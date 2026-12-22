# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Recorded handoff conditions and pointing receipts, with no hardware writes."""
import errno
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, RLock, Thread
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from asterielle.alpaca import AlpacaEndpoint
from asterielle.alpaca_motion import Motion, MotionTransport
from asterielle.alpaca_observing import AlpacaCamera
from asterielle.observatory_session import ObservatorySession
from asterielle.recorded_acquisition import Exposure


class HandoffTests(TestCase):
    def setUp(self):
        self.interfaces = [
            dict(device_type=kind, number=number, name='Seestar S30 Pro '+kind)
            for kind, number in [('telescope', 0), ('camera', 0), ('camera', 1),
                                 ('focuser', 0), ('focuser', 1), ('switch', 0), ('filterwheel', 0)]
        ]
        self.pose = dict(driverversion='1.3.4', interfaceversion=3, tracking=False,
                         slewing=False, athome=True, atpark=True, altitude=-89.8,
                         azimuth=0., alignmentmode=0)
        self.change = None
        self.open = set()
        self.requests = []
        case = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                url = urlsplit(self.path)
                case.requests.append(url.path)
                if url.path.endswith('/tracking') and case.requests.count(url.path) == 2 and case.change:
                    case.pose.update(case.change)
                error = 0
                if url.path.endswith('/configureddevices'):
                    value = [dict(DeviceType=item['device_type'], DeviceNumber=item['number'],
                                  DeviceName=item['name']) for item in case.interfaces]
                elif url.path.endswith('/apiversions'):
                    value = [1]
                elif url.path.endswith('/description'):
                    value = dict(ManufacturerVersion=case.pose['driverversion'])
                else:
                    kind, number, member = url.path.split('/')[-3:]
                    if member == 'connected':
                        value = (kind, int(number)) in case.open
                    else:
                        value = case.pose.get(member)
                        error = 1024 if value is None else 0
                tx = int(parse_qs(url.query).get('ClientTransactionID', ['0'])[0])
                payload = json.dumps(dict(Value=value, ErrorNumber=error, ErrorMessage='',
                                          ClientTransactionID=tx, ServerTransactionID=1)).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        mount = Mock()
        mount.owns.return_value = False
        self.service = SimpleNamespace(_live=mount, _stopped=False, supervised_pointing=False,
                                       _motion=SimpleNamespace(factory=MotionTransport),
                                       _equipment=SimpleNamespace(owners={}))
        self.record = dict(id='fixture', model_key='s30-pro', ip='127.0.0.1', port=server.server_port,
                           alpaca=dict(interfaces=self.interfaces))
        self.session = ObservatorySession(self.service)
        self.session.job = dict(observing=True)

    def connect(self):
        return self.session.review_cold_connection(self.record, Event())

    def test_native_tracking_refuses_before_connection_even_with_park_and_links_false(self):
        self.pose.update(tracking=True, athome=False, altitude=76.03, azimuth=327.03)
        with self.assertRaisesRegex(PermissionError, 'tracking or moving'):
            self.connect()

    def test_device_can_report_parked_before_closure_is_complete(self):
        self.pose.update(altitude=-84.8)
        with self.assertRaisesRegex(PermissionError, 'arm readings disagree'):
            self.connect()

    def test_passive_read_failure_prevents_connection(self):
        self.pose['tracking'] = None
        with self.assertRaisesRegex(ValueError, 'Could not verify current telescope'):
            self.connect()

    def test_external_wide_angle_is_checked_before_opening_mount(self):
        self.open.add(('camera', 1))
        with self.assertRaisesRegex(PermissionError, 'still open'):
            self.connect()

    def test_folded_and_idle_reaches_existing_connection_worker(self):
        self.connect()
        self.assertEqual(self.requests.count('/api/v1/telescope/0/tracking'), 2)
        self.assertEqual(self.requests.count('/api/v1/switch/0/connected'), 2)
    def test_flag_change_with_unchanged_encoders_prevents_connection(self):
        for update in ({'atpark': False}, {'alignmentmode': 1}):
            with self.subTest(update=update):
                self.pose.update(athome=True, atpark=True, alignmentmode=0)
                self.change = update
                self.requests.clear()
                with self.assertRaisesRegex(PermissionError, 'changed during handoff'):
                    self.connect()


class MotionUncertaintyTests(TestCase):
    def test_restart_requires_reconciliation_if_marker_cannot_be_inspected(self):
        with TemporaryDirectory() as root:
            directory = Path(root)
            self.assertFalse(Motion(SimpleNamespace(directory=directory)).unsafe())
            with patch.object(Path, 'lstat', side_effect=OSError(errno.EIO, 'marker lookup failed')):
                self.assertTrue(Motion(SimpleNamespace(directory=directory)).unsafe())

    def test_lost_stage_b_reply_keeps_uncertainty_without_relying_on_marker_lookup(self):
        for command in ('park', 'unpark'):
            with self.subTest(command=command), TemporaryDirectory() as root:
                values = {'connected': True, 'can'+command: True, 'slewing': False,
                          'tracking': False, 'atpark': command == 'unpark'}

                def get(_endpoint, path, _timeout):
                    parts = urlsplit(path)
                    tx = int(parse_qs(parts.query)['ClientTransactionID'][0])
                    return json.dumps(dict(Value=values[parts.path.split('/')[-1]],
                                           ClientTransactionID=tx, ServerTransactionID=1,
                                           ErrorNumber=0, ErrorMessage='')).encode()

                transport = SimpleNamespace(get=get, closed=True, fixture_only=True)
                service = SimpleNamespace(directory=Path(root), lock=RLock(),
                                          _live=Mock(), _end_hardware=Mock())
                motion = Motion(service, transport_factory=lambda: transport)
                record = dict(id='fixture', ip='192.0.2.16', port=32323)

                def no_reply(_endpoint, member, tx, _timeout):
                    self.assertEqual((member, tx), (command, 6))
                    self.assertTrue(motion.marker.is_file())
                    raise TimeoutError('lost synthetic reply')

                transport.stage_b_command = Mock(side_effect=no_reply)

                def execute():
                    motion.state.update(command=command, profile_id=record['id'], history=[], job={})
                    motion._run(record, 'motion_execute')

                # A lost reply keeps the marker and the unsafe state without
                # needing any marker metadata after the PUT may have been sent.
                with patch.object(motion, '_marker_may_exist',
                                  side_effect=AssertionError('mutation outcome must not depend on lookup')):
                    execute()
                transport.stage_b_command.assert_called_once()
                self.assertTrue(motion.marker.exists())
                self.assertTrue(motion.unsafe())
                self.assertEqual(motion.state['phase'], 'uncertain')

                # Reconcile only after stationary readbacks and confirmation.
                values.update(interfaceversion=3, driverversion='1.3.4',
                              athome=command == 'park', atpark=command == 'park')
                motion.state.update(history=[], job={}, encoder_recovery=False,
                                    reconciliation_observation='arm_stowed_stationary' if command == 'park'
                                    else 'arm_deployed_stationary')
                motion._run(record, 'motion_reconcile')
                self.assertEqual(motion.state['phase'], 'reconciled')
                self.assertFalse(motion.marker.exists())
                transport.stage_b_command.assert_called_once()

                values['connected'] = False
                execute()
                self.assertEqual(motion.state['phase'], 'preflight_failed')
                self.assertFalse(motion.marker.exists())
                transport.stage_b_command.assert_called_once()


class PointingEvidenceTests(TestCase):
    def test_small_correction_requires_the_owning_workers_bound_exposure(self):
        with TemporaryDirectory() as root:
            service = SimpleNamespace(directory=Path(root))
            motion = Motion(service)
            request = dict(action='motion_pointing_prepare', id='fixture', target_id='Iris',
                           supervised=True, no_other_controller=True, clearance_confirmed=True,
                           outdoor_setup_confirmed=True)
            correction = dict(ra_degrees=315., dec_degrees=68., offset_arcmin=13.)
            with self.assertRaisesRegex(PermissionError, 'bound pointing exposure'):
                motion._pointing_action(request, observing=True, independent_observe=True,
                                        correction=correction)
            with self.assertRaisesRegex(PermissionError, 'owning Observe attempt'):
                motion._pointing_action(request, observing=True, independent_observe=True,
                                        correction=correction, recovery={'target': {'id': 'Iris'}})

    def test_recovery_expiry_is_measured_after_context_and_file_reads(self):
        from asterielle.alpaca import AlpacaError
        from asterielle.field_astrometry import file_identity

        with TemporaryDirectory() as root:
            path = Path(root) / 'captured.fits'
            path.write_bytes(b'fixture')
            observe = SimpleNamespace(telescope=Mock(), stop=Event())
            camera = AlpacaCamera(observe, 'fixture')
            target = dict(id='NGC7023', frame='ICRS', ra_hours=21., dec_degrees=68.)
            site, lease = ({'id': 'site'}, ('epoch', 'marker', 0.))
            evidence = dict(captured=0., path=path, identity=file_identity(path.stat()), site=site,
                            lease=lease, target=target)
            camera.optical_recovery = evidence
            with patch('time.monotonic', return_value=89.) as clock:
                camera.optical_context = Mock(return_value=(site, lease))
                camera.check_optical_recovery(evidence, target, site)

                def context():
                    clock.return_value = 90.3
                    return site, lease
                camera.optical_context.side_effect = context
                with self.assertRaisesRegex(AlpacaError, 'exposure expired'):
                    camera.check_optical_recovery(evidence, target, site)

    def test_failed_optical_verification_keeps_mount_and_actual_exposure_evidence(self):
        with TemporaryDirectory() as root:
            folder = Path(root)
            exposure = Exposure(folder/'frame.fits', requested_seconds=5,
                                commanded_at='2026-12-21T00:53:19Z', filter='IR')
            exposure.path.write_bytes(b'fixture pointing frame')
            mount = SimpleNamespace(state={'command_coordinates': {'frame': 1}, 'source': 'synthetic_fixture'})
            observing = SimpleNamespace(telescope=SimpleNamespace(_motion=mount), stop=Event(),
                                        state={}, publish=Mock())
            adapter = AlpacaCamera(observing, 'fixture')
            adapter.frame = Mock(return_value=exposure)
            target = dict(id='NGC0869', name='h Persei Cluster', frame='J2000',
                          ra_hours=2.3162666666666665, dec_degrees=57.11725)
            with patch('asterielle.field_astrometry.verify', side_effect=ValueError('Catalogue solve failed')):
                with self.assertRaisesRegex(RuntimeError, 'stars did not verify'):
                    adapter.centre(target, folder)
            record = json.loads((folder/'pointing-1.json').read_text())
            self.assertEqual(record['optical']['state'], 'unverified')
            self.assertEqual(record['exposure']['requested_seconds'], 5)
            self.assertIsNone(record['exposure']['measured_seconds'])
            self.assertEqual(record['mount']['command_coordinates']['frame'], 1)
            self.assertEqual(exposure.path.read_bytes(), b'fixture pointing frame')


class SyncWireTests(TestCase):
    def test_sync_uses_explicit_equatorial_parameters_and_rejects_invalid_data(self):
        wire = MotionTransport()
        endpoint = AlpacaEndpoint('192.0.2.16',32323)
        with patch.object(wire, '_exchange', return_value=b'fixture') as exchange:
            self.assertEqual(wire.pointing_command(endpoint, 'synctocoordinates',
                                                  dict(RightAscension=21.57, Declination=72.64), 1, 1), b'fixture')
            self.assertEqual(exchange.call_args.args[1:4], ('PUT','/api/v1/telescope/0/synctocoordinates',1))
            self.assertEqual(parse_qs(exchange.call_args.args[4])['RightAscension'], ['21.57'])
            self.assertEqual(parse_qs(exchange.call_args.args[4])['Declination'], ['72.64'])
            exchange.reset_mock()
            for invalid in (dict(RightAscension=float('nan'),Declination=0.),
                            dict(RightAscension=True,Declination=0.),
                            dict(RightAscension=24.,Declination=0.),
                            dict(RightAscension=1.,Declination=91.),
                            dict(Azimuth=13.,Altitude=27.)):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    wire.pointing_command(endpoint,'synctocoordinates',invalid,1,1)
            exchange.assert_not_called()


    def test_pointing_admission_runs_after_queue_and_connection_before_request_bytes(self):
        from asterielle.alpaca import AlpacaError
        from asterielle.alpaca_schedule import device_queue
        from time import monotonic

        endpoint = AlpacaEndpoint('192.0.2.16', 32323)
        wire = MotionTransport()
        socket = Mock()
        connected = Event()
        released = Event()
        reached = Event()
        outcomes = []

        def connect(_):
            connected.set()
            if not released.wait(1):
                raise AssertionError('test did not release the simulated connect')

        socket.connect.side_effect = connect

        def admission(check_budget):
            self.assertTrue(connected.is_set())
            self.assertGreater(check_budget(), 0)
            reached.set()
            raise AlpacaError('visit revoked while connecting')

        def send():
            try:
                wire.pointing_command(endpoint, 'unpark', {}, 1, 2, before_send=admission)
            except (AlpacaError, AssertionError, TimeoutError) as error:
                outcomes.append(str(error))

        with patch.object(wire, '_open_socket', return_value=socket):
            queue = device_queue(endpoint)
            with queue.slot(stop=False, can_start=False, timeout=2, cancel=None):
                worker = Thread(target=send)
                worker.start()
                with queue.condition:
                    # The actual transport competes for the same device slot.
                    end = monotonic() + 1
                    while not queue.requests and monotonic() < end:
                        queue.condition.wait(.01)
                    self.assertTrue(queue.requests)
                self.assertFalse(connected.is_set())
                self.assertFalse(reached.is_set())
            try:
                self.assertTrue(connected.wait(1))
                self.assertFalse(reached.is_set())
            finally:
                released.set()
                worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcomes, ['visit revoked while connecting'])
        self.assertTrue(wire.closed)
        socket.sendall.assert_not_called()

    def test_pointing_admits_once_for_multiple_http_writes(self):
        from asterielle.alpaca import _DeadlineSocket

        transport = MotionTransport()
        socket, admission = Mock(), Mock()
        wrapped = _DeadlineSocket(transport, socket, transport.now() + 2, admission)
        wrapped.sendall(b'headers')
        wrapped.sendall(b'body')
        admission.assert_called_once()
        self.assertEqual([c.args[0] for c in socket.sendall.call_args_list], [b'headers', b'body'])


class SyncReadbackEvidenceTests(TestCase):
    def test_pre_sync_gap_uses_mount_readback_in_the_same_frame(self):
        from asterielle.optical_recovery import distinguishable_sync

        measured = dict(ra_hours=0., dec_degrees=0.)
        for arcminutes, allowed in ((19.99, False), (20., False), (20.01, False),
                                    (29.99, False), (30., True), (30.01, True)):
            with self.subTest(arcminutes=arcminutes):
                pose = dict(rightascension=0., declination=arcminutes / 60)
                error, distinguishable = distinguishable_sync(pose, measured)
                self.assertAlmostEqual(error * 60, arcminutes)
                self.assertIs(distinguishable, allowed)

    def test_pre_sync_gap_respects_right_ascension_wrap(self):
        from asterielle.optical_recovery import distinguishable_sync

        pose = dict(rightascension=23.99, declination=0.)
        error, distinguishable = distinguishable_sync(pose, dict(ra_hours=.01, dec_degrees=0.))
        self.assertAlmostEqual(error, .3)
        self.assertFalse(distinguishable)


class OfflinePointingInputTests(TestCase):
    def test_corrupted_and_missing_files_fail_before_loading_the_engine(self):
        from hashlib import sha256
        from asterielle import blind_astrometry

        with TemporaryDirectory() as directory:
            root = Path(directory)
            index = root / 'indexes'
            manifest = root / 'data/installation/pointing-support.json'
            manifest.parent.mkdir(parents=True)
            name = 'index-4108.fits'
            manifest.write_text(json.dumps(dict(indexes=[
                dict(file=name, bytes=3, sha256=sha256(b'abc').hexdigest())])))
            with patch.object(blind_astrometry, 'ROOT', root):
                with self.assertRaisesRegex(ValueError, 'unavailable'):
                    blind_astrometry.verified_solver(index)
                index.mkdir()
                (index / name).write_bytes(b'xyz')
                with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                    blind_astrometry.verified_solver(index)
                (index / 'extra.fits').write_bytes(b'abc')
                with self.assertRaisesRegex(ValueError, 'dedicated directory'):
                    blind_astrometry.verified_solver(index)

    def test_cancelled_request_does_not_spawn_a_solver(self):
        from asterielle.blind_astrometry import resolve

        stop = Event()
        stop.set()
        with patch('asterielle.blind_astrometry.subprocess.Popen') as spawn:
            with self.assertRaises(InterruptedError):
                resolve(Path('unused.fits'), (), stop)
        spawn.assert_not_called()

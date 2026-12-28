# SPDX-License-Identifier: GPL-3.0-or-later
"""End-to-end Observe ownership through the ordinary HTTP client on local loopback."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from asterielle.camera_buffer import BufferState, CameraBuffer
from asterielle.captures import CaptureStore
from asterielle.immediate_observing import ImmediateObserving
from asterielle.telescope_service import TelescopeService


class CommunicationRecovery(TestCase):
    def setUp(self):
        self.interfaces = [('telescope', 0), ('camera', 0), ('camera', 1), ('focuser', 0),
                           ('focuser', 1), ('filterwheel', 0), ('switch', 0)]
        self.open = set()
        self.writes = []
        self.image_requests = []
        self.image = pack('<16H', *range(16))
        self.refuse_image = False
        self.fault = None
        self.stalled = False
        self.pose = dict(driverversion='1.3.4', interfaceversion=3, equatorialsystem=1,
                         tracking=False, slewing=False, athome=True, atpark=False,
                         altitude=-89.8, azimuth=0., alignmentmode=0, canpark=True,
                         canslewasync=True, cansettracking=True, canpulseguide=True,
                         imageready=False, camerastate=0, ccdtemperature=15.,
                         cameraxsize=2160, cameraysize=3840, sensorname='Test sensor',
                         rightascension=5., declination=35.)
        case = self

        class Peer(BaseHTTPRequestHandler):
            def answer(self, fields, **values):
                reply = dict(ClientTransactionID=int(fields.get('ClientTransactionID', ['0'])[0]),
                             ServerTransactionID=1, ErrorNumber=0, ErrorMessage='')
                reply.update(values)
                data = json.dumps(reply).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                url = urlsplit(self.path)
                fields = parse_qs(url.query)
                if url.path.endswith('/configureddevices'):
                    value = [dict(DeviceType=k, DeviceNumber=n, DeviceName='Seestar S30 Pro ' +
                                  (('Telephoto Camera','Wide Angle Camera')[n] if k=='camera' else k.title()))
                             for k, n in case.interfaces]
                elif url.path.endswith('/apiversions'):
                    value = [1]
                elif url.path.endswith('/description'):
                    value = dict(ServerName='Lab', Manufacturer='Fixture', ManufacturerVersion='1.3.4')
                else:
                    k, n, name = url.path.split('/')[-3:]
                    if (k, int(n), name) == ('camera', 0, 'imagearray'):
                        case.image_requests.append(tuple(case.writes))
                        if case.refuse_image:
                            self.answer(fields, ErrorNumber=1024)
                            return
                        tx = int(fields['ClientTransactionID'][0])
                        payload = pack('<iiII7i', 1, 0, tx, 1, 44, 8, 8, 2, 4, 4, 0) + case.image
                        self.send_response(200)
                        self.send_header('Content-Type', 'application/imagebytes')
                        self.send_header('Content-Length', str(len(payload)))
                        self.end_headers()
                        self.wfile.write(payload)
                        return
                    if name == 'connected':
                        value = (k, int(n)) in case.open
                    elif case.stalled and name in ('athome','altitude','azimuth','slewing','tracking','alignmentmode'):
                        return  # Socket closes without a status reply. Connection flags still work.
                    else:
                        value = case.pose.get(name)
                self.answer(fields, Value=value, ErrorNumber=1024 if value is None else 0)

            def do_PUT(self):
                k, n, member = self.path.split('/')[-3:]
                fields = parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
                value = fields.get('Connected', [''])[0] == 'true'
                case.writes.append((k, int(n), member, value))
                if member != 'connected':
                    self.answer(fields, ErrorNumber=1024)
                    return
                if case.fault == 'postconnect' and k == 'camera' and value:
                    case.stalled = True
                    case.fault = None
                if case.fault and k == 'camera' and value:
                    if case.fault == 'open':
                        case.open.add((k, int(n)))
                    if case.fault == 'changed':
                        case.open.discard(('telescope', 0))
                    case.stalled = True
                    case.fault = None
                    return
                if value:
                    case.open.add((k, int(n)))
                else:
                    case.open.discard((k, int(n)))
                self.answer(fields)

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Peer)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        f = TemporaryDirectory()
        self.addCleanup(f.cleanup)
        self.folder = Path(f.name)
        self.start()
        self.addCleanup(lambda: self.service.shutdown())
        s = self.service
        s.action(dict(action='verify_alpaca', ip='127.0.0.1', port=server.server_port))
        s._setup.thread.join(10)
        result = s.snapshot()['alpaca_setup']
        self.assertEqual(result['state'], 'complete', result)
        item, = result['results']
        self.key = s.action(dict(action='remember_alpaca', candidate_id=item['candidate_id'],
                                 name='Indoor fixture'))['selected_id']

    def start(self):
        self.service = TelescopeService(self.folder, session_scheduler=False)
        self.observe = ImmediateObserving(self.service, None)
        self.service.immediate_observing = self.observe

    def action(self, name, phase, **kwargs):
        self.observe.action(dict(action=name, **kwargs))
        self.observe.worker.join(20)
        state = self.observe.snapshot()
        self.assertFalse(state['busy'])
        self.assertEqual(state['phase'], phase, state.get('error'))

    def connect(self, phase):
        self.action('connect', phase, source='alpaca', profile_id=self.key)

    def recover(self, phase):
        self.action('recover', phase, source='alpaca', profile_id=self.key, setup_confirmed=True)

    def interrupted(self, fault='closed'):
        self.fault = fault
        self.connect('action_required')
        self.assertEqual(self.writes, [('telescope',0,'connected',True), ('camera',0,'connected',True)])
        self.assertFalse(self.service._session.owned(self.observe.adapter.record))

    def verify_recovery(self):
        with self.assertRaises(PermissionError):
            self.observe.action(dict(action='recover', source='alpaca', profile_id=self.key,
                                     setup_confirmed=False))
        self.recover('action_required')
        self.assertEqual(len(self.writes), 2)
        self.stalled = False
        self.recover('ready')
        self.assertEqual(self.writes[2:], [('telescope',0,'connected',False),
                                          ('telescope',0,'connected',True),
                                          ('camera',0,'connected',True)])
        self.action('disconnect', 'disconnected')
        self.assertEqual(self.open, set())

    def test_same_session_waits_for_real_pose_then_recovers(self):
        self.interrupted()
        self.verify_recovery()

    def test_backend_restart_preserves_independent_confirmed_mount(self):
        self.interrupted()
        self.service.shutdown()
        self.start()
        self.verify_recovery()

    def test_open_camera_without_ack_is_never_adopted(self):
        self.interrupted('open')
        self.stalled = False
        self.recover('action_required')
        self.assertEqual(len(self.writes), 2)

    def test_observed_mount_break_invalidates_restart_even_if_open_again(self):
        self.interrupted('changed')
        self.open.add(('telescope', 0))
        self.stalled = False
        self.recover('action_required')
        self.assertEqual(len(self.writes), 2)

    def test_guided_inspection_does_not_advertise_silent_mount_as_responding(self):
        self.fault = 'postconnect'
        self.service.action(dict(action='session_guided_connect', id=self.key))
        session = self.service._session
        session.thread.join(20)
        view = session.view(self.key)
        self.assertFalse(session.busy())
        self.assertFalse(view['readiness']['ready_for_sky'])
        self.assertEqual(view['guided']['phase'], 'partial', (view['error'], view['guided'], self.writes))
        self.assertIn('Live readings interrupted', view['guided']['message'])
        self.assertEqual(len(self.writes), 2)
        self.stalled = False
        self.service.action(dict(action='session_disconnect', id=self.key))
        session.thread.join(20)
        self.assertFalse(self.open)

    def test_active_session_detects_partial_outage_and_recovers(self):
        from asterielle.observatory_session import OperationBudget
        self.connect('ready')
        session = self.service._session
        record = self.observe.adapter.record

        def refresh():
            session.budget = OperationBudget(record, 'session_read_state', 80, 40, session.cancel)
            try:
                session._observe(record, mode='summary')
            finally:
                session.budget = None
            return session.view(self.key)

        self.stalled = True
        snapshot = refresh()
        mount = next(g for g in snapshot['telemetry']['groups'] if g['device_type']=='telescope')
        self.assertTrue(mount['device_connected'])
        self.assertNotEqual(mount['status'], 'responding')
        self.assertEqual(snapshot['control_state'], 'attention')
        self.assertEqual(self.observe.snapshot()['mount_link'], 'stale')
        self.assertEqual(len(self.writes), 2)
        self.stalled = False
        snapshot = refresh()
        self.assertEqual(snapshot['control_state'], 'connected')
        self.assertEqual(self.observe.snapshot()['mount_link'], 'verified')
        self.assertEqual(len(self.writes), 2)
        self.action('disconnect', 'disconnected')
        self.assertFalse(self.open)

    def test_observe_retains_owned_camera_if_final_read_cannot_preserve_image(self):
        self.connect('ready')
        record = self.service._record(self.key)
        ledger = CameraBuffer(self.folder, record, 0)
        ledger.write(BufferState(unread=True))
        initial = list(self.writes)
        self.action('disconnect', 'failed')
        self.assertIn('saving', self.observe.snapshot()['error'])
        self.assertEqual(self.writes, initial)
        self.assertTrue(self.service._equipment.owner('camera', 0).owns(record))
        self.assertTrue(self.service._live.owns(record))
        self.assertTrue(ledger.read().unread)
        self.service.shutdown()
        self.start()
        self.pose['imageready'] = True
        self.recover('ready')
        self.assertFalse(ledger.read().unread)
        self.action('disconnect', 'disconnected')

    def test_equipment_release_cannot_skip_unread_image_or_unreadable_record(self):
        s = self.service
        record = s._record(self.key)
        s.action(dict(action='session_camera_connect', id=self.key))
        s._session.thread.join(20)
        owner = s._equipment.owner('camera', 0)
        self.assertTrue(owner.owns(record))
        before = list(self.writes)
        ledger = CameraBuffer(self.folder, record, 0)
        ledger.write(BufferState(unread=True))
        for damage in (False, True):
            if damage:
                with ledger._area() as fd:
                    ledger._commit(fd, ledger.name, {'schema': 999})
            s.action(dict(action='session_disconnect', id=self.key))
            s._session.thread.join(20)
            self.assertIn('storage', s._session.error)
            self.assertEqual(self.writes, before)
            self.assertTrue(owner.owns(record))

    def pending_buffer_after_restart(self, ready):
        self.connect('ready')
        ledger = CameraBuffer(self.folder, self.service._record(self.key), 0)
        ledger.write(BufferState(unread=True))
        self.pose['imageready'] = ready
        self.service.shutdown()
        self.start()
        return ledger

    def test_recovery_preserves_unread_raster_before_any_release(self):
        ledger = self.pending_buffer_after_restart(True)
        opened = tuple(self.writes)
        self.recover('ready')
        self.assertEqual(self.image_requests, [opened])
        stored = ledger.read()
        self.assertEqual(stored.phase, 'clear')
        store = CaptureStore(self.folder)
        with store.root() as directory:
            image, metadata = store.image(directory, stored.original_id)
        self.assertEqual(bytes(image.data), self.image)
        self.assertEqual(metadata['attribution'], 'unverified')
        self.assertIsNone(metadata['captured_at'])
        self.assertIsNone(metadata['actual_exposure_seconds'])
        self.assertEqual(self.writes[2:4], [('camera',0,'connected',False),
                                           ('telescope',0,'connected',False)])
        self.action('disconnect', 'disconnected')

    def test_recovery_leaves_unread_buffer_for_a_later_successful_read(self):
        ledger = self.pending_buffer_after_restart(False)
        opened = tuple(self.writes)
        self.recover('action_required')
        self.assertEqual(self.image_requests, [])
        self.assertEqual(tuple(self.writes), opened)
        self.pose['imageready'] = True
        self.refuse_image = True
        self.recover('action_required')
        self.assertEqual(self.image_requests, [opened])
        self.assertEqual(tuple(self.writes), opened)
        self.assertEqual(ledger.read().phase, 'unread')
        self.refuse_image = False
        self.recover('ready')
        self.assertEqual(ledger.read().phase, 'clear')
        self.action('disconnect', 'disconnected')

    def test_recovery_cannot_release_when_original_cannot_be_saved(self):
        ledger = self.pending_buffer_after_restart(True)
        opened = tuple(self.writes)
        with patch('asterielle.acquisition.preserve', side_effect=OSError('Save failed')):
            self.recover('action_required')
        self.assertEqual(self.image_requests, [opened])
        self.assertEqual(tuple(self.writes), opened)
        self.assertEqual(ledger.read().phase, 'unread')
        self.recover('ready')
        self.action('disconnect', 'disconnected')

    def test_recovery_retains_bytes_if_confirmation_changes_during_storage(self):
        from asterielle.acquisition import preserve

        ledger = self.pending_buffer_after_restart(True)
        opened = tuple(self.writes)

        def store_and_lose_mount_record(*args, **kwargs):
            original = preserve(*args, **kwargs)
            self.service._live.marker.unlink()
            return original

        with patch('asterielle.acquisition.preserve', side_effect=store_and_lose_mount_record):
            self.recover('action_required')
        self.assertEqual(tuple(self.writes), opened)
        self.assertEqual(ledger.read().phase, 'unread')
        receipt = self.service._session.idle_recovery_report
        saved, = [row['capture_id'] for row in receipt['rows'] if 'capture_id' in row]
        store = CaptureStore(self.folder)
        with store.root() as directory:
            image, metadata = store.image(directory, saved)
        self.assertEqual(bytes(image.data), self.image)
        self.assertEqual(metadata['attribution'], 'unverified')

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the native camera worker with a synthetic driver and no device."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import numpy as np

from asterielle.acquisition import Acquisition, ExposureTarget, FIELDS
from asterielle.alpaca import HTTPTransport
from asterielle.holodeck_transport import MemorySocket
from asterielle.immediate_observing import ObservingStop
from asterielle.observatory_session import OperationBudget
from asterielle.preview import Pixels, PreviewTarget


class ExposureDispatchTest(TestCase):
    def test_start_is_admitted_after_connect(self):
        for case in ('stop', 'camera lease', 'mount lease', 'visit expired',
                     'visit withdrawn', 'visit active', 'renewal', 'stop after write', 'lost acknowledgement'):
            with self.subTest(case=case):
                report, starts, recovery = self.capture(case)
                if case in ('stop', 'camera lease', 'mount lease', 'visit expired', 'visit withdrawn'):
                    self.assertEqual(starts, 0)
                    self.assertFalse(report['exposure_started'])
                    self.assertFalse(recovery)
                    if case in ('camera lease', 'mount lease'):
                        self.assertIn('ownership_lost', report['error'])
                    else:
                        self.assertEqual(report['state'], 'cancelled_before_start')
                else:
                    self.assertEqual(starts, 1)
                    self.assertTrue(report['exposure_started'])
                    if case == 'lost acknowledgement':
                        self.assertFalse(report['final_state_verified'])
                        self.assertTrue(recovery)
                    else:
                        self.assertTrue(report['final_state_verified'])
                        self.assertTrue(report['original_preserved'])
                        self.assertFalse(report['exposure_timing_verified'])
                        self.assertFalse(recovery)

    def test_explicit_filter_requires_agreement_before_every_exposure(self):
        for case, band in (('wrong filter', 'lp'), ('wrong filter', 'ircut'),
                           ('missing filter', 'lp'), ('ambiguous filter', 'lp'),
                           ('unsettled filter', 'lp')):
            with self.subTest(case=case, band=band):
                report, starts, recovery = self.capture(case, band)
                self.assertEqual(starts, 0)
                self.assertFalse(report['exposure_started'])
                self.assertFalse(report['original_preserved'])
                self.assertEqual(report['error'], report['filter_error'])
                self.assertFalse(recovery)

    def test_filter_evidence_and_preservation_after_exposure(self):
        for case, band, expected in (('control', 'lp', 'LP'), ('control', 'ircut', 'IR'),
                                     ('changed after exposure', 'lp', None),
                                     ('missing after exposure', 'lp', None),
                                     ('missing filter', None, None)):
            with self.subTest(case=case, band=band):
                report, starts, recovery = self.capture(case, band)
                self.assertEqual(starts, 1)
                self.assertTrue(report['final_state_verified'])
                self.assertTrue(report['original_preserved'])
                self.assertFalse(recovery)
                self.assertEqual(report['stored_filter'], expected)
                self.assertEqual('filter_error' in report, case.endswith('after exposure'))

    def capture(self, case, requested_filter=None):
        epoch = datetime(2026, 12, 21, tzinfo=timezone.utc)
        class FixtureClock(datetime):
            elapsed = 0

            @classmethod
            def now(cls, tz=None):
                return (epoch + timedelta(seconds=cls.elapsed)).astimezone(tz)

        def wait(seconds):
            FixtureClock.elapsed += seconds
            return False

        stop = ObservingStop()
        record = dict(ip='127.0.0.1', port=39983, id='fixture')
        devices = [('Telescope', 0, 'Seestar S30 Pro'), ('Camera', 0, 'Seestar S30 Pro Telephoto Camera'),
                   ('Camera', 1, 'Seestar S30 Pro Wide Angle Camera')]
        record['alpaca'] = dict(interfaces=[dict(device_type=kind.lower(), number=number, name=name)
                                           for kind, number, name in devices])
        lease = dict(expires_at=1e10)
        owner = PreviewTarget('fixture', 0, (), lease)
        mount_lease = dict(expires_at=1e10)
        active = SimpleNamespace(camera=owner, starts=0, connected=False)
        mount = SimpleNamespace(owns=lambda record: True, _leases={'fixture': mount_lease},
                                links={'fixture': {}}, _renew=Mock())
        camera = SimpleNamespace(owns=lambda record: True, links={'fixture': {}}, _renew=Mock())
        properties = dict(cameraxsize=2160, cameraysize=3840, maxbinx=1, maxbiny=1,
                          canasymmetricbin=False, exposuremin=.01, exposuremax=30, exposureresolution=.01,
                          gain=10, gainmin=0, gainmax=100, binx=1, biny=1, startx=0, starty=0, numx=2160,
                          numy=3840, offset=0, readoutmode=0, connected=True, interfaceversion=3,
                          driverversion='1.3.4', sensortype=0, canabortexposure=True)

        def envelope(tx, value):
            return json.dumps(dict(Value=value, ErrorNumber=1024 if value is None else 0,
                                   ErrorMessage='', ClientTransactionID=tx, ServerTransactionID=tx+1)).encode()

        class FixtureSocket(MemorySocket):
            def connect(self, address):
                active.connected = True
                if case == 'stop':
                    stop.set()
                elif case == 'camera lease':
                    active.camera = replace(owner, lease=lease.copy())
                elif case == 'mount lease':
                    mount._leases['fixture'] = mount_lease.copy()
                elif case == 'renewal':
                    lease['expires_at'] += 10

        class Driver(HTTPTransport):
            fixture_only = True

            def get(self, endpoint, path, timeout):
                uri = urlsplit(path)
                member = uri.path.rsplit('/', 1)[-1]
                tx = int(parse_qs(uri.query).get('ClientTransactionID', [0])[0])
                if member == 'configureddevices':
                    value = [dict(DeviceType=kind, DeviceNumber=number, DeviceName=name)
                             for kind, number, name in devices]
                elif member == 'apiversions':
                    value = [1]
                elif '/telescope/' in path:
                    value = {'connected': True, 'tracking': True, 'slewing': False}[member]
                elif '/camera/1/' in path:
                    value = False
                elif '/filterwheel/' in path:
                    names = ['LP', 'IR']
                    position = int(requested_filter == 'ircut')
                    if case == 'wrong filter' or case == 'changed after exposure' and active.starts:
                        position = 1 - position
                    if case == 'ambiguous filter':
                        names = ['LP', 'IR', 'LP']
                    if case == 'unsettled filter':
                        position = -1
                    if case == 'missing filter' or case == 'missing after exposure' and active.starts:
                        names = None
                    value = {'names': names, 'position': position}[member]
                elif member in ('camerastate', 'imageready'):
                    pending = active.starts and FixtureClock.elapsed < 10
                    value = bool(active.starts and not pending) if member == 'imageready' else 2 if pending else 0
                else:
                    value = properties.get(member)
                self.closed = True
                return envelope(tx, value)

            def _open_socket(self, family, endpoint):
                return FixtureSocket(self)

            def respond(self, request):
                headers, _, form = request.partition(b'\r\n\r\n')
                assert b'PUT /api/v1/camera/0/startexposure ' in headers
                active.starts += 1
                if case == 'lost acknowledgement':
                    return b'', 'reset'
                if case == 'stop after write':
                    stop.set()
                body = envelope(int(parse_qs(form.decode())['ClientTransactionID'][0]), True)
                return (b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: '
                        + str(len(body)).encode() + b'\r\nConnection: close\r\n\r\n' + body, None)

            def get_image(self, *args, **kwargs):
                pixels = np.arange(2160 * 3840, dtype='<u2').tobytes()
                return Pixels(2160, 3840, memoryview(pixels), struct.Struct('<H'))

        def visit_admission(seconds):
            self.assertTrue(active.connected)
            self.assertEqual(seconds, 10)
            if case == 'visit expired':
                return None
            def admit(commit):
                if case == 'visit withdrawn':
                    return False
                commit()
                return True
            return admit

        with TemporaryDirectory() as directory:
            budget = OperationBudget(record, 'session_field_camera', 120, 120,
                                     SimpleNamespace(wait=wait, is_set=lambda: False), preview_camera=0)
            service = SimpleNamespace(directory=Path(directory), _stopped=False, lock=RLock(),
                                      _session=SimpleNamespace(budget=budget, safety=False),
                                      _live=mount, _equipment=SimpleNamespace(owner=lambda *_:camera),
                                      _preview=SimpleNamespace(matches=lambda a, b: a.lease is b.lease,
                                                               clock=lambda: 1, _slots={}),
                                      _first_light=SimpleNamespace(owned_target=lambda *_:active.camera),
                                      _inspector=Mock(), _contacts=Mock(), _begin_hardware=Mock(), _end_hardware=Mock())
            driver = Driver()
            acq = Acquisition(service, transport_factory=lambda:driver, image_factory=lambda *a, **kw:driver)
            selection = dict.fromkeys(FIELDS)
            selection.update(camera=0, duration_seconds=10)
            capabilities = dict(devices=[dict(device_type='camera', number=0, properties={},
                                              connection_generation=1)])
            target = ExposureTarget(0, owner, selection, capabilities, full_frame=True, tracked=True,
                                    field_camera=True, observing=True, field_stop=stop, mount_lease=mount_lease,
                                    visit_admission=visit_admission if case.startswith('visit') else None,
                                    requested_filter=requested_filter)
            with patch('asterielle.acquisition.datetime', FixtureClock):
                acq.run(record, target, budget)
            if acq.report['original_preserved']:
                from asterielle.captures import CaptureStore
                store = CaptureStore(Path(directory))
                with store.root() as folder:
                    _, metadata, warning, _ = store.metadata(folder, acq.report['capture_id'])
                self.assertIsNone(warning)
                self.assertEqual(metadata['requested_exposure_seconds'], 10)
                acq.report['stored_filter'] = metadata.get('filter_name')
            return acq.report, active.starts, service._session.safety

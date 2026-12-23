# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, RLock, Thread
from time import monotonic
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from asterielle.alpaca import AlpacaEndpoint, HTTPTransport, PROPERTIES, _property
from asterielle.alpaca_observing import AlpacaCamera
from asterielle.imaging import ImagingWorkspace
from asterielle.immediate_observing import ImmediateObserving, ObservingCancelled, ObservingStop
from asterielle.onboard_accessories import Accessory
from asterielle.telescope_service import TelescopeService


class ManualFocusTests(TestCase):
    def setUp(self):
        self.readings = dict(driverversion='1.3.4', interfaceversion=4, absolute=True,
                             ismoving=False, tempcompavailable=True, tempcomp=False,
                             position=50, maxstep=100, maxincrement=10)
        record = dict(ip='127.0.0.1', port=32323)
        owner = Mock()
        owner.owns.return_value = True
        service = SimpleNamespace(_equipment=Mock(), _session=Mock(), lock=RLock(),
                                  _begin_hardware=Mock(), _end_hardware=Mock())
        service._equipment.owner.return_value = owner
        record['id'] = 'fixture'
        core_lease = dict(expires_at=monotonic()+30)
        owner._leases = {record['id']:dict(expires_at=monotonic()+30)}
        service._hardware_lease = object()
        observing = SimpleNamespace(closed=False, stop=ObservingStop())
        camera = SimpleNamespace(key=record['id'], service=service, record=record,
                                 observing=observing, tracked=False,
                                 core_leases=Mock(return_value=(core_lease,)),
                                 owns_core=Mock(return_value=True), unsafe=Mock(return_value=False))
        observing.adapter = camera
        self.focus = Accessory(camera, 'focuser')
        self.focus.refresh_management = Mock()
        self.focus.stationary = Mock()
        self.focus.link = Mock()
        self.focus.get = Mock(side_effect=self.read_property)
        self.focus.move = Mock(side_effect=self.move)

    def read_property(self, kind, number, member):
        self.assertEqual((kind, number), ('focuser', 0))
        value = self.readings[member]
        return _property(value, PROPERTIES[kind][member]) if member in PROPERTIES[kind] else value

    def move(self, member, position):
        self.assertEqual(member, 'move')
        self.readings.update(position=position)

    def test_position_read_describes_only_the_directions_within_limits(self):
        for position, allowed in ((5, [10]), (50, [-10, 10]), (95, [-10]), (105, [])):
            with self.subTest(position=position):
                self.readings.update(position=position)
                result = self.focus.run()
                self.assertEqual(result['position'], position)
                self.assertEqual(result['manual_steps'], allowed)
        self.focus.move.assert_not_called()

    def test_readable_position_can_have_unavailable_manual_focus(self):
        for readings in ({'maxstep': 0}, {'maxincrement': 5}, {'tempcomp': True}):
            with self.subTest(readings=readings):
                self.readings.update(maxstep=100, maxincrement=10, tempcomp=False)
                self.readings.update(readings)
                result = self.focus.run()
                self.assertEqual(result['position'], 50)
                self.assertEqual(result['manual_steps'], [])
                self.assertTrue(result['manual_focus_status'])
                with self.assertRaises((ValueError, RuntimeError)):
                    self.focus.run(10)
        self.focus.move.assert_not_called()

    def test_manual_move_rechecks_current_limits_and_refreshes_allowed_steps(self):
        self.readings.update(position=85)
        self.assertEqual(self.focus.run()['manual_steps'], [-10, 10])
        self.readings.update(maxstep=90)
        with self.assertRaisesRegex(ValueError, 'exceeds'):
            self.focus.run(10)
        self.focus.move.assert_not_called()
        self.readings.update(maxstep=100)
        result = self.focus.run(10)
        self.focus.move.assert_called_once_with('move', 95)
        self.assertEqual((result['position'], result['manual_steps']), (95, [-10]))

    def test_autofocus_keeps_its_own_step_limit_and_requires_tracking(self):
        self.readings.update(maxincrement=40)
        with self.assertRaises(PermissionError):
            self.focus.run(30, focus_scan=True)
        self.focus.camera.tracked = True
        self.focus.camera.core_leases.return_value *= 2
        self.focus.core_leases = None  # A separate tracked observing operation.
        self.assertEqual(self.focus.run(focus_scan=True),
                         dict(position=50, max_step=100, max_increment=40))
        self.assertEqual(self.focus.run(30, focus_scan=True), dict(position=80))
        self.focus.move.assert_called_once_with('move', 80)

    def test_unowned_or_uncertain_equipment_never_reads_or_moves_accessory(self):
        self.focus.camera.unsafe.return_value = True
        with self.assertRaises(PermissionError):
            self.focus.run()
        self.focus.get.assert_not_called()
        self.focus.move.assert_not_called()
        self.focus.link.assert_not_called()

    def test_post_move_rechecks_compensation_and_preserves_position(self):
        def move(member, position):
            self.move(member, position)
            self.readings.update(tempcomp=True)

        self.focus.move.side_effect = move
        result = self.focus.run(10)
        self.assertEqual(result['position'], 60)
        self.assertEqual(result['manual_steps'], [])
        self.assertIn('already controlling', result['manual_focus_status'])

    def test_write_guard_uses_current_operation_and_original_lease(self):
        focus = self.focus
        focus.run()
        with focus.focus_write_guard() as deadline:
            self.assertGreater(deadline, monotonic())
        focus.camera.owns_core.return_value = False
        with self.assertRaises(PermissionError), focus.focus_write_guard():
            self.fail('The move survived loss of its original core lease')
        focus.camera.owns_core.return_value = True
        focus.owner._leases[focus.camera.key] = dict(expires_at=monotonic()+30)
        with self.assertRaises(PermissionError), focus.focus_write_guard():
            self.fail('The move survived replacement of its accessory lease')

    def test_stop_prevents_new_write_without_claiming_a_mutation(self):
        focus = self.focus
        focus.run()
        focus.stop.set()
        with self.assertRaises(ObservingCancelled), focus.focus_write_guard():
            self.fail('The move survived Stop')
        self.assertFalse(focus.sent)

    def test_transport_holds_write_guard_through_body_and_releases_before_acknowledgement(self):
        wire = HTTPTransport()
        endpoint = AlpacaEndpoint('127.0.0.1', 32323)
        sock = Mock()
        locked = Lock()
        chunks = []

        @contextmanager
        def guard():
            sock.connect.assert_called_once()
            with locked:
                yield monotonic()+1

        def send(data):
            self.assertTrue(locked.locked())
            chunks.append(data)

        def disconnected(buffer, capacity):
            self.assertFalse(locked.locked())
            raise ConnectionError('fixture lost the acknowledgement')

        sock.sendall.side_effect = send
        sock.recv_into.side_effect = disconnected
        form = b'Position=60'
        with patch.object(wire, '_open_socket', return_value=sock), self.assertRaises(ConnectionError):
            wire._exchange(endpoint, 'PUT', '/api/v1/focuser/0/move', 2, form, write_guard=guard)
        self.assertTrue(b''.join(chunks).endswith(b'\r\n\r\n'+form))
        self.assertTrue(wire.closed)


class QueuedFocusTests(TestCase):
    def test_adjustment_cannot_adopt_ownership_after_waiting_for_poll(self):
        for route in ('observe', 'workbench'):
            for change in ('mount disconnect', 'replace mount', 'replace camera', 'connect mount',
                           'connect camera', 'tracking starts', 'renew', 'stop', 'camera only'):
                with self.subTest(route=route, change=change):
                    self.check_poll(route, change)

    def check_poll(self, route, change):
        with TemporaryDirectory() as directory:
            service = TelescopeService(Path(directory), session_scheduler=False)
            observing = ImmediateObserving(service, ImagingWorkspace(Path(directory)))
            service.immediate_observing = observing
            key = 'focus-fixture'
            record = dict(id=key, source='alpaca', model_key='s30-pro', ip='127.0.0.1', port=32323)
            entered, release = Event(), Event()

            def grant(owner):
                owner._mark(key)
                owner.links[key] = owner.empty(intent='local_confirmed', connected=True, phase='connected')
                owner._grant(record)

            class PendingPoll(Thread):
                def join(self, timeout=None):
                    entered.set()
                    super().join(timeout)

            def poll():
                if not release.wait(5):
                    return
                with service.lock:
                    if change == 'mount disconnect':
                        mount._clear(key)
                        mount.links[key].update(intent='none', phase='idle', connected=False)
                    elif change in ('replace mount', 'replace camera'):
                        (mount if change == 'replace mount' else camera)._grant(record)
                    elif change == 'connect mount':
                        adapter.managing_mount = True
                        grant(mount)
                    elif change == 'connect camera':
                        grant(camera)
                    elif change == 'tracking starts':
                        adapter.tracked = True
                    elif change == 'renew':
                        camera._renew(record, camera.links[key])
                        mount._renew(record, mount.links[key])
                    service._session.job = None

            with patch.object(service, '_record', return_value=record):
                adapter = observing.adapter = AlpacaCamera(observing, key)
                camera, mount = service._equipment.owner('camera', 0), service._live
                observing.state.update(source='alpaca', profile_id=key, phase='ready')
                observing.hardware_reserved.set()
                with service.lock:
                    if change != 'connect camera':
                        grant(camera)
                    adapter.managing_mount = change not in ('connect mount', 'connect camera', 'camera only')
                    if adapter.managing_mount:
                        grant(mount)
                    adapter.manual_focus_readback = (dict(position=35, manual_steps=[-10, 10]),
                                                     adapter.core_leases(record), False)
                session = service._session
                session.job = dict(action='session_observe_poll', record_id=key, state='running')
                session.thread = PendingPoll(target=poll, daemon=True)
                session.thread.start()
                try:
                    with (patch.object(Accessory, 'refresh_management'),
                          patch.object(Accessory, 'stationary'),
                          patch.object(Accessory, 'link') as link,
                          patch.object(Accessory, 'get', side_effect=['1.3.4', 4]),
                          patch.object(Accessory, 'read', side_effect=[{'position': 35}, {'position': 45}]),
                          patch.object(Accessory, 'focus_limits', return_value=(100, 10)),
                          patch.object(Accessory, 'move') as move):
                        command = dict(kind='focuser', selection=10)
                        if route == 'observe':
                            result = observing.action(dict(command, action='field_accessory'))
                        else:
                            result = service.action(dict(command, action='session_accessory', id=key))['observe_control']
                        self.assertEqual(result['phase'], 'focusing')
                        self.assertTrue(entered.wait(2))
                        move.assert_not_called()
                        if change == 'stop':
                            self.assertEqual(observing.action(dict(action='stop'))['phase'], 'stopping')
                        release.set()
                        observing.worker.join(5)
                        self.assertFalse(observing.worker.is_alive())
                        result = observing.snapshot()
                        if change in ('renew', 'camera only'):
                            self.assertIsNone(result['error'])
                            move.assert_called_once_with('move', 45)
                            self.assertEqual(result['focuser']['position'], 45)
                        else:
                            move.assert_not_called()
                            link.assert_not_called()
                            self.assertIsNone(result['focuser'])
                finally:
                    release.set()
                    session.thread.join(5)
                    observing.shutdown()
                    service.shutdown()

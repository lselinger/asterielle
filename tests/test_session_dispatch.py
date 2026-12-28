# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise native setter framing through the ordinary session budget, without hardware."""
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from asterielle.alpaca import AlpacaEndpoint, AlpacaError, HTTPTransport
from asterielle.alpaca_connection import ConnectionTransport
from asterielle.observatory_session import OperationBudget, SessionTransport


class TestSessionDispatch(TestCase):
    def setUp(self):
        self.endpoint = AlpacaEndpoint('127.0.0.1', 33311)
        self.cancel = Event()
        self.raw = ConnectionTransport()
        self.service = SimpleNamespace(_session=SimpleNamespace(budget=None), _contacts=Mock())
        self.transport = SessionTransport(self.service, self.raw)
        self.events = []
        self.wire = Mock()
        self.wire.connect.side_effect = lambda addr: self.events.append('connected')
        self.wire.sendall.side_effect = lambda data: self.events.append('sent')
        reply = bytearray(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}')

        def receive(buf, size):
            length = min(size, len(reply))
            buf[:length] = reply[:length]
            del reply[:length]
            return length

        self.wire.recv_into.side_effect = receive
        sockets = patch.object(self.raw, '_open_socket', return_value=self.wire)
        sockets.start()
        self.addCleanup(sockets.stop)

    def dispatch(self, kind, connected, action, *, guard_error=False):
        budget = OperationBudget(dict(ip=self.endpoint.host, port=self.endpoint.port),
                                 action, 1, 10, self.cancel)
        self.service._session.budget = budget

        @contextmanager
        def guard():
            self.events.append('enter')
            if guard_error:
                raise AlpacaError('ownership changed')
            try:
                yield lambda: budget.deadline
            finally:
                self.events.append('exit')

        def before_send(prepare):
            self.events.append('prepare')
            prepare()

        if kind == 'telescope':
            setter, target = self.transport.set_connected, ()
        else:
            setter, target = self.transport.set_interface_connected, (kind, 0)
        HTTPTransport.dispatch(self.transport, setter,
                               (self.endpoint, *target, connected, 1, 4), guard,
                               self.cancel, before_send=before_send)

    def verify_setter(self, kind, connected, action):
        self.dispatch(kind, connected, action)
        request = b''.join(c.args[0] for c in self.wire.sendall.call_args_list)
        self.assertTrue(request.startswith(f'PUT /api/v1/{kind}/0/connected '.encode()))
        self.assertIn(b'Connected=' + str(connected).lower().encode(), request)
        self.assertEqual(self.events, ['connected', 'enter', 'prepare', 'sent', 'sent', 'exit'])
        self.assertIs(self.transport.progress, self.raw.progress)
        self.assertTrue(self.transport.progress.completed)
        self.assertTrue(self.transport.closed)
        self.assertEqual(self.service._session.budget.requests, 1)

    def test_mount_connect(self):
        self.verify_setter('telescope', True, 'session_guided_connect')

    def test_camera_release(self):
        self.verify_setter('camera', False, 'session_disconnect')

    def test_supervised_release(self):
        self.verify_setter('telescope', False, 'session_recover_idle')

    def test_camera_ownership_changed_during_connection(self):
        with self.assertRaisesRegex(AlpacaError, 'ownership changed'):
            self.dispatch('camera', True, 'session_guided_connect', guard_error=True)
        self.assertFalse(self.transport.progress.write_started)
        self.wire.sendall.assert_not_called()
        self.wire.close.assert_called_once()

    def test_cancellation_during_connection(self):
        self.wire.connect.side_effect = lambda _: self.cancel.set()
        with self.assertRaises(AlpacaError):
            self.dispatch('telescope', True, 'session_connect')
        self.wire.sendall.assert_not_called()
        self.assertFalse(self.transport.progress.transmitted)

    def test_lost_reply_preserves_dispatch_evidence(self):
        self.wire.recv_into.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.dispatch('camera', False, 'session_disconnect')
        self.assertTrue(self.transport.progress.transmitted)
        self.assertFalse(self.transport.progress.completed)
        self.assertTrue(self.transport.closed)

    def test_budget_still_excludes_mount_setter_for_camera_operation(self):
        with self.assertRaisesRegex(AlpacaError, 'camera_only_setter_scope'):
            self.dispatch('telescope', True, 'session_camera_connect')
        self.wire.connect.assert_not_called()

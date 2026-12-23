# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from threading import RLock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from asterielle.alpaca import PROPERTIES, _property
from asterielle.onboard_accessories import Accessory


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
        service._session.owned.return_value = [('camera', 0)]
        camera = SimpleNamespace(service=service, record=record, unsafe=Mock(return_value=False))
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
        self.focus.service._session.owned.return_value.append(('telescope', 0))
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

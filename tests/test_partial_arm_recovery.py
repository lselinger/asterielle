# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Scoped checks for equipment access after a verified partial-arm Stop."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from asterielle.alpaca_observing import AlpacaCamera


class PartialArmTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.record = dict(id='device', model_key='s30-pro')
        service = SimpleNamespace(directory=Path(folder.name), lock=RLock(), _record=lambda _:self.record)
        service._motion = SimpleNamespace(deploy_arm=Mock(), unsafe=Mock(return_value=False))
        service._session = SimpleNamespace(owned=Mock(return_value=[('telescope',0),('camera',0)]))
        self.camera = AlpacaCamera(SimpleNamespace(telescope=service), 'device')
        self.camera.unsafe = Mock(return_value=False)
        self.camera.observe_mount = Mock(return_value={'driverversion':'1.3.4','interfaceversion':3,'altitude':-89.8,
            'alignmentmode':0,'athome':True,'atpark':True,'tracking':False,'slewing':False})
        self.camera.connect = Mock()
        self.service = service

        def release_camera(action, **_):
            self.assertEqual(action,'session_camera_disconnect')
            service._session.owned.return_value = [('telescope',0)]

        self.camera._action = Mock(side_effect=release_camera)

    def partial(self, *, reported=-86.56, owned=True):
        self.camera.observe_mount.return_value.update(altitude=reported, athome=True, atpark=False)
        self.service._session.owned.return_value = [('telescope',0)] if owned else []

    def test_stop_keeps_stow_available_with_home_switch_still_asserted(self):
        def stop(_):
            self.partial()
            return 'stopped', {'altitude':-86.56}
        self.service._motion.deploy_arm.side_effect = stop
        self.assertEqual(self.camera.open_arm(),'stopped')
        self.camera.connect.assert_not_called()
        self.assertEqual(self.camera.stow_pose(),'away')
        self.assertEqual(self.camera.stopped_arm_altitude,-86.56)

    def test_explicit_recovery_does_not_accept_changed_pose_or_owner(self):
        for owned, reported in ((False,-86.56),(True,-87.0)):
            with self.subTest(owned=owned, reported=reported):
                self.partial(owned=owned,reported=reported)
                with self.assertRaisesRegex(RuntimeError,'could not be verified'):
                    self.camera.finish_mount_stop(-86.56)
                self.camera.connect.assert_not_called()

    def test_full_deployment_and_folded_stop_resume_camera(self):
        for result, altitude in [('open',3.6),('stopped',-89.8)]:
            with self.subTest(result=result):
                self.camera.connect.reset_mock()
                self.service._session.owned.return_value = [('telescope',0),('camera',0)]
                self.service._motion.deploy_arm.return_value = result, {'altitude':altitude}
                self.assertEqual(self.camera.open_arm(),result)
                self.assertIsNone(self.camera.stopped_arm_altitude)
                self.camera.connect.assert_called_once_with()

    def prepare_stow(self, *, withheld_at=None, error='timeout', uncertain=False):
        self.partial()
        self.service._session._ensure_management = Mock()
        self.service._live = SimpleNamespace(owns=Mock(return_value=True))
        self.camera.stopped_arm_altitude = -86.56
        self.camera.observing.publish = Mock()

        def release(_):
            self.service._session.owned.return_value = []

        self.camera._action = Mock(side_effect=release)
        motion = self.service._motion
        motion.state = {}
        motion.thread = Mock()
        motion._clear = Mock()

        def park(value, *, field_stow):
            nonlocal withheld_at
            self.assertIs(field_stow, self.camera)
            stage = value['action']
            if stage == withheld_at:
                withheld_at = None
                motion.state = {'phase': 'uncertain' if uncertain else 'preflight_failed', 'error': error}
            elif stage == 'motion_prepare':
                motion.state = {'phase': 'prepared'}
            else:
                self.camera.observe_mount.return_value.update(altitude=-89.8, atpark=True)
                motion.state = dict(profile_id='device', command='park', phase='awaiting_observer', logical_complete=True)

        motion.action = Mock(side_effect=park)
        return motion

    def test_refused_park_keeps_partial_arm_owned_for_a_new_confirmed_stow(self):
        for stage, error, keep_connected in (
            ('motion_prepare', 'timeout', False),
            ('motion_execute', 'park_requires_both_cameras_released', False),
            ('motion_prepare', 'timeout', True),
        ):
            with self.subTest(stage=stage, error=error, keep_connected=keep_connected):
                motion = self.prepare_stow(withheld_at=stage, error=error)
                self.camera.connect.reset_mock()
                with self.assertRaisesRegex(RuntimeError, 'Park failed verification'):
                    self.camera.stow(clearance_confirmed=True, keep_connected=keep_connected)
                self.camera._action.assert_not_called()
                self.camera.connect.assert_not_called()
                self.assertEqual(self.camera.stopped_arm_altitude, -86.56)
                motion._clear.assert_not_called()
                with self.assertRaisesRegex(PermissionError, 'clear'):
                    self.camera.stow(clearance_confirmed=False, keep_connected=keep_connected)
                self.assertEqual(motion.action.call_args.args[0]['action'], stage)

                # A new, confirmed request performs fresh preparation after the refusal clears.
                motion.action.reset_mock()
                with patch('asterielle.alpaca_observing.sleep'):
                    self.assertEqual(self.camera.stow(clearance_confirmed=True, keep_connected=keep_connected),
                                     'Stationary Home and Park verified')
                self.assertEqual([call.args[0]['action'] for call in motion.action.call_args_list],
                                 ['motion_prepare', 'motion_execute'])
                motion._clear.assert_called_once()
                self.assertIsNone(self.camera.stopped_arm_altitude)
                if keep_connected:
                    self.camera.connect.assert_called_once()
                    self.camera._action.assert_not_called()
                else:
                    self.camera.connect.assert_not_called()
                    self.camera._action.assert_called_once_with('session_disconnect')

    def test_uncertain_park_leaves_recovery_without_releasing_mount(self):
        motion = self.prepare_stow(withheld_at='motion_execute', error='timeout', uncertain=True)
        self.camera.unsafe.side_effect = lambda: motion.state.get('phase') == 'uncertain'
        with self.assertRaisesRegex(RuntimeError, 'Park failed verification'):
            self.camera.stow(clearance_confirmed=True)
        self.assertEqual(motion.state['phase'], 'uncertain')
        with self.assertRaisesRegex(PermissionError, 'Locally owned idle equipment'):
            self.camera.stow(clearance_confirmed=True)
        self.assertEqual([call.args[0]['action'] for call in motion.action.call_args_list],
                         ['motion_prepare', 'motion_execute'])
        self.camera._action.assert_not_called()
        motion._clear.assert_not_called()

    def test_partial_recovery_requires_park_if_arm_now_reads_folded(self):
        self.prepare_stow()
        self.camera.observe_mount.return_value.update(altitude=-89.8)
        with self.assertRaisesRegex(RuntimeError, 'Home and Park'):
            self.camera.stow(clearance_confirmed=True)
        self.camera._action.assert_not_called()
        self.assertEqual(self.camera.stopped_arm_altitude, -86.56)

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Scoped checks for equipment access after a verified partial-arm Stop."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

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

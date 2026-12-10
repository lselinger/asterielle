# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from threading import Event
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from asterielle.holodeck import VirtualEquipment
from asterielle.holodeck_scene import OPTICS, horizon, scenery, terrain_shape
from asterielle.holodeck_transport import CameraPeer
from asterielle.observatory_context import SIMULATOR_SITES
from asterielle.preview import PreviewError


class VirtualCameraTransportTests(TestCase):
    def setUp(self):
        self.rig = VirtualEquipment('s30-pro', SIMULATOR_SITES['prairie'])
        self.rig.connect()
        self.peer = CameraPeer(self.rig)
        self.events = {}
        self.stop = Event()
        # The transport must remain socket-free even if a test host has a
        # listening service at the fixture's reserved endpoint.
        sockets = patch('asterielle.alpaca.socket.socket', side_effect=AssertionError('Fixture opened a socket'))
        sockets.start()
        self.addCleanup(sockets.stop)
        self.frame = np.arange(128*96,dtype=np.uint16).reshape(96,128)

    def capture(self):
        return self.peer.capture(0, 30, 0., lambda: self.rig.pixels(self.frame), self.stop,
                                 lambda **fields: self.events.update(fields))

    def scenario(self, name):
        self.rig.configure(name,'2026-10-15T05:00:00Z',False)

    def test_partial_body_is_reread_without_starting_another_exposure(self):
        self.scenario('transfer')
        self.capture()
        result = self.capture()
        self.assertEqual(result.data,self.rig.pixels(self.frame).data)
        self.assertEqual(self.peer.receipt(),dict(starts=2,transfers=3,injected_faults=['interrupt']))
        self.assertTrue(self.events['image_transfer_retry_verified'])

    def test_replaced_buffer_is_never_retried_or_accepted(self):
        self.scenario('replacement')
        self.capture()
        with self.assertRaisesRegex(PreviewError, 'image_transfer_buffer_changed'):
            self.capture()
        self.assertEqual((self.peer.starts,self.peer.transfers),(2,2))
        self.assertNotIn('image_transfer_retry_verified',self.events)

    def test_identity_is_checked_again_after_retry(self):
        from datetime import datetime, timedelta

        self.scenario('transfer')
        self.capture()
        respond = self.peer.respond

        def replace_after_reply(request):
            result = respond(request)
            if request.startswith(b'GET /api/v1/camera/0/imagearray') and self.peer.transfers == 3:
                self.peer.stamp = (datetime.fromisoformat(self.peer.stamp)+timedelta(seconds=1)).isoformat()
            return result

        self.peer.respond = replace_after_reply
        with self.assertRaisesRegex(PreviewError, 'image_transfer_buffer_changed'):
            self.capture()
        self.assertEqual((self.peer.starts,self.peer.transfers),(2,3))
        self.assertTrue(self.events['image_transfer_retry_attempted'])
        self.assertNotIn('image_transfer_retry_verified',self.events)

    def test_deadline_and_completion_read_reuse_bounded_retry(self):
        for mode, verification in (('timeout','image_transfer_retry_verified'),
                                   ('telemetry','camera_read_retry_verified'),
                                   ('slow',None)):
            with self.subTest(mode=mode):
                self.peer = CameraPeer(self.rig)
                self.events.clear()
                self.scenario(mode)
                self.capture()
                self.capture()
                self.assertEqual(self.peer.starts,2)
                if verification:
                    self.assertTrue(self.events[verification])
                else:
                    self.assertEqual(self.peer.receipt()['injected_faults'],['delay'])
                    self.assertNotIn('image_transfer_retry_attempted',self.events)

    def test_missing_readback_never_counts_an_unverified_frame(self):
        self.scenario('stale')
        self.capture()
        with self.assertRaises(ConnectionResetError):
            self.capture()
        self.assertFalse(self.rig.camera_readback_available)
        self.assertEqual((self.peer.starts,self.peer.transfers),(2,1))
        self.assertNotIn('camera_read_retry_verified',self.events)

    def test_rejected_command_and_abort_never_read_an_image(self):
        self.scenario('command')
        with self.assertRaises(PreviewError):
            self.capture()
        self.assertEqual(self.peer.starts,0)
        self.stop.set()
        self.assertIsNone(self.capture())
        self.assertFalse(self.peer.active)
        self.assertEqual((self.peer.starts,self.peer.transfers),(1,0))


class VirtualOpticsTests(TestCase):
    def test_camera_projection_and_filter_have_visible_effects(self):
        params = dict(defocus=.1, sky_brightness=.9, clouds=8, seconds=.2, filter_name='IR Cut', site='prairie')
        wide = OPTICS['s30-pro'][1]
        a = scenery(wide,55,14,**params)
        b = scenery(wide,75,14,**params)
        self.assertEqual(a.shape,(480,270,3))
        self.assertGreater(np.mean(np.abs(a.astype(float)-b)),400)
        self.assertFalse(np.array_equal(a,scenery(wide,55,23,**params)))
        lp = scenery(wide,55,14,**{**params,'filter_name':'LP'})
        self.assertLess(np.mean(lp[...,1]),np.mean(a[...,1])*.7)
        def contrast(values):
            return np.abs(np.diff(values.astype(float),axis=0)).mean()
        blurry = scenery(wide,55,14,**{**params,'defocus':4.})
        self.assertLess(contrast(blurry),contrast(a)*.8)
        self.assertAlmostEqual(horizon(55),float(terrain_shape(np.array(55),np)))

    def test_virtual_heater_and_power_have_time_dependent_telemetry(self):
        seconds = [0.]
        rig = VirtualEquipment('s30', SIMULATOR_SITES['prairie'], clock=lambda:seconds[0])
        rig.connect()
        before = rig.report()
        rig.heater = True
        seconds[0] += 60.
        heating = rig.report()
        self.assertGreater(heating['temperature_c'],before['temperature_c'])
        self.assertLess(heating['battery_percent'],before['battery_percent'])
        rig.charging = True
        seconds[0] += 60.
        self.assertGreater(rig.report()['battery_percent'],heating['battery_percent'])

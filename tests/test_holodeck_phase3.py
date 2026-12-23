# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from asterielle.holodeck import VirtualEquipment
from asterielle.holodeck_scene import OPTICS, horizon, scenery, terrain_asset
from asterielle.observatory_context import SIMULATOR_SITES
import test_holodeck
from test_holodeck import SETTINGS, TARGET


class DarkTransitionTest(TestCase):
    setUp = test_holodeck.HolodeckTest.setUp
    wait = test_holodeck.HolodeckTest.wait
    wait_for_image = test_holodeck.HolodeckTest.wait_for_image

    def test_simulator_reconciles_dark_before_pointing_and_autofocus(self):
        observing = self.observing
        observing.action(dict(action='field_accessory',kind='filterwheel',selection='Dark'))
        self.assertEqual(observing.adapter.rig.filter,'Dark')
        observing.action(dict(action='simulator_environment',scenario='clear',
                              utc='2026-10-15T05:00:00Z',charging=False))
        with patch.object(observing,'target',return_value=TARGET):
            observing.action(dict(action='target',target_id=TARGET['id']))
        adapter = observing.adapter
        ordering = []
        acquire, focus = adapter.acquire, adapter.autofocus

        def point(*args):
            ordering.append(('point',adapter.rig.filter))
            return acquire(*args)

        def measure():
            ordering.append(('focus',adapter.rig.filter))
            return focus()

        with patch.object(adapter,'acquire',point), patch.object(adapter,'autofocus',measure):
            observing.action(dict(action='image',settings=SETTINGS,setup_confirmed=False))
            self.wait_for_image()
        state = observing.snapshot()
        self.assertEqual(ordering,[('point','IR Cut'),('focus','IR Cut')])
        self.assertEqual(state['verified_filter'],'IR/CUT')
        self.assertEqual(state['recorded_outcome'],'completed')
        self.assertEqual(state['observing_sequence']['focus'],'done')
        self.assertNotEqual(state['observing_sequence']['stow'],'done')

    def test_unverified_filter_never_reaches_pointing(self):
        with patch.object(self.observing,'target',return_value=TARGET):
            self.observing.action(dict(action='target',target_id=TARGET['id']))
        adapter = self.observing.adapter
        with (patch.object(adapter,'apply_observing_filter',return_value={'name':'Dark'}),
              patch.object(adapter,'acquire') as acquire):
            self.observing.action(dict(action='image',settings=SETTINGS,setup_confirmed=False))
            self.observing.worker.join(5)
            acquire.assert_not_called()
        state = self.observing.snapshot()
        self.assertIsNone(state['verified_filter'])
        self.assertEqual(state['observing_sequence']['filter'],'interrupted')


class ImmersionTests(TestCase):
    def test_each_site_has_a_distinct_shared_skyline_and_render(self):
        params = dict(defocus=.03,sky_brightness=1,clouds=8,seconds=.2,filter_name='IR Cut')
        frames = {}
        for site, settings in SIMULATOR_SITES.items():
            rig = VirtualEquipment('s30-pro',settings)
            geometry = rig.geometry(TARGET)
            self.assertEqual(geometry['horizon_degrees'],horizon(geometry['azimuth_degrees'],site))
            frames[site] = scenery(OPTICS['s30-pro'][1],55,11,site=site,**params)
        self.assertEqual(len({horizon(55,site) for site in frames}),3)
        self.assertEqual(len({frame.tobytes() for frame in frames.values()}),3)

    def test_terrain_matte_and_horizon_agree_at_each_sample(self):
        for site in ('prairie', 'coastal'):
            with self.subTest(site=site):
                pixels, skyline = terrain_asset(site)
                colour, opacity = pixels[..., :3], pixels[..., 3]
                self.assertTrue(np.all(colour <= opacity[..., None]))
                self.assertTrue(np.all((opacity >= 128).any(axis=0)))
                first = np.argmax(opacity >= 128, axis=0)
                columns = np.arange(len(first))
                above = opacity[first - 1, columns].astype(float)
                below = opacity[first, columns].astype(float)
                contour = first - 1 + (127.5 - above) / (below - above)
                np.testing.assert_allclose(skyline, 24 - contour * 55 / (len(pixels) - 1),
                                           atol=.0006)

    def test_synthetic_emission_is_target_specific_and_exposure_responsive(self):
        from asterielle.synthetic_sky import training_nebula
        original = np.full((180,100),100,np.uint16)
        dark = training_nebula(original,'NGC7023',(0,0),1,0)
        iris = training_nebula(original,'NGC7023',(0,0),1,1)
        longer = training_nebula(original,'NGC7023',(0,0),1,1.7)
        rosette = training_nebula(original,'NGC2237',(0,0),1,1)
        self.assertTrue(np.array_equal(original,dark))
        self.assertGreater(longer.mean(),iris.mean())
        self.assertFalse(np.array_equal(iris,rosette))

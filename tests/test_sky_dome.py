# SPDX-License-Identifier: GPL-3.0-or-later
from datetime import datetime, timezone
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
from math import pi, radians, sin
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np

from asterielle.clear_horizon import Survey
from asterielle.sky_dome import sky_dome
from asterielle.survey_display import environmental_png, exposure_quality
from asterielle.survey_store import SurveyStore
from asterielle.settings import Conflict
from asterielle.preview import Pixels
from struct import Struct


class DomeTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = SurveyStore(directory.name)
        self.site = dict(latitude=52,longitude=-106,elevation_m=0)
        self.scope = dict(site_id='test-site',mode='live')
        self.row = dict(schema_version=2,site_id='test-site',location=[52,-106,0],instrument='North pad',
                        valid=True,source='observer',measured_utc='2026-12-16T00:00:00Z',expires_utc='2026-12-18T00:00:00Z',
                        regions=[dict(azimuth=345,span=30,lower=15,upper=36,uncertainty=1,state='clear'),
                                 dict(azimuth=345,span=30,lower=42,upper=53,uncertainty=1,state='obstructed'),
                                 dict(azimuth=345,span=30,lower=59,upper=75,uncertainty=1,state='clear')])
        self.store.save(dict(revision=0,entries={'test-site':dict(enabled=True,placement='North pad',history=[self.row])}))
        self.request=dict(revision=1,scope=self.scope,site=self.site,at='2026-12-17T00:00:00Z',minimum_elevation=18)

    def test_solid_angle_and_classification(self):
        result=sky_dome(self.store,dict(self.request,direction=[0,25]))
        self.assertEqual(result['direction']['state'],'clear')
        get=lambda lo,hi:radians(28)*(sin(radians(hi))-sin(radians(lo)))
        self.assertAlmostEqual(result['denominator'],2*pi*(1-sin(radians(18))))
        self.assertAlmostEqual(result['steradians']['clear'],get(18,35)+get(60,74))
        self.assertAlmostEqual(result['steradians']['obstructed'],get(43,52))
        self.assertGreater(result['steradians']['uncertain'],0)
        self.assertLess(result['steradians']['uncertain'],result['steradians']['unknown'])
        when=datetime(2026,12,17,tzinfo=timezone.utc)
        survey=Survey(self.store.horizon(1,self.scope,None),self.site)
        for a in [.4,12.7,13.7,30.25,346.2,359.3]:
            for h in [19.4,27.3,35.8,40.2,46.1,58.9,67.3,83.4]:
                found=next((s for low,high,bottom,top,s in result['cells'] if low<a<high and bottom<h<top),'unknown')
                self.assertEqual(found if found!='uncertain' else 'unknown',survey.classify(h,a,when)[0])

    def test_scope_time_and_revision_fail_closed(self):
        for changes, expected in [(dict(at='2026-12-19T02:00:00Z'),'stale_measurement'),
                                  (dict(site=dict(self.site,latitude=53)),'site_changed')]:
            result=sky_dome(self.store,dict(self.request,**changes))
            self.assertEqual(result['status'],expected)
            self.assertEqual(result['cells'],[])
        self.store.save(dict(revision=1,entries={'test-site':dict(enabled=True,placement='North pad',
                                                                 history=[self.row,dict(self.row,valid=False)])}))
        with self.assertRaises(Conflict):
            sky_dome(self.store,self.request)
        self.assertEqual(sky_dome(self.store,dict(self.request,revision=2))['status'],'invalidated')

    def test_structure_preview_preserves_sensor_and_reports_range(self):
        source=np.arange(64*32,dtype='<u2').reshape(64,32)*np.uint16(32)
        raw=source.tobytes()
        image=Pixels(64,32,memoryview(raw),Struct('<H'))
        quality=exposure_quality(image)
        self.assertGreater(quality['p998'],quality['p50'])
        self.assertEqual(quality['full_scale_fraction'],0)
        self.assertTrue(environmental_png(image).startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertEqual(image.data,raw)

    def test_repeated_buffer_read_recovery_is_read_only_and_bounded(self):
        from asterielle.acquisition import read_survey_buffer

        old = SimpleNamespace(data=b'identical preceding raster')
        new = SimpleNamespace(data=b'distinct sampled sensor frame')
        baseline = sha256(old.data).hexdigest()
        ready = Mock(return_value=True)
        delay = Mock(return_value=True)
        read = Mock(side_effect=[old,new])
        pixels, samples = read_survey_buffer(old,baseline,read,ready=ready,delay=delay)
        self.assertIs(pixels,new)
        self.assertEqual(samples[:2],[baseline,baseline])
        self.assertEqual(read.call_count,2)
        ready.reset_mock()
        read=Mock(return_value=old)
        pixels,samples=read_survey_buffer(old,baseline,read,ready=ready,delay=delay)
        self.assertEqual(samples,[baseline]*3)
        self.assertEqual(read.call_count,2)
        delay=Mock(return_value=False)
        read.reset_mock()
        read_survey_buffer(old,baseline,read,ready=ready,delay=delay)
        read.assert_not_called()

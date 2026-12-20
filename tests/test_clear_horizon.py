# SPDX-License-Identifier: GPL-3.0-or-later
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from threading import Event, RLock
from types import SimpleNamespace
from unittest import TestCase
from zoneinfo import ZoneInfo

import numpy as np

from asterielle.clear_horizon import Survey, assess_survey
from asterielle.horizon import Horizon, assess
from asterielle.immediate_observing import ImmediateObserving
from asterielle.visibility import Track, calculate, opportunity, SECTORS
from asterielle.wide_angle_geometry import Lens, align_rays, local_to_pixel, pixel_to_local


SITE = {'latitude':50.45, 'longitude':-104.62, 'elevation_m':0, 'timezone':'America/Regina'}
START = datetime(2026,12,17,3,30,tzinfo=timezone.utc)
UTC = ZoneInfo('UTC')


def region(start, span, lower, upper, state, uncertainty=.4):
    return dict(azimuth=start, span=span, lower=lower, upper=upper, state=state, uncertainty=uncertainty)


def survey(regions=None):
    return {
        'context':{'site_id':'test-site', 'instrument':'S30 Pro, marked pad', 'mode':'simulator'},
        'survey':{
            'schema_version':2, 'valid':True, 'site_id':'test-site', 'instrument':'S30 Pro, marked pad',
            'location':[50.45,-104.62,0], 'source':'controlled_fixture',
            'measured_utc':(START-timedelta(hours=1)).isoformat(),
            'expires_utc':(START+timedelta(hours=1)).isoformat(),
            'regions':regions if regions is not None else [
                region(75,26,15,70,'clear'),
                region(102,10,0,74,'obstructed'),
                region(114,36,0,35,'clear'),
                region(114,36,36,50,'obstructed'),
                region(114,36,51,75,'clear')
            ],
        },
    }


def fixture_track():
    track = Track.__new__(Track)
    track.start, track.duration, track.minimum, track.sectors = START, 1000., 5, SECTORS
    track.angles = lambda t: (58 - .032*np.asarray(t), 80+.08*np.asarray(t))
    return track


def spans(rows):
    return [((datetime.fromisoformat(row['start']['utc'])-START).total_seconds(),
             (datetime.fromisoformat(row['end']['utc'])-START).total_seconds(), row['state']) for row in rows]


class SurveyTests(TestCase):
    def test_building_overhang_gap_and_unmeasured_against_skyline(self):
        track = fixture_track()
        skyline = Horizon(dict(schema_version=1,valid=True,location=[50.45,-104.62,0],
                                maximum_gap_degrees=45,points=[
                                    dict(azimuth=a,altitude=12,uncertainty=1) for a in (60,100,140,180)]),SITE)
        self.assertEqual(assess(track,UTC,skyline)['clear_seconds'],1000.)
        entered = Survey(survey(), SITE)
        calculated = assess_survey(track,UTC,entered,[])
        actual = spans(calculated['intervals'])
        self.assertEqual([state for _,_,state in actual],
                         ['clear','unknown','unknown','unknown','obstructed','unknown','unknown','unknown',
                          'obstructed','unknown','unknown','unknown','clear','unknown','unknown'])
        def at(t):
            return next(label for a,b,label in actual if a<=t<b)
        self.assertEqual([at(t) for t in (60,325,540,800,950)],
                         ['clear','obstructed','obstructed','clear','unknown'])
        observing = opportunity(track,UTC,dict(obstruction=calculated),[(0,1000)])
        self.assertEqual(observing['clearance'],'survey')
        self.assertEqual(len(observing['intervals']),2)
        self.assertGreater(observing['integration_ceiling_seconds'],300)
        self.assertLess(observing['longest_interval_seconds'],265)

    def test_wrap_conflict_uncertainty_and_stale(self):
        check = Survey(survey([region(355,12,16,40,'clear',1),
                               region(4,5,26,35,'obstructed',.5)]),SITE)
        self.assertEqual(check.classify(24,1,START), ('clear','survey_clear'))
        self.assertEqual(check.classify(24,355,START), ('unknown','measurement_boundary'))
        self.assertEqual(check.classify(29,5,START), ('unknown','conflicting_or_boundary'))
        self.assertEqual(check.classify(29,8.25,START), ('obstructed','survey_obstructed'))
        self.assertEqual(check.classify(18,2,START+timedelta(hours=1)), ('unknown','stale_measurement'))
        self.assertEqual(check.classify(18,2,START-timedelta(hours=2)), ('unknown','before_measurement'))
        self.assertEqual(check.classify(90,None,START),('unknown','bearing_undefined'))

    def test_stale_invalidation_and_site_identity_never_fall_back_to_clear(self):
        for update, reason in [(('expires_utc', START.isoformat()),'stale_measurement'),
                               (('valid',False),'invalidated'),
                               (('instrument','Moved mount'),'instrument_changed'),
                               (('site_id','Another site'),'site_changed')]:
            payload=survey()
            field,value=update
            payload['survey'][field]=value
            with self.subTest(reason=reason):
                track=fixture_track()
                result=assess_survey(track,UTC,Survey(payload,SITE),[])
                self.assertEqual(result['profile_state'],reason)
                self.assertEqual(result['clear_seconds'],0)
                self.assertEqual(opportunity(track,UTC,dict(obstruction=result),[(0,1000)])['intervals'],[])
        payload=survey()
        payload['survey']['expires_utc']=(START+timedelta(seconds=200)).isoformat()
        result=assess_survey(fixture_track(),UTC,Survey(payload,SITE),[])
        self.assertEqual(result['intervals'][-1]['reason'],'stale_measurement')
        self.assertEqual(result['clear_seconds'],200.)

    def test_payload_bounds_and_mode_separation(self):
        original=survey()
        for key,value in [('regions',original['survey']['regions']*7),
                          ('regions',[region(40,260,10,50,'clear')]),
                          ('measured_utc','2026-12-17T03:30:00')]:
            altered=deepcopy(original)
            altered['survey'][key]=value
            with self.assertRaises(ValueError):
                Survey(altered,SITE)
        original['context']['mode']='live'
        with self.assertRaisesRegex(ValueError,'different observatory mode'):
            Survey(original,SITE)

    def test_calculation_api_with_real_ephemeris_and_controlled_profile(self):
        night = dict(date='2026-12-16', time='21:30', duration_minutes=120,
                     minimum_altitude=15, sectors=list(SECTORS))
        target = dict(id='NGC0224',ra_hours=.712,dec_degrees=41.269,frame='J2000')
        base = calculate(SITE,night,[target])
        proof = survey([region(0,180,0,90,'clear',0),region(180,180,0,90,'clear',0)])
        proof['survey']['expires_utc']=(START+timedelta(minutes=30)).isoformat()
        row,=calculate(SITE,night,[target],horizon=proof)['targets']
        self.assertEqual(row['status'],'calculated')
        self.assertEqual(row['visibility_seconds'],base['targets'][0]['visibility_seconds'])
        self.assertEqual(row['opportunity']['clearance'],'survey')
        self.assertEqual(row['obstruction']['intervals'][-1]['reason'],'stale_measurement')
        self.assertTrue(row['opportunity']['intervals'])
        self.assertLess(row['opportunity']['integration_ceiling_seconds'],base['targets'][0]['opportunity']['integration_ceiling_seconds'])


class OpticalTests(TestCase):
    def test_distorted_raster_roll_and_north_wrap_round_trip(self):
        lens=Lens(2160,3840,3500,3490,1079.5,1919.5,(-.13,.049,.001),(.003,-.001),.72)
        angle=np.deg2rad(1.35)
        offset=np.array(((np.cos(angle),0,np.sin(angle)),(0,1,0),(-np.sin(angle),0,np.cos(angle))))
        pose=(359.,28.,90.)
        for point in ((80,120),(900,2200),(1079.5,1919.5),(2020,3550)):
            az,el=pixel_to_local(lens,point,pose,offset)
            returned=local_to_pixel(lens,az,el,pose,offset)
            np.testing.assert_allclose(returned,point,atol=1e-5,rtol=0)
        a,e=pixel_to_local(lens,(1079.5,1919.5),pose,np.eye(3))
        np.testing.assert_allclose((a,e),(359.,28.),atol=1e-8)
        with self.assertRaises(ValueError):
            pixel_to_local(lens,(20,20),pose,np.diag((1,-1,1)))
        with self.assertRaises(ValueError):
            lens.pixel((0,0,-1))

    def test_fit_offset_with_independent_wide_frame_point(self):
        lens=Lens(200,100,130,135,99.5,49.5,(-.09,.01,0.),(.002,0.),1.)
        camera = [lens.ray(p) for p in ((55,25),(70,72),(143,32),(155,65))]
        expected=np.array(((0.,-1,0),(1.,0,0),(0,0,1.)))
        platform=[expected@ray for ray in camera]
        prediction=align_rays(camera[:3],platform[:3])
        np.testing.assert_allclose(prediction@camera[3],platform[3],atol=1e-8)
        with self.assertRaises(ValueError):
            align_rays([camera[0]]*3,[platform[0]]*3)


class AcquisitionIsolationTests(TestCase):
    def test_terrestrial_requests_never_enter_active_astronomical_worker(self):
        observing = ImmediateObserving.__new__(ImmediateObserving)
        observing.lock=RLock()
        observing.control=RLock()
        observing.magic_owner=None
        observing.closed=False
        observing.worker=SimpleNamespace(is_alive=lambda:True)
        observing.state={'phase':'imaging','source':'alpaca'}
        observing.stop=Event()
        observing.telescope=SimpleNamespace(_context=SimpleNamespace(saved={'mode':'live'}))
        for action in ('field_snapshot','field_preview_start'):
            with self.assertRaisesRegex(RuntimeError,'current operation'):
                observing.action(dict(action=action,camera=1,seconds=.05,clear_of_sun=True))

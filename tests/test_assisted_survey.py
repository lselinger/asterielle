# SPDX-License-Identifier: GPL-3.0-or-later
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from asterielle.assisted_survey import EncoderMove, collect, survey_points
from asterielle.captures import CaptureStore
from asterielle.clear_horizon import Survey
from asterielle.survey_optics import align, calibration, preview_region
from asterielle.survey_store import SurveyStore
from asterielle.wide_angle_geometry import Lens, local_to_pixel


LENS = dict(width=800, height=600, fx=725., fy=720., cx=401., cy=298.,
            radial=[-.08,.012,0.], tangential=[.001,-.0003], radius=.7)
ROTATION = [[0.,-1.,0.],[1.,0.,0.],[0.,0.,1.]]
WHEN = '2026-12-16T00:00:00Z'
UNTIL = '2026-12-18T00:00:00Z'


def fit(source='controlled'):
    lens = Lens(**LENS)
    rows = []
    for index, (a,e,da,de) in enumerate([(350,18,3,5), (9,22,-10,3), (15,35,6,-4), (26,52,13,7), (46,26,-8,-10)]):
        bearing, altitude = (a+8+da)%360, e+de
        x,y = local_to_pixel(lens,bearing,altitude,((a+8)%360,e,0),ROTATION)
        rows.append([x,y,a,e,bearing,altitude,'fit' if index<3 else 'check'])
    return align(LENS,rows,source,.2,WHEN,UNTIL,'scope',8,'prairie','Level pad')


class AssistedGeometryTests(TestCase):
    def test_coverage_and_north_crossing(self):
        points = survey_points(350,24,17,29,24)
        self.assertEqual(points,[(350,17),(14,17),(14,29),(350,29)])
        sweep = survey_points(355,360,18,18,30)
        self.assertEqual(len(sweep),12)
        self.assertEqual(len(set(sweep)),12)
        with self.assertRaises(ValueError):
            survey_points(0,360,1,79,5)
        with self.assertRaises(ValueError):
            survey_points(0,45,18,90,10)
        drive = EncoderMove(0,14,dict(azimuth=350,altitude=18))
        self.assertGreater(drive.read()[0],0)
        drive.position(dict(azimuth=14.2,altitude=18))
        self.assertIsNone(drive.read())

    def test_alignment_survives_roll_north_offset_and_overlap(self):
        model = fit()
        portable = deepcopy(model)
        portable['lens'].update(fx=725, fy=720, cx=401, cy=298)
        lens, matrix = calibration(portable)
        self.assertLess(model['check_residual'],.00001)
        self.assertAlmostEqual(matrix[1][0],1)
        pose = [357,25]
        desired = [(359,19),(10,31)]
        pixels = [list(local_to_pixel(lens,a,e,(5,25,0),ROTATION)) for a,e in desired]
        result = preview_region(model,pose,pixels,[1,25])
        self.assertTrue(result['usable'])
        self.assertAlmostEqual(result['azimuth'],359.,places=7)
        self.assertAlmostEqual(result['span'],11.,places=7)
        self.assertAlmostEqual(result['upper'],31.,places=7)
        self.assertTrue(result['overlap'])
        self.assertIsNone(preview_region(model,pose,pixels,[180,25])['overlap'])
        bad = deepcopy(model)
        bad['north_offset'] = 1
        with self.assertRaises(ValueError):
            preview_region(bad,pose,pixels)

    def test_projected_record_requires_outdoor_original_and_preserves_history(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        directory = Path(root.name)
        store = SurveyStore(directory)
        capture = CaptureStore(directory)
        path = directory/'captures'
        path.mkdir()
        identifier = 'a'*32
        receipt = dict(run_id='b'*32,index=1,total=2,site='prairie',placement='Level pad',instrument='scope',
                       environment='indoor',conditions='Controlled test fixture',before=[350,25],after=[350,25])
        raw = dict(camera=1,width=800,height=600,element='<H',order='X-major (Alpaca)',sha256='0'*64,bytes=960000,
                   capture=dict(source='native_alpaca',imaging_mode='terrestrial',survey=receipt,received_at='2026-12-17T00:01:00Z'))
        capture_file = path/(identifier+'.json')
        capture_file.write_text(json.dumps(raw))
        (path/(identifier+'.pixels')).write_bytes(bytes(raw['bytes']))
        record = dict(schema_version=3,source='observer',site_id='prairie',valid=True,instrument='Level pad',
                      measured_utc='2026-12-17T00:00:00Z',expires_utc=UNTIL,location=[52,-106,0],
                      regions=[dict(azimuth=0,span=35,lower=18,upper=33,uncertainty=1,state='clear')],
                      evidence=dict(calibration=fit('outdoor_reference'),frames=[identifier]))
        row = dict(enabled=True,placement='Level pad',history=[record])
        request = dict(revision=0,entries=dict(prairie=row))
        with self.assertRaisesRegex(ValueError,'outdoor site'):
            store.save(request)
        receipt['environment']='outdoor'  # Controlled metadata fixture, without physical claims.
        capture_file.write_text(json.dumps(raw))
        self.assertEqual(capture.list()['captures'][0]['survey'],receipt)
        first = store.save(request)
        scope = dict(site_id='prairie',mode='live')
        surveyed = Survey(store.horizon(first['revision'],scope,None),dict(latitude=52,longitude=-106))
        time = datetime(2026,12,17,1,tzinfo=timezone.utc)
        self.assertEqual(surveyed.classify(24,10,time)[0],'clear')
        self.assertEqual(surveyed.classify(24,42,time)[0],'unknown')
        second = store.save(dict(revision=1,entries=dict(prairie=dict(row,history=[record,dict(record,valid=False)]))))
        self.assertEqual(len(second['entries']['prairie']['history']),2)
        invalid = Survey(store.horizon(2,scope,None),dict(latitude=52,longitude=-106))
        self.assertEqual(invalid.classify(24,10,time)[0],'unknown')


class CaptureSequenceTests(TestCase):
    def test_partial_pass_leaves_only_verified_frames_and_releases_wide_angle(self):
        from unittest.mock import Mock

        observing = Mock(stop=Event())
        owner = Mock()
        owner.owns.side_effect=[True,False]
        observing.telescope._equipment.owner.return_value=owner
        adapter = Mock(abort=Event())
        adapter.unsafe.return_value=False
        adapter.capture_frame.side_effect=[{'capture_id':'test'}, {'state':'preview_unchanged'}]
        service = observing.telescope
        service._acquisition.save_preview.return_value=dict(capture_id='a'*32)
        run = dict(run_id='b'*32,total=2,site='bench',placement='Bench',instrument='test',environment='indoor',conditions='Fixture')
        with patch('asterielle.assisted_survey.verified_pose',return_value=dict(azimuth=350,altitude=25)):
            collect(observing,adapter,[None,None],run,.2)
        receipt=service._acquisition.save_preview.call_args.kwargs['survey']
        self.assertEqual(receipt['before'],receipt['after'])
        self.assertEqual(service._acquisition.save_preview.call_count,1)
        self.assertEqual(adapter._action.call_args.args,('session_wide_camera_disconnect',))
        states=[row.kwargs['survey_capture'] for row in observing.publish.call_args_list if 'survey_capture' in row.kwargs]
        self.assertEqual(states[-1]['state'],'interrupted')
        self.assertEqual(len(states[-1]['completed']),1)
        self.assertIn('previous image',states[-1]['error'])

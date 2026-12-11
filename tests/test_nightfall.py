from datetime import datetime
from unittest import TestCase

from asterielle.observatory_context import SIMULATOR_SITES
from asterielle.visibility import SECTORS, calculate

IRIS = dict(id='iris', ra_hours=21.0249, dec_degrees=68.169, frame='ICRS')
WINTER = dict(date='2026-12-10', time='20:00', duration_minutes=480,
              minimum_altitude=0, sectors=list(SECTORS))


def site(key):
    return {k: v for k, v in SIMULATOR_SITES[key].items() if k != 'name'}


class NightfallTests(TestCase):
    def test_virtual_sites_and_summer_without_astronomical_darkness(self):
        prairie = calculate(site('prairie'), WINTER, [IRIS], horizon={'simulation_site':'prairie'})
        desert = calculate(site('desert'), WINTER, [IRIS], horizon={'simulation_site':'desert'})
        summer = calculate(site('prairie'), dict(WINTER, date='2026-06-21'), [IRIS])
        p, d, s = (result['targets'][0] for result in (prairie, desert, summer))
        self.assertEqual(p['horizon_state'], 'above_throughout')
        self.assertGreater(p['opportunity']['integration_ceiling_seconds'], 18000)
        self.assertEqual(p['opportunity']['clearance'], 'simulated')
        self.assertEqual(d['horizon_state'], 'below_throughout')
        self.assertEqual(d['opportunity']['intervals'], [])
        self.assertEqual(summer['astronomical_darkness'], [])
        self.assertEqual(s['opportunity']['integration_ceiling_seconds'], 0)
        start, end = [datetime.fromisoformat(p['samples'][i]['local']) for i in (0,-1)]
        self.assertNotEqual(start.date(),end.date())
        self.assertEqual((end-start).total_seconds(),28800)
        with self.assertRaisesRegex(ValueError, 'match'):
            calculate(site('coastal'), WINTER, [IRIS], horizon={'simulation_site':'desert'})

    def test_transit_moon_illumination_and_partial_obstruction(self):
        location = site('prairie')
        daylight_and_dark = dict(WINTER, time='12:00', duration_minutes=1190)
        skyline = dict(schema_version=1, valid=True,
                       location=[location['latitude'],location['longitude'],0],
                       maximum_gap_degrees=45,
                       points=[dict(azimuth=a,altitude=48,uncertainty=0) for a in range(0,360,45)])
        result = calculate(location, daylight_and_dark, [IRIS], horizon=skyline)['targets'][0]
        self.assertEqual([e['kind'] for e in result['track_events']],['transit'])
        self.assertIn('clear', {i['state'] for i in result['obstruction']['intervals']})
        self.assertIn('obstructed', {i['state'] for i in result['obstruction']['intervals']})
        self.assertLess(result['opportunity']['integration_ceiling_seconds'], result['obstruction']['clear_seconds'])
        sample = min(result['samples'],key=lambda s:s['moon_separation_degrees'])
        self.assertGreaterEqual(sample['moon_separation_degrees'],0)
        self.assertLess(sample['moon_illumination_fraction'],.12)
        self.assertTrue(0 <= sample['moon_azimuth_degrees'] < 360)

    def test_moon_proximity_and_rise_set_for_a_non_circumpolar_field(self):
        sirius = dict(id='sirius', ra_hours=6.7525, dec_degrees=-16.7161, frame='ICRS')
        local = dict(WINTER, time='12:00', duration_minutes=1440)
        result = calculate(site('prairie'), local, [sirius])['targets'][0]
        self.assertEqual({event['kind'] for event in result['track_events']},
                         {'rise', 'transit', 'set'})
        self.assertEqual(result['opportunity']['clearance'], 'unknown')
        # Fixed field near the Moon for the test epoch, with a control far away.
        close = dict(IRIS, id='near-field', ra_hours=18.4, dec_degrees=-27)
        result = calculate(site('prairie'), local, [close, IRIS])['targets']
        separations = [row['samples'][0]['moon_separation_degrees'] for row in result]
        self.assertLess(separations[0], 25, separations)
        self.assertGreater(separations[1], 75, separations)

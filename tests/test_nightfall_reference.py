"""Independent geometric cross-check. No astronomy library in reference path."""
from datetime import datetime, timedelta
from math import asin, atan2, cos, degrees, radians, sin
from unittest import TestCase

from asterielle.visibility import SECTORS, calculate


def horizontal(moment, lat, lon, ra, dec):
    """IAU-style mean sidereal rotation and spherical horizon projection."""
    days = moment.timestamp() / 86400 - 10957.5  # J2000.0 at Greenwich
    hour = radians((280.46061837 + 360.98564736629 * days + lon - ra) % 360)
    phi, delta = radians(lat), radians(dec)
    east = -cos(delta) * sin(hour)
    north = cos(phi) * sin(delta) - sin(phi) * cos(delta) * cos(hour)
    up = sin(phi) * sin(delta) + cos(phi) * cos(delta) * cos(hour)
    return degrees(asin(up)), degrees(atan2(east, north)) % 360, degrees(hour)


def solar_altitude(moment, lat, lon):
    """Low precision mean Sun with equation of centre and obliquity."""
    days = moment.timestamp() / 86400 - 10957.5
    anomaly = radians((357.528 + .9856003 * days) % 360)
    ecliptic = radians((280.460 + .9856474 * days + 1.915 * sin(anomaly)
                        + .020 * sin(2 * anomaly)) % 360)
    tilt = radians(23.439 - .0000004 * days)
    ra = degrees(atan2(cos(tilt) * sin(ecliptic), cos(ecliptic)))
    dec = degrees(asin(sin(tilt) * sin(ecliptic)))
    return horizontal(moment, lat, lon, ra, dec)[0]


class ReferenceAgreement(TestCase):
    def test_regina_horizontal_geometry_and_twilight(self):
        lat, lon = 50.45, -104.62
        site = dict(latitude=lat, longitude=lon, timezone='America/Regina')
        targets = [dict(id=name,ra_hours=ra,dec_degrees=dec,frame='ICRS')
                   for name, ra, dec in [('iris',21.0249,68.169),('sirius',6.7525,-16.7161),('southern',12.,-70.)]]
        winter = dict(date='2026-12-10',time='16:00',duration_minutes=960,minimum_altitude=15,sectors=list(SECTORS))
        result = calculate(site,winter,targets)
        for target, row in zip(targets,result['targets']):
            for sample in row['samples'][::15]:
                instant=datetime.fromisoformat(sample['utc'])
                alt,az,_=horizontal(instant,lat,lon,15*target['ra_hours'],target['dec_degrees'])
                # Mean J2000 reference omits precession, nutation and aberration.
                self.assertAlmostEqual(sample['altitude_degrees'],alt,delta=.5)
                self.assertAlmostEqual((sample['azimuth_degrees']-az+180)%360-180,0,delta=.8)
            for event in row['track_events']:
                if event['kind']=='transit':
                    _,_,angle=horizontal(datetime.fromisoformat(event['utc']),lat,lon,15*target['ra_hours'],target['dec_degrees'])
                    self.assertLess(abs((angle+180)%360-180),.6)
            for interval in row['opportunity']['intervals']:
                a,b=(datetime.fromisoformat(interval[key]['utc']) for key in ('start','end'))
                mid=a+(b-a)/2
                self.assertGreater(horizontal(mid,lat,lon,15*target['ra_hours'],target['dec_degrees'])[0],14.5)
                self.assertLess(solar_altitude(mid,lat,lon),-17.8)
        self.assertEqual(result['targets'][0]['horizon_state'],'above_throughout')
        self.assertEqual(result['targets'][2]['horizon_state'],'below_throughout')
        self.assertEqual(result['targets'][2]['opportunity']['intervals'],[])
        dark,=result['astronomical_darkness']
        for key in ('start','end'):
            when=datetime.fromisoformat(dark[key]['utc'])
            self.assertAlmostEqual(solar_altitude(when,lat,lon),-18,delta=.17)
        self.assertNotEqual(dark['start']['local'][:10],dark['end']['local'][:10])
        summer=calculate(site,dict(winter,date='2026-06-21'),targets[:1])
        start=datetime.fromisoformat(summer['start_utc'])
        self.assertGreater(min(solar_altitude(start+timedelta(minutes=n),lat,lon) for n in range(961)),-18)
        self.assertEqual(summer['astronomical_darkness'],[])

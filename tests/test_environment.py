# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from datetime import datetime, timedelta, timezone
from threading import Event, Thread
from unittest import TestCase
from unittest.mock import patch

from asterielle.environment import (DEFAULT_LIMITS, FIELDS, HOURLY_FIELDS, Environment,
                                   WeatherChanged, decode, fetch_forecast, suitability)

AT = datetime(2026, 11, 1, 5, 20, tzinfo=timezone.utc)
SITE = dict(id='regina', name='Public test', latitude=50.44521, longitude=-104.61234,
            timezone='America/Regina', elevation_m=577)
OTHER = dict(SITE, id='halifax', latitude=44.65, longitude=-63.57, timezone='America/Halifax')


def fixture():
    current = dict(time=AT.replace(minute=15, tzinfo=None).isoformat(), interval=900, cloud_cover=17,
                   temperature_2m=4, dew_point_2m=0, precipitation=0)
    start = AT.replace(minute=0, tzinfo=None)
    hourly = dict(time=[(start + timedelta(hours=i)).isoformat() for i in range(5)],
                  cloud_cover=[10, 20, 80, 10, 10], cloud_cover_low=[5]*5, cloud_cover_high=[10]*5,
                  wind_gusts_10m=[15]*5, temperature_2m=[4]*5, dew_point_2m=[0]*5,
                  precipitation_probability=[80, 5, 5, 5, 5], precipitation=[1, 0, 0, 0, .3])
    return dict(utc_offset_seconds=0, current=current, current_units={k:v[0] for k,v in FIELDS.items()},
                hourly=hourly, hourly_units={k:v[0] for k,v in HOURLY_FIELDS.items()})


class ForecastTests(TestCase):
    def test_utc_boundary_and_preceding_hour_precipitation(self):
        result = decode(fixture(), AT)
        slots = suitability(dict(result, forecast_state='available'), DEFAULT_LIMITS)
        self.assertEqual([s['state'] for s in slots], ['favourable', 'unfavourable', 'unfavourable', 'unfavourable'])
        self.assertIn('cloud', slots[1]['reasons'])
        self.assertIn('precipitation', slots[3]['reasons'])
        self.assertEqual(slots[0]['start'], '2026-11-01T05:00:00+00:00')
        self.assertEqual(slots[0]['values']['precipitation_probability'], 5)
        self.assertIsNone(result['issue_at'])

    def test_missing_units_times_and_conflict_are_never_clear(self):
        raw = fixture()
        raw['hourly']['time'][2] = raw['hourly']['time'][1]
        raw['hourly_units']['dew_point_2m'] = '°F'
        slots = suitability(dict(decode(raw, AT), forecast_state='available'), DEFAULT_LIMITS)
        self.assertEqual([s['state'] for s in slots], ['conflicting', 'unavailable', 'unfavourable'])
        self.assertIn('missing_hour', slots[1]['reasons'])
        self.assertIn('missing_dew_margin', slots[2]['reasons'])
        raw['utc_offset_seconds'] = 3600
        with self.assertRaises(ValueError):
            decode(raw, AT)

    def test_fixed_host_and_coordinate_rounding(self):
        with patch('asterielle.environment.http.client.HTTPSConnection') as connect:
            response = connect.return_value.getresponse.return_value
            response.status = 200
            response.getheader.return_value = 'application/json'
            response.read.return_value = b'{}'
            fetch_forecast(SITE)
            connect.assert_called_once_with('api.open-meteo.com', timeout=5)
            target = connect.return_value.request.call_args.args[1]
            self.assertIn('latitude=50.45&longitude=-104.61', target)
            for local in ('50.44521', '-104.61234', SITE['timezone'], SITE['name'], SITE['id']):
                self.assertNotIn(local, target)
            response.read.assert_called_once_with(65537)


class CacheTests(TestCase):
    def setUp(self):
        self.elapsed = 0
        self.calls = []
        self.fail = False
        self.cache = Environment(self.provider, now=lambda: AT + timedelta(seconds=self.elapsed),
                                 clock=lambda: self.elapsed)

    def provider(self, site):
        self.calls.append(site['id'])
        if self.fail:
            raise OSError('test offline')
        return fixture()

    def test_bounded_cache_freshness_and_authoritative_verification(self):
        with self.assertRaises(PermissionError):
            self.cache.weather(SITE, False)
        self.assertEqual(self.calls, [])
        first = self.cache.weather(SITE, True)
        self.assertEqual(first['state'], 'available')
        self.assertTrue(self.cache.weather(SITE, True)['cached'])
        self.assertEqual(self.cache.cached(OTHER)['forecast_state'], 'unavailable')
        self.assertEqual(self.cache.cached(dict(SITE, longitude=-103))['forecast_state'], 'unavailable')
        revision = first['revision']
        self.assertEqual(self.cache.outlook(SITE, DEFAULT_LIMITS, revision)['slots'][0]['state'], 'favourable')
        self.fail = True
        self.elapsed = 1200
        failed = self.cache.weather(SITE, True)
        self.assertEqual(failed['revision'], revision)
        self.assertEqual(failed['forecast_state'], 'stale')
        self.assertTrue(self.cache.weather(SITE, True)['cached'])
        with self.assertRaises(WeatherChanged):
            self.cache.outlook(SITE, DEFAULT_LIMITS, revision)
        self.fail = False
        self.elapsed = 1320
        recovered = self.cache.weather(SITE, True)
        self.assertEqual(recovered['forecast_state'], 'available')
        self.assertNotEqual(recovered['revision'], revision)
        with self.assertRaises(WeatherChanged):
            self.cache.outlook(SITE, DEFAULT_LIMITS, revision)
        self.elapsed += 3600
        self.assertEqual(self.cache.outlook(SITE, DEFAULT_LIMITS)['slots'][0]['state'], 'stale')
        with self.assertRaises(WeatherChanged):
            self.cache.outlook(SITE, DEFAULT_LIMITS, recovered['revision'])
        self.assertEqual(len(self.calls), 3)

    def test_inflight_reset_does_not_publish_old_coverage(self):
        entered, released = Event(), Event()
        received = []

        def provider(site):
            entered.set()
            if not released.wait(2):
                raise TimeoutError()
            return fixture()

        cache = Environment(provider, now=lambda: AT, clock=lambda: self.elapsed)
        thread = Thread(target=lambda: received.append(cache.weather(SITE, True)))
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertTrue(cache.weather(SITE, True)['refreshing'])
            cache.reset()
            self.assertTrue(cache.weather(OTHER, True)['refreshing'])
        finally:
            released.set()
            thread.join(2)
        self.assertEqual(received[0]['forecast_state'], 'unavailable')
        self.assertEqual(cache.cached(SITE)['forecast_state'], 'unavailable')

    def test_maximum_retained_sites_and_invalid_preferences(self):
        for index in range(35):
            self.elapsed += 2
            self.cache.weather(dict(SITE, id=str(index)), True)
        self.assertEqual(len(self.cache.cache), 32)
        self.assertEqual(self.cache.cached(dict(SITE, id='0'))['forecast_state'], 'unavailable')
        with self.assertRaises(ValueError):
            self.cache.outlook(SITE, dict(DEFAULT_LIMITS, gust_max=True))

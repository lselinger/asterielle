# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from unittest import TestCase

from asterielle.telemetry_catalogue import catalogue


def row(value, age=2, ttl=120, state='available'):
    return dict(value=value, age_seconds=age, fresh_for_seconds=ttl, state=state,
                last_success={'received_at': '2026-12-14T00:00:00+00:00'},
                source='native_alpaca')


def fields(heater, *, name='Dew heater', connected=True, temp=27.8125, other=None):
    properties = {
        'connected': row(connected, age=13, ttl=20), 'maxswitch': row(1),
        'getswitchname:0': row(name), 'getswitch:0': heater,
    }
    groups = [
        dict(device_type='camera', number=0, device_connected=True,
             properties={'ccdtemperature': row(temp)}),
        dict(device_type='switch', number=0, device_connected=connected, properties=properties),
    ]
    if other is not None:
        groups.append(dict(device_type='switch', number=1, device_connected=True,
                           properties=dict(properties, **{'getswitchname:0': row(other)})))
    return catalogue(dict(groups=groups))['fields']


class PulseTelemetryTests(TestCase):
    def test_disabled_and_enabled_are_distinct_and_link_limits_freshness(self):
        for value in (True, False):
            sample = fields(row(value))['dew_heater']
            self.assertIs(sample['value'], value)
            self.assertEqual(sample['fresh_for_seconds'], 9)
            self.assertEqual(sample['label'], 'Dew heater switch')

    def test_invalid_stale_and_ambiguous_switch_readings(self):
        cases = [
            (row(1), {}, 'unavailable'),
            (row(False, age=125, state='stale'), {}, 'stale'),
            (row(True), {'connected': False}, 'not_exposed'),
            (row(True), {'name': 'Cabinet heater'}, 'not_exposed'),
            (row(True), {'other': 'dew heater'}, 'not_exposed'),
        ]
        for sample, options, expected in cases:
            with self.subTest(options=options, sample=sample):
                reading = fields(sample, **options)['dew_heater']
                self.assertIsNone(reading['value'])
                self.assertEqual(reading['state'], expected)

    def test_temperature_never_uses_focuser_or_battery_fallback(self):
        for value in (27.8125, 0, True, '31', float('nan'), 1200):
            readings = fields(row(False), temp=value)
            self.assertNotIn('battery', readings)
            self.assertNotIn('charging', readings)
            self.assertEqual(readings['camera:0/ccdtemperature']['value'],
                             value if type(value) in (int, float) and -273.15 <= value <= 1000 else None)

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from asterielle.environment import DEFAULT_LIMITS, Environment
from asterielle.pulse import weather_opportunity
from test_environment import AT, SITE, fixture


class PulseOpportunityTests(TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.site=dict(SITE)
        self.settings=SimpleNamespace(directory=Path(self.temp.name),
            read=lambda: (dict(sites=[self.site],active_site_id=self.site['id']),0))
        self.calls=[]
        def provider(site):
            self.calls.append(site['id'])
            return fixture()
        self.environment=Environment(provider,now=lambda:AT,clock=lambda:0)

    def test_cached_weather_uses_authoritative_hourly_classification_without_fetch(self):
        initial=weather_opportunity(self.settings,self.environment)
        self.assertEqual(initial['state'],'unavailable')
        self.assertEqual(self.calls,[])
        self.environment.weather(self.site,True)
        current=weather_opportunity(self.settings,self.environment)
        self.assertEqual(current['state'],'available')
        self.assertEqual(current['limits'],DEFAULT_LIMITS)
        self.assertEqual([row['state'] for row in current['slots']],
                         ['favourable','unfavourable','unfavourable','unfavourable'])
        self.assertEqual(self.calls,[self.site['id']])

    def test_expired_forecast_is_stale_and_exposes_no_coordinates(self):
        self.environment.weather(self.site,True)
        self.environment.now=lambda: AT+timedelta(hours=2)
        result=weather_opportunity(self.settings,self.environment)
        self.assertEqual(result['state'],'stale')
        self.assertTrue(all(slot['state']=='stale' for slot in result['slots']))
        self.assertNotIn('latitude',result)
        self.assertNotIn('longitude',result)

    def test_site_change_and_simulator_never_reuse_other_weather(self):
        self.environment.weather(self.site,True)
        self.site['latitude']+=1
        self.assertEqual(weather_opportunity(self.settings,self.environment)['state'],'unavailable')
        with patch('asterielle.observatory_context.ObservatoryContext.read_saved',
                   return_value={'mode':'simulator'}):
            result=weather_opportunity(self.settings,self.environment)
        self.assertEqual(result['state'],'unavailable')
        self.assertEqual(result['slots'],[])
        self.assertIsNone(result['site'])

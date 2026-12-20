# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local observing preferences scoped to the exact configured site."""
import json

from .device_registry import _unique
from .environment import DEFAULT_LIMITS, planning_limits, site_binding
from .recorded_sky import open_registered
from .settings import SettingsStore

LIMIT = 16 * 1024


class WeatherPreferences(SettingsStore):
    published = 'weather-preferences.json'
    stage = '.weather-preferences.pending'
    stage_owner = '.weather-preferences.owner'

    def bindings(self):
        try:
            with open_registered(self.directory / self.published) as source:
                body = source.read(LIMIT + 1)
        except FileNotFoundError:
            return {}
        if len(body) > LIMIT:
            raise ValueError('Weather preferences exceed their local storage limit.')
        result = json.loads(body, object_pairs_hook=_unique)
        if type(result) is not dict or len(result) > 30 or any(
                type(entry) is not dict or set(entry) != {'site', 'limits'}
                or type(entry['site']) is not list or len(entry['site']) != 5
                or entry['site'][0] != key for key, entry in result.items()):
            raise ValueError('Local weather preferences require review.')
        for entry in result.values():
            planning_limits(entry['limits'])
        return result

    def preferences(self, site):
        row = self.bindings().get(site['id'])
        configured = row is not None and row['site'] == site_binding(site)
        return dict(limits=row['limits'] if configured else dict(DEFAULT_LIMITS), configured=configured)

    def set_preferences(self, site, limits):
        limits = planning_limits(limits)
        with self.writer() as fd:
            self.clear_stage(fd)
            entries = self.bindings()
            row = dict(site=site_binding(site), limits=limits)
            if entries.get(site['id']) != row:
                entries[site['id']] = row
                body = json.dumps(entries, allow_nan=False, separators=(',', ':')).encode()
                if len(entries) > 30 or len(body) > LIMIT:
                    raise ValueError('Weather preferences exceed their local storage limit.')
                self.publish(fd, self.published, body, replace=True)
        return dict(limits=limits, configured=True)

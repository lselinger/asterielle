# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared mode and synthetic site selection, separate from live equipment settings."""
import json
import os
import stat
from tempfile import NamedTemporaryFile

from .settings import SettingsStore
from .telescope_models import MODELS

SIMULATOR_SITES = {
    'prairie': {'name': 'Saskatchewan prairie', 'latitude': 50.45, 'longitude': -104.62, 'timezone': 'America/Regina'},
    'coastal': {'name': 'Coastal observatory', 'latitude': 49.28, 'longitude': -123.12, 'timezone': 'America/Vancouver'},
    'desert': {'name': 'Desert observatory', 'latitude': -23.86, 'longitude': -69.13, 'timezone': 'America/Santiago'},
}
DEFAULTS = dict(mode='live', simulator_model='s30-pro', simulator_site='prairie')


def virtual_data_root(directory):
    from .storage import Paths

    return Paths.read(directory).data / 'holodeck'


class ObservatoryContext:
    def __init__(self, directory):
        self.directory = directory
        self.path = directory / 'observatory-mode.json'
        self.saved = self.read_saved(directory)
        self.virtual = self.virtual_equipment()

    def virtual_equipment(self):
        from .holodeck import VirtualEquipment

        return VirtualEquipment(self.saved['simulator_model'], SIMULATOR_SITES[self.saved['simulator_site']])

    @classmethod
    def read_saved(cls, directory):
        try:
            fd = os.open(directory / "observatory-mode.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return DEFAULTS.copy()
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 1024:
                raise ValueError('Invalid observatory mode file; original preserved.')
            saved = json.load(stream)
        if not isinstance(saved, dict) or saved.keys() != DEFAULTS.keys():
            raise ValueError('Invalid observatory mode file; original preserved.')
        cls.validate(saved)
        return saved

    @staticmethod
    def validate(value):
        if value['mode'] not in ('live','simulator') or value['simulator_model'] not in MODELS or value['simulator_site'] not in SIMULATOR_SITES:
            raise ValueError('Choose a supported observatory mode, simulator model and site.')

    def save(self, **changes):
        value = {**self.saved, **changes}
        self.validate(value)
        if value == self.saved:
            return
        if self.directory.is_symlink():
            raise ValueError('Invalid observatory directory; original preserved.')
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(mode='w', dir=self.directory, prefix='.observatory-mode-', delete=False) as stream:
                temporary = stream.name
                json.dump(value, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            profile_changed = any(value[key] != self.saved[key] for key in ('simulator_model', 'simulator_site'))
            self.saved = value
            if profile_changed:
                self.virtual = self.virtual_equipment()
        finally:
            if temporary is not None and os.path.exists(temporary):
                os.unlink(temporary)

    def snapshot(self, *, live_in_use=False):
        value = self.saved.copy()
        value['live_in_use'] = live_in_use
        if live_in_use:
            value['mode'] = 'live'
        try:
            config, _ = SettingsStore(self.directory).read()
            sites = [{key: site[key] for key in ('id','name','timezone')} for site in config['sites']]
            value.update(sites=sites, active_site_id=config['active_site_id'])
        except (ValueError, OSError, KeyError):
            value.update(sites=[], active_site_id=None)
        from .adapters import MODEL_IDS

        device_id = MODEL_IDS[value['simulator_model']]
        value['simulator_device_id'] = device_id
        if value['mode'] == 'simulator':
            from .holodeck import SCENARIOS

            value['simulator_telemetry'] = self.virtual.report()
            value['simulator_scenarios'] = SCENARIOS
            value['simulator_planning_sites'] = SIMULATOR_SITES
        sim = SIMULATOR_SITES[value['simulator_site']]
        value.update(simulator_name=MODELS[value['simulator_model']]['name'], simulated_site=sim,
                     simulator_models={key: model['name'] for key, model in MODELS.items()},
                     simulator_sites={key: site['name'] for key, site in SIMULATOR_SITES.items()})
        return value

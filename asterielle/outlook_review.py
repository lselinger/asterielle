# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""The observing site and night reviewed for an unscheduled project handoff."""
from datetime import date
import math
import re

from .compositions import Conflict
from .settings import timezone_name


class OutlookChanged(Conflict):
    def __init__(self):
        super().__init__('Outlook inputs changed. Review this night again through Project outlook. '
                         'Any saved visits remain in the plan.')


def validate_review(value):
    """Validate the bounded context stored with a pending batch."""
    invalid = ValueError('Invalid Project outlook review.')
    if type(value) is not dict or set(value) != {'site', 'window', 'constraints', 'survey_revision'}:
        raise invalid
    site = value['site']
    if type(site) is not list or len(site) != 2 or site[0] not in ('configured', 'alternative', 'holodeck'):
        raise invalid
    source, identity = site
    if type(identity) is not list or len(identity) != 6:
        raise invalid
    key, lat, lon, height, zone, virtual = identity
    if not isinstance(key, str) or not re.fullmatch(r'[0-9A-Za-z_-]{1,80}', key):
        raise invalid
    for item, low, high in ((lat, -90, 90), (lon, -180, 180), (height, -500, 9000)):
        if type(item) not in (int, float) or not low <= item <= high or not math.isfinite(item):
            raise invalid
    timezone_name(zone)
    if source == 'holodeck':
        from .observatory_context import SIMULATOR_SITES
        if not isinstance(virtual, str) or virtual not in SIMULATOR_SITES or key != 'holodeck-' + virtual:
            raise invalid
    elif virtual is not None:
        raise invalid
    window = value['window']
    if type(window) is not list or len(window) != 6:
        raise invalid
    day, start, end, next_day, *folds = window
    if not isinstance(day, str) or not re.fullmatch(r'\d{4}-\d\d-\d\d', day):
        raise invalid
    date.fromisoformat(day)
    if (any(not isinstance(t, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', t) for t in (start, end))
            or type(next_day) is not bool
            or any(fold is not None and (type(fold) is not int or fold not in (0, 1)) for fold in folds)):
        raise invalid
    bounds = value['constraints']
    if type(bounds) is not dict or set(bounds) != {'minimum_altitude', 'sectors'}:
        raise invalid
    altitude, sectors = bounds['minimum_altitude'], bounds['sectors']
    if (type(altitude) not in (int, float) or not 0 <= altitude <= 90
            or type(sectors) is not list or len(sectors) > 8
            or not all(isinstance(s, str) and s in ('N','NE','E','SE','S','SW','W','NW') for s in sectors)
            or len(sectors) != len(set(sectors))):
        raise invalid
    if type(value['survey_revision']) is not int or not 0 <= value['survey_revision'] < 2**53:
        raise invalid
    return value


def check_current(settings, review):
    """Check backend-owned evidence while holding the settings/survey writer lock.

    Alternative sites and window inputs belong to the browser plan. The
    project ledger binds their reviewed values without taking over that plan.
    """
    from .observatory_context import ObservatoryContext, SIMULATOR_SITES
    from .survey_store import SurveyStore

    source, expected = review['site']
    mode = ObservatoryContext.read_saved(settings.directory)['mode']
    if (mode == 'simulator') != (source == 'holodeck'):
        raise OutlookChanged()
    if source == 'configured':
        cfg, _ = settings.read()
        active = next((x for x in cfg['sites'] if x['id'] == cfg['active_site_id']), None)
        if active is None:
            raise OutlookChanged()
        current = [active[k] for k in ('id','latitude','longitude','elevation_m','timezone')] + [None]
        if current != expected:
            raise OutlookChanged()
    if source == 'holodeck':
        site = SIMULATOR_SITES[expected[-1]]
        if expected[1:5] != [site['latitude'], site['longitude'], site.get('elevation_m', 0), site['timezone']]:
            raise OutlookChanged()
    if SurveyStore(settings.directory).snapshot()['revision'] != review['survey_revision']:
        raise OutlookChanged()

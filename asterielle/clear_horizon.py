# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Site-bound angular survey cells for planning. No device or motion authority."""
from datetime import datetime, timedelta, timezone

import numpy as np

from .horizon import finite


MAX_REGIONS = 32
SURVEY_SOURCE = 'angular_obstruction_survey'


def _utc(value):
    if not isinstance(value, str) or len(value) > 40 or 'T' not in value:
        raise ValueError('Survey times must be ISO 8601 UTC timestamps.')
    try:
        timestamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError('Survey times must be ISO 8601 UTC timestamps.') from None
    if timestamp.utcoffset() != timedelta(0):
        raise ValueError('Survey times must be in UTC.')
    return timestamp.astimezone(timezone.utc)


def _identity(value):
    return isinstance(value, str) and 0 < len(value) <= 100 and value.isprintable() and bool(value.strip())


def is_survey(value):
    return isinstance(value, dict) and 'survey' in value


class Survey:
    """Each record certifies the interior of a measured angular rectangle.

    Margins are bounds on azimuth and elevation separately. A boundary margin
    does not certify either side. Strongly conflicting evidence stays unknown.
    Azimuth spans are clockwise and may wrap north.
    """

    def __init__(self, value, site):
        if not isinstance(value, dict) or set(value) != {'survey', 'context'}:
            raise ValueError('Invalid obstruction survey request.')
        profile, context = value['survey'], value['context']
        fields = {'schema_version', 'valid', 'site_id', 'instrument', 'location', 'source',
                  'measured_utc', 'expires_utc', 'regions'}
        version = profile.get('schema_version') if isinstance(profile, dict) else None
        if type(version) is int and version == 3:
            fields.add('evidence')
        if (type(version) is not int or version not in (2, 3) or set(profile) != fields
                or type(profile['valid']) is not bool
                or not isinstance(context, dict) or set(context) != {'site_id', 'instrument', 'mode'}):
            raise ValueError('Invalid angular obstruction profile.')
        for row in (profile, context):
            if not _identity(row['site_id']) or not _identity(row['instrument']):
                raise ValueError('Choose a site and identify the instrument placement.')
        self.source = profile['source']
        if context['mode'] not in ('live', 'simulator') or self.source not in ('observer', 'controlled_fixture'):
            raise ValueError('Invalid survey evidence or observatory mode.')
        if context['mode'] != ('simulator' if self.source == 'controlled_fixture' else 'live'):
            raise ValueError('The survey evidence belongs to a different observatory mode.')
        location = profile['location']
        if (not isinstance(location, list) or len(location) != 3
                or not all(finite(x, lo, hi) for x, lo, hi in zip(location, (-90,-180,-500), (90,180,9000)))):
            raise ValueError('Invalid obstruction survey location.')
        self.measured = _utc(profile['measured_utc'])
        self.expires = _utc(profile['expires_utc'])
        if self.expires <= self.measured:
            raise ValueError('Survey expiry must follow measurement.')
        if version == 3:
            from .survey_optics import validate_evidence
            validate_evidence(profile)

        self.instrument = profile['instrument']
        self.state = 'measured'
        if not profile['valid']:
            self.state = 'invalidated'
        elif location != [site['latitude'], site['longitude'], site.get('elevation_m', 0)] or context['site_id'] != profile['site_id']:
            self.state = 'site_changed'
        elif context['instrument'] != self.instrument:
            self.state = 'instrument_changed'
        regions = profile['regions']
        if not isinstance(regions, list) or not 1 <= len(regions) <= MAX_REGIONS:
            raise ValueError(f'Use 1–{MAX_REGIONS} angular regions.')
        self.regions = []
        azimuths = set()
        elevations = set()
        limits = {'azimuth':(0, 360 - 1e-9), 'span':(.01, 180),
                  'lower':(0, 90), 'upper':(0, 90), 'uncertainty':(0, 20)}
        for row in regions:
            if (not isinstance(row, dict) or set(row) != (limits.keys() | {'state'})
                    or row['state'] not in ('clear', 'obstructed')
                    or not all(finite(row[key], *allowed) for key, allowed in limits.items())
                    or row['lower'] >= row['upper']):
                raise ValueError('Each region needs a clockwise bearing span, elevation bounds, uncertainty and state.')
            az, span, low, high, margin = (float(row[k]) for k in limits)
            azimuths.update((az-margin, az+margin, az+span-margin, az+span+margin))
            elevations.update((low-margin, low+margin, high-margin, high+margin))
            self.regions.append((az, span, low, high, margin, row['state']))
        self.azimuths = np.deg2rad(sorted({v % 360 for v in azimuths}))
        self.elevations = np.array(sorted(elevations))

    def classify(self, alt, az, when):
        if self.state != 'measured':
            return 'unknown', self.state
        if when < self.measured:
            return 'unknown', 'before_measurement'
        if when >= self.expires:
            return 'unknown', 'stale_measurement'
        if az is None or abs(90 - alt) < 1e-5:
            return 'unknown', 'bearing_undefined'
        definite, possible = set(), set()
        for start, span, low, high, error, state in self.regions:
            angle = (az - start) % 360
            near = angle <= span + error or angle >= 360 - error
            if near and low-error <= alt <= high+error:
                possible.add(state)
                if error < angle < span-error and low+error < alt < high-error:
                    definite.add(state)
        if len(possible) > 1:
            return 'unknown', 'conflicting_or_boundary'
        if len(definite) == 1:
            state, = definite
            return state, 'survey_clear' if state == 'clear' else 'survey_obstructed'
        return 'unknown', 'measurement_boundary' if possible else 'unmeasured_region'


def assess_survey(track, zone, survey, samples):
    from .observing import stamp
    from .visibility import BOUNDARY_SECONDS, SECTORS, Track

    class SurveyTrack(Track):
        def functions(self, seconds):
            alt, az = self.angles(seconds)
            altitude = np.deg2rad(alt)
            bearing = np.deg2rad(az)
            planes = np.cos(altitude)[:, None] * np.sin(bearing[:, None] - survey.azimuths)
            return np.column_stack((self.constraints(alt, az), alt,
                                    alt[:, None] - survey.elevations, planes))

    def state(alt, az, when):
        if alt < 0:
            return 'below_horizon', 'geometric_horizon'
        if alt < track.minimum or az is not None and SECTORS[int(((az + 22.5) % 360) // 45)] not in track.sectors:
            return 'outside_limits', 'planner_limits'
        return survey.classify(alt, az, when)

    def instant(offset):
        return track.start + timedelta(seconds=float(offset))

    end = instant(track.duration)
    usable = survey.state == 'measured' and survey.expires > track.start and survey.measured < end
    if usable:
        solver = SurveyTrack.__new__(SurveyTrack)
        solver.__dict__.update(track.__dict__)
        boundaries, _ = solver.events()
        cuts = [(time - track.start).total_seconds() for time in (survey.measured, survey.expires)
                if track.start < time < end]
        boundaries = np.unique(np.concatenate((boundaries, cuts)))
        mid = (boundaries[:-1] + boundaries[1:]) / 2
        alt, az = solver.angles(mid)
        segments = []
        for a, b, h, z, t in zip(boundaries[:-1], boundaries[1:], alt, az, mid):
            status, reason = state(h, z, instant(t))
            if segments and segments[-1][2:] == [status, reason]:
                segments[-1][1] = b
            else:
                segments.append([a, b, status, reason])
    else:
        reason = survey.state if survey.state != 'measured' else (
            'stale_measurement' if survey.expires <= track.start else 'before_measurement')
        segments = [[0, track.duration, 'unknown', reason]]
    clear = [b-a for a,b,status,_ in segments if status == 'clear']
    classifications = [state(sample['altitude_degrees'], sample['azimuth_degrees'], _utc(sample['utc']))
                       if usable else ('unknown', segments[0][3]) for sample in samples]
    return dict(
        profile_state=survey.state if usable else segments[0][3], source=SURVEY_SOURCE,
        survey_provenance=survey.source, instrument=survey.instrument,
        measured_utc=survey.measured.isoformat(), expires_utc=survey.expires.isoformat(),
        clear_seconds=round(float(sum(clear)), 2), longest_clear_seconds=round(float(max(clear, default=0)), 2),
        intervals=[dict(start=stamp(instant(a),zone), end=stamp(instant(b),zone),
                        state=status, reason=reason, duration_seconds=round(float(b-a),2))
                   for a,b,status,reason in segments],
        track_states=[status for status,_ in classifications], track_reasons=[reason for _,reason in classifications],
        boundary_tolerance_seconds=BOUNDARY_SECONDS,
        limitations='Angular survey for planning only. Clearance depends on the recorded placement, validity period and entered uncertainty.'
    )

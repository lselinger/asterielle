# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""User-measured skyline envelope; never infer an unmeasured bearing is clear.

Azimuth is true north=0, east=90, clockwise. Linear interpolation is restricted
to adjacent measured points separated by at most the declared gap. It models a
skyline, not overhangs, transparent foliage, terrain prediction or optical safety.
"""
from bisect import bisect_right
from functools import lru_cache
import math
import numpy as np


def finite(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


class Horizon:
    def __init__(self, profile, site):
        self.points = []
        self.state = 'unmeasured'
        self.gap = 45
        if profile is None:
            return
        fields = {'schema_version', 'valid', 'location', 'maximum_gap_degrees', 'points'}
        if type(profile) is not dict or set(profile) != fields or type(profile['schema_version']) is not int or profile['schema_version'] != 1 or type(profile['valid']) is not bool:
            raise ValueError('Invalid obstruction profile')
        location = profile['location']
        if (type(location) is not list or len(location) != 3 or
                not all(finite(v, low, high) for v, low, high in zip(location, [-90, -180, -500], [90, 180, 9000]))):
            raise ValueError('Invalid obstruction measurement location')
        if not finite(profile['maximum_gap_degrees'], 1, 90):
            raise ValueError('Interpolation gap must be 1–90 degrees')
        if type(profile['points']) is not list or len(profile['points']) > 72:
            raise ValueError('At most 72 skyline measurements accepted')
        for point in profile['points']:
            if (type(point) is not dict or set(point) != {'azimuth', 'altitude', 'uncertainty'} or
                    not finite(point['azimuth'], 0, 360 - 1e-9) or
                    not finite(point['altitude'], 0, 90) or not finite(point['uncertainty'], 0, 20)):
                raise ValueError('Measurements need azimuth 0–<360, altitude 0–90, uncertainty 0–20 degrees')
            self.points.append((point['azimuth'], point['altitude'], point['uncertainty']))
        self.points.sort()
        if len({p[0] for p in self.points}) != len(self.points):
            raise ValueError('Duplicate skyline bearing')
        self.gap = profile['maximum_gap_degrees']
        self.state = ('invalidated' if not profile['valid'] else 'position_changed'
                      if location != [site['latitude'], site['longitude'], site.get('elevation_m', 0)]
                      else 'measured' if self.points else 'unmeasured')

    def bounds(self, azimuth):
        if self.state != 'measured' or not finite(azimuth, 0, 360):
            return None
        azimuth %= 360
        right = bisect_right(self.points, azimuth, key=lambda point: point[0])
        left_point = self.points[(right - 1) % len(self.points)]
        if abs((azimuth - left_point[0]) % 360) < 1e-9:
            return max(0, left_point[1] - left_point[2]), min(90, left_point[1] + left_point[2])
        if len(self.points) < 2:
            return None
        right_point = self.points[right % len(self.points)]
        gap = (right_point[0] - left_point[0]) % 360
        if gap > self.gap:
            return None
        fraction = ((azimuth - left_point[0]) % 360) / gap
        altitude = left_point[1] + fraction * (right_point[1] - left_point[1])
        uncertainty = left_point[2] + fraction * (right_point[2] - left_point[2])
        return max(0, altitude - uncertainty), min(90, altitude + uncertainty)

    def sky(self):
        return [dict(azimuth=i, lower=None if (b := self.bounds(i)) is None else b[0],
                     upper=None if b is None else b[1]) for i in range(0, 361, 2)]


@lru_cache(maxsize=3)
def _virtual_points(key):
    from .holodeck_scene import terrain_asset, terrain_shape

    asset = terrain_asset(key)
    azimuths = np.arange(len(asset[1]) if asset else 3600)
    azimuths = azimuths * (360 / len(azimuths)) - 180
    elevation = terrain_shape(azimuths, np, key)
    # Give each 5-degree edge the maximum terrain height on both adjacent
    # spans so interpolation cannot smooth away a narrow obstruction.
    return tuple((bearing, max(0., float(max(elevation[
        abs((azimuths - bearing + 180) % 360 - 180) <= 5]))), 0.)
        for bearing in range(0, 360, 5))


def virtual_horizon(key, site):
    from .observatory_context import SIMULATOR_SITES

    expected = SIMULATOR_SITES.get(key) if isinstance(key, str) else None
    if (not expected or any(site.get(k) != expected[k] for k in ('latitude','longitude','timezone'))
            or site.get('elevation_m', 0) != 0):
        raise ValueError('Holodeck skyline must match its virtual observing site')
    skyline = Horizon(None, site)
    skyline.points = _virtual_points(key)
    skyline.state = 'measured'
    skyline.gap = 5
    return skyline


def assess(track, zone, horizon, samples=()):
    """Refine skyline/uncertainty and bearing-boundary crossings with Track's solver.

    Returns geometric clearance intervals, not darkness/weather/GoTo permission.
    Requested duration must fit a continuous clear interval, not disjoint totals.
    """
    from .visibility import Track, SECTORS, BOUNDARY_SECONDS

    class SkylineTrack(Track):
        def functions(self, seconds):
            altitude, azimuth = self.angles(seconds)
            base = super().constraints(altitude, azimuth)
            bounds = [horizon.bounds(float(z)) if abs(float(h) - 90) > 1e-5 else None
                      for h, z in zip(altitude, azimuth)]
            lower = np.array([0 if b is None else b[0] for b in bounds])
            upper = np.array([0 if b is None else b[1] for b in bounds])
            # Knot planes bracket each piece, including known/unknown transitions.
            knots = np.array([p[0] for p in horizon.points])
            planes = np.cos(np.deg2rad(altitude))[:, None] * np.sin(np.deg2rad(azimuth[:, None] - knots))
            return np.column_stack((base, altitude, altitude - lower, altitude - upper, planes))

    refined = SkylineTrack.__new__(SkylineTrack)
    refined.__dict__.update(track.__dict__)
    def state(h, z):
        if h < 0:
            return 'below_horizon'
        if h < track.minimum or SECTORS[int(((z + 22.5) % 360) // 45)] not in track.sectors:
            return 'outside_limits'
        envelope = horizon.bounds(float(z)) if abs(float(h) - 90) > 1e-5 else None
        if envelope is None:
            return 'unknown'
        if h > envelope[1]:
            return 'clear'
        return 'obstructed' if h < envelope[0] else 'unknown'

    segments = []
    if horizon.state != 'measured':
        # Clearance is unknown, not a measured zero. Existing target geometry remains
        # separately available; no second coordinate/event solve is needed here.
        segments = [[0., float(track.duration), 'unknown']]
    else:
        bounds, _ = refined.events()
        mids = (bounds[:-1] + bounds[1:]) / 2
        altitude, azimuth = refined.angles(mids)
        for a, b, h, z in zip(bounds[:-1], bounds[1:], altitude, azimuth):
            label = state(h, z)
            if segments and segments[-1][2] == label and abs(segments[-1][1] - a) < .001:
                segments[-1][1] = float(b)
            else:
                segments.append([float(a), float(b), label])

    from datetime import timedelta
    def stamp(seconds):
        instant = track.start + timedelta(seconds=float(seconds))
        return {'utc': instant.isoformat().replace('+00:00', 'Z'), 'local': instant.astimezone(zone).isoformat()}
    clear = [s for s in segments if s[2] == 'clear']
    return dict(profile_state=horizon.state, source='user_entered_skyline',
                clear_seconds=round(sum(b - a for a, b, _ in clear), 2) if horizon.state=='measured' else None,
                longest_clear_seconds=round(max((b - a for a, b, _ in clear), default=0), 2) if horizon.state=='measured' else None,
                intervals=[dict(start=stamp(a), end=stamp(b), state=label, duration_seconds=round(b - a, 2)) for a, b, label in segments],
                skyline=horizon.sky(),
                track_states=[state(s['altitude_degrees'], s['azimuth_degrees']) if s['azimuth_degrees'] is not None else 'unknown' for s in samples],
                boundary_tolerance_seconds=BOUNDARY_SECONDS,
                limitations='Geometric skyline clearance with entered uncertainty; unmeasured bearings are unknown. No Moon, weather, darkness or device-limit qualification.')

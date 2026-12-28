# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline fixed-target geometry and observing intent. No adapter/command imports."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfoNotFoundError

from .observing_time import site_zone
import hashlib
import importlib.metadata
import json
import math
import re
from threading import Lock

import numpy as np
from astropy import units as u
from astropy.coordinates import AltAz, EarthLocation, FK5, ICRS, SkyCoord, get_body, get_sun
from astropy.time import Time
from astropy.utils import iers

SECTORS = ('N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW')
UTC = timezone.utc
ROOT = Path(__file__).resolve().parent.parent
GRID_SECONDS = 120.0
BOUNDARY_SECONDS = 0.25
PREDICTION_LIMITS = {"ut1_seconds":0.1,"polar_motion_arcsec":0.1}


def number(value, low, high, name):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f'{name} must be a finite number in {low}…{high}')
    return float(value)


def prediction_end(table, leap_expiry):
    # Use reported IERS-A uncertainties, not extrapolation or a calendar-age guess.
    predicted=(np.array(table['UT1Flag'])=='P') | (np.array(table['PolPMFlag'])=='P')
    bad=np.zeros(len(table),dtype=bool)
    for field,limit in [('e_UT1_UTC_A',PREDICTION_LIMITS['ut1_seconds']),
                        ('e_PM_x_A',PREDICTION_LIMITS['polar_motion_arcsec']),
                        ('e_PM_y_A',PREDICTION_LIMITS['polar_motion_arcsec'])]:
        error=np.array(table[field],dtype=float)
        bad |= predicted & (np.ma.getmaskarray(table[field]) | ~np.isfinite(error) | (error<0) | (error>limit))
    first_bad=float(table['MJD'][np.where(bad)[0][0]].value) if np.any(bad) else float('inf')
    return min(float(table['MJD'][-1].value),leap_expiry,first_bad)


_DATA_LOCK = Lock()

def offline_data():
    with _DATA_LOCK:
        return _offline_data()


@lru_cache(maxsize=1)
def _offline_data():
    """Open only the hash-pinned installed package, never Auto/user download caches."""
    iers.conf.auto_download = False
    iers.conf.iers_degraded_accuracy = 'error'
    info = json.loads((ROOT / 'data/astronomy/manifest.json').read_text())
    if importlib.metadata.version('astropy-iers-data') != info['package_version']:
        raise OSError('Offline IERS package differs from the reviewed snapshot')
    for name, path in [('iers_a', iers.IERS_A_FILE), ('leap_seconds', iers.IERS_LEAP_SECOND_FILE)]:
        if hashlib.sha256(Path(path).read_bytes()).hexdigest() != info[name]['sha256']:
            raise OSError('Offline astronomy data checksum mismatch')
    table = iers.IERS_A.open(iers.IERS_A_FILE)
    leaps = iers.LeapSeconds.open(iers.IERS_LEAP_SECOND_FILE)
    leaps.update_erfa_leap_seconds(initialize_erfa=True)
    iers.earth_orientation_table.set(table)
    observed = (np.array(table['UT1Flag']) != 'P') & (np.array(table['PolPMFlag']) != 'P')
    last_observed = float(table['MJD'][observed][-1].value)
    end = prediction_end(table,leaps.expires.mjd)
    return table, float(table['MJD'][0].value), end, last_observed, info


def site_inputs(site):
    if not isinstance(site,dict) or not {'latitude','longitude','timezone'}<=set(site) or set(site)-{'latitude','longitude','timezone','elevation_m'}:
        raise ValueError('Site needs latitude, longitude and IANA timezone')
    number(site.get('elevation_m',0),-500,9000,'Elevation metres')
    lat = number(site['latitude'], -90, 90, 'Latitude')
    lon = number(site['longitude'], -180, 180, 'Longitude')
    if not isinstance(site['timezone'], str) or len(site['timezone']) > 80:
        raise ValueError('Invalid IANA timezone')
    try: zone = site_zone(site['timezone'])
    except (ValueError, ZoneInfoNotFoundError): raise ValueError('Unknown IANA timezone') from None
    return lat, lon, zone


def local_instant(zone, date, time, fold=None):
    if not isinstance(date, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date):
        raise ValueError('Invalid local date')
    if not isinstance(time, str) or not re.fullmatch(r'\d{2}:\d{2}(?::\d{2})?', time):
        raise ValueError('Invalid local start time')
    try: naive = datetime.fromisoformat(date + 'T' + time)
    except ValueError: raise ValueError('Invalid local date/time') from None
    candidates = {}
    for candidate_fold in (0, 1):
        local = naive.replace(tzinfo=zone, fold=candidate_fold)
        try:
            instant = local.astimezone(UTC)
            round_trip = instant.astimezone(zone).replace(tzinfo=None)
        except OverflowError: raise ValueError('Local time is outside supported datetime range') from None
        if round_trip == naive:
            candidates[candidate_fold] = instant
    if not candidates: raise ValueError('Local time does not exist during the DST transition')
    if fold is not None and (type(fold) is not int or fold not in (0, 1)):
        raise ValueError('DST occurrence must be 0 (first) or 1 (second)')
    if len(set(candidates.values())) > 1 and fold is None:
        raise ValueError('Ambiguous local time: choose first or second DST occurrence')
    return candidates[fold if fold is not None else min(candidates)]


def session_inputs(site, session):
    lat, lon, zone = site_inputs(site)
    fields = {'date', 'time', 'duration_minutes', 'minimum_altitude', 'sectors'}
    if not isinstance(session, dict) or not fields <= set(session) or set(session) - fields - {'fold'}:
        raise ValueError('Session needs date, time, duration, minimum altitude and sectors')
    start = local_instant(zone, session['date'], session['time'], session.get('fold'))
    duration = number(session['duration_minutes'], 1, 2880, 'Session minutes') * 60
    try: start + timedelta(seconds=duration)
    except OverflowError: raise ValueError('Session end is outside supported datetime range') from None
    altitude = number(session['minimum_altitude'], 0, 90, 'Minimum altitude')
    sectors = session['sectors']
    if not isinstance(sectors, list) or len(sectors) > 8 or any(s not in SECTORS for s in sectors) or len(set(sectors)) != len(sectors):
        raise ValueError('Directions must be a unique list of N, NE, E, SE, S, SW, W, NW')
    return lat, lon, zone, start, duration, altitude, sectors


class Track:
    def __init__(self, target, lat, lon, start, duration, minimum, sectors, elevation_m=0):
        frame = ICRS() if target.get('frame') == 'ICRS' else FK5(equinox=Time('J2000'))
        self.coord = SkyCoord(ra=target['ra_hours']*u.hourangle, dec=target['dec_degrees']*u.deg, frame=frame)
        self.location = EarthLocation.from_geodetic(lon*u.deg, lat*u.deg, height=elevation_m*u.m)
        self.start, self.duration, self.minimum, self.sectors = start, duration, minimum, sectors
        self.base = Time(start)

    def horizontal_frame(self, seconds):
        times = self.base + np.asarray(seconds)*u.s
        return AltAz(obstime=times, location=self.location, pressure=0*u.hPa)

    def angles(self, seconds):
        sky = self.coord.transform_to(self.horizontal_frame(seconds))
        return np.asarray(sky.alt.deg), np.asarray(sky.az.deg)

    def functions(self, seconds):
        alt, az = self.angles(seconds)
        return self.constraints(alt, az)

    def constraints(self, alt, az):
        # Four continuous vertical planes include all eight sector boundary rays.
        # Cartesian projections remain continuous through azimuth wrap / zenith.
        plane = np.cos(np.deg2rad(alt))[:, None] * np.sin(np.deg2rad(az[:, None] - np.array([22.5, 67.5, 112.5, 157.5])))
        return np.column_stack((alt - self.minimum, alt, plane))

    def extrema(self, grid, values):
        left, right, columns, signs = [], [], [], []
        for c in range(values.shape[1]):
            for sign in (-1, 1):
                v = sign * values[:, c]
                for i in np.where((v[1:-1] > v[:-2]) & (v[1:-1] >= v[2:]))[0] + 1:
                    left.append(grid[i-1]); right.append(grid[i+1]); columns.append(c); signs.append(sign)
        if not left: return np.array([])
        a, b, cols, signs = np.array(left), np.array(right), np.array(columns), np.array(signs)
        # Batched golden-section searches; include minima as well as maxima to
        # capture sub-grid grazing altitude/direction windows and interruptions.
        for _ in range(26):
            x = b - (b-a)*0.6180339887498949
            y = a + (b-a)*0.6180339887498949
            # Evaluate both brackets in one vectorized frame transform.
            probes = self.functions(np.concatenate((x, y)))
            indices = np.arange(len(x))
            fx = probes[indices, cols] * signs
            fy = probes[indices + len(x), cols] * signs
            keep_left = fx >= fy
            b = np.where(keep_left, y, b); a = np.where(keep_left, a, x)
        return (a+b)/2

    def events(self):
        grid = np.linspace(0, self.duration, int(math.ceil(self.duration/GRID_SECONDS))+1)
        values = self.functions(grid)
        critical = self.extrema(grid, values)
        grid = np.unique(np.concatenate((grid, critical)))
        values = self.functions(grid)
        rows, cols = np.where(values[:-1] * values[1:] < 0)
        a, b = grid[rows].copy(), grid[rows+1].copy()
        fa = values[rows, cols].copy()
        for _ in range(12):
            if not len(a) or np.max(b-a) <= BOUNDARY_SECONDS: break
            mid = (a+b)/2
            fm = self.functions(mid)[np.arange(len(mid)), cols]
            same = fa*fm > 0
            a = np.where(same, mid, a); fa = np.where(same, fm, fa)
            b = np.where(same, b, mid)
        exact = grid[np.any(values == 0, axis=1)]
        bounds = np.unique(np.concatenate(([0, self.duration], (a+b)/2, exact)))
        return bounds, np.unique(np.concatenate(([0, self.duration], critical)))

    def result(self, zone, lunar):
        bounds, extrema = self.events()
        mids = (bounds[:-1]+bounds[1:])/2
        alt, az = self.angles(mids)
        headings = (np.floor((az+22.5) % 360 / 45)).astype(int)
        permitted = (alt >= self.minimum) & np.isin(headings, [SECTORS.index(s) for s in self.sectors])
        intervals = []
        for a, b, valid in zip(bounds[:-1], bounds[1:], permitted):
            if valid and b-a > 0.001:
                if intervals and abs(intervals[-1][1]-a) < .001: intervals[-1][1] = float(b)
                else: intervals.append([float(a),float(b)])
        above = alt >= 0
        horizon_crossings = [(bounds[i], 'rise' if above[i] else 'set')
                             for i in range(1, len(above)) if above[i] != above[i-1]]
        peaks, _ = self.angles(extrema)
        peak_index = int(np.argmax(peaks))
        sample_times, moon, illumination = lunar
        target_sky = self.coord.transform_to(moon.frame)
        separation = target_sky.separation(moon).deg
        def stamp(seconds):
            instant = self.start + timedelta(seconds=float(seconds))
            return {'utc': instant.isoformat().replace('+00:00','Z'), 'local': instant.astimezone(zone).isoformat()}
        events = [dict(stamp(t), kind=kind) for t, kind in horizon_crossings]
        # The upper culmination is the local altitude maximum inside the window.
        candidates = extrema[1:-1]
        if candidates.size:
            middle, _ = self.angles(candidates)
            before, _ = self.angles(candidates - 0.5)
            after, _ = self.angles(candidates + 0.5)
            events.extend(dict(stamp(t), kind='transit') for t in candidates[(middle > before) & (middle >= after)])
        return {
            'horizon_state': 'above_throughout' if all(above) else 'below_throughout' if not any(above) else 'crosses_horizon',
            'horizon_events': [event for event in events if event['kind'] != 'transit'],
            'track_events': sorted(events, key=lambda event: event['utc']),
            'intervals': [{'start': stamp(a), 'end': stamp(b), 'duration_seconds': round(b-a, 2)} for a,b in intervals],
            'visibility_seconds': round(sum(b-a for a,b in intervals), 2),
            'longest_interval_seconds': round(max((b-a for a,b in intervals), default=0), 2),
            'peak_altitude_degrees': round(float(peaks[peak_index]), 5), 'peak_time': stamp(extrema[peak_index]),
            'samples': [dict(stamp(t), altitude_degrees=round(float(h),5),
                             azimuth_degrees=None if abs(h-90)<1e-5 else round(float(z),5),
                             moon_altitude_degrees=round(float(m),5),
                             moon_separation_degrees=round(float(sep),5),
                             moon_azimuth_degrees=round(float(ma),5),
                             moon_illumination_fraction=round(float(lit),5))
                        for t,h,z,m,sep,ma,lit in zip(sample_times, target_sky.alt.deg, target_sky.az.deg,
                                               moon.alt.deg, separation, moon.az.deg, illumination)],
            'boundary_tolerance_seconds': BOUNDARY_SECONDS,
        }


def opportunity(track, zone, result, darkness):
    """Expose reusable intervals and elapsed exposure ceilings, independent of scheduling."""
    from .observing import stamp
    from .clear_horizon import SURVEY_SOURCE

    obstruction = result.get('obstruction')
    known = obstruction is not None and obstruction['clear_seconds'] is not None
    rows = obstruction['intervals'] if known else result['intervals']
    intervals = []
    for row in rows:
        if known and row['state'] != 'clear':
            continue
        first, last = ((datetime.fromisoformat(row[key]['utc']) - track.start).total_seconds()
                       for key in ('start', 'end'))
        for a, b in darkness:
            left, right = max(first, a), min(last, b)
            if right > left:
                intervals.append(dict(start=stamp(track.start + timedelta(seconds=left), zone),
                                      end=stamp(track.start + timedelta(seconds=right), zone),
                                      duration_seconds=round(right-left, 2)))
    clearance = 'survey' if known and obstruction['source'] == SURVEY_SOURCE else (
        obstruction['profile_state'] if known else 'unknown')
    return dict(clearance=clearance, intervals=intervals,
                integration_ceiling_seconds=round(sum(i['duration_seconds'] for i in intervals), 2),
                longest_interval_seconds=max((i['duration_seconds'] for i in intervals), default=0))


@lru_cache(maxsize=16)
def _night_conditions(lat, lon, start, duration, elevation):
    from .observing import astronomical_darkness
    # Track supplies the same geometric horizontal frame for every fixed field.
    track = Track(dict(frame='J2000', ra_hours=0, dec_degrees=0),
                  lat, lon, start, duration, 0, SECTORS, elevation)
    sample_times = np.linspace(0, duration, min(193, int(duration / 300) + 2))
    frame = track.horizontal_frame(sample_times)
    moon = get_body('moon', frame.obstime, frame.location, ephemeris='builtin')
    geocentric_moon = get_body('moon', frame.obstime, ephemeris='builtin')
    sun = get_sun(frame.obstime)
    elongation = geocentric_moon.separation(sun).rad
    phase = np.arctan2(sun.distance * np.sin(elongation),
                       geocentric_moon.distance - sun.distance * np.cos(elongation))
    return (sample_times, moon.transform_to(frame), (1 + np.cos(phase)) / 2), astronomical_darkness(track)


@lru_cache(maxsize=96)
def _cached_target_geometry(sky_key, ra, dec, frame, minimum, sectors, zone_key, site_json, horizon_json):
    from .clear_horizon import Survey, assess_survey, is_survey
    from .horizon import Horizon, assess, virtual_horizon
    lat, lon, start, duration, elevation = sky_key
    track = Track(dict(ra_hours=ra, dec_degrees=dec, frame=frame),
                  lat, lon, start, duration, minimum, sectors, elevation)
    zone = site_zone(zone_key)
    site, horizon = json.loads(site_json), json.loads(horizon_json)
    simulated = isinstance(horizon, dict) and set(horizon) == {'simulation_site'}
    lunar, darkness = _night_conditions(*sky_key)
    result = track.result(zone, lunar)
    if is_survey(horizon):
        result['obstruction'] = assess_survey(track, zone, Survey(horizon, site), result['samples'])
    elif horizon is not None:
        skyline = virtual_horizon(horizon['simulation_site'], site) if simulated else Horizon(horizon, site)
        result['obstruction'] = assess(track, zone, skyline, result['samples'])
        if simulated:
            result['obstruction'].update(profile_state='simulated', source='holodeck_skyline',
                                         limitations='Conservative Holodeck skyline on a 5° grid. No real obstruction measurements.')
    result['opportunity'] = opportunity(track, zone, result, darkness)
    # Never return cached mutable objects to callers.
    return json.dumps(result, allow_nan=False)


def _target_geometry(*args):
    return json.loads(_cached_target_geometry(*args))


def calculate(site, session, targets, *, horizon=None):
    lat, lon, zone, start, duration, minimum, sectors = session_inputs(site, session)
    from .observing import stamp
    from .horizon import Horizon, virtual_horizon
    from .clear_horizon import Survey, is_survey
    if is_survey(horizon):
        Survey(horizon, site)
    elif isinstance(horizon, dict) and set(horizon) == {'simulation_site'}:
        virtual_horizon(horizon['simulation_site'], site)
    else:
        Horizon(horizon, site)
    if not isinstance(targets, list) or len(targets)>20 or any(not isinstance(t,dict) for t in targets):
        raise ValueError('At most 20 target records accepted')
    table, first, last, observed, info = offline_data()
    # Range check UTC before asking ERFA to convert an unsupported distant date.
    epoch = datetime(1858,11,17,tzinfo=UTC)
    mjds = [(instant-epoch).total_seconds()/86400 for instant in (start,start+timedelta(seconds=duration))]
    data_status = 'observed' if max(mjds) <= observed else 'predicted'
    valid_data = min(mjds) >= first and max(mjds) < last
    results = []
    lunar = darkness = None
    for target in targets:
        result = {'id': target.get('id'), 'status': 'calculated', 'position_quality': 'source_position',
                  'peak_altitude_degrees': None, 'peak_time': None, 'longest_interval_seconds': None}
        status = None
        if target.get('identification_status') == 'uncertain' or target.get('coordinate_quality') in ('uncertain','conflicting'):
            status = 'uncertain_coordinates'
        elif target.get('ra_hours') is None or target.get('dec_degrees') is None: status = 'missing_coordinates'
        elif target.get('frame') not in ('J2000','FK5','ICRS'): status = 'frame_unverified'
        else:
            try:
                if number(target['ra_hours'],0,24,'RA hours') == 24:
                    raise ValueError('RA must be less than 24 hours')
                number(target['dec_degrees'],-90,90,'Declination')
            except ValueError: status = 'invalid_coordinates'
        if status:
            result.update(status=status, visibility_seconds=None, intervals=[], samples=[])
        elif not valid_data:
            result.update(status='offline_data_out_of_range', visibility_seconds=None, intervals=[], samples=[])
        else:
            if target.get('frame') == 'J2000' or target.get('coordinate_quality') == 'approximate':
                result['position_quality'] = 'approximate_catalogue_position'
            sky_key = (lat, lon, start, duration, site.get('elevation_m', 0))
            lunar, darkness = _night_conditions(*sky_key)
            geometry = _target_geometry(sky_key, target['ra_hours'], target['dec_degrees'],
                                        target['frame'], minimum, tuple(sectors), zone.key,
                                        json.dumps(site, sort_keys=True), json.dumps(horizon, sort_keys=True))
            result.update(geometry)
        results.append(result)
    return {
        'source': 'calculated', 'physical_control': False, 'targets': results,
        'start_utc': start.isoformat(), 'end_utc': (start+timedelta(seconds=duration)).isoformat(),
        'astronomical_darkness': None if darkness is None else [
            dict(start=stamp(start+timedelta(seconds=a),zone), end=stamp(start+timedelta(seconds=b),zone))
            for a,b in darkness],
        'timezone': zone.key, 'data_status': data_status if valid_data else 'out_of_range',
        'prediction_uncertainty_limits': PREDICTION_LIMITS,
        'data_version': info['package_version'],
        'algorithm': 'Astropy AltAz / ERFA; geometric, fixed J2000 targets',
        'dependencies': {name: importlib.metadata.version(name) for name in ('astropy','pyerfa','numpy')},
        'data_valid_from_utc': Time(first,format='mjd').utc.isot,
        'data_valid_until_utc': Time(last,format='mjd').utc.isot,
        'assumptions': [f'Geometric altitude; no atmospheric refraction; site height {site.get("elevation_m",0)} m ({"provided" if "elevation_m" in site else "assumed"}); no terrain/horizon dip model.',
                        'J2000 catalogue positions interpreted as FK5 J2000; source centre accuracy is not independently qualified.',
                        ('Darkness and environmental clearance are intersected. Weather and device limits were not evaluated.' if horizon is not None else 'Obstruction clearance is unknown without a skyline profile.'),
                        'Moon position and target separation are topocentric. Illumination is the geocentric lit fraction; sky brightness is not estimated.',
                        'Pinned IERS predictions require finite reported UT1 uncertainty <=0.1 s, polar motion <=0.1 arcsec and unexpired leap data; no extrapolation/downloads. These are reported uncertainties, not hard accuracy guarantees.'],
    }

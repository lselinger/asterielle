# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional site forecasts and bounded, revision-checked planning guidance."""

from collections import OrderedDict
from datetime import datetime, timedelta, timezone
import http.client
import json
import socket
from threading import Lock, Timer
from time import monotonic
from urllib.parse import urlencode
from uuid import uuid4

SOURCE = 'Open-Meteo'
SOURCE_URL = 'https://open-meteo.com/'
HORIZON = 72
FRESH_SECONDS = 3600
REFRESH_SECONDS = 1200
RETRY_SECONDS = 120
MAX_SITES = 32
MAX_PENDING = 2
PROVIDER_SPACING_SECONDS = 2
FIELDS = {
    'temperature_2m': ('°C', -100, 70), 'relative_humidity_2m': ('%', 0, 100),
    'cloud_cover': ('%', 0, 100), 'surface_pressure': ('hPa', 300, 1200),
    'wind_speed_10m': ('km/h', 0, 500), 'wind_gusts_10m': ('km/h', 0, 500),
    'dew_point_2m': ('°C', -100, 70), 'precipitation': ('mm', 0, 1000),
}
HOURLY_FIELDS = {key: value for key, value in FIELDS.items() if key != 'surface_pressure'}
HOURLY_FIELDS.update({key: ('%', 0, 100) for key in
                      ('precipitation_probability', 'cloud_cover_low', 'cloud_cover_mid', 'cloud_cover_high')})
HOURLY_FIELDS['visibility'] = ('m', 0, 250000)
DEFAULT_LIMITS = {'cloud_max': 35, 'precipitation_probability_max': 20, 'gust_max': 30, 'dew_margin_min': 2}
LIMIT_RANGES = {'cloud_max': (0, 100), 'precipitation_probability_max': (0, 100),
                'gust_max': (0, 150), 'dew_margin_min': (0, 20)}
HOUR = timedelta(hours=1)


class WeatherChanged(ValueError):
    pass


def fetch_forecast(site):
    # Only an approximate forecast point travels beyond the observatory.
    # The request contains no site name, identifier, elevation or timezone.
    query = urlencode(dict(latitude=round(site['latitude'], 2), longitude=round(site['longitude'], 2),
                           current=','.join(FIELDS), hourly=','.join(HOURLY_FIELDS),
                           forecast_hours=HORIZON + 1, timezone='UTC'))
    connection = http.client.HTTPSConnection('api.open-meteo.com', timeout=5)
    deadline = monotonic() + 8

    def abort():
        sock = connection.sock
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        connection.close()

    timer = Timer(8, abort)
    timer.daemon = True
    timer.start()
    try:
        connection.request('GET', '/v1/forecast?' + query,
                           headers={'Accept': 'application/json', 'User-Agent': 'Asterielle (optional personal-use weather)'})
        if connection.sock:
            connection.sock.settimeout(max(.001, deadline - monotonic()))
        response = connection.getresponse()
        if response.status != 200 or 'application/json' not in response.getheader('Content-Type', ''):
            raise ValueError('Weather provider unavailable')
        body = response.read(65537)
        if len(body) > 65536:
            raise ValueError('Weather response too large')
        return json.loads(body)
    finally:
        timer.cancel()
        connection.close()


def instant(value):
    if not isinstance(value, str) or len(value) > 35:
        raise ValueError('Invalid forecast timestamp')
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is not None and parsed.utcoffset() != timedelta(0):
        raise ValueError('Forecast is expected in UTC')
    return parsed.replace(tzinfo=timezone.utc)


def numeric(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def measured(values, units, fields):
    return {key: values[key] for key, (unit, low, high) in fields.items()
            if units.get(key) == unit and numeric(values.get(key), low, high)}


def decode(raw, received):
    if raw.get('utc_offset_seconds') != 0:
        raise ValueError('Forecast is expected in UTC')
    current = raw.get('current', {})
    stamp = None
    try:
        stamp = instant(current.get('time'))
        if not -900 <= (received - stamp).total_seconds() <= 10800:
            stamp = None
    except ValueError:
        pass
    values = measured(current, raw.get('current_units', {}), FIELDS) if stamp else {}
    hours, units = raw.get('hourly', {}), raw.get('hourly_units', {})
    times = hours.get('time', [])
    if not isinstance(times, list) or len(times) > HORIZON + 1:
        raise ValueError('Forecast hour limit exceeded')
    columns = {key: hours.get(key) for key in HOURLY_FIELDS
               if isinstance(hours.get(key), list) and len(hours[key]) == len(times)}
    series = {}
    for index, value in enumerate(times):
        try:
            at = instant(value)
        except ValueError:
            continue
        if at.minute or at.second or at.microsecond or not -HOUR <= at - received <= (HORIZON + 1) * HOUR:
            continue
        row = measured({key: column[index] for key, column in columns.items()}, units, HOURLY_FIELDS)
        if 'temperature_2m' in row:
            row['temperature'] = row.pop('temperature_2m')
        if at in series and series[at] != row:
            series[at] = {'conflict': True}
        else:
            series[at] = row
    if not values and not any(series.values()):
        raise ValueError('No usable weather fields')
    return dict(forecast_at=stamp.isoformat() if stamp else None, issue_at=None,
                current_period_seconds=current.get('interval') if current.get('interval') == 900 else None,
                values={key: dict(value=value, unit=FIELDS[key][0], source='Weather model')
                        for key, value in values.items()},
                series=[dict(at=at.isoformat(), **values) for at, values in sorted(series.items())])


def planning_limits(value):
    if type(value) is not dict or set(value) != set(DEFAULT_LIMITS):
        raise ValueError('Use cloud, precipitation probability, gust and dew-margin preferences')
    for key, bounds in LIMIT_RANGES.items():
        if not numeric(value[key], *bounds):
            raise ValueError('Weather preferences are out of range')
    return dict(value)


def worst(first, last, key):
    return max(first[key], last[key]) if key in first and key in last else None


def classify(first, last, limits):
    if first.get('conflict') or last.get('conflict'):
        return 'conflicting', ['conflicting_hours'], {}
    cloud = worst(first, last, 'cloud_cover')
    gust = worst(first, last, 'wind_gusts_10m')
    # Open-Meteo precipitation and probability refer to the preceding hour.
    probability = last.get('precipitation_probability')
    amount = last.get('precipitation')
    margins = [row['temperature'] - row['dew_point_2m'] for row in (first, last)
               if 'temperature' in row and 'dew_point_2m' in row]
    margin = min(margins) if len(margins) == 2 else None
    readings = {'cloud': cloud, 'precipitation_probability': probability, 'precipitation': amount,
                'gust': gust, 'dew_margin': round(margin, 2) if margin is not None else None}
    exceeded = [code for code, present in (
        ('cloud', cloud is not None and cloud > limits['cloud_max']),
        ('precipitation_probability', probability is not None and probability > limits['precipitation_probability_max']),
        ('precipitation', amount is not None and amount > 0),
        ('gust', gust is not None and gust > limits['gust_max']),
        ('dew_margin', margin is not None and margin < limits['dew_margin_min']),
    ) if present]
    missing = ['missing_' + key for key, value in readings.items() if value is None]
    if exceeded:
        return 'unfavourable', exceeded + missing, readings
    if missing:
        return 'unavailable', missing, readings
    return 'favourable', [], readings


def suitability(snapshot, limits):
    """Conservative hourly estimates, independent of target and equipment."""
    rows = snapshot['series']
    slots = []
    for first, last in zip(rows, rows[1:]):
        start, end = instant(first['at']), instant(last['at'])
        if snapshot['forecast_state'] != 'available':
            state, reasons, values = snapshot['forecast_state'], ['forecast_' + snapshot['forecast_state']], {}
        elif (end - start) != HOUR:
            # Account for the entire gap, with no interpolation over missing hours.
            state, reasons, values = 'unavailable', ['missing_hour'], {}
        else:
            state, reasons, values = classify(first, last, limits)
        slots.append(dict(start=first['at'], end=last['at'], state=state, reasons=reasons, values=values))
    return slots


def site_binding(site):
    return [site['id'], site['latitude'], site['longitude'], site['timezone'], site['elevation_m']]


class Environment:
    def __init__(self, fetcher=fetch_forecast, *, now=lambda: datetime.now(timezone.utc), clock=monotonic):
        self.fetcher = fetcher
        self.now = now
        self.clock = clock
        self.cache = OrderedDict()
        self.pending = set()
        self.last_request = float('-inf')
        self.lock = Lock()
        self.generation = 0

    def reset(self):
        with self.lock:
            self.generation += 1
            self.cache.clear()
            # In-flight work still owns a slot until it returns.

    def empty(self, site):
        return dict(source='Synthetic weather fixture' if getattr(self.fetcher, 'fixture_only', False) else SOURCE,
                    source_url=SOURCE_URL, licence='CC BY 4.0', site_id=site['id'], site=site_binding(site),
                    current_kind='modelled', received_at=None, forecast_at=None, issue_at=None, series=[], values={},
                    revision=None, provider_unavailable=False)

    def snapshot(self, site, entry=None):
        now = self.now()
        record = dict(entry[1]) if entry else self.empty(site)
        received = record['received_at']
        fresh = received and 0 <= (now - instant(received)).total_seconds() < FRESH_SECONDS
        current = record['forecast_at']
        current_fresh = current and -900 <= (now - instant(current)).total_seconds() < FRESH_SECONDS
        forecast_available = any(len(row) > 1 for row in record['series'])
        forecast_state = ('available' if fresh and not record['provider_unavailable'] else 'stale') if forecast_available else 'unavailable'
        current_state = ('available' if fresh and current_fresh and not record['provider_unavailable'] else 'stale') if record['values'] else 'unavailable'
        record.update(state=current_state, forecast_state=forecast_state,
                      checked_at=now.isoformat(),
                      expires_at=(instant(received) + timedelta(seconds=FRESH_SECONDS)).isoformat() if received else None,
                      values={key: dict(value, availability=current_state) for key, value in record['values'].items()})
        return record

    def cached(self, site):
        key = tuple(site_binding(site))
        with self.lock:
            return self.snapshot(site, self.cache.get(key))

    def admit_forecast(self, binding, approved, commit):
        """Validate the reviewed site's cached forecast through local command commitment."""
        with self.lock:
            entry = self.cache.get(tuple(binding))
            if entry is None:
                return False
            record = entry[1]
            received = record['received_at']
            if (approved != [record['revision'], 'available'] or record['provider_unavailable']
                    or not received or not any(len(row) > 1 for row in record['series'])
                    or not 0 <= (self.now() - instant(received)).total_seconds() < FRESH_SECONDS):
                return False
            return commit()

    def outlook(self, site, limits, revision=None):
        limits = planning_limits(limits)
        record = self.cached(site)
        if revision is not None and (record['forecast_state'] != 'available' or record['revision'] != revision):
            raise WeatherChanged('The site forecast changed or expired. Review Weather outlook and recalculate, or switch explicitly to geometry-only planning.')
        return dict(record, limits=limits, slots=suitability(record, limits), physical_control=False)

    def weather(self, site, consent):
        if consent is not True:
            raise PermissionError('Confirm sharing this observing site with Open-Meteo')
        key = tuple(site_binding(site))
        with self.lock:
            entry = self.cache.get(key)
            if entry and self.clock() - entry[0] < (RETRY_SECONDS if entry[1]['provider_unavailable'] else REFRESH_SECONDS):
                self.cache.move_to_end(key)
                return dict(self.snapshot(site, entry), cached=True)
            generation = self.generation
            pending = generation, key
            if pending in self.pending or len(self.pending) >= MAX_PENDING or self.clock() - self.last_request < PROVIDER_SPACING_SECONDS:
                record = self.snapshot(site, entry)
                if not entry:
                    record['state'] = 'checking'
                return dict(record, refreshing=True)
            self.pending.add(pending)
            self.last_request = self.clock()
        record = self.empty(site)
        try:
            raw = self.fetcher(site)
            now = self.now()
            record.update(decode(raw, now), received_at=now.isoformat(), revision=uuid4().hex)
        except (OSError, http.client.HTTPException, ValueError, TypeError, AttributeError, OverflowError, RecursionError):
            # Provider failures never log site coordinates or response bodies.
            if entry:
                record = dict(entry[1])
            record.update(provider_unavailable=True)
        finally:
            with self.lock:
                self.pending.discard(pending)
                if generation == self.generation:
                    self.cache[key] = (self.clock(), record)
                    self.cache.move_to_end(key)
                    if len(self.cache) > MAX_SITES:
                        self.cache.popitem(last=False)
                else:
                    record = self.empty(site)
        return self.snapshot(site, (None, record))

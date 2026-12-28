# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded property observations, separate from management and control readiness."""
from copy import deepcopy
from datetime import datetime, timezone
import time

from .alpaca import AlpacaClient, AlpacaDevice, ReadPermit, confirmation_token, property_path, switch_path
from .alpaca_connection import read_interface_property
from .camera_observation import project_camera_groups,wide_camera_identity

MAX_GETS = 20
STALE_SECONDS = 30
READS = {
    'telescope': (('tracking', 'Tracking', ''), ('rightascension', 'Right ascension', 'hours'),
                  ('declination', 'Declination', '°'), ('altitude', 'Altitude', '°'),
                  ('azimuth', 'Azimuth', '°')),
    'camera': (('camerastate', 'Camera state', ''), ('ccdtemperature', 'Sensor temperature', '°C')),
    'focuser': (('position', 'Reported focus position', 'steps'),),
    'filterwheel': (('position', 'Filter position', ''), ('names', 'Reported filter names', '')),
}
ORDER = ('telescope', 'camera', 'focuser', 'filterwheel')
DASHBOARD_READS = {
    'telescope': (('tracking', 'Tracking', ''), ('slewing', 'Slewing', ''),
                  ('atpark', 'AtPark', ''), ('equatorialsystem', 'Equatorial system', ''),
                  ('rightascension', 'Right ascension', 'hours'),
                  ('declination', 'Declination', '°')),
    'camera': READS['camera'],
}
EQUIPMENT_READS = {
    'camera': (('camerastate','Acquisition state',''), ('ccdtemperature','Sensor temperature','°C'),
               ('sensorname','Sensor name',''), ('cameraxsize','Sensor width','pixels'),
               ('cameraysize','Sensor height','pixels'), ('heatsinktemperature','Heat sink temperature','°C')),
    'focuser': (('absolute','Absolute position supported',''), ('ismoving','Focus moving',''),
                ('position','Reported focus position','steps'), ('temperature','Focuser temperature','°C'),
                ('tempcomp','Temperature compensation enabled','')),
    'filterwheel': READS['filterwheel'],
    'switch': (('maxswitch','Reported channel count',''),) + tuple(
        (f'{member}:{index}', f'Channel {index} {label}', '')
        for index in range(2) for member,label in (
            ('getswitchname','name'), ('getswitchdescription','description'),
            ('getswitch','state'), ('getswitchvalue','value (vendor units)'))),
}
OBSERVATORY_READS = {
    'telescope': (('tracking','Tracking',''), ('slewing','Slewing',''),
                  ('rightascension','Right ascension','hours'), ('declination','Declination','°'),
                  ('equatorialsystem','Equatorial system',''), ('atpark','AtPark',''),
                  ('altitude','Altitude','°'), ('azimuth','Azimuth','°')),
    'camera': READS['camera'] + (('cameraxsize','Sensor width','pixels'),
               ('cameraysize','Sensor height','pixels'), ('sensorname','Sensor name','')),
}
STATIC_MEMBERS = frozenset(('equatorialsystem','atpark','cameraxsize','cameraysize','sensorname'))
STOP_ERRORS = {'timeout', 'connection_refused', 'network_unreachable', 'network_permission_denied',
               'transport_error', 'invalid_http_response', 'malformed_http', 'malformed_response',
               'correlation_error', 'response_limit', 'cleanup_failed', 'truncated_response',
               'http_error', 'redirect_refused', 'unsupported_content_type',
               'unsupported_content_encoding', 'invalid_clock'}


def utc():
    return datetime.now(timezone.utc).isoformat()


def groups_for(record, *, dashboard=False, equipment=False, observatory=False):
    items = sorted(record['alpaca']['interfaces'], key=lambda d: (
        ORDER.index(d['device_type']) if d['device_type'] in ORDER else len(ORDER),
        d['device_type'], d['number']))
    groups = []
    for item in items:
        kind, number = item['device_type'], item['number']
        if dashboard and (kind not in DASHBOARD_READS or (kind == 'telescope' and number != 0)):
            continue
        if observatory and (kind not in OBSERVATORY_READS or number!=0):continue
        props = (('connected', 'Device connected', ''),) + (OBSERVATORY_READS if observatory else EQUIPMENT_READS if equipment else DASHBOARD_READS if dashboard else READS).get(kind, ())
        if equipment and kind=='camera' and number==1 and wide_camera_identity(record):
            props+=(('exposuremin','Driver-reported minimum exposure','s'),('exposuremax','Driver-reported maximum exposure','s'))
        groups.append(dict(key=f'{kind}:{number}', device_type=kind, number=number,
                           name=item['name'], connection_lost=False, properties={
                               prop: dict(label=label, unit=unit, path=(switch_path(number, prop.split(':')[0], int(prop.split(':')[1]))
                                                if ':' in prop else property_path(kind, number, prop)),
                                          cache_policy='connection' if observatory and prop in STATIC_MEMBERS else 'dynamic',
                                          outcome='not_read', error_number=None, attempted_at=None,
                                          source='not_observed', network_attempted=False, last_success=None)
                               for prop, label, unit in props}))
    return groups


def collect(record, *, service=None, observations=None, client_factory=AlpacaClient, previous=None, cancel, deadline,
            progress, clock=time.monotonic, dashboard=False, equipment=False, observatory=False,
            include_static=False, skip_paths=(), retry_connected=False):
    """One serialized read cycle, with an optional fresh check of an owned link."""
    from .alpaca import AlpacaEndpoint
    groups = groups_for(record, dashboard=dashboard, equipment=equipment, observatory=observatory)
    old = {group['key']: group for group in (previous or {}).get('groups', [])}
    for group in groups:
        for prop, reading in group['properties'].items():
            reading['last_success'] = deepcopy(old.get(group['key'], {}).get('properties', {}).get(prop, {}).get('last_success'))
    retained=set()
    for group in groups:
        for prop,reading in group['properties'].items():
            previous_read=old.get(group['key'],{}).get('properties',{}).get(prop)
            if reading['path'] in skip_paths or (observatory and prop in STATIC_MEMBERS and not include_static):
                retained.add(reading['path'])
                if previous_read:
                    reading.update(deepcopy(previous_read));reading['network_attempted']=False
    paths = tuple(reading['path'] for group in groups for reading in group['properties'].values()
                  if reading['path'] not in retained)[:MAX_GETS]
    if not paths:
        return dict(groups=groups, requests=0, started_at=utc(), finished_at=utc(), outcome='no_interfaces')
    endpoint = AlpacaEndpoint(record['ip'], record['port'])
    permit = ReadPermit(endpoint, paths, True, confirmation_token(endpoint, paths, MAX_GETS), MAX_GETS)
    snapshot = dict(groups=groups, requests=0, started_at=utc(), finished_at=None, outcome='complete')
    stop = None
    inventory = tuple(AlpacaDevice(item['device_type'], item['number'], item['name'])
                      for item in record['alpaca']['interfaces'])
    versions = tuple(record['alpaca']['api_versions'])
    with client_factory(endpoint, permit=permit) as client:
        client.use_verified_inventory(inventory, versions)
        for group in groups:
            device = next(d for d in client.devices if d.device_type == group['device_type'] and d.number == group['number'])
            connected = None
            for prop, reading in group['properties'].items():
                if reading['path'] in retained:continue
                if cancel.is_set():
                    stop = 'cancelled'
                elif clock() >= deadline:
                    stop = stop or 'timeout'
                skip = stop or ('budget_skipped' if reading['path'] not in paths else None)
                if not skip and prop != 'connected' and connected is not True:
                    skip = 'disconnected' if connected is False else 'connection_unknown'
                if not skip and ':' in prop:
                    count = group['properties']['maxswitch']
                    sample = count['last_success'] if count['outcome']=='success' else None
                    if not sample or int(prop.split(':')[1]) >= sample['value']:
                        skip = 'channel_not_advertised'
                if not skip and equipment and prop=='position' and group['device_type']=='focuser':
                    absolute = group['properties']['absolute']
                    if absolute['outcome']!='success' or absolute['last_success']['value'] is not True:
                        skip = 'relative_position_unavailable'
                if skip:
                    reading['outcome'] = skip
                    continue
                client.timeout = min(5, max(.001, deadline - clock()))
                progress(f'Reading {reading["label"].lower()} · {group["name"]}', snapshot['requests'])
                reading['attempted_at'] = utc()
                result = read_interface_property(service, record, client, device, prop, observations=observations)
                snapshot['requests'] += int(result.network_attempted)
                if (observatory and retry_connected and prop=='connected'
                        and result.outcome in ('timeout','connection_refused','transport_error',
                                               'peer_closed_or_invalid_transport')
                        and result.network_attempted and snapshot['requests'] < MAX_GETS
                        and not cancel.is_set() and clock() < deadline):
                    retry_connected = False
                    reading['retried_after'] = result.outcome
                    only_link = (reading['path'],)
                    verify = ReadPermit(endpoint, only_link, True, confirmation_token(endpoint, only_link, 1), 1)
                    # A reader deliberately attempts each path only once. A new
                    # one-path permit still uses the same session and wire queue.
                    with client_factory(endpoint, permit=verify) as recheck:
                        recheck.use_verified_inventory(inventory, versions)
                        recheck.timeout = min(5,max(.001,deadline-clock()))
                        result = read_interface_property(service, record, recheck, device, prop, observations=observations)
                    snapshot['requests'] += int(result.network_attempted)
                reading.update(outcome=result.outcome, error_number=result.error_number, source=result.source,
                               network_attempted=result.network_attempted,
                               client_transaction_id=result.client_transaction_id,
                               server_transaction_id=result.server_transaction_id)
                if result.outcome == 'success':
                    reading['last_success'] = dict(value=result.value, received_at=result.received_utc,
                                                   source=result.source)
                    if prop == 'connected':
                        connected = result.value
                    if (dashboard or observatory) and prop == 'slewing' and result.value is True:
                        stop = 'unexpected_slewing'
                    if (dashboard or equipment or observatory) and prop == 'camerastate' and result.value in (1, 2, 3, 4):
                        stop = 'camera_acquisition_active'
                    if (equipment or observatory) and prop=='camerastate' and result.value==5:
                        stop = 'camera_reported_error'
                    if equipment and prop=='ismoving' and result.value is True:
                        stop = 'unexpected_focus_motion'
                    if equipment and prop=='position' and group['device_type']=='filterwheel' and result.value == -1:
                        stop = 'unexpected_filter_motion'
                elif result.error_number == 1031:
                    connected = None
                    group['connection_lost'] = True
                    if dashboard or equipment or observatory:stop='connection_lost'
                if observatory and result.outcome=='alpaca_error' and result.error_number not in (1026,1035):stop='alpaca_error'
                if result.outcome in STOP_ERRORS or (observatory and result.outcome=='invalid_value') or (equipment and result.outcome not in ('success','not_implemented','not_connected')):
                    stop = result.outcome
            progress(f'Checked {group["name"]}', snapshot['requests'])
    snapshot.update(finished_at=utc(), outcome='cancelled' if cancel.is_set() else stop or 'complete')
    return snapshot


def view(record, snapshot, *, now=None, verified=False):
    """Derive freshness without networking; cached values never become new samples."""
    moment = datetime.now(timezone.utc) if now is None else now
    result = deepcopy(snapshot) if snapshot else dict(groups=groups_for(record), requests=0,
        started_at=None, finished_at=None, outcome='not_refreshed')
    for group in result['groups']:
        connected = group['properties']['connected']
        successes = []
        for prop, reading in group['properties'].items():
            sample = reading['last_success']
            age = max(0, (moment - datetime.fromisoformat(sample['received_at'])).total_seconds()) if sample else None
            reading.update(age_seconds=round(age, 1) if age is not None else None, value=None)
            if sample:
                successes.append(sample)
            if reading['outcome'] == 'success' and sample:
                state = 'unverified' if not verified else 'cached' if reading.get('cache_policy')=='connection' else 'stale' if age >= STALE_SECONDS else 'available'
            else:
                state = {'not_implemented': 'unsupported', 'not_connected': 'connection_required',
                         'disconnected': 'connection_required', 'connection_unknown': 'connection_required',
                         'not_read': 'unavailable'}.get(reading['outcome'], 'unavailable')
            reading['state'] = state
        connection_sample = connected['last_success']
        connection = (connection_sample['value'] if connected['state'] == 'available' and not group['connection_lost'] else None)
        group['device_connected'] = connection
        for prop, reading in group['properties'].items():
            if prop != 'connected' and connection is not True and reading['state'] in ('available','cached'):
                reading['state'] = 'connection_required'
            if reading['state'] in ('available','cached'):
                reading['value'] = reading['last_success']['value']
        latest = max(successes, key=lambda item: item['received_at']) if successes else None
        group.update(last_success_at=latest['received_at'] if latest else None,
                     age_seconds=round(max(0, (moment - datetime.fromisoformat(latest['received_at'])).total_seconds()), 1) if latest else None,
                     source=latest['source'] if latest else 'not_observed',
                     freshness='unverified' if not verified else 'not_read' if not latest else
                         'stale' if any(p['last_success'] and (p['state'] not in ('available','cached')) for p in group['properties'].values()) else 'fresh')
    result['verified_profile'] = verified
    result['physical_control'] = False
    project_camera_groups(record,result['groups'])
    return result

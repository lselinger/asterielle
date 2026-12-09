# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure camera observation policy. No I/O, ownership or command authority.

Hardware evidence identifies a tested API scope, never seeds current readings.
Presentation quality is independent from transport success and connection health.
"""
import re
from .alpaca import S30_ALPACA_DRIVERS

EVIDENCE = 'phase-1am-camera1-connection'
LIMITS = frozenset(('exposuremin', 'exposuremax', 'exposureresolution', 'maxbinx', 'maxbiny'))


def camera_role(record, number):
    if record.get('source') != 'alpaca':
        return None
    device = next((d for d in record.get('alpaca', {}).get('interfaces', ())
                   if d['device_type'] == 'camera' and d['number'] == number), None)
    name = device['name'] if device else ''
    wide = bool(re.search(r'\bWide Angle Camera\b', name, re.I))
    tele = bool(re.search(r'\bTelephoto Camera\b', name, re.I))
    return 'wide_angle' if wide and not tele else 'telephoto' if tele and not wide else None


def _fresh_value(properties, member):
    p = properties.get(member, {})
    return p.get('value') if p.get('api_state', p.get('state')) in ('available', 'cached') else None


def qualified_wide_camera(record, properties):
    return (wide_camera_identity(record)
            and _fresh_value(properties, 'interfaceversion') == 3
            and _fresh_value(properties, 'driverversion') in S30_ALPACA_DRIVERS)


def wide_camera_identity(record):
    return (record.get('source') == 'alpaca' and record.get('model_key') == 's30-pro'
            and record.get('alpaca', {}).get('model') == 'Seestar S30 Pro'
            and camera_role(record, 1) == 'wide_angle')


def project_camera_groups(record, groups):
    """Annotate derived copies only. Original last_success/raw cache is unchanged."""
    for group in groups:
        if group['device_type'] != 'camera':
            continue
        number = group['number']
        role = camera_role(record, number)
        props = group['properties']
        group.update(interface_role=role, role_source='management_inventory' if role else 'unidentified',
                     read_only_qualification='qualified' if number == 1 and qualified_wide_camera(record, props)
                     else 'advertised_unverified',
                     qualification_evidence=(EVIDENCE if _fresh_value(props, 'driverversion') == '1.3.1-1'
                         else 'clean-horizon-camera1-readback') if number == 1 and qualified_wide_camera(record, props) else None)
        uncertain_temperature = (record.get('source') == 'alpaca' and number == 1
                                 and (record.get('model_key') == 's30-pro'
                                      or record.get('alpaca', {}).get('model') == 'Seestar S30 Pro'))
        for member, p in props.items():
            # Preserve the API state on an already-projected reading (idempotent).
            if not (p.get('measurement_qualification') == 'unverified' and p.get('state') == 'not_verified'):
                p['api_state'] = p.get('state', 'unavailable')
            if member in LIMITS:
                p.update(value_semantics='driver_reported_limit', capture_demonstrated=False,
                         capture_demonstrated_scope='full_reported_range',
                         qualification_note='Driver-reported limit; the full capture range is not qualified. Individual First Light captures do not qualify every setting.')
            if member == 'sensorname' and p.get('value') == '' and p.get('api_state') in ('available', 'cached'):
                p['qualification_note'] = 'Sensor model not reported.'
            if member == 'ccdtemperature' and uncertain_temperature:
                p.update(measurement_qualification='unverified',
                         qualification_note='Driver-reported temperature; physical measurement validity unverified.')
                if p.get('state') in ('available', 'cached'):
                    p.update(value=None, state='not_verified')
    return groups

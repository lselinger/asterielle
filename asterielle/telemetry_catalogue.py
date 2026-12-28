# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure per-profile equipment presentation. No I/O, credentials or connection authority.

Only the existing inspector's current, identity-scoped observations supply values.
An advertised interface or a community field definition is never a measurement.
"""
from copy import deepcopy
from math import isfinite


LABELS = {
    'available': 'Available', 'cached': 'Available (cached)', 'stale': 'Stale',
    'unsupported': 'Not supported', 'not_exposed': 'Not exposed by this interface',
    'not_verified': 'Not yet read or verified', 'unavailable': 'Temporarily unavailable',
    'connection_required': 'Connection required', 'disconnected': 'Disconnected',
    'connection_unknown': 'Connection uncertain',
}
def catalogue(inspection):
    """One coherent projection; preserve errors and old samples for diagnostics only."""
    fields = {}
    groups = inspection['groups']

    def field(key, label, group, member, unit=None):
        p = group.get('properties', {}).get(member, {}) if group else {}
        state = p.get('state', 'not_verified' if group else 'not_exposed')
        if group and group.get('device_connected') is False and p.get('requires_connection', True):
            state = 'connection_required'
        sample = p.get('last_success')
        result = dict(label=label, state=state, status_label=LABELS[state],
                      value=p.get('value') if state in ('available', 'cached') else None,
                      unit=p.get('unit', '') if unit is None else unit,
                      source=p.get('source', 'not_observed'), path=p.get('path'),
                      received_at=sample.get('received_at') if sample else None,
                      attempted_at=p.get('attempted_at'), age_seconds=p.get('age_seconds'),
                      fresh_for_seconds=p.get('fresh_for_seconds'), error_number=p.get('error_number'),
                      outcome=p.get('outcome', 'not_read'), last_success=deepcopy(sample),
                      evidence='synthetic_fixture' if p.get('source') == 'synthetic_fixture' else
                               'device_observed' if sample else 'not_observed',
                      api_state=p.get('api_state',state),measurement_qualification=p.get('measurement_qualification'),
                      value_semantics=p.get('value_semantics'),qualification_note=p.get('qualification_note'),
                      reason=None)
        if state == 'connection_unknown':
            result['invalidated_at'] = p.get('invalidated_at')
        fields[key] = result
        return result

    channels = []
    heaters = []
    for g in groups:
        kind, number = g['device_type'], g['number']
        prefix = f'{kind}:{number}'
        mappings = {
            'telescope': ('tracking', 'slewing', 'atpark', 'equatorialsystem',
                          'rightascension', 'declination', 'altitude', 'azimuth',
                          'alignmentmode', 'athome', 'trackingrate', 'trackingrates'),
            'camera': ('camerastate', 'ccdtemperature', 'cameraxsize', 'cameraysize',
                       'pixelsizex', 'pixelsizey', 'sensorname', 'cooleron', 'coolerpower',
                       'cangetcoolerpower', 'cansetccdtemperature', 'heatsinktemperature',
                       'exposuremin', 'exposuremax', 'exposureresolution', 'maxbinx', 'maxbiny',
                       'sensortype', 'binx', 'biny', 'canasymmetricbin', 'gain', 'gainmin',
                       'gainmax', 'gains', 'offset', 'offsetmin', 'offsetmax', 'offsets',
                       'readoutmode', 'readoutmodes', 'startx', 'starty', 'numx', 'numy',
                       'canabortexposure', 'canstopexposure', 'imageready'),
            'focuser': ('position', 'temperature', 'absolute'),
        }
        for member in ('connected', 'interfaceversion', 'driverinfo', 'driverversion', 'supportedactions') + (('name','description') if kind=='camera' else ()) + mappings.get(kind, ()):
            field(f'{prefix}/{member}', g.get('properties', {}).get(member, {}).get('label', member), g, member)
        if kind == 'filterwheel':
            names = field(f'{prefix}/names', 'Reported filter names', g, 'names')
            field(f'{prefix}/position', 'Filter index', g, 'position', 'index')
            selection = field(f'{prefix}/selection', 'Selected filter', g, 'position', '')
            selection['name_source'] = deepcopy(names)
            index = selection['value']
            if index == -1:
                selection.update(value=None, state='unavailable', status_label='Changing position', reason='Driver reports Position=-1.')
            elif index is not None:
                if names['value'] is not None and 0 <= index < len(names['value']):
                    selection['value'] = names['value'][index]
                    # Both dependencies must remain fresh in the browser.
                    remaining = min(selection['fresh_for_seconds'] - selection['age_seconds'],
                                    names['fresh_for_seconds'] - names['age_seconds'])
                    selection['fresh_for_seconds'] = selection['age_seconds'] + remaining
                else:
                    selection.update(value=None, state=names['state'] if names['value'] is None else 'unavailable',
                                     reason='Filter name and position could not be correlated.')
                    selection['status_label'] = LABELS[selection['state']]
            if number == 0:
                fields['filter'] = deepcopy(selection)
        if kind == 'switch':
            count = field(f'{prefix}/maxswitch', 'Advertised Switch channels', g, 'maxswitch')
            from .alpaca import MAX_SWITCH_CHANNELS
            for index in range(min(count['value'] or 0, MAX_SWITCH_CHANNELS)):
                channel = dict(interface=prefix, index=index, units='Vendor units; meaning unqualified', properties={})
                for member in ('getswitchname', 'getswitchdescription', 'canwrite', 'minswitchvalue',
                               'maxswitchvalue', 'switchstep', 'getswitch', 'getswitchvalue'):
                    channel['properties'][member] = field(f'{prefix}/{member}:{index}', member, g, f'{member}:{index}')
                channels.append(channel)
                props = channel['properties']
                name = props['getswitchname']
                if isinstance(name['value'], str) and name['value'].strip().casefold() == 'dew heater':
                    heaters.append((props['getswitch'], (name, count, fields[f'{prefix}/connected'])))

    heater = field('dew_heater', 'Dew heater switch', None, '')
    if len(heaters) == 1:
        state, dependencies = heaters[0]
        heater.update(deepcopy(state), label='Dew heater switch')
        if heater['state'] in ('available', 'cached'):
            if type(heater['value']) is bool and dependencies[-1]['value'] is True:
                remaining = min(p['fresh_for_seconds'] - p['age_seconds'] for p in dependencies)
                heater['fresh_for_seconds'] = min(heater['fresh_for_seconds'], heater['age_seconds'] + remaining)
            else:
                heater.update(state='unavailable', status_label=LABELS['unavailable'], value=None)
    temperature = fields.get('camera:0/ccdtemperature')
    if temperature and temperature['state'] in ('available', 'cached'):
        value = temperature['value']
        if type(value) not in (int, float) or not -273.15 <= value <= 1000 or not isfinite(value):
            temperature.update(state='unavailable', status_label=LABELS['unavailable'], value=None)
    if 'filter' not in fields:
        field('filter', 'Selected filter', None, '')
    return dict(schema_version=1, fields=fields, switch_channels=channels,
                source_policy='Identity-scoped Alpaca readbacks. Switch names alone do not identify physical equipment.')

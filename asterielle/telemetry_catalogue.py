# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure per-profile equipment presentation. No I/O, credentials or connection authority.

Only the existing inspector's current, identity-scoped observations supply values.
An advertised interface or a community field definition is never a measurement.
"""
from copy import deepcopy

LABELS = {
    'available': 'Available', 'cached': 'Available (cached)', 'stale': 'Stale',
    'unsupported': 'Not supported', 'not_exposed': 'Not exposed by this interface',
    'not_verified': 'Not yet verified', 'unavailable': 'Temporarily unavailable',
    'connection_required': 'Connection required', 'disconnected': 'Disconnected',
}
NATIVE_FIELDS = {
    'battery': ('Battery', '%', 'pi_status.battery_capacity'),
    'charging': ('Charging / external power', '', 'pi_status.charger_status / charge_online'),
    'storage_free': ('Free storage', '', 'storage / get_disk_volume (units unqualified)'),
    'storage_total': ('Total storage', '', 'storage / get_disk_volume (units unqualified)'),
    'firmware': ('Firmware', '', 'device.firmware_ver_string'),
    'level': ('Level / tilt', '', 'balance_sensor.data (axes and units unqualified)'),
    'dew_heater': ('Dew heater', '', 'setting.heater_enable'),
    'wifi': ('Device Wi-Fi', '', 'station (sensitive fields must not be collected)'),
}


def catalogue(inspection, native=None, position=None):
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
        fields[key] = result
        return result

    for key, (label, unit, candidate) in NATIVE_FIELDS.items():
        p = field(key, label, None, '', unit)
        p.update(reason='No qualified read source on the current native Alpaca interfaces; '
                        'the separate Seestar TCP path remains unverified.',
                 candidate=candidate, qualification='documented_but_unverified')
    # Profile identity is enforced by NativeArmControl.view(record). This projection
    # does not request status, acquire ownership or turn an old sample into live data.
    observation=(native.get('status_observation') if 'status_observation' in native else native) if native else None
    if observation and observation.get('result',{}):
        from datetime import datetime, timezone
        from math import isfinite
        result=observation['result'];value=result.get('battery_percent');stamp=observation.get('observed_at')
        try:age=(datetime.now(timezone.utc)-datetime.fromisoformat(stamp)).total_seconds()
        except (ValueError,TypeError):age=None
        if result.get('outcome')=='OBSERVED' and type(value) in (int,float) and isfinite(value) and 0<=value<=100 and age is not None and age>=0:
            sample=dict(value=value,received_at=stamp)
            fresh=age<120
            fields['battery'].update(state='available' if fresh else 'stale',status_label='Available' if fresh else 'Stale',
                value=value if fresh else None,source='native_authenticated_status',path='pi_status.battery_capacity',
                received_at=stamp,age_seconds=age,fresh_for_seconds=120,last_success=sample,
                evidence='device_observed',reason=None,qualification='native_reported',outcome='observed')
    channels = []
    for g in groups:
        kind, number = g['device_type'], g['number']
        prefix = f'{kind}:{number}'
        mappings = {
            'telescope': ('tracking', 'slewing', 'atpark', 'equatorialsystem',
                          'rightascension', 'declination', 'altitude', 'azimuth',
                          'alignmentmode', 'trackingrate', 'trackingrates'),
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
    if position:
        from datetime import datetime, timezone
        from time import time
        stamp=datetime.fromtimestamp(position['timestamp'], timezone.utc).isoformat()
        age=max(0,time()-position['timestamp'])
        for key in ('altitude','azimuth'):
            member=field(f'telescope:0/{key}',key.title(),None,'','°')
            member.update(state='available',status_label='Available',value=position[key],
                          received_at=stamp,age_seconds=age,fresh_for_seconds=12,
                          source='native_scenery',path='scope_get_horiz_coord',
                          evidence='device_observed',outcome='observed')
    if 'filter' not in fields:
        field('filter', 'Selected filter', None, '')
    return dict(schema_version=1, fields=fields, switch_channels=channels,
                native=dict(enabled=False, state='not_verified',
                            reason='No qualified credential-free native telemetry path. No native requests are sent.'),
                source_policy='Identity-scoped Alpaca observations only; no model specifications or weather substituted. '
                              'Switch names are retained without automatic battery/heater mappings.')

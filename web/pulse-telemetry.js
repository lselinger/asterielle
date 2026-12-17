// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {sampleAge} from '/sample-age.js';

const temperature = value => Number.isFinite(value) && value >= -273.15 && value <= 1000;
const temperatureText = value => value.toFixed(1)+' °C';
const heaterText = value => value ? 'Enabled' : 'Disabled';

function display(scope, key, field, valid, format, suffix) {
  const age = sampleAge('pulse/'+scope+'/'+key, field?.received_at, field?.age_seconds);
  if (field?.state === 'stale') return 'Stale';
  if (!['available','cached'].includes(field?.state) || !valid(field.value) ||
      age === null || age < 0 || !Number.isFinite(field.fresh_for_seconds)) return 'Unavailable';
  if (age >= field.fresh_for_seconds) return 'Stale';
  return format(field.value)+(field.evidence === 'synthetic_fixture' ? ' · Simulated test peer' : '')+suffix;
}

export function pulseRows(scope, fields = {}, context) {
  if (context?.mode === 'simulator') {
    const data = context.simulator_telemetry;
    if (!data?.connected) return [['Telephoto sensor temperature','Unavailable · Holodeck'],
      ['Dew heater switch','Unavailable · Holodeck']];
    return [
      ['Telephoto sensor temperature',temperature(data.temperature_c) ? temperatureText(data.temperature_c)+' · Simulated sensor' : 'Unavailable · Holodeck'],
      ['Dew heater switch',typeof data.dew_heater === 'boolean' ? heaterText(data.dew_heater)+' · Simulated switch' : 'Unavailable · Holodeck'],
    ];
  }
  if (!scope) return [];
  return [
    ['Telephoto sensor temperature',display(scope,'temperature',fields['camera:0/ccdtemperature'],temperature,temperatureText,' · Driver-reported device sensor')],
    ['Dew heater switch',display(scope,'heater',fields.dew_heater,value=>typeof value==='boolean',heaterText,' · Driver state only')],
  ];
}

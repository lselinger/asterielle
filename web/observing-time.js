// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {epochRange, rulesVersion, transitions, zoneIndex} from '/observing-time-data.js';
export {rulesVersion};

export const hasSiteZone = zone => typeof zone === 'string' && Object.hasOwn(zoneIndex, zone);

export function siteOffset(zone, instant) {
  const epoch = Math.floor(new Date(instant).getTime() / 1000);
  if (!hasSiteZone(zone) || !Number.isFinite(epoch) || epoch < epochRange[0] || epoch >= epochRange[1]) return null;
  const rules = transitions[zoneIndex[zone]];
  let left = 0, right = (rules.length - 1) / 2;
  while (left < right) {
    const middle = Math.floor((left + right + 1) / 2);
    if (rules[2 * middle - 1] <= epoch) left = middle;
    else right = middle - 1;
  }
  return rules[2 * left];
}

function formatOffset(seconds) {
  if (!seconds) return 'UTC';
  const amount = Math.abs(seconds), hours = Math.floor(amount / 3600);
  const minutes = Math.floor(amount % 3600 / 60), remainder = amount % 60;
  const digits = n => String(n).padStart(2, '0');
  return 'UTC' + (seconds > 0 ? '+' : '−') + hours +
    (minutes || remainder ? ':' + digits(minutes) : '') + (remainder ? ':' + digits(remainder) : '');
}

export function siteClock(zone, options, locale = 'en') {
  const {timeZoneName, ...fields} = options;
  const formatter = new Intl.DateTimeFormat(locale, {...fields, timeZone: 'UTC'});
  function parts(instant) {
    const offset = siteOffset(zone, instant);
    const value = new Date(instant).getTime() + 1000 * (offset ?? 0);
    const result = formatter.formatToParts(value);
    if (timeZoneName || offset === null) {
      result.push({type: 'literal', value: ' '}, {type: 'timeZoneName', value: formatOffset(offset)});
    }
    return result;
  }
  return {formatToParts: parts, format: instant => parts(instant).map(part => part.value).join('')};
}

export function siteDate(zone, instant) {
  const offset = siteOffset(zone, instant);
  return new Date(new Date(instant).getTime() + 1000 * (offset ?? 0)).toISOString().slice(0, 10);
}

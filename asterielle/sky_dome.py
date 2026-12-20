# SPDX-License-Identifier: GPL-3.0-or-later
"""Solid-angle view of the same survey classification used by the planner."""

from math import pi, radians, sin

from .clear_horizon import Survey, _utc
from .horizon import finite
from .survey_store import scope


def sky_dome(store, request):
    fields = {'revision', 'scope', 'site', 'at', 'minimum_elevation'}
    if type(request) is not dict or not fields <= set(request) <= fields | {'direction'}:
        raise ValueError('Expected site, survey revision, review time and minimum elevation.')
    selected = scope(request['scope'])
    site = request['site']
    if (type(site) is not dict or set(site) != {'latitude','longitude','elevation_m'}
            or not finite(site['latitude'],-90,90) or not finite(site['longitude'],-180,180)
            or not finite(site['elevation_m'],-500,9000)):
        raise ValueError('Observing site coordinates are unavailable.')
    direction = request.get('direction')
    if direction is not None and (not isinstance(direction,list) or len(direction)!=2
            or not finite(direction[0],0,359.99999999999994) or not finite(direction[1],0,90)):
        raise ValueError('Choose a bearing from 0° up to 360° and an elevation from 0° to 90°.')
    when = _utc(request['at'])
    minimum = request['minimum_elevation']
    if not finite(minimum,0,89):
        raise ValueError('Choose a minimum elevation from 0° to 89°.')
    revision = request['revision']
    active = store.check(revision)['entries'].get(selected['site_id'])
    record = active['history'][-1] if active else None
    cells = []
    result = dict(revision=revision, at=when.isoformat(), minimum_elevation=minimum,
                  steradians=dict(clear=0., obstructed=0., unknown=0., uncertain=0.),
                  denominator=2*pi*(1-sin(radians(minimum))), cells=cells, record=record)
    if direction is not None:
        result['direction'] = dict(angles=direction,state='unknown',reason='survey_disabled' if record else 'unmeasured_region')
    stats = result['steradians']
    stats['unknown'] = result['denominator']
    if not record or not active['enabled']:
        return dict(result, status='disabled' if record else 'absent')
    model = Survey(dict(survey=record,context=dict(selected,instrument=active['placement'])),site)
    _, status = model.classify(45, 0, when)
    if direction is not None:
        value,reason=model.classify(direction[1],direction[0],when)
        result['direction'].update(state=value,reason=reason)
    if model.state != 'measured' or status in ('before_measurement','stale_measurement'):
        return dict(result, status=status)
    azimuth = {0.,360.}
    elevation = {0.,float(minimum),90.}
    for start, span, low, high, error, _ in model.regions:
        azimuth.update(v%360 for v in (start-error,start+error,start+span-error,start+span+error))
        elevation.update(max(0.,min(90.,v)) for v in (low-error,low+error,high-error,high+error))
    bearings = sorted(azimuth)
    heights = sorted(elevation)
    for low, high in zip(heights, heights[1:]):
        previous = None
        for start, end in zip(bearings, bearings[1:]):
            state, reason = model.classify((low+high)/2, (start+end)/2, when)
            if reason == 'unmeasured_region':
                previous = None
                continue
            category = state if state != 'unknown' else 'uncertain'
            if previous and previous[4] == category and previous[1] == start:
                previous[1] = end
            else:
                previous = [start,end,low,high,category]
                cells.append(previous)
            if low >= minimum:
                area = radians(end-start)*(sin(radians(high))-sin(radians(low)))
                stats[category] += area
    # Uncertain solid angle is part of unknown. Small round-off cannot make
    # the uncovered amount negative.
    stats['unknown'] = max(0., result['denominator']-stats['clear']-stats['obstructed'])
    store.check(revision)
    return dict(result,status='measured')

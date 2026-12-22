# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate the reviewed planner record before making an execution ledger."""
from datetime import timedelta
from uuid import uuid4

from . import wish
from .environment import instant
from .immediate_observing import ALT_AZ_EXPOSURES


DEFAULT_FILTER = 'ircut'


def settings(row, autofocus):
    seconds = row['seconds'] if row['seconds'] is not None else 10
    band = row['filter'] if row['filter'] is not None else DEFAULT_FILTER
    if (type(seconds) is not int or seconds not in ALT_AZ_EXPOSURES or
            band not in ('lp','ircut') or type(autofocus) is not bool):
        raise ValueError('Review the exposure and filter. This MAGIC mode requires supported Alt/Az capture settings.')
    return dict(seconds=seconds, filter=band, focus=autofocus, save_subs=True)


def required(condition, message):
    if not condition:
        raise ValueError(message)


def programme(handler, source, kind, autofocus, calculate):
    from .observing import resolve_window

    wish.exact(source, 'request programme assessed_at profile outdoors' if kind=='physical'
               else 'request programme assessed_at')
    request, exported = source['request'], source['programme']
    wish.configure(request)
    required(type(exported) is dict and exported.get('schema_version') == 1
             and exported.get('execution_authorized') is False, 'Choose a reviewed Night Choreographer programme.')
    state = wish.inputs(handler,request)
    basis = state[-1]
    reviewed_at = instant(source['assessed_at'])
    if (not timedelta(0) <= wish.now()-reviewed_at < wish.AGE
            or exported.get('assessment_revision') != wish.token(request,basis,reviewed_at)):
        raise wish.Changed('The programme evidence changed or expired. Reassess and save it in Night Choreographer.')
    wanted_mode = 'simulator' if kind=='holodeck' else 'live'
    if basis['mode']['mode'] != wanted_mode:
        raise ValueError('Choose a programme for the current observatory mode.')
    if kind=='holodeck' and state[0]['simulation_site'] != basis['mode']['simulator_site']:
        raise ValueError('The programme and connected Holodeck must use the same site.')
    if kind=='holodeck' and handler.telescopes()._context.virtual.mount_mode!='Alt/Az':
        raise ValueError('MAGIC Holodeck supports Alt/Az. Review the simulator mount mode first.')
    physical = {}
    if kind=='physical':
        from .equipment_inspector import _identity
        from .projects import digest

        required(source['outdoors'] is True and request['policy']=='strict',
                 'Supervised physical execution requires confirmed outdoor setup and fresh forecast limits.')
        config, _ = handler.settings().read()
        required(config['active_site_id']==basis['site'][0],
                 'Select the reviewed site as the current observing site in Settings.')
        telescope = handler.telescopes()
        with telescope.lock:
            record = telescope._record(source['profile'])
            required(record['source']=='alpaca' and record['model_key']=='s30-pro',
                     'Choose the verified onboard Alpaca S30 Pro profile.')
            required(not getattr(telescope,'indoor_pointing_proof',False),
                     'Indoor encoder qualification cannot authorize an astronomical programme.')
            physical = dict(profile=record['id'], instrument=digest(_identity(record)))
    nights = wish.assessment(request,state,calculate,resolve_window,reviewed_at)
    result = checked_programme(request, exported, state, nights, kind, autofocus)
    if wish.inputs(handler,request)[-1] != basis:
        raise wish.Changed('Review the changed programme inputs before authorizing MAGIC.')
    return dict(result, **physical)


def checked_programme(request, exported, state, nights, kind, autofocus, *,
                      allow_empty=False, observed=None, prepared=None):
    basis = state[-1]
    checked = {n['window']['date']:n for n in nights}
    bands = exported.get('nights')
    required(type(bands) is list and 1<=len(bands)<=3, 'Review the programme evenings.')
    visits = []
    used = {}
    night_keys = set()
    estimates = exported.get('estimates')
    required(type(estimates) is dict and set(estimates)=={'setup','target','filter','finish'}
             and all(type(n) is int and 0<=n<=20 for n in estimates.values()),
             'Review the programme preparation, transition and finish estimates.')
    for night in bands:
        key = night['window']['date']
        required(key in checked and key not in night_keys, 'The programme contains an unverified or repeated night.')
        night_keys.add(key)
        authoritative = checked[key]
        if instant(night['start_utc'])!=instant(authoritative['start']) or instant(night['end_utc'])!=instant(authoritative['end']):
            raise ValueError('The programme night does not match the reviewed site and observing window.')
        eligible = {entry['id']:entry for entry in authoritative['rows'] if not entry['problem']}
        required(type(night['visits']) is list and len(night['visits'])<=96, 'Too many visits in the programme.')
        continuation = prepared if observed is not None and prepared and prepared['night']==key else None
        floor = instant(authoritative['start'])
        if observed is not None:
            # SMART rounds lower bounds up to milliseconds. Compare its output
            # with the full server timestamp here, including any setup reserve.
            floor = max(floor, observed)
        if continuation is None:
            floor += timedelta(minutes=estimates['setup'])
        ceiling = instant(authoritative['end'])-timedelta(minutes=estimates['finish'])
        prior = None
        for value in night['visits']:
            row = eligible.get(value.get('objective'))
            required(row is not None, 'A planned objective is no longer eligible.')
            start, end = (instant(value[k]) for k in ('start_utc','end_utc'))
            seconds = (end-start).total_seconds()
            required(floor<=start<end<=ceiling and 60<=seconds<=43200 and seconds % 60==0,
                     'A planned visit crosses the night reserve or the supported visit duration.')
            required(any(instant(a)<=start and end<=instant(b) for a,b in row['intervals'])
                     and not any(state=='unfavourable' and start<instant(b) and instant(a)<end
                                 for a,b,state in row['weather_intervals']),
                     'A planned visit crosses an obstruction, darkness or forecast limit.')
            identity = dict(target=row['target'],centre=row['centre'],project=row.get('project'),goal=row.get('goal'),
                            objective_version=row.get('version'),objective_generation=row.get('generation'),
                            composition_revision=row.get('revision'),composition_digest=row.get('composition_digest'),
                            panel=row.get('panel'),filter=row['filter'],seconds=row['seconds'])
            required(all(identity[k]==value.get(k) for k in identity), 'The pinned field, objective or capture settings changed.')
            capture = settings(row,autofocus)
            if kind=='physical':
                from .acquisition import FIELD_SECONDS
                required(capture['seconds'] in FIELD_SECONDS,
                         'This physical camera path supports 10 s programme subexposures. Review the objective.')
                required(row['clearance']!='unknown',
                         'This visit needs a reviewed skyline or confirmed Clear Horizon visibility.')
            if prior:
                target_changed = prior['target']!=row['target']
                filter_changed = prior['capture']['filter']!=capture['filter']
                # A reviewed proposal still reserves time for unresolved settings.
                # MAGIC reassessment already uses the authorized capture defaults.
                if observed is None and prior['objective']!=row['id']:
                    filter_changed |= prior['filter'] is None or row['filter'] is None
                gap = timedelta(minutes=estimates['target']*target_changed+estimates['filter']*filter_changed)
                required(start>=instant(prior['end'])+gap, 'The programme lacks its estimated transition time.')
            elif continuation:
                gap = timedelta(minutes=(estimates['target']*(continuation['target']!=row['target'])
                                         +estimates['filter']*(continuation['filter']!=capture['filter'])))
                required(start>=floor+gap, 'The programme lacks its estimated first transition time.')
            previous = used.get(row['id'], 0)
            if kind=='physical':
                from .acquisition_budget import integration_capacity, wall_budget
                sub = capture['seconds']
                deferred = row['seconds'] is None
                available = ((row['remaining']-previous)//sub)*sub
                amount = min(available, integration_capacity(seconds, sub, deferred=deferred))
                required(amount>0 and seconds<=wall_budget(available, sub, deferred=deferred),
                         'The reviewed physical visit does not fit the remaining objective at the estimated cadence.')
                identity['integration_budget_seconds'] = amount
            else:
                amount = seconds
            used[row['id']] = previous+amount
            required(used[row['id']]<=row['remaining'], 'The reviewed allocations exceed the authoritative remaining goal.')
            identity.update(id=str(uuid4()), objective=row['id'], name=row['name'], night=key, start=start.isoformat(),
                            end=end.isoformat(), capture=capture, requested_seconds=row['remaining'],
                            project_accepted=row.get('accepted'), budget_seconds=int(seconds),
                            clearance=row['clearance'], weather=row['weather_reasons'])
            visits.append(identity)
            prior=identity
    required((bool(visits) or allow_empty) and len(visits)<=96 and all(instant(a['end'])<=instant(b['start']) for a,b in zip(visits,visits[1:])),
             'The programme needs ordered, non-overlapping visits.')
    return dict(site=state[0]['name'], site_binding=basis['site'], selection=request['selection'], estimates=estimates,
                policy=request['policy'], limits=request['limits'], mode=basis['mode'], survey=basis['survey'],
                simulation_revision=basis['simulator_revision'], assessment_revision=exported['assessment_revision'],
                forecasts=basis['weather'], visits=visits, request=request, basis=basis,
                nights=sorted(night_keys), autofocus=autofocus)

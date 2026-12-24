# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reassess authorised remaining work with WISH and Night Choreographer's SMART."""
from types import SimpleNamespace

from . import wish
from .environment import instant
from .magic_programme import DEFAULT_FILTER, checked_programme
from .observing import resolve_window
from .smart_runner import allocate


def reassess(magic, run):
    from .personal_targets import LocalLibrary
    from .server import CALCULATIONS, wish_geometry

    old = run['programme']
    request = old['request']
    handler = SimpleNamespace(settings=lambda:magic.settings, library=lambda:LocalLibrary(magic.settings.directory),
                              server=SimpleNamespace(environment=magic.environment,telescopes=magic.observe.telescope))
    initial = run.get('approved_basis', old['basis'])

    def validate_scope(basis):
        if run['kind']=='physical' and basis.get('withdrawn', {})!=initial.get('withdrawn', {}):
            raise wish.Changed('Physical project evidence changed. Review the receipts and authorize a new programme.')
        if any(basis[key]!=initial[key] for key in ('site', 'mode', 'fields')):
            raise wish.Changed('Site, observatory mode or pinned field changed. Fresh programme authorization is required.')
        if ({key:row[:1]+row[2:] for key,row in basis['projects'].items()}
                != {key:row[:1]+row[2:] for key,row in initial['projects'].items()}):
            raise wish.Changed('A project objective or composition revision changed. Authorize the new objective before continuing.')

    if not CALCULATIONS.acquire(timeout=3):
        raise RuntimeError('Astronomy calculations are busy. Assess the remaining nights in Night Choreographer.')
    try:
        state = wish.inputs(handler, request)
        basis = state[-1]
        validate_scope(basis)
        physical = run['kind']=='physical'
        if physical and basis['weather'][1]!='available':
            raise wish.Changed('A fresh physical site forecast is unavailable. Review conditions before resuming.')
        credit = {}
        for record in run['records']:
            key = record.get('objective')
            credit[key] = credit.get(key, 0) + record.get('accepted_seconds', 0)
        for row in state[3]:
            if not row.get('problem') and not row.get('project'):
                row['remaining'] = max(0,row['remaining'] - credit.get(row['id'], 0))
                if row['remaining'] < ((row['seconds'] or 10) if physical else 60):
                    row['problem'] = 'goal_complete'
        assessed = wish.now()
        observed = state[-2] or assessed
        # Do not replay an earlier Holodeck clock span across a time reset.
        if run.get('last_execution') and observed < instant(run['last_execution']):
            raise wish.Changed('The observing clock moved behind the last acquisition. Review and authorize a new run.')
        nights = wish.assessment(request,state,wish_geometry,resolve_window,assessed)
        selected = [i for i, night in enumerate(nights) if night['window']['date'] in old['nights']]
        prepared = magic.prepared_visit(run)
        if prepared:
            night = next((nights[i] for i in selected if nights[i]['window']['date']==prepared['night']), None)
            if not night or not instant(night['start'])<=observed<instant(night['end']):
                prepared = None
        unproductive = {(entry.get('night'),entry['objective']) for entry in run['records']
                        if entry['outcome']=='no accepted exposures'}
        for night in nights:
            for row in night['rows']:
                if not row['problem'] and (night['window']['date'],row['id']) in unproductive:
                    row['problem']='acquisition_needs_review'
                if physical and not row['problem'] and row['clearance']=='unknown':
                    row['problem']='obstruction_limits'
        token = wish.token(request,basis,assessed)
        export = allocate(dict(nights=nights, observing_at=observed.isoformat(), revision=token,
                               site=state[0]['name'], mode=basis['mode']['mode'],timezone=state[0]['timezone'],
                               basis=basis, survey_revision=basis['survey'], forecast_revision=basis['weather'][0],
                               forecast_state=basis['weather'][1]), selected, old['estimates'], prepared, DEFAULT_FILTER)
        planned = checked_programme(request,export,state,nights,run['kind'],old['autofocus'],
                                    allow_empty=True,observed=observed,prepared=prepared)
        if wish.inputs(handler,request)[-1]!=basis:
            raise wish.Changed('Observing inputs changed during SMART reassessment. Review the latest programme.')
        if physical:
            planned.update(profile=old['profile'],instrument=old['instrument'])
        requested = {row['id']:row.get('minutes',0)*60 for row in request['wishes']}
        for visit in planned['visits']:
            if not visit['project']:
                visit['requested_seconds'] = requested[visit['objective']]
        return planned
    finally:
        CALCULATIONS.release()

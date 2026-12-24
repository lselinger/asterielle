# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only assessment of photographic intentions using qualified planner inputs."""
from datetime import date, datetime, timedelta, timezone
import json
import sqlite3

from .compositions import Conflict
from .device_registry import _unique
from .environment import Environment, instant, numeric, planning_limits, site_binding
from .observatory_context import ObservatoryContext, SIMULATOR_SITES
from .projects import digest, identifier as visit_identifier, integer, require, uuid
from .projects_http import service as project_service
from .settings import Conflict as SettingsConflict
from .survey_store import SurveyStore

ROUTE = '/api/wish/v1'
MAX_WISHES = 12
MAX_NIGHTS = 3
AGE = timedelta(minutes=10)
SECTORS = frozenset(('N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'))


class Changed(ValueError):
    pass


def now():
    return datetime.now(timezone.utc)


def exact(value, fields):
    require(type(value) is dict and set(value) == set(fields.split()), 'Invalid WISH request.')


def identifier(value):
    require(isinstance(value, str) and 1 <= len(value) <= 100, 'Choose a saved objective or target.')
    return value


def configure(value):
    exact(value, 'site selection horizon minimum_altitude sectors limits policy moon window nights wishes')
    site = value['site']
    require(type(site) is list and len(site) == 5, 'Choose a configured observing site.')
    identifier(site[0])
    require(value['selection'] in ('default', 'configured', 'holodeck'), 'Choose a configured site or Holodeck.')
    altitude, sectors = value['minimum_altitude'], value['sectors']
    require(numeric(altitude, 0, 90) and type(sectors) is list and
            1 <= len(sectors) <= 8 and all(isinstance(row, str) and row in SECTORS for row in sectors)
            and len(set(sectors)) == len(sectors), 'Set a minimum altitude and selected compass directions.')
    planning_limits(value['limits'])
    require(value['policy'] in ('advisory', 'strict') and type(value['moon']) is bool, 'Choose planning preferences.')
    integer(value['nights'], 1, MAX_NIGHTS)
    window = value['window']
    exact(window, 'date time end_time end_next_day')
    require(isinstance(window['date'], str), 'Set the first observing date.')
    start = date.fromisoformat(window['date'])
    require(start.isoformat() == window['date'], 'Use an ISO observing date.')
    rows = value['wishes']
    require(type(rows) is list and 1 <= len(rows) <= MAX_WISHES, 'Choose 1–12 active intentions.')
    seen = set()
    for row in rows:
        require(type(row) is dict, 'Invalid photographic intention.')
        project = row.get('kind') == 'project'
        exact(row, 'id kind priority project goal' if project else 'id kind priority target minutes filter seconds')
        require(row['kind'] in ('target', 'composition', 'project'), 'Choose a target, saved framing or project.')
        visit_identifier(row['id'])
        integer(row['priority'], 1, 3)
        if project:
            uuid(row['project'])
            uuid(row['goal'])
            key = (row['project'], row['goal'])
        else:
            identifier(row['target'])
            integer(row['minutes'], 1, 720)
            require(row['filter'] in (None, 'ircut', 'lp') and
                    (row['seconds'] is None or type(row['seconds']) is int and row['seconds'] in (10,20,30,60)),
                    'Choose a supported planning filter and exposure.')
            key = (row['target'], row['filter'])
        require(key not in seen, 'This objective already appears in WISH for that filter.')
        seen.add(key)
    require(len({row['id'] for row in rows}) == len(rows), 'Repeated WISH identity.')
    return start


def site_state(handler, request):
    settings = handler.settings()
    mode = ObservatoryContext.read_saved(settings.directory)
    selected = request['site'][0]
    if request['selection'] == 'holodeck':
        key = selected.removeprefix('holodeck-')
        if mode['mode'] != 'simulator' or key not in SIMULATOR_SITES or selected != 'holodeck-' + key:
            raise Changed('The observatory mode or Holodeck site changed. Reassess WISH.')
        site = dict(SIMULATOR_SITES[key], id=selected, elevation_m=0, simulation_site=key)
    else:
        config, _ = settings.read()
        site = next((row for row in config['sites'] if row['id'] == selected), None)
        if (mode['mode'] != 'live' or not site or
                request['selection'] == 'default' and config['active_site_id'] != selected):
            raise Changed('The observing site or mode changed. Review Site & skyline and reassess WISH.')
    if request['site'] != site_binding(site):
        raise Changed('The saved observing site changed. Reopen Mission Control and reassess WISH.')
    return settings.directory, site, mode


def resolve_objectives(wishes, projects, library, mode):
    """Only Projects supplies integration credit or remaining project seconds."""
    records = {}
    objectives = []
    versions, withdrawn = {}, {}
    for wish in wishes:
        row = dict(id=wish['id'], kind=wish['kind'], priority=wish['priority'], problem=None)
        if wish['kind'] == 'project':
            project_id = wish['project']
            if project_id not in records:
                try:
                    records[project_id] = projects.detail(project_id)
                except ValueError as error:
                    if str(error) != 'Project unavailable in this profile.':
                        raise
                    records[project_id] = None
            record = records[project_id]
            row.update(project=project_id, goal=wish['goal'])
            if record:
                versions[project_id] = [record[k] for k in ('version', 'generation', 'digest', 'archived', 'mode')]
                if record['mode']=='physical':
                    withdrawn[project_id] = record['withdrawn_receipts']
            goal = next((goal for goal in (record or {}).get('goals', []) if goal['id'] == wish['goal']), None)
            row.update(name=(record or {}).get('name', 'Unavailable project objective'))
            if not goal:
                row['problem'] = 'objective_changed'
            else:
                row.update(target=goal['field'], minutes=goal['requested']/60, remaining=goal['remaining'],
                           accepted=goal['simulated'] if record['mode'] == 'simulator' else goal['physical'],
                           filter=goal['filter'], seconds=goal['seconds'], version=record['version'],
                           generation=record['generation'], panel=goal['panel'], mode=record['mode'],
                           revision=record['number'], composition=record['composition_name'])
                if record['mode']=='physical':
                    row.update(nominal=goal.get('nominal', goal['physical']),
                               nominal_remaining=goal.get('nominal_remaining', goal['remaining']))
                if record['archived']:
                    row['problem'] = 'project_archived'
                elif record['mode'] != mode:
                    row['problem'] = 'mode_mismatch'
                elif not row['remaining']:
                    row['problem'] = 'goal_complete'
        else:
            row.update(target=wish['target'], name=wish['target'], minutes=wish['minutes'],
                       remaining=wish['minutes']*60, accepted=None, filter=wish['filter'], seconds=wish['seconds'])
        objectives.append(row)
    ids = list(dict.fromkeys(row['target'] for row in objectives if 'target' in row))
    targets = {target['id']:target for target in library.lookup(ids)} if ids else {}
    for row in objectives:
        target = targets.get(row.get('target'))
        field = bool(target and target['id'].startswith('FIELD:'))
        if not row['problem'] and (not target or field != (row['kind'] in ('project', 'composition'))
                                  or row.get('target', '').startswith('previous:')):
            row['problem'] = 'field_unavailable'
        if target:
            row.update(centre=[target.get(k) for k in ('id','ra_hours','dec_degrees','frame')],
                       composition_digest=target.get('composition_digest'))
        if target and row['kind'] != 'project':
            row.update(name=target['name'], panel=target.get('panel_number'),
                       revision=target.get('composition_revision'), composition=target.get('mosaic_name'))
    fields = {key:[row.get(k) for k in ('id','ra_hours','dec_degrees','frame','composition_revision',
                                       'coordinate_quality','identification_status','composition_digest')] for key,row in targets.items()}
    return objectives, targets, dict(projects=versions, fields=fields, withdrawn=withdrawn)


def inputs(handler, request, *, refresh_pending=False):
    directory, site, mode = site_state(handler, request)
    survey = SurveyStore(directory)
    revision = survey.snapshot()['revision']
    skyline = request['horizon']
    simulated = site.get('simulation_site')
    if simulated:
        skyline = {'simulation_site': simulated}
    else:
        from .clear_horizon import is_survey
        require(not is_survey(skyline) and (skyline is None or type(skyline) is dict and 'simulation_site' not in skyline),
                'Use the authoritative survey and existing manual skyline.')
    horizon = survey.horizon(revision, dict(site_id=site['id'], mode=mode['mode']), skyline)
    if simulated:
        outlook = dict(revision=None, forecast_state='unavailable', slots=[], source=None, expires_at=None)
    else:
        provider = getattr(handler.server, 'environment', None) or Environment()
        outlook = provider.outlook(site, request['limits'])
    clock = None
    if simulated:
        telescope = getattr(handler.server, 'telescopes', None)
        context = telescope.operating_context() if telescope else {}
        clock = context.get('simulator_telemetry') if context.get('mode') == 'simulator' else None
        if not clock:
            raise Changed('The Holodeck clock is unavailable. Open Mission Control and review the mode again.')
    project_mode = 'simulator' if simulated else 'physical'
    projects = project_service(handler)
    if refresh_pending and project_mode=='physical':
        for key in dict.fromkeys(w['project'] for w in request['wishes'] if w['kind']=='project'):
            projects.recover_pending_physical(key)
    objectives, targets, revisions = resolve_objectives(request['wishes'], projects, handler.library(), project_mode)
    basis = dict(site=site_binding(site), site_name=site['name'], mode=mode, survey=revision,
                 weather=[outlook['revision'], outlook['forecast_state']],
                 simulator_revision=clock['scenario_revision'] if clock else None, **revisions)
    return site, horizon, outlook, objectives, targets, (instant(clock['simulated_at']) if clock else None), basis


def intersect(a, b):
    """Intersect UTC boundaries supplied by the two existing services."""
    return [(max(s,t), min(e,u)) for s,e in a for t,u in b if max(s,t) < min(e,u)]


def joined(rows):
    result = []
    for start, end in sorted(rows):
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], end))
        else:
            result.append((start,end))
    return result


def elapsed(rows):
    return sum((end-start).total_seconds() for start,end in rows)


def opportunity(row, objective, start, end, darkness, forecast, strict, moon):
    if objective['problem']:
        return dict(problem=objective['problem'], intervals=[])
    if not row or row['status'] != 'calculated':
        return dict(problem=(row or {}).get('status','field_unavailable'), intervals=[])
    if end <= start:
        return dict(problem='night_elapsed', intervals=[])
    span = [(start,end)]
    def boundaries(rows):
        return [(instant(interval['start']['utc']),instant(interval['end']['utc'])) for interval in rows]
    view = row['opportunity']
    dark = joined(intersect(boundaries(darkness or []), span))
    dark_visible = joined(intersect(boundaries(row['intervals']), dark))
    geometric = joined(intersect(boundaries(view['intervals']), dark_visible))
    obstruction = (row.get('obstruction') or {}).get('intervals', [])
    blocked = elapsed(joined(intersect(boundaries([i for i in obstruction if i['state']=='obstructed']), dark_visible)))
    unknown = elapsed(joined(intersect(boundaries([i for i in obstruction if i['state']=='unknown']), dark_visible)))
    parts = {}
    reasons = set()
    weather_intervals = []
    for slot in forecast['slots']:
        overlap = intersect(geometric, [(instant(slot['start']),instant(slot['end']))])
        if overlap:
            parts.setdefault(slot['state'], []).extend(overlap)
            reasons.update(slot['reasons'])
            weather_intervals.extend([a.isoformat(),b.isoformat(),slot['state']] for a,b in overlap)
    favourable = joined(parts.get('favourable', []))
    weather_seconds = elapsed(favourable)
    geometry_seconds = elapsed(geometric)
    adverse = elapsed(parts.get('unfavourable', []))
    uncertain = max(0, geometry_seconds - weather_seconds - adverse)
    intervals = favourable if strict else geometric
    longest = max(((b-a).total_seconds() for a,b in intervals), default=0)
    if not dark:
        problem = 'no_astronomical_darkness'
    elif not dark_visible:
        problem = 'below_altitude_or_direction'
    elif not geometric:
        problem = 'obstruction_limits'
    elif longest < 60:
        problem = ('no_favourable_forecast' if strict and not favourable else 'below_one_minute')
    else:
        problem = None
    confirmed = view['clearance'] != 'unknown'
    # Compare sampled lunar geometry only during candidate intervals. No sky brightness model.
    sample_window = favourable or intervals
    samples = [sample for sample in row['samples']
               if any(a <= instant(sample['utc']) <= b for a,b in sample_window)]
    above = [sample for sample in samples if sample['moon_altitude_degrees'] > 0]
    nearest = min((sample['moon_separation_degrees'] for sample in above), default=None)
    if above and moon:
        lunar = max(s['moon_illumination_fraction'] * (180 - s['moon_separation_degrees']) / 180 for s in above)
    else:
        lunar = 0 if samples else None
    return dict(problem=problem, intervals=[[a.isoformat(),b.isoformat()] for a,b in intervals],
                clearance=view['clearance'], confirmed_clearance=confirmed,
                geometry_seconds=round(geometry_seconds), blocked_seconds=round(blocked), unknown_clearance_seconds=round(unknown),
                favourable_seconds=round(weather_seconds),
                adverse_seconds=round(adverse), uncertain_seconds=round(uncertain),
                longest_seconds=int(longest), favourable_longest_seconds=int(max(
                    ((b-a).total_seconds() for a,b in favourable), default=0)),
                suggested_minutes=min(720, int(longest//60), int(objective['remaining']//60) or 1),
                peak_altitude=max((s['altitude_degrees'] for s in samples), default=None),
                moon_separation=nearest, moon_samples=len(samples), lunar_preference=lunar,
                weather_intervals=weather_intervals, weather_reasons=sorted(reasons))


def rank(nights, objectives, moon):
    """Priority first, then scarcity of a comparable later opportunity."""
    def weather_rank(row):
        if row['favourable_longest_seconds'] >= 60:
            return 0
        if row['uncertain_seconds'] >= 60:
            return 1
        return 2

    def quality(row):
        return (weather_rank(row), not row['confirmed_clearance'],
                -min(row['remaining'],row['favourable_longest_seconds'] or row['longest_seconds']),
                (row['lunar_preference'] if row['lunar_preference'] is not None else 2) if moon else 0,
                -(row['peak_altitude'] if row['peak_altitude'] is not None else -1))

    # Weather and verified clearance drive the recommended night before fit and ties.
    by_id = {row['id']:[] for row in objectives}
    for index, night in enumerate(nights):
        for row in night['rows']:
            if not row['problem']:
                by_id[row['id']].append((index, row))
    for opportunities in by_id.values():
        if opportunities:
            best = min(opportunities, key=lambda item:(quality(item[1]), item[0]))[0]
            for index, row in opportunities:
                row['recommended_night'] = index == best
                row['best_night'] = nights[best]['window']['date']
                row['later_nights'] = sum(i > index and quality(other)[:2] <= quality(row)[:2] and
                    other['suggested_minutes'] >= row['suggested_minutes'] for i,other in opportunities)
    for night in nights:
        night['rows'].sort(key=lambda row:(bool(row['problem']), -row['priority'],
            0 if row['problem'] else row['later_nights'], () if row['problem'] else quality(row),
            row['name'].casefold(), row['id']))


def assessment(request, state, calculate, resolve_window, assessed):
    site, horizon, weather, objectives, targets, simulated, _ = state
    observed = simulated or assessed
    coordinates = {key:site[key] for key in ('latitude','longitude','timezone','elevation_m')}
    first = date.fromisoformat(request['window']['date'])
    nights = []
    active = list(dict.fromkeys(row['target'] for row in objectives if not row['problem']))
    for offset in range(request['nights']):
        window = dict(request['window'], date=(first+timedelta(days=offset)).isoformat())
        resolved = resolve_window(coordinates,window)
        start,end = (instant(resolved[key]['utc']) for key in ('start','end'))
        require(end - start <= timedelta(hours=24), 'Choose an evening window no longer than 24 elapsed hours.')
        session = dict(resolved['session'], minimum_altitude=request['minimum_altitude'], sectors=request['sectors'])
        geometry = calculate(coordinates, session, [targets[key] for key in active], horizon) if active and end > observed else {}
        data = {row['id']:row for row in geometry.get('targets', [])}
        rows = []
        for objective in objectives:
            details = (dict(problem='night_elapsed', intervals=[]) if end <= observed else
                opportunity(data.get(objective.get('target')), objective, max(start,observed), end, geometry.get('astronomical_darkness'), weather,
                            request['policy']=='strict', request['moon']))
            rows.append(objective | details)
        nights.append(dict(window=window, start=start.isoformat(), end=end.isoformat(), rows=rows))
    rank(nights,objectives,request['moon'])
    return nights


def token(request, basis, assessed):
    return digest([1, request, basis, assessed.isoformat()])  # Local revision comparison only.


def post(handler, calculations, calculate):
    if not handler.post_authorized():
        handler.reject_operation_csrf('Sign in to review WISH.')
        return
    acquired = False
    try:
        size = int(handler.headers.get('Content-Length','0'))
        require(handler.headers.get('Content-Type') == 'application/json' and
                not handler.headers.get('Transfer-Encoding') and 0 < size <= 32768, 'A bounded JSON WISH request is required.')
        body = json.loads(handler.rfile.read(size), object_pairs_hook=_unique)
        action = body.get('action') if type(body) is dict else None
        require(action in ('assess','verify'), 'Choose a WISH assessment action.')
        exact(body, 'action request' if action == 'assess' else 'action request revision assessed_at valid_before')
        request = body['request']
        configure(request)
        state = inputs(handler, request, refresh_pending=action=='assess')
        basis = state[-1]
        if action == 'verify':
            stamp = instant(body['assessed_at'])
            current = now()
            deadline = instant(body['valid_before'])
            if deadline-(state[-2] or current) < timedelta(minutes=1):
                raise Changed('A selected opportunity is ending. Assess the nights again.')
            if not timedelta(0) <= current - stamp < AGE or body['revision'] != token(request,basis,stamp):
                raise Changed('An objective, site, survey or forecast changed, or this review expired. Assess the nights again.')
            handler.reply(200,dict(revision=body['revision'], physical_control=False))
            return
        acquired = calculations.acquire(blocking=False)
        if not acquired:
            handler.reply(503, {'error':'Astronomy calculations are busy. Choose Assess nights again shortly.'})
            return
        assessed = now()
        from .observing import resolve_window
        nights = assessment(request,state,calculate,resolve_window,assessed)
        if inputs(handler,request)[-1] != basis:
            raise Changed('Inputs changed during assessment. Assess the nights again.')
        handler.reply(200, dict(nights=nights, site=state[0]['name'], timezone=state[0]['timezone'],
                                forecast_state=state[2]['forecast_state'], forecast_source=state[2]['source'],
                                mode=basis['mode']['mode'],
                                forecast_revision=state[2]['revision'], survey_revision=basis['survey'],
                                revision=token(request,basis,assessed), assessed_at=assessed.isoformat(),
                                observing_at=(state[-2] or assessed).isoformat(), basis=basis,
                                expires_at=(assessed+AGE).isoformat(), physical_control=False))
    except (Changed, Conflict, SettingsConflict) as error:
        handler.reply(409, {'error':str(error)})
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError) as error:
        handler.reply(400, {'error':str(error)[:240]})
    except (OSError, sqlite3.Error, ImportError):
        handler.reply(503, {'error':'WISH inputs are unavailable. Your intentions and plans remain saved.'})
    finally:
        if acquired:
            calculations.release()

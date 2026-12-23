# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Managed execution over existing Observe acquisition and instrument ownership."""
from copy import deepcopy
from math import ceil
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import json
import logging
import sqlite3
from threading import Event, Lock, RLock, Thread
from time import monotonic
from uuid import uuid4

from . import wish
from .environment import instant, site_binding
from .evidence_revision import EvidenceRevision
from .magic_state import Journal
from .recorded_sky import open_registered
from .survey_store import SurveyStore

LOG = logging.getLogger(__name__)
ACTIVE = {'waiting','connecting','running','reassessing','pausing','stopping','stowing'}
TERMINAL = {'completed','stopped','held','paused','interrupted'}
ERRORS = (ValueError, OSError, RuntimeError, sqlite3.Error)


def clock():
    return datetime.now(timezone.utc)


def programme_timezone(programme):
    site = programme.get('site_binding') or []
    return site[3] if len(site) >= 4 and isinstance(site[3], str) else 'UTC'


def attended_review(run, now):
    """Project wall-clock review windows without changing execution state."""
    if run['kind'] != 'attended' or run['state'] not in ACTIVE | {'paused'}:
        return None
    programme = run['programme']
    visits = programme.get('visits', [])
    elapsed = next((index for index, row in enumerate(visits) if instant(row['end']) > now), len(visits))

    def window(index):
        if index >= len(visits):
            return None
        return {key: visits[index].get(key) for key in ('name', 'target', 'panel', 'start', 'end')}

    current = elapsed < len(visits) and instant(visits[elapsed]['start']) <= now
    return dict(current=window(elapsed) if current else None,
                next=window(elapsed + int(current)), elapsed=elapsed,
                timezone=programme_timezone(programme))


def attended_status(run, review):
    if review['current']:
        reason = 'Review the current visit in attended Observe.'
    elif review['next']:
        reason = 'Waiting for the next attended review window.'
    else:
        reason = 'All attended review windows elapsed.'
    revision = run.get('forecast_revision')
    if revision is not None:
        if revision != run['programme']['forecasts'][0]:
            reason += ' Forecast updated. Reassess the programme before acting.'
        else:
            reason += ' Forecast checked. Verify physical conditions in Observe.'
    return reason


def review_reason(run, review):
    reason = run['reason']
    if run['kind'] != 'attended':
        return reason
    if review and run['state'] == 'waiting' and not run.get('intent'):
        return attended_status(run, review)
    # Before the review lifecycle was separated, these generic terminal
    # reasons could be journaled for reviews that never held equipment.
    if reason in ('Reviewed activity finished and equipment released.',
                  'Stopped. Authorization revoked and equipment released.'):
        return 'Attended review ended. Check Observe for equipment status.'
    return reason


class EnvironmentChanged(wish.Changed):
    pass


class Magic:
    def __init__(self, directory, observe, projects, settings, environment, *, background=True):
        self.journal = Journal(directory)
        self.observe = observe
        self.projects = projects
        self.settings = settings
        self.environment = environment
        self.lock = RLock()
        # The Observe worker can commit a first write against the same published
        # run without taking the coordinator lock or holding a lock across I/O.
        self.pointing_publication = Lock()
        self.publishing = False
        self.signal = Event()
        self.owner = object()
        self.lease = False
        self.gate_error = None
        self.closing = False
        self.force_exit = False
        self.thread = None
        self.background = background
        self.next_forecast = 0
        self.state = self.journal.load()
        run = self.run
        if run and run['state'] in ACTIVE:
            if run['kind'] == 'attended':
                if run['intent']:
                    self.finish_attended_review(run['intent'])
                else:
                    self.update(state='interrupted', intent=None, cleanup=None,
                                reason='Attended review was interrupted. Resume to check the remaining windows.')
            else:
                self.reconcile(run)
                self.update(state='interrupted', intent=None, cleanup=None,
                            reason='Previous execution was interrupted. Its visit was reconciled and will not be repeated. Review before resuming.')

        if self.run and self.run['state'] in ('interrupted', 'paused'):
            self.guard_physical_evidence()

    @property
    def run(self):
        return self.state['current']

    def persist(self, data):
        with self.pointing_publication:
            self.publishing = True
        # A failed save leaves pointing closed until a successful publication.
        self.journal.save_state(data)
        with self.pointing_publication:
            self.state = data
            self.publishing = False

    def update(self, **changes):
        self.persist({**self.state, 'current':{**self.run, **changes, 'updated':clock().isoformat()}})

    def small_observe(self):
        with self.observe.lock:
            state = self.observe.state
            return ({k:deepcopy(state.get(k)) for k in ('id','source','phase','status','error','stats','stack_revision')},
                    bool(self.observe.worker and self.observe.worker.is_alive()))

    def snapshot(self):
        with self.lock:
            run = deepcopy(self.run)
            progress, busy = self.small_observe() if self.lease else ({}, False)
            sites = self.settings.read()[0]['sites']
            sharing = [dict(id=site['id'],name=site['name'],
                            enabled=self.state['weather'].get(site['id'])==site_binding(site)) for site in sites]
            fault = self.gate_error
            physical_control = bool(self.lease and run and run['kind']=='physical')
        if run:
            if run['kind']=='physical' and run['records']:
                # Project credit can change after any visit. Project the
                # ledger onto the copy without delaying equipment control or
                # changing the journal and the Resume authorization check.
                warning, run['records'] = self.physical_evidence_fault(run, for_display=True)
                if warning and warning != run['reason']:
                    run['credit_warning'] = warning
            rows = run['programme'].get('visits', [])
            run['next_visit'] = rows[run['cursor']] if run['cursor']<len(rows) else None
            run['total'] = len(rows) or 1
            run['timezone'] = programme_timezone(run['programme'])
            review = run['attended_review'] = attended_review(run, clock())
            run['reason'] = review_reason(run, review)
            run.pop('request_key',None)
            run.pop('signature',None)
            run.pop('binding_plan',None)
            run['programme'] = {k:v for k,v in run['programme'].items()
                                if k in ('site','dataset','assessment_revision','visits','estimates','source')}
        from .smart_runner import runtime
        return dict(run=run, observe=progress, observing_busy=busy, weather_permissions=sharing,
                    smart_reassessment=bool(runtime()),fault=fault,physical_control=physical_control)

    def permission(self, site_id, enabled):
        with self.lock:
            if type(enabled) is not bool:
                raise ValueError('Choose whether to allow automatic forecasts for this site.')
            site = next((s for s in self.settings.read()[0]['sites'] if s['id']==site_id),None)
            if not site:
                raise ValueError('Choose a configured observing site.')
            grants = dict(self.state['weather'])
            if enabled:
                if site_id not in grants and len(grants)>=32:
                    raise ValueError('Revoke an existing forecast permission first.')
                grants[site_id] = site_binding(site)
            else:
                grants.pop(site_id,None)
            self.persist({**self.state,'weather':grants})
            self.next_forecast = 0
            self.signal.set()
        return self.snapshot()

    def start(self, key, signature, kind, programme, adapt):
        self._start(key, signature, kind, programme, adapt)
        return self.snapshot()

    def _start(self, key, signature, kind, programme, adapt):
        with self.lock:
            if self.run and self.run['request_key']==key:
                if self.run['signature']!=signature:
                    raise wish.Changed('This authorization has a different recorded request.')
                return
            if self.lease or self.run and self.run['state'] not in {'completed','stopped','held'}:
                raise wish.Changed('Stop the existing MAGIC run before starting a different one.')
            if self.closing or self.gate_error:
                raise wish.Changed('MAGIC needs a fresh service and evidence review before starting.')
            run = dict(id=uuid4().hex, request_key=key, signature=signature, kind=kind, programme=programme,
                       adapt=adapt, authorization='active', state='waiting', cursor=0, records=[], current=None,
                       binding_plan=str(uuid4()), approved_basis=programme.get('basis'), intent=None,
                       cleanup=None, updated=clock().isoformat(),
                       reason='Waiting for the first reviewed visit.')
            if kind=='recorded':
                run['reason']='Preparing the selected Recorded Sky replay. Project credit is disabled.'
            if kind=='attended':
                run['reason']='Ready for attended Observe review. MAGIC will monitor this site without commanding equipment.'
            if kind=='physical':
                self.check_authority(run)
                reason, _ = self.physical_evidence_fault(run)
                if reason:
                    raise wish.Changed(reason)
            if self.adaptive(run):
                from .smart_runner import runtime
                if not runtime():
                    raise wish.Changed('Automatic reallocation is unavailable on this host. Review a fixed programme.')
            try:
                if kind!='attended':
                    self.observe.claim_magic(self.owner,simulator=kind=='holodeck')
                    self.lease = True
                self.persist({**self.state,'current':run})
            except ERRORS:
                self.release()
                raise
            self.ensure_worker()

    def ensure_worker(self):
        self.signal.set()
        if self.background and (not self.thread or not self.thread.is_alive()):
            self.thread = Thread(target=self.loop,daemon=True,name='magic-coordinator')
            self.thread.start()

    def command(self, action, run_id):
        self._command(action, run_id)
        return self.snapshot()

    def _command(self, action, run_id):
        with self.lock:
            run = self.run
            if not run or run['id']!=run_id:
                raise wish.Changed('That MAGIC run is no longer current.')
            if action=='stop':
                if run['state'] in ('completed','stopped') or run.get('intent')=='held':
                    return
                try:
                    if run['kind'] == 'attended':
                        self.finish_attended_review('stopped')
                    elif run['state'] in TERMINAL:
                        self.update(state='stopped', authorization='revoked', intent=None,
                                    reason='Programme authorization revoked. Saved acquisition evidence retained.')
                    else:
                        self.update(state='stopping', authorization='revoked', intent='stopped',
                                    reason='Stopping and finalizing the current operation.')
                except ERRORS:
                    self.stop_without_journal()
                    raise
            elif action=='pause':
                if run['state']=='paused':
                    return
                if run['state'] not in ACTIVE or run['authorization']!='active' or run['intent']:
                    raise wish.Changed('This MAGIC run cannot be paused in its current state.')
                self.update(state='pausing', intent='paused',reason='Pausing and preserving completed exposures.')
            elif action=='resume':
                if run['state'] not in ('paused','interrupted') or run['authorization']!='active' or self.gate_error:
                    raise wish.Changed('A reviewed, paused or interrupted run is required for explicit resume.')
                if run['kind']=='physical' and run['state']=='interrupted':
                    raise wish.Changed('Verify the physical telescope in Observe, then review and authorize a new programme.')
                if self.guard_physical_evidence():
                    raise wish.Changed(self.run['reason'])
                reassess = self.adaptive(run)
                if run['kind']!='attended':
                    self.check_authority(run,environmental=not reassess)
                    self.observe.claim_magic(self.owner,simulator=run['kind']=='holodeck')
                    self.lease = True
                try:
                    self.update(state='waiting',intent=None,cleanup=None,
                                replan_reason='Reassessing after an authorized pause.' if reassess else None,
                                reason='Resumed. Checking remaining reviewed windows.')
                except ERRORS:
                    self.release()
                    raise
            else:
                raise ValueError('Choose Pause, Resume or Stop.')
            self.ensure_worker()

    def release(self):
        if self.lease:
            self.observe.release_magic(self.owner)
            self.lease = False

    def stop_without_journal(self):
        self.force_exit = True
        self.signal.set()
        self.gate_error = ('MAGIC could not save execution state. Check the current Observe session and its '
                           'retained evidence before restarting.')
        if self.lease:
            try:
                self.drive('stop')
            except ERRORS:
                pass

    def drive(self, action, session=None, physical_visit=None, **values):
        request = dict(action=action,**values)
        if physical_visit is None:
            return self.observe.action(request, owner=self.owner, session_id=session)
        return self.observe.action(request, owner=self.owner, session_id=session, physical_visit=physical_visit)

    def sim_report(self):
        context = self.observe.telescope.operating_context()
        if context['mode']!='simulator':
            raise wish.Changed('Holodeck is no longer the selected operating mode.')
        return context['simulator_telemetry']

    def prepared_visit(self, run):
        """Use the last reconciled visit and current owned equipment for planning only."""
        last = next((row for row in reversed(run['records']) if row.get('session')), None)
        if (not last or not last.get('night') or last['outcome'] not in
                ('completed', 'stopped', 'no accepted exposures') or run['cleanup']):
            return None
        physical = run['kind']=='physical'
        with self.observe.lock:
            adapter = self.observe.adapter
            state = self.observe.state
            if (not self.lease or self.observe.magic_owner is not self.owner or not adapter
                    or self.observe.worker and self.observe.worker.is_alive()
                    or state.get('id')!=last['session'] or state.get('phase')!='stopped' or state.get('error')
                    or state.get('source')!=('alpaca' if physical else 'simulator')):
                return None
            target = (state.get('observing_target') or {}).get('id')
            pose = dict(state.get('encoder_report') or {})
            band = state.get('verified_filter')
        if physical:
            from .project_history import normalize_band

            try:
                age = clock()-instant(pose.get('read_at'))
            except ValueError:
                return None
            # Use the same freshness window as the owned interface readbacks.
            if (adapter.key!=run['programme']['profile'] or not timedelta(0)<=age<timedelta(seconds=30)
                    or pose.get('atpark') is not False or adapter.arm_readback(pose)!='away'
                    or adapter.link_state(mount=True)!='verified' or adapter.link_state()!='verified'
                    or adapter.unsafe()):
                return None
            band = normalize_band(band or '')
        else:
            from .holodeck_observing import observing_filter_key

            report = self.sim_report()
            if (report.get('connected') is not True or report.get('arm')!='deployed'
                    or (report.get('encoder') or {}).get('slewing') is not False
                    or report.get('camera_state')!='Idle'):
                return None
            band = observing_filter_key(report.get('filter') or '')
        if not target or band not in ('ircut', 'lp'):
            return None
        return dict(night=last['night'], target=target, filter=band, group=last['objective'])

    def check_authority(self, run, *, environmental=True):
        if run['kind']=='recorded':
            if self.observe.telescope.operating_context()['mode']!='live':
                raise wish.Changed('Recorded Sky needs its existing real-library mode with the telescope disconnected.')
            return
        programme = run['programme']
        if environmental and SurveyStore(self.settings.directory).snapshot()['revision']!=programme['survey']:
            raise EnvironmentChanged('The obstruction survey changed. Reassess the programme in Night Choreographer.')
        context = self.observe.telescope._context.saved
        if any(context[k]!=programme['mode'][k] for k in ('mode','simulator_model','simulator_site')):
            raise wish.Changed('The observatory mode, instrument or site changed. Reassess the programme.')
        if run['kind']=='holodeck':
            report = self.sim_report()
            if environmental and report['scenario_revision']!=programme['simulation_revision']:
                raise EnvironmentChanged('The Holodeck scenario or clock changed. Reassess the programme.')
            if self.observe.telescope._context.virtual.mount_mode!='Alt/Az':
                raise wish.Changed('Review the Holodeck mount mode.')
        else:
            config = self.settings.read()[0]
            binding = programme['site_binding']
            site = next((s for s in config['sites'] if s['id']==binding[0]),None)
            if (not site or site_binding(site)!=binding
                    or ((programme['selection']=='default' or run['kind']=='physical')
                        and config['active_site_id']!=site['id'])):
                raise wish.Changed('The configured observing site changed. Reassess the programme.')
            if run['kind']=='physical':
                telescope = self.observe.telescope
                with telescope.lock:
                    if not self.physical_instrument_matches(programme):
                        raise wish.Changed('The physical telescope profile changed. Review Equipment.')
                weather = self.environment.cached(site)
                if environmental and [weather['revision'], weather['forecast_state']] != programme['forecasts']:
                    raise EnvironmentChanged('The site forecast changed or is no longer fresh. Reassess the programme.')

    def physical_instrument_matches(self, programme):
        """Compare the current in-memory equipment context under telescope.lock."""
        from .equipment_inspector import _identity
        from .projects import digest

        telescope = self.observe.telescope
        context = telescope._context.saved
        if any(context[key] != value for key, value in programme['mode'].items()):
            return False
        try:
            instrument = telescope._record(programme['profile'])
        except ValueError:
            return False
        return digest(_identity(instrument)) == programme['instrument']

    def physical_projects(self, run):
        basis = run.get('approved_basis') or {}
        return [key for key, row in basis.get('projects', {}).items() if row[4]=='physical']

    def physical_evidence_fault(self, run, *, for_display=False):
        records = run['records']
        if run['kind']!='physical':
            return None, records
        ambiguous = next((r for r in records if r['outcome'] in
                          ('interrupted', 'unverified physical evidence')), None)
        basis = run.get('approved_basis') or {}
        projects = self.physical_projects(run)
        reason = None
        if projects:
            wishes = {row['id']:(row['project'], row['goal'])
                      for row in run['programme']['request']['wishes'] if row['kind']=='project'}
            credited = {r['session']:(*wishes[r['objective']], r['accepted_seconds'])
                        for r in records if r.get('accepted_seconds') and r.get('objective') in wishes}
            try:
                withdrawn, receipts = self.projects.physical_evidence(projects, credited)
            except (OSError, ValueError, sqlite3.Error):
                if for_display:
                    records = [dict(row, accepted_seconds=None) if row.get('session') in credited else row
                               for row in records]
                return 'Physical project evidence could not be read. Review it before authorizing another programme.', records
            invalid = {session for session, identity in credited.items() if receipts.get(session)!=identity}
            if invalid:
                records = [dict(row, withdrawn_seconds=row['accepted_seconds'], accepted_seconds=0)
                           if row.get('session') in invalid else row for row in records]
            if invalid or withdrawn!=basis.get('withdrawn'):
                reason = 'Physical project evidence changed. Review the receipts and authorize a new programme.'
        if ambiguous and not reason:
            reason = ambiguous.get('reason') or 'Unconfirmed physical acquisition. Inspect retained session evidence.'
        return reason, records

    def physical_visit_admission(self, pending, binding_plan, start, end, exposure):
        """Read current project and environment evidence, then bind the dispatch to this run."""
        active = self.run

        def current():
            now = clock()
            return (not self.publishing and not self.closing and not self.force_exit
                    and self.run is active and start <= now and now + timedelta(seconds=exposure) <= end)

        if (not current() or not active or active['kind'] != 'physical'
                or active['state'] != 'running' or active['authorization'] != 'active'
                or active['intent'] or active['current'] != pending or active['binding_plan'] != binding_plan):
            return None
        sources = [self.settings.evidence_revision]
        if self.physical_projects(active):
            sources.append(self.projects.evidence_revision)
        snapshot = EvidenceRevision.snapshot(sources)
        if snapshot is None:
            return None
        try:
            self.check_authority(active)
        except (OSError, ValueError):
            return None
        reason, _ = self.physical_evidence_fault(active)
        if reason or not current():
            return None

        def admit(commit):
            # Callers hold telescope.lock through command commitment. Keep
            # the ownership, equipment and publication checks local here.
            if not self.physical_instrument_matches(active['programme']):
                return False

            def commit_current():
                if not current():
                    return False
                commit()
                return True

            programme = active['programme']
            # The nested locks order the first possible write against the
            # run, durable evidence publications and forecast cache. Check
            # time after acquiring these locks. The acknowledgement remains
            # outside them.
            with self.pointing_publication:
                return EvidenceRevision.admit(snapshot, lambda: self.environment.admit_forecast(
                    programme['site_binding'], programme['forecasts'], commit_current))

        return admit

    def physical_visit_allowed(self, pending, binding_plan, start, end, exposure):
        admission = self.physical_visit_admission(pending, binding_plan, start, end, exposure)
        if admission is None:
            return False
        with self.observe.telescope.lock:
            return admission(lambda: None)

    def guard_physical_evidence(self, error=None):
        if self.run['kind']!='physical':
            return False
        fault, records = self.physical_evidence_fault(self.run)
        if not (fault or error):
            return False
        reason = fault or error
        if self.lease:
            if (self.run['intent'], self.run['authorization'], self.run.get('detail'), self.run['records']) != (
                    'held', 'revoked', reason, records):
                self.update(intent='held', authorization='revoked', records=records, detail=reason, reason=reason)
        else:
            self.update(state='held', authorization='revoked', intent=None, records=records, reason=reason)
        return True

    def bind(self, run):
        if run.get('bound'):
            return
        groups = {}
        for row in run['programme']['visits']:
            if row['project'] is None:
                continue
            group = groups.setdefault(row['project'], dict(project=row['project'],version=row['objective_version'],
                                                            generation=row['objective_generation'], rows=[]))
            capture = {k:row['capture'][k] for k in ('filter','seconds')}
            visit = dict(id=row['id'], target_id=row['target'], duration_minutes=row['budget_seconds']//60,
                         notes='', assignment=None, capture=capture)
            if 'integration_budget_seconds' in row:
                visit.update(wall_budget=True,integration_goal_seconds=row['integration_budget_seconds'])
            group['rows'].append(dict(goal=row['goal'],visit=visit))
        if groups:
            self.projects.mutate('bind-programme',run.get('binding_request',run['id']),
                                 dict(plan=run['binding_plan'],mode='physical' if run['kind']=='physical' else 'simulator',
                                      groups=list(groups.values())))
        self.update(bound=True)

    def fresh_goal(self, visit):
        if visit['project'] is None:
            credited = sum(r.get('accepted_seconds',0) for r in self.run['records'] if r.get('objective')==visit['objective'])
            return max(0,visit['requested_seconds']-credited)
        project = self.projects.detail(visit['project'])
        goal = next((g for g in project['goals'] if g['id']==visit['goal']),None)
        if (project['version']!=visit['objective_version'] or project['archived'] or not goal or
                goal['centre']!=visit['centre'] or goal['seconds']!=visit['capture']['seconds']
                or goal['filter']!=visit['capture']['filter'] or project['digest']!=visit['composition_digest']):
            raise wish.Changed('A pinned project objective changed. Reassess before another visit.')
        expected = (visit['project_accepted'] or 0)+sum(r.get('accepted_seconds',0)
                       for r in self.run['records'] if r.get('objective')==visit['objective'])
        if not self.run['adapt'] and goal['physical' if self.run['kind']=='physical' else 'simulated']!=expected:
            raise wish.Changed('Project integration changed. Review the updated balance before proceeding.')
        return goal['remaining']

    def reconcile(self, run):
        active = run.get('current')
        if not active:
            return
        row = active.get('visit')
        physical = run['kind']=='physical'
        record = dict(session=active['session'], objective=row['objective'] if row else None,
                      name=row['name'] if row else run['programme']['dataset'],
                      outcome='interrupted', accepted=None, rejected=None, accepted_seconds=0, replay_seconds=0,
                      source='Live Observatory' if physical else 'Holodeck' if row else 'Recorded Sky',
                      visit=row['id'] if row else None, night=row.get('night') if row else None)
        try:
            base = self.observe.virtual_root/'recorded-sky' if row and not physical else self.observe.recorded_root
            folder=base/active['session']
            if folder.is_symlink():
                raise FileNotFoundError()
            with open_registered(folder/'session.json') as stream:
                limit = 262144 if physical else 65536
                data=stream.read(limit+1)
            if len(data)>limit:
                raise ValueError('Unbounded session report')
            report=json.loads(data)
            stats=report['stats']
            if (report['id']!=active['session'] or report['outcome'] not in ('completed','stopped','incomplete')
                    or type(stats['accepted']) is not int or stats['accepted']<0
                    or not physical and (type(stats['integration_seconds']) not in (int,float)
                                         or not 0<=stats['integration_seconds']<=86400)):
                raise ValueError('Unverified finalized receipt.')
            rejected = stats.get('rejected')
            counts = dict(accepted=stats['accepted'],
                          rejected=rejected if type(rejected) is int and rejected>=0 else None)
            if row:
                expected = dict(plan=run['binding_plan'], entry=row['id'], field=row['centre'],revision=None,
                                session=active['session'], mode='physical' if physical else 'simulator', filter=row['capture']['filter'],
                                seconds=row['capture']['seconds'])
                credit = stats['integration_seconds']
                if physical:
                    if report.get('source')=='alpaca' and report.get('plan_visit')==expected:
                        # The finalized image has its own frame counts and
                        # nominal exposure time, independent of project credit.
                        record.update(counts)
                        nominal = stats.get('nominal_integration_seconds')
                        if type(nominal) in (int,float) and 0<=nominal<=stats['accepted']*expected['seconds']:
                            record['nominal_image_seconds'] = nominal
                        if stats['accepted']==0:
                            self.update(records=[*run['records'],dict(record,outcome='no accepted exposures')],
                                        cursor=run['cursor']+1,current=None)
                            return
                    from .physical_visit import accepted_exposures
                    try:
                        if row['project'] and report.get('plan_visit')==expected:
                            # Index finalized evidence even when the original
                            # cannot establish measured timing. The decision
                            # below still requires a verified receipt.
                            self.projects.index(active['session'])
                        credit, evidence, exposures = accepted_exposures(folder, report, expected)
                        from .projects import digest
                        signature = digest([sha256(data).hexdigest(), evidence])
                        if not row['project']:
                            if not self.projects.claim_unlinked_physical(active['session'], signature, exposures):
                                record.update(outcome='unverified physical evidence',
                                              reason='Could not claim physical exposure samples and shutter intervals. Review the retained evidence.')
                                self.update(records=[*run['records'],record],cursor=run['cursor']+1,current=None)
                                return
                    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
                        record.update(outcome='unverified physical evidence',
                                      reason='Originals retained. Verified device timing, filter and field evidence are required for credit.')
                        self.update(records=[*run['records'],record],cursor=run['cursor']+1,current=None)
                        return
                elif (report['source']!='synthetic_fixture' or report.get('plan_visit')!=expected or
                        credit!=stats['accepted']*row['capture']['seconds']):
                    raise ValueError('Mismatched synthetic visit evidence.')
                else:
                    record.update(counts)
                if row['project']:
                    if not physical:
                        self.projects.index(active['session'])
                    with self.projects.db() as db:
                        session = db.execute('SELECT status,credit,document,digest FROM project_sessions WHERE id=? AND project=? AND goal=?',
                                             (active['session'],row['project'],row['goal'])).fetchone() if db else None
                    if (not session or session['status']!='final' or session['credit'] != credit
                            or physical and session['digest'] != signature):
                        details = json.loads(session['document'] or '{}') if session else {}
                        record.update(outcome='unverified physical evidence' if physical else 'interrupted',
                                      reason=details.get('review_reason', 'Project evidence needs review.'))
                        self.update(records=[*run['records'],record],cursor=run['cursor']+1,current=None)
                        return
                record['accepted_seconds']=credit
            else:
                if report['source']!='recorded':
                    raise ValueError('Replay provenance mismatch.')
                record['replay_seconds']=stats['integration_seconds']
                record.update(counts)
            record['outcome'] = report['outcome']
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
            pass  # Unknown or failed products earn zero goal credit; originals belong to Observe.
        self.update(records=[*run['records'],record],cursor=run['cursor']+1,current=None)

    def skip(self, visit, reason):
        run=self.run
        record=dict(name=visit['name'],objective=visit['objective'],visit=visit['id'],outcome='skipped',
                    source='Live Observatory' if run['kind']=='physical' else 'Holodeck',
                    accepted=0,accepted_seconds=0,replay_seconds=0,reason=reason)
        self.update(cursor=run['cursor']+1,records=[*run['records'],record],reason=reason)

    def finish_intent(self, info, busy):
        run=self.run
        if busy:
            if info['phase'] in ('preparing','acquiring','focusing','imaging') and not run.get('cleanup'):
                self.drive('stop')
            return
        had_current = bool(run['current'])
        if had_current:
            self.reconcile(run)
        self.guard_physical_evidence(info['error'] if had_current else None)
        run=self.run
        if self.lease and run['kind']=='holodeck' and self.observe.adapter:
            rig=self.sim_report()
            if rig['arm']!='stowed':
                if run.get('cleanup')=='park':
                    raise RuntimeError('Virtual stow readback did not confirm home.')
                self.update(state='stowing',cleanup='park',reason='Stowing the virtual telescope.')
                self.drive('field_stow',attended=False)
                return
            self.update(state='stowing',cleanup='disconnect',reason='Virtual home verified · releasing equipment.')
            self.drive('disconnect')
            return
        if self.lease and run['kind']=='physical':
            if self.observe.adapter:
                if info['phase']=='action_required' or self.observe.adapter.unsafe():
                    self.release()
                    self.update(state='held',authorization='revoked',intent=None,
                                reason='Equipment completion is uncertain. Inspect Observe before further movement.')
                    return
                if run['cleanup'] in ('park','between_nights'):
                    raise RuntimeError('Physical stow and interface release were not verified. Review Observe.')
                self.update(state='stowing',cleanup='park',reason='Stopping tracking and verifying physical stow.')
                self.drive('field_stow',attended=True)
                return
            if run['cleanup']=='park' and info['phase']!='disconnected':
                raise RuntimeError('Check stationary Home and equipment release in Observe.')
        self.release()
        result=run['intent']
        if not result:  # Evidence guard reached a hold without an equipment lease.
            return
        self.update(state=result,intent=None,cleanup=None,
                    authorization='revoked' if result in ('held','stopped','completed') else 'active',
                    reason=run.get('detail') or {
                       'paused':'Paused. Finalized evidence was retained.',
                       'completed':'Reviewed activity finished and equipment released.',
                       'stopped':'Stopped. Authorization revoked and equipment released.',
                       'held':'Held for observer review.',
                    }[result])

    def finish_attended_review(self, result):
        # A schedule review has no Observe lease. Its lifecycle must be
        # independent of any manually owned acquisition.
        reasons = {
            'paused': 'Attended review paused. Manual Observe is unaffected.',
            'stopped': 'Attended review stopped. Manual Observe is unaffected.',
            'completed': 'All attended review windows elapsed. Check Observe for equipment status.',
            'held': self.run.get('detail') or 'Attended programme held for observer review.',
        }
        self.update(state=result, intent=None, cleanup=None, detail=None,
                    authorization=self.run['authorization'] if result == 'paused' else 'revoked',
                    reason=reasons[result])

    def attended(self, run):
        self.check_authority(run)
        programme=run['programme']
        review = attended_review(run, clock())
        cursor = review['elapsed']
        reason = attended_status(run, review)
        if cursor == len(programme['visits']):
            self.update(intent='completed', cursor=cursor, reason=reason)
            return None
        if cursor != run['cursor'] or reason != run['reason']:
            self.update(cursor=cursor, reason=reason)
        site = next((s for s in self.settings.read()[0]['sites'] if site_binding(s)==programme['site_binding']),None)
        if site and self.state['weather'].get(site['id'])==site_binding(site) and monotonic()>=self.next_forecast:
            self.next_forecast=monotonic()+120
            return site
        return None

    def adaptive(self, run):
        return run['adapt'] and bool(run['programme'].get('request')) and run['kind'] in ('holodeck','physical')

    def revise(self, run, reason):
        if len(run['records'])>=96 or run.get('adaptations',0)>=24:
            raise wish.Changed('The programme reached its reassessment limit. Review remaining work.')
        self.update(state='reassessing', reason=reason, replan_reason=reason)
        return ('replan', self.run)

    def reassess(self, run):
        from .magic_reassessment import reassess

        try:
            programme = reassess(self,run)
            with self.lock:
                if self.run is not run:
                    return
                if self.guard_physical_evidence():
                    return
                self.check_authority({**run, 'programme':programme})
                count = len(programme['visits'])
                self.update(programme=programme,cursor=0,binding_plan=str(uuid4()),binding_request=uuid4().hex,
                            bound=False,state='waiting',replan_reason=None,adaptations=run.get('adaptations',0)+1,
                            reason=f"{run['replan_reason']} SMART retained {count} eligible visits.",
                            intent=None if count else 'completed',
                            detail=None if count else 'SMART found no further eligible allocations in the authorized nights.')
        except ERRORS as error:
            with self.lock:
                if self.run is run and not self.guard_physical_evidence():
                    self.update(state='stopping',intent='held',authorization='revoked',detail=str(error)[:240])

    def advance(self):
        run=self.run
        if not run or run['state'] not in ACTIVE:
            return None
        if run['kind']=='attended':
            if run['intent']:
                self.finish_attended_review(run['intent'])
                return None
            return self.attended(run)
        info,busy=self.small_observe()
        if run['intent']:
            self.finish_intent(info,busy)
            return None
        if run['kind']=='physical':
            binding=run['programme']['site_binding']
            site=next((s for s in self.settings.read()[0]['sites'] if site_binding(s)==binding),None)
            if site and self.state['weather'].get(site['id'])==binding and monotonic()>=self.next_forecast:
                self.next_forecast=monotonic()+120
                return site
        adaptive = self.adaptive(run)
        changed = None
        try:
            self.check_authority(run)
        except EnvironmentChanged as error:
            if not adaptive:
                raise
            changed = str(error)
        if run['current']:
            # Do not stop at this boundary once Observe is already finalizing.
            if busy:
                if (run['kind'] in ('holodeck','physical') and info['phase'] in ('preparing','acquiring','focusing','imaging')
                        and (changed or self.visit_clock(run)>=instant(run['current']['visit']['end']))):
                    self.drive('stop')
                return None
            self.reconcile(run)
            last = self.run['records'][-1]
            if self.guard_physical_evidence(info['error']):
                return None
            if info['error'] or last['outcome']=='interrupted':
                self.update(intent='held',detail=info['error'] or last.get('reason')
                            or 'Unconfirmed acquisition outcome. Inspect retained session evidence.')
            elif adaptive:
                self.update(last_execution=self.visit_clock(run).isoformat())
                return self.revise(self.run, changed or 'Finalized acquisition changed the remaining objectives.')
            else:
                self.update(state='waiting',reason='Finalized visit recorded. Checking the next reviewed window.')
            return None
        if busy:
            return None
        if self.guard_physical_evidence():
            return None
        if run['cleanup']=='between_nights':
            if self.observe.adapter or info['phase']!='disconnected':
                raise RuntimeError('Between-night stow and equipment release could not be verified. Review Observe.')
            self.update(cleanup=None,reason='Verified stow. Waiting for the next authorized night.')
            run = self.run
        if run['state']=='connecting':
            if not self.observe.adapter or info['phase']!='ready':
                raise RuntimeError(info['error'] or 'Equipment connection could not be verified.')
            if run['kind']=='physical':
                adapter = self.observe.adapter
                pose = self.observe.state.get('encoder_report') or {}
                if not adapter.catalogue_pointing or adapter.arm_readback(pose)!='home':
                    raise RuntimeError('A verified stationary folded S30 Pro in Alt/Az is required to begin physical MAGIC.')
            self.update(state='waiting',reason='Equipment connected. Waiting for the reviewed visit.')
            run = self.run
        if adaptive and (changed or run.get('replan_reason')):
            return self.revise(run, changed or run['replan_reason'])
        if run['kind']=='recorded':
            if run['cursor']:
                self.update(intent='completed')
                return None
            pending=dict(session=uuid4().hex,visit=None)
            self.update(state='running',current=pending,reason='Replaying individual original FITS exposures.')
            self.drive('recorded_start',session=pending['session'],dataset=run['programme']['dataset'],speed=run['programme']['speed'])
            return None
        visits=run['programme']['visits']
        if run['cursor']>=len(visits):
            self.update(intent='completed')
            return None
        row=visits[run['cursor']]
        physical = run['kind']=='physical'
        at=self.visit_clock(run)
        start,end=instant(row['start']),instant(row['end'])
        if at>=end:
            if not run['adapt']:
                raise wish.Changed('The planned visit was missed. Reassess before continuing.')
            self.skip(row,'The reviewed visit ended before it could start.')
            return self.revise(self.run,'A reviewed observing window was missed.') if adaptive else None
        if at<start:
            lead = timedelta(minutes=run['programme']['estimates']['setup'])
            last_night = next((record['night'] for record in reversed(run['records'])
                               if record.get('session') and record.get('night')), None)
            if physical and self.observe.adapter and last_night and last_night!=row['night'] and start-at>lead:
                self.update(cleanup='between_nights',reason='Stowing before the next authorized night.')
                self.drive('field_stow',attended=True)
            elif not self.observe.adapter and start-at<=lead:
                self.connect()
            elif not physical and self.observe.adapter and self.sim_report()['arm']!='stowed' and (start-at)>timedelta(minutes=15):
                self.drive('field_stow',attended=False)
            return None
        if not run.get('bound'):
            self.bind(run)
            run=self.run
        remaining=self.fresh_goal(row)
        if not self.observe.adapter:
            self.connect()
            return None
        if remaining<=0:
            self.skip(row,'The photographic objective is already complete.')
            return self.revise(self.run,'An objective was completed before its visit.') if adaptive else None
        # Observe accepts whole-minute goals. The reviewed deadline remains a
        # separate stop, and a fractional leftover never grants project credit
        # beyond the observer's authorised objective.
        wall=(end-at).total_seconds()
        sub=row['capture']['seconds']
        minutes=min(row['budget_seconds']//60, remaining//60, ceil(wall/60))
        if physical and 'integration_budget_seconds' in row:
            from .acquisition_budget import integration_capacity
            count=min(row['integration_budget_seconds'],remaining,
                      integration_capacity(wall,sub,deferred=row['seconds'] is None))//sub
        else:
            count=min(minutes*60,int(wall))//sub
        if not count:
            self.skip(row,'No complete exposure fits the remaining visit or whole-minute objective.')
            return None
        self.drive('target',target_id=row['target'])
        pending=dict(session=uuid4().hex,visit=row)
        self.update(state='running',current=pending,reason='Executing the reviewed visit through Observe.')
        if physical:
            from .physical_visit import PhysicalVisit
            seconds = row['capture']['seconds']
            binding_plan = run['binding_plan']

            def check_window(exposure):
                return self.physical_visit_allowed(pending, binding_plan, start, end, exposure)

            def prepare_pointing(exposure):
                return self.physical_visit_admission(pending, binding_plan, start, end, exposure)

            evidence = PhysicalVisit(binding_plan, row, pending['session'], check_window,
                                     prepare_pointing=prepare_pointing)
            self.drive('field_image',session=pending['session'],physical_visit=evidence,
                       setup_confirmed=True, seconds=seconds, count=count, autofocus=row['capture']['focus'])
        else:
            self.drive('image',session=pending['session'],setup_confirmed=False,
                       settings=dict(row['capture'],minutes=minutes),
                       plan_visit=dict(plan=run['binding_plan'],entry=row['id'],revision=None,field=row['centre']))
        return None

    def visit_clock(self,run):
        return clock() if run['kind']=='physical' else instant(self.sim_report()['simulated_at'])

    def connect(self):
        physical = self.run['kind']=='physical'
        self.update(state='connecting',reason='Connecting the reviewed telescope for the programme.')
        self.drive('connect',source='alpaca' if physical else 'simulator',
                   profile_id=self.run['programme'].get('profile'))

    def refresh(self, site):
        # The permission and site are re-read under the coordinator lock.
        # Revocation prevents subsequent requests, including a retry.
        forecast=self.environment.weather(site,True)
        with self.lock:
            run=self.run
            if run and run['kind']=='attended' and run['state']=='waiting':
                self.update(weather_state=forecast['forecast_state'],forecast_revision=forecast['revision'])

    def loop(self):
        while not self.force_exit:
            self.signal.wait(.35)
            self.signal.clear()
            if self.force_exit:
                return
            site=None
            with self.lock:
                if not self.run or self.run['state'] not in ACTIVE:
                    self.thread=None
                    return
                try:
                    site=self.advance()
                except ERRORS as error:
                    LOG.info('MAGIC operation requires review (%s)',type(error).__name__)
                    try:
                        if self.run['intent'] and self.run.get('cleanup'):
                            self.release()
                            self.update(state='held',authorization='revoked',intent=None,reason=str(error)[:240])
                        else:
                            self.update(state='stopping',intent='held',detail=str(error)[:240])
                    except ERRORS:
                        self.stop_without_journal()
                        return
            if isinstance(site,tuple):
                self.reassess(site[1])
            elif site:
                with self.lock:
                    current = self.state['weather'].get(site['id'])==site_binding(site)
                if current:
                    try:
                        self.refresh(site)
                    except ERRORS:
                        LOG.info('MAGIC forecast refresh could not be confirmed.')

    def close(self):
        with self.lock:
            self.closing=True
            if self.run and self.run['state'] in ACTIVE and not self.run['intent'] and not self.gate_error:
                try:
                    self.update(intent='paused',state='pausing',reason='Service stopping. Explicit resume required.')
                except ERRORS:
                    if self.lease:
                        try:
                            self.drive('stop')
                        except ERRORS:
                            pass
            self.signal.set()
            worker=self.thread
        if worker:
            worker.join(9)
        self.force_exit=True

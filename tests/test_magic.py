# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from asterielle import wish
from asterielle.magic import Magic
from asterielle.magic_programme import checked_programme, programme
from asterielle.magic_state import Journal
from asterielle.settings import Conflict
from test_wish import configured


NOW = datetime(2026, 12, 17, 3, 30, tzinfo=timezone.utc)
MODE = dict(mode='simulator', simulator_model='s30-pro', simulator_site='prairie')


def at(seconds):
    return (NOW+timedelta(seconds=seconds)).isoformat()


def visit(target, start, end, **extra):
    return dict(id=str(uuid4()), objective=target, name=target, centre=[target,1,45,'J2000'], target=target,
                start=at(start), end=at(end), requested_seconds=120, budget_seconds=end-start,
                capture=dict(seconds=10, filter='ircut', focus=True, save_subs=True), project=None) | extra


class ObserveFixture:
    def __init__(self, folder):
        self.virtual_root = folder/'virtual'
        self.recorded_root = folder/'recorded'
        self.telescope = SimpleNamespace(operating_context=self.context,
            _context=SimpleNamespace(saved=dict(MODE), virtual=SimpleNamespace(mount_mode='Alt/Az')))
        self.lock = RLock()
        self.owner = None
        self.adapter = None
        self.state = dict(phase='disconnected')
        self.worker = SimpleNamespace(is_alive=lambda:self.busy)
        self.busy = False
        self.now = 0
        self.arm = 'stowed'
        self.actions = []

    def context(self):
        return dict(mode=self.telescope._context.saved['mode'],
                    simulator_telemetry=dict(simulated_at=at(self.now),arm=self.arm,scenario_revision=7))

    def claim_magic(self, owner, *, simulator):
        if self.owner or self.adapter or self.busy or simulator!=(self.context()['mode']=='simulator'):
            raise PermissionError('Ownership unavailable')
        self.owner = owner

    def release_magic(self, owner):
        if self.owner is owner:
            self.owner = None

    def action(self, values, *, owner, session_id):
        assert owner is self.owner
        action = values['action']
        self.actions.append((action,session_id,values))
        if action=='connect':
            self.state = dict(phase='ready')
            self.adapter = object()
        elif action in ('image','recorded_start'):
            self.state = dict(phase='imaging',id=session_id)
            self.busy = True
            self.arm = 'deployed'
        elif action=='field_stow':
            self.arm = 'stowed'
        elif action=='disconnect':
            self.adapter = None
            self.state = dict(phase='disconnected')

    def receipt(self, current, plan, accepted, *, source='synthetic_fixture', outcome='stopped'):
        row,session = current['visit'],current['session']
        root = self.virtual_root/'recorded-sky' if row else self.recorded_root
        directory = root/session
        directory.mkdir(parents=True)
        report = dict(id=session, source=source, outcome=outcome,
                      stats=dict(accepted=accepted,rejected=0,integration_seconds=accepted*(10 if row else 30)))
        if row:
            report['plan_visit'] = dict(plan=plan,entry=row['id'],field=row['centre'],
                                        revision=None,session=session,mode='simulator',filter='ircut',seconds=10)
        (directory/'session.json').write_text(json.dumps(report))
        self.state = dict(phase='stopped')
        self.busy = False


class MagicTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.observe = ObserveFixture(self.directory)
        self.site = dict(id='site',name='Fixture site',latitude=50.45,longitude=-104.62,timezone='America/Regina',elevation_m=0)
        self.settings = SimpleNamespace(directory=self.directory,read=lambda:({'sites':[self.site]},0))
        self.fake_survey = self.enterContext(patch('asterielle.magic.SurveyStore')).return_value
        self.fake_survey.snapshot.return_value = dict(revision=2)
        self.magic = self.create()

    def create(self):
        return Magic(self.directory,self.observe,SimpleNamespace(),self.settings,None,background=False)

    def approval(self, rows, adapt=True):
        key = str(uuid4())
        plan = dict(visits=rows, mode=dict(MODE), survey=2, simulation_revision=7, estimates=dict(setup=0))
        self.magic.start(key,'approved','holodeck',plan,adapt)
        return key,plan

    def run_visit(self, time):
        self.observe.now = time
        self.magic.advance()
        if self.magic.run['state']=='connecting':
            self.magic.advance()
        return self.magic.run['current']

    def end_visit(self, accepted, **extra):
        self.observe.receipt(self.magic.run['current'],self.magic.run['binding_plan'],accepted,**extra)
        self.magic.advance()

    def test_waits_then_executes_a_b_a_with_partial_evidence_and_verified_stow(self):
        rows = [visit('A',10,70),visit('B',90,150),visit('A',180,240)]
        key,plan = self.approval(rows)
        self.magic.advance()
        self.assertEqual(self.observe.actions,[])
        identifier=self.magic.run['id']
        self.assertEqual(self.magic.start(key,'approved','holodeck',plan,True)['run']['id'],identifier)
        with self.assertRaises(wish.Changed):
            self.magic.start(key,'modified','holodeck',plan,True)
        self.assertEqual(self.run_visit(10)['visit']['name'],'A')
        self.end_visit(3)
        self.assertEqual(self.run_visit(90)['visit']['name'],'B')
        self.end_visit(6)
        self.assertEqual(self.run_visit(180)['visit']['name'],'A')
        self.end_visit(6)
        for _ in range(5):
            self.magic.advance()
        self.assertEqual(self.magic.run['state'],'completed')
        self.assertEqual([r['accepted_seconds'] for r in self.magic.run['records']],[30,60,60])
        self.assertEqual([a[0] for a in self.observe.actions][-2:],['field_stow','disconnect'])
        self.assertIsNone(self.observe.owner)

    def test_pause_partial_then_resume_and_stop_leaves_originals_and_does_not_repeat(self):
        rows=[visit('A',0,60),visit('B',70,130)]
        self.approval(rows)
        current=self.run_visit(2)
        identifier=self.magic.run['id']
        self.magic.command('pause',identifier)
        self.magic.advance()
        self.assertEqual(self.observe.actions[-1][0],'stop')
        self.observe.receipt(current,self.magic.run['binding_plan'],2)
        for _ in range(5):
            self.magic.advance()
        self.assertEqual(self.magic.run['state'],'paused')
        self.assertEqual(self.magic.run['records'][0]['accepted_seconds'],20)
        self.magic.command('resume',identifier)
        self.assertEqual(self.run_visit(70)['visit']['name'],'B')
        self.magic.command('stop',identifier)
        self.magic.advance()
        self.observe.receipt(self.magic.run['current'],self.magic.run['binding_plan'],0)
        for _ in range(5):
            self.magic.advance()
        self.assertEqual(self.magic.run['authorization'],'revoked')
        self.assertEqual(self.magic.run['state'],'stopped')

    def test_restarts_reconcile_no_acknowledgement_without_repeating_visit(self):
        self.approval([visit('A',0,60),visit('B',70,130)])
        session=self.run_visit(0)
        self.observe.receipt(session,self.magic.run['binding_plan'],4)
        self.observe.owner=self.observe.adapter=None
        self.magic=self.create()
        self.assertEqual(self.magic.run['state'],'interrupted')
        self.assertEqual(self.magic.run['records'][0]['accepted_seconds'],40)
        self.assertEqual(self.magic.run['cursor'],1)
        actions=len(self.observe.actions)
        self.magic.advance()
        self.assertEqual(len(self.observe.actions),actions)
        self.magic.command('resume',self.magic.run['id'])
        self.assertEqual(self.run_visit(70)['visit']['name'],'B')

    def test_survey_change_and_missed_window_are_not_executed(self):
        self.approval([visit('A',0,60),visit('B',70,130)])
        self.fake_survey.snapshot.return_value=dict(revision=3)
        with self.assertRaisesRegex(wish.Changed,'survey changed'):
            self.magic.advance()
        self.assertEqual(self.observe.actions,[])
        self.fake_survey.snapshot.return_value=dict(revision=2)
        self.run_visit(60)
        self.assertEqual(self.magic.run['records'][0]['outcome'],'skipped')
        self.assertEqual(self.observe.actions,[])

    def test_recorded_receipt_is_separate_from_photographic_credit(self):
        self.observe.telescope._context.saved['mode']='live'
        self.magic.start(str(uuid4()),'approved','recorded',dict(dataset='ros-8',speed=30),False)
        self.magic.advance()
        self.end_visit(7,source='recorded',outcome='completed')
        receipt=self.magic.run['records'][0]
        self.assertEqual((receipt['accepted_seconds'],receipt['replay_seconds']),(0,210))
        self.magic.advance()
        self.magic.advance()
        self.assertEqual(self.magic.run['state'],'completed')

    def test_unverified_evidence_and_unavailable_storage_journal_fail_closed(self):
        self.approval([visit('A',0,60)])
        self.run_visit(0)
        with patch.object(self.magic.journal,'save_state',side_effect=OSError):
            with self.assertRaises(OSError):
                self.magic.command('stop',self.magic.run['id'])
        self.assertTrue(self.magic.force_exit)
        self.assertEqual(self.observe.actions[-1][0],'stop')
        self.end_visit(9,source='recorded')
        self.assertEqual(self.magic.run['records'][0]['accepted_seconds'],0)
        self.assertEqual(self.magic.run['records'][0]['outcome'],'interrupted')

    def test_forecast_grant_is_revocable_and_bound_to_one_location(self):
        self.magic.permission('site',True)
        self.assertTrue(self.create().snapshot()['weather_permissions'][0]['enabled'])
        self.site['latitude']=51
        self.assertFalse(self.create().snapshot()['weather_permissions'][0]['enabled'])
        self.magic.permission('site',False)
        self.assertFalse(self.create().snapshot()['weather_permissions'][0]['enabled'])

    def test_journal_reclaims_recognized_stage_after_rename_and_preserves_unknown_collision(self):
        journal=Journal(self.directory)
        saved=journal.load()
        journal.save_state(saved)
        path=self.directory/journal.published
        owner=self.directory/journal.stage_owner
        owner.hardlink_to(path)
        self.assertEqual(journal.load(),saved)
        self.assertFalse(owner.exists())
        staging=self.directory/journal.stage
        staging.write_bytes(b'not an Asterielle artifact')
        with self.assertRaises(Conflict):
            journal.save_state(saved)
        self.assertEqual(staging.read_bytes(),b'not an Asterielle artifact')
        self.assertEqual(journal.load(),saved)


class ProgrammeTests(TestCase):
    def test_authoritative_geometry_weather_time_and_capture_apply_again(self):
        request=configured()
        identity=dict(target='NGC0224',centre=['NGC0224',1,45,'J2000'],project=None,goal=None,
                      objective_version=None,objective_generation=None,composition_revision=None,
                      composition_digest=None,panel=None,filter=None,seconds=None)
        visit=dict(identity,objective='tested',start_utc=at(10),end_utc=at(70))
        night=dict(window=dict(date='2026-12-16'),start_utc=at(0),end_utc=at(600),visits=[visit])
        basis=dict(mode=dict(MODE),site=None,survey=2,simulator_revision=7,weather=[None,'unavailable'])
        handler=SimpleNamespace(telescopes=lambda: SimpleNamespace(
            _context=SimpleNamespace(virtual=SimpleNamespace(mount_mode='Alt/Az'))))
        source=dict(request=request,assessed_at=at(0),programme=dict(schema_version=1,execution_authorized=False,
            assessment_revision=wish.token(request,basis,NOW),estimates=dict(setup=0,target=0,filter=0,finish=0),nights=[night]))
        observed=dict(identity,id='tested',name='Andromeda',remaining=120,problem=None,
                      clearance='survey',weather_reasons=[],intervals=[[at(0),at(80)]],weather_intervals=[])
        sky=[dict(window=night['window'],start=at(0),end=at(600),rows=[observed])]
        with patch.object(wish,'now',return_value=NOW), patch.object(wish,'assessment',return_value=sky), \
                patch.object(wish,'inputs',return_value=[dict(name='Prairie',simulation_site='prairie'),basis]):
            row=programme(handler,source,'holodeck',True,None)['visits'][0]
            self.assertEqual(row['capture'],dict(seconds=10,filter='ircut',focus=True,save_subs=True))
            visit['centre']=['NGC0224',2,45,'J2000']
            with self.assertRaisesRegex(ValueError,'pinned field'):
                programme(handler,source,'holodeck',False,None)
            visit['centre']=identity['centre']
            observed['weather_intervals']=[[at(0),at(11),'unfavourable']]
            with self.assertRaisesRegex(ValueError,'forecast limit'):
                programme(handler,source,'holodeck',False,None)

    def test_physical_review_checks_wall_and_verified_integration_separately(self):
        identity = dict(target='NGC0224',centre=['NGC0224',1,45,'J2000'],project=None,goal=None,
                        objective_version=None,objective_generation=None,composition_revision=None,
                        composition_digest=None,panel=None,filter='lp',seconds=10)
        row = dict(identity,id='tested',name='Andromeda',remaining=60,nominal=60,
                   problem=None,clearance='survey',weather_reasons=[],intervals=[[at(0),at(600)]],
                   weather_intervals=[])
        window = dict(date='2026-12-16')
        sky = [dict(window=window,start=at(0),end=at(600),rows=[row])]
        visit = dict(identity,objective='tested',start_utc=at(0),end_utc=at(120))
        night = dict(window=window,start_utc=at(0),end_utc=at(600),visits=[visit])
        exported = dict(assessment_revision='test',estimates=dict(setup=0,target=0,filter=0,finish=0),
                        nights=[night])
        basis = dict(mode={'mode':'live'},site=None,survey=2,simulator_revision=None,weather=['A','available'])
        request = configured()
        state = [dict(name='Prairie'),basis]
        result = checked_programme(request,exported,state,sky,'physical',True)['visits'][0]
        self.assertEqual(result['budget_seconds'],120)
        self.assertEqual(result['integration_budget_seconds'],60)
        visit['end_utc'] = at(180)
        with self.assertRaisesRegex(ValueError,'estimated cadence'):
            checked_programme(request,exported,state,sky,'physical',True)
        visit['end_utc'] = at(60)
        partial = checked_programme(request,exported,state,sky,'physical',True)['visits'][0]
        self.assertEqual(partial['integration_budget_seconds'],30)

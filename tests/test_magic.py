# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from asterielle import wish
from asterielle.magic import Magic
from asterielle.magic_http import summary
from asterielle.magic_programme import checked_programme, programme
from asterielle.magic_state import Journal
from asterielle.settings import Conflict
from asterielle.smart_runner import allocate, runtime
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
                    simulator_telemetry=dict(simulated_at=at(self.now),arm=self.arm,scenario_revision=7,
                        connected=self.adapter is not None, encoder=dict(slewing=False),
                        camera_state='Exposing' if self.busy else 'Idle', filter='IR Cut'))

    @property
    def magic_owner(self):
        return self.owner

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

    def test_attended_review_distinguishes_open_future_and_elapsed_windows(self):
        rows = [visit('A',10,70), visit('B',90,150)]
        run = dict(id=uuid4().hex, kind='attended', state='waiting', cursor=0, current=None, records=[],
                   reason='Review only', programme=dict(visits=rows,
                       site_binding=['site',50.45,-104.62,'America/Regina',0]))
        self.magic.state['current'] = run
        expected = deepcopy(run)
        for offset, current, upcoming, elapsed in (
            (9,None,'A',0), (10,'A','B',0), (69,'A','B',0), (70,None,'B',1),
            (90,'B',None,1), (150,None,None,2),
        ):
            instant = NOW + timedelta(seconds=offset)
            with (patch('asterielle.magic.clock',return_value=instant),
                  patch('asterielle.magic_http.clock',return_value=instant)):
                desktop = self.magic.snapshot()['run']
                pocket = summary(self.magic)
            review = desktop['attended_review']
            self.assertEqual(review,pocket['attended_review'])
            self.assertEqual(desktop['timezone'],'America/Regina')
            self.assertEqual((review['current'] or {}).get('name'),current)
            self.assertEqual((review['next'] or {}).get('name'),upcoming)
            self.assertEqual(review['elapsed'],elapsed)
            self.assertEqual(self.magic.run,expected)
        self.magic.run['state'] = 'stopped'
        self.assertIsNone(self.magic.snapshot()['run']['attended_review'])
        self.assertIsNone(summary(self.magic)['attended_review'])
    def test_attended_feedback_matches_advancing_windows_and_forecast(self):
        self.observe.telescope._context.saved = dict(MODE, mode='live')
        plan = dict(visits=[visit('A',10,70),visit('B',90,150)],
                    mode=dict(MODE, mode='live'), survey=2, selection='configured',
                    site_binding=['site',50.45,-104.62,'America/Regina',0], forecasts=['original','fresh'])
        self.magic.start(str(uuid4()), 'reviewed', 'attended', plan, False)
        self.magic.update(forecast_revision='changed')
        self.observe.busy = True
        for offset, text in (
            (9, 'Waiting for the next'), (10, 'Review the current'),
            (69, 'Review the current'), (70, 'Waiting for the next'),
            (89, 'Waiting for the next'), (90, 'Review the current'),
            (150, 'All attended review windows elapsed'),
        ):
            instant = NOW + timedelta(seconds=offset)
            with (patch('asterielle.magic.clock', return_value=instant),
                  patch('asterielle.magic_http.clock', return_value=instant)):
                self.assertIn(text, self.magic.snapshot()['run']['reason'])
                self.assertIn(text, summary(self.magic)['reason'])
                self.magic.advance()
                desktop = self.magic.snapshot()['run']
                pocket = summary(self.magic)
            self.assertIn(text, desktop['reason'])
            self.assertEqual(desktop['reason'], pocket['reason'])
            self.assertIn('Forecast updated', desktop['reason'])
        self.magic.advance()
        self.assertEqual(self.magic.run['state'], 'completed')
        self.assertEqual(self.magic.run['authorization'], 'revoked')
        self.assertNotIn('released', self.magic.run['reason'])
        self.assertEqual(self.observe.actions, [])
        self.assertTrue(self.observe.busy)

    def test_legacy_attended_terminal_reason_does_not_claim_equipment_release(self):
        self.magic.start(str(uuid4()), 'reviewed', 'attended', dict(visits=[]), False)
        for state, reason in (
            ('completed', 'Reviewed activity finished and equipment released.'),
            ('stopped', 'Stopped. Authorization revoked and equipment released.'),
        ):
            self.magic.update(state=state, authorization='revoked', reason=reason)
            self.magic = self.create()
            self.assertEqual(self.magic.run['reason'], reason)
            self.assertIn('Check Observe', self.magic.snapshot()['run']['reason'])
            self.assertIn('Check Observe', summary(self.magic)['reason'])

    def test_attended_review_stop_does_not_stop_manual_observe(self):
        for busy, phase in ((False, 'ready'), (True, 'imaging')):
            with self.subTest(phase=phase):
                plan = dict(visits=[visit('A', 10, 70)])
                result = self.magic.start(str(uuid4()), 'reviewed', 'attended', plan, False)
                run_id = result['run']['id']
                self.observe.busy = busy
                self.observe.state = dict(phase=phase, id='manual-observation')
                with patch.object(self.magic, 'small_observe', side_effect=AssertionError('Manual Observe read')):
                    reply = self.magic.command('stop', run_id)
                    self.magic.advance()
                self.assertEqual(reply['run']['state'], 'stopped')
                self.assertEqual(reply['run']['authorization'], 'revoked')
                self.assertNotIn('released', reply['run']['reason'])
                self.assertEqual(self.observe.state, dict(phase=phase, id='manual-observation'))
                self.assertEqual(self.observe.actions, [])
                self.assertIsNone(self.observe.owner)
                self.magic = self.create()
                self.assertEqual(self.magic.run['state'], 'stopped')
                with self.assertRaises(wish.Changed):
                    self.magic.command('resume', run_id)
                self.observe.busy = False

    def test_attended_review_pause_and_restart_reconcile_without_a_lease(self):
        plan = dict(visits=[visit('A', 10, 70)])
        run_id = self.magic.start(str(uuid4()), 'reviewed', 'attended', plan, False)['run']['id']
        self.observe.busy = True
        self.observe.state = dict(phase='imaging')
        self.magic.command('pause', run_id)
        with patch.object(self.magic, 'small_observe', side_effect=AssertionError('Manual Observe read')):
            self.magic.advance()
        self.assertEqual(self.magic.run['state'], 'paused')
        self.assertEqual(self.magic.command('resume', run_id)['run']['state'], 'waiting')
        # Old journals can still contain a pending attended Stop.
        self.magic.update(state='stopping', intent='stopped', authorization='revoked')
        restored = self.create()
        self.assertEqual(restored.run['state'], 'stopped')
        self.assertEqual(restored.run['authorization'], 'revoked')
        self.assertNotIn('released', restored.run['reason'])
        self.assertEqual(self.observe.actions, [])
        self.assertTrue(self.observe.busy)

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

    @skipUnless(runtime(), 'Portable SMART worker unavailable')
    def test_same_night_reassessment_keeps_b_window_and_preparation_for_later_night(self):
        from asterielle.magic_reassessment import reassess

        evening, following = '2026-12-16', '2026-12-17'
        estimates = dict(setup=2, finish=2, target=1, filter=1)
        a = dict(id='A', target='A', name='A', centre=['A',1,45,'J2000'], filter='ircut', seconds=10,
                 priority=2, problem=None, remaining=300, clearance='survey', weather_reasons=[],
                 intervals=[[at(120),at(180)],[at(480),at(600)]], weather_intervals=[])
        b = dict(a, id='B', target='B', name='B', centre=['B',2,45,'J2000'], filter='lp', remaining=60,
                 intervals=[[at(300),at(360)]])
        later_a = dict(a, intervals=[[at(86400),at(86640)]])
        sky = [dict(window=dict(date=evening),start=at(0),end=at(720),rows=[a,b]),
               dict(window=dict(date=following),start=at(86400),end=at(87120),rows=[later_a])]
        basis = dict(mode=dict(MODE),site=None,survey=2,simulator_revision=7,
                     weather=[None,'unavailable'],fields={},projects={})
        request = configured(wishes=[dict(id='A',minutes=5),dict(id='B',minutes=1)])
        state = [dict(name='Prairie',timezone='America/Regina'),None,None,[a,b],None,NOW,basis]
        initial = allocate(dict(nights=sky, observing_at=at(0),mode='simulator',revision='initial'),[0,1],estimates)
        plan = checked_programme(request,initial,state,sky,'holodeck',False)
        self.assertEqual([v['target'] for v in plan['visits']],['A','B','A','A'])
        self.magic.start(str(uuid4()),'approved','holodeck',plan,True)
        current = self.run_visit(120)
        self.observe.receipt(current,self.magic.run['binding_plan'],6,outcome='completed')
        self.observe.state.update(id=current['session'],source='simulator',observing_target={'id':'A'})
        self.observe.now = 180
        action, run = self.magic.advance()
        self.assertEqual(action,'replan')
        self.assertEqual(run['records'][0]['accepted_seconds'],60)
        observed = NOW+timedelta(seconds=180)

        def inputs(*_):
            return deepcopy([*state[:-2],observed,basis])

        def assess(_request, supplied, *_):
            next_a, next_b = supplied[3]
            return [dict(sky[0],rows=[next_a,next_b]),dict(sky[1],rows=[dict(next_a, intervals=later_a['intervals'])])]

        with patch.object(wish,'inputs',side_effect=inputs), patch.object(wish,'assessment',side_effect=assess):
            self.magic.reassess(run)
            warm = self.magic.run['programme']['visits']
            self.assertEqual([(v['target'],v['start'],v['end']) for v in warm],
                             [('B',at(300),at(360)),('A',at(480),at(600)),('A',at(86520),at(86640))])
            self.assertEqual(self.magic.run['authorization'],'active')
            self.observe.arm = 'stowed'
            self.assertIsNone(self.magic.prepared_visit(run))
            cold = reassess(self.magic,run)
            # In a cold state the first two minutes are setup. A later night
            # pays a separate setup even after a successful same-night visit.
            self.assertEqual(cold['visits'][0]['start'],at(300))
            self.assertEqual(cold['visits'][-1]['start'],at(86520))

            self.observe.arm = 'deployed'
            observed += timedelta(microseconds=1)
            _, narrow = self.magic.revise(self.magic.run, 'Fixture clock update.')
            self.magic.reassess(narrow)
            self.assertEqual(self.magic.run['authorization'], 'active')
            self.assertEqual([v['target'] for v in self.magic.run['programme']['visits']], ['A','A'])

            observed = NOW+timedelta(seconds=180, microseconds=123456)
            b['intervals'] = [[at(300),at(420)]]
            a['intervals'] = [[at(120),at(180)],[at(540),at(600)]]
            _, wider = self.magic.revise(self.magic.run, 'Fixture visibility update.')
            self.magic.reassess(wider)
            self.assertEqual(self.magic.run['authorization'], 'active')
            durable = self.magic.journal.load()['current']
            first, returning, *_ = durable['programme']['visits']
            self.assertEqual((first['target'], first['start'], first['end']),
                             ('B', at(300.124), at(360.124)))
            self.assertEqual((returning['target'], returning['start']), ('A', at(540)))
            self.assertEqual(durable['records'], run['records'])

    def test_physical_preparation_requires_current_owned_stationary_readbacks(self):
        adapter = SimpleNamespace(key='scope', arm_readback=lambda pose:pose.get('arm'),
                                  link_state=lambda **_: 'verified', unsafe=lambda:False)
        self.observe.adapter = adapter
        self.observe.owner = self.magic.owner
        self.magic.lease = True
        state = self.observe.state = dict(id='last', phase='stopped', source='alpaca',
            observing_target={'id':'A'}, verified_filter='IR', encoder_report=dict(
                read_at=at(0), atpark=False, arm='away'))
        run = dict(kind='physical', cleanup=None, programme={'profile':'scope'}, records=[
            dict(session='last', night='2026-12-16', outcome='completed', objective='A')])
        with patch('asterielle.magic.clock',return_value=NOW+timedelta(seconds=1)):
            self.assertEqual(self.magic.prepared_visit(run),
                dict(night='2026-12-16', target='A', filter='ircut', group='A'))
            for pose in (dict(atpark=True),dict(arm='home'),dict(read_at='unreadable'),dict(read_at=at(-60))):
                with self.subTest(pose=pose), patch.dict(state['encoder_report'],pose):
                    self.assertIsNone(self.magic.prepared_visit(run))
            with patch.object(adapter,'link_state',return_value='stale'):
                self.assertIsNone(self.magic.prepared_visit(run))
            self.observe.owner = None
            self.assertIsNone(self.magic.prepared_visit(run))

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
    def test_only_server_reassessment_can_credit_setup_and_it_still_checks_the_first_transition(self):
        date = '2026-12-16'
        row = dict(id='B', target='B', name='B', centre=['B',1,45,'J2000'], filter='lp', seconds=10,
                   problem=None, remaining=120, clearance='survey', weather_reasons=[],
                   weather_intervals=[], intervals=[[at(0),at(600)]])
        window = dict(date=date)
        sky = [dict(window=window,start=at(0),end=at(600),rows=[row])]
        dated = dict(window=window,start_utc=at(0),end_utc=at(600))
        visit = dict(objective='B',target='B',centre=row['centre'],filter='lp',seconds=10,
                     start_utc=at(60),end_utc=at(120))
        prepared = dict(night=date,target='A',filter='ircut',group='A')
        observed = NOW+timedelta(seconds=60, microseconds=1)
        exported = dict(estimates=dict(setup=2,target=1,filter=1,finish=1),
                        assessment_revision='test',nights=[dict(dated,visits=[visit])],prepared=prepared)
        state = [dict(name='Prairie'),dict(mode=dict(MODE),site=None,survey=2,
                                          simulator_revision=7,weather=[None,'unavailable'])]
        with self.assertRaisesRegex(ValueError,'night reserve'):
            checked_programme(configured(),exported,state,sky,'holodeck',False)
        visit.update(start_utc=at(180),end_utc=at(240))
        with self.assertRaisesRegex(ValueError,'first transition'):
            checked_programme(configured(),exported,state,sky,'holodeck',False,
                              observed=observed,prepared=prepared)
        with self.assertRaisesRegex(ValueError,'night reserve'):
            checked_programme(configured(),exported,state,sky,'holodeck',False,observed=observed)
        visit.update(start_utc=at(180.001),end_utc=at(240.001))
        result = checked_programme(configured(),exported,state,sky,'holodeck',False,
                                  observed=observed,prepared=prepared)
        self.assertEqual(result['visits'][0]['start'],at(180.001))

        row['filter'] = visit['filter'] = None
        visit.update(start_utc=at(120.001),end_utc=at(180.001))
        result = checked_programme(configured(),exported,state,sky,'holodeck',False,
                                  observed=observed,prepared=prepared)
        self.assertIsNone(result['visits'][0]['filter'])
        self.assertEqual(result['visits'][0]['capture']['filter'],'ircut')
        with self.assertRaisesRegex(ValueError,'first transition'):
            checked_programme(configured(),exported,state,sky,'holodeck',False,
                              observed=observed,prepared=dict(prepared,filter='lp'))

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

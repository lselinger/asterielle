# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from asterielle.compositions import Compositions, Conflict, as_target
from asterielle.outlook_review import OutlookChanged
from asterielle.projects import Projects
from asterielle.settings import SettingsStore
from asterielle.survey_store import SurveyStore
from asterielle import visit_revisions


class ProjectTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.compositions = Compositions(self.root)
        self.projects = Projects(self.compositions,self.root/'holodeck')
        self.source = dict(id='NGC7000',type='nebula',ra_hours=20.99,dec_degrees=44.53,frame='J2000')
        self.definition = dict(action='create',base_field=None,subject_id='NGC7000',name='Coastline',
                               centre=dict(ra_hours=20.99678912345679,dec_degrees=44.5289123456789),pa_deg=27.5)
        self.record = self.compositions.save(dict(self.definition,mosaic=dict(width_deg=3.5,height_deg=5.2,overlap=.2)),
                                             self.source)
        self.goals = [dict(field=p['field_id'],filter=band,seconds=10,minutes=2)
                      for p in self.record['mosaic']['panels'] for band in ('lp','ircut')]
        self.project = self.create()
        self.plan = str(uuid4())

    def create(self, mode='simulator', field=None, goals=None):
        result = self.write('create',dict(name='Coast test',mode=mode,reference=None,
                            field=field or self.record['field_id'],goals=goals or self.goals))
        return result['id']

    def write(self, action, body, key=None):
        return self.projects.mutate(action,key or uuid4().hex,body)

    def detail(self, project=None):
        return self.projects.detail(project or self.project)

    def prepare(self, positions=(0,), project=None, confirm=True, minutes=1, excess=False):
        detail = self.detail(project)
        payload = dict(project=detail['id'],mode=detail['mode'],plan=self.plan,
                       version=detail['version'],generation=detail['generation'],
                       rows=[dict(goal=detail['goals'][i]['id'],minutes=minutes,excess=excess) for i in positions])
        key = uuid4().hex
        batch = self.write('prepare',payload,key)
        self.assertEqual(batch,self.write('prepare',payload,key))
        if confirm:
            self.confirm(batch,detail)
        return batch, detail

    def confirm(self, batch, detail):
        return self.write('confirm',dict(batch=batch['batch'],plan=self.plan,visits=batch['visits'],
                            version=detail['version'],generation=detail['generation']))

    def outlook_handoff(self, source='configured'):
        detail = self.detail(self.create(mode='physical'))
        settings = SettingsStore(self.root)
        site = dict(id=str(uuid4()), name='Bench', latitude=50.45, longitude=-104.62,
                    elevation_m=500, timezone='America/Regina')
        settings.save(dict(settings.read()[0], sites=[site], active_site_id=site['id']))
        context = dict(site=[source, [site['id'], 50.45, -104.62, 500, 'America/Regina', None]],
                       window=['2027-01-15', '20:00', '04:00', True, None, None],
                       constraints=dict(minimum_altitude=30, sectors=['N', 'NE']), survey_revision=0)
        revision = dict(version=detail['version'], generation=detail['generation'])
        prepared = self.projects.mutate('prepare', uuid4().hex, dict(
            project=detail['id'], mode='physical', plan=self.plan, **revision,
            rows=[dict(goal=detail['goals'][0]['id'], minutes=1, excess=False)],
            outlook=context), settings=settings)
        confirm = dict(batch=prepared['batch'], plan=self.plan, visits=prepared['visits'], **revision)
        return settings, site, detail, context, confirm

    def test_outlook_binding_pins_pending_actions_and_preserves_receipts(self):
        settings, site, detail, reviewed, confirm = self.outlook_handoff()
        project = detail['id']
        self.assertTrue(self.projects.handoff(project, self.plan)[0]['outlook'])
        resume = {key: item for key, item in confirm.items() if key != 'visits'}
        resume.update(mode=detail['mode'], excess=False)
        later = {**reviewed, 'window': ['2027-01-16', *reviewed['window'][1:]]}
        for action, body in (('confirm', confirm), ('resume', resume)):
            with self.subTest(action=action):
                for supplied in ({}, {'outlook': later}):
                    with self.assertRaises(OutlookChanged):
                        self.projects.mutate(action, uuid4().hex, body | supplied, settings=settings)

        def place(record):
            settings.save(dict(settings.read()[0], sites=[record]))

        moved = dict(site, latitude=54.70, longitude=-107.1)
        place(moved)
        key = uuid4().hex
        for action, args in (('resume', resume), ('confirm', confirm)):
            with self.assertRaises(OutlookChanged):
                self.projects.mutate(action, key, dict(args, outlook=reviewed), settings=settings)
        self.assertEqual(self.projects.handoff(project, self.plan)[0]['visits'], confirm['visits'])
        place(dict(site, name='Updated label'))
        receipt = self.projects.mutate('confirm', key, dict(confirm, outlook=reviewed), settings=settings)
        place(moved)
        self.assertEqual(receipt, self.projects.mutate('confirm', key, dict(confirm, outlook=reviewed),
                                                       settings=settings))
        self.assertEqual(self.projects.handoff(project, self.plan), [])
        self.assertEqual(self.detail(project)['goals'], detail['goals'])

    def test_outlook_alternative_survives_configured_site_change(self):
        settings, site, detail, reviewed, confirm = self.outlook_handoff('alternative')
        settings.save(dict(settings.read()[0], sites=[dict(site, latitude=54.70, longitude=-107.1)]))
        self.projects.mutate('confirm', uuid4().hex, dict(confirm, outlook=reviewed), settings=settings)
        self.assertEqual(self.projects.handoff(detail['id'], self.plan), [])

    def test_outlook_survey_change_retires_old_pending_review(self):
        settings, _, detail, reviewed, confirm = self.outlook_handoff()
        SurveyStore(self.root).save(dict(revision=0, entries={}))
        with self.assertRaises(OutlookChanged):
            self.projects.mutate('confirm', uuid4().hex, dict(confirm, outlook=reviewed), settings=settings)
        self.assertEqual(self.projects.handoff(detail['id'], self.plan)[0]['visits'], confirm['visits'])

    def pin(self, visit):
        [field] = self.compositions.fields([visit['target_id']])
        target = as_target(field)
        key = visit_revisions.visit_key(self.plan,visit['id'],visit.get('visit_revision'))
        visit_revisions.admit_start(self.projects.virtual_root,key)
        link = dict(plan=self.plan,entry=visit['id'],revision=visit.get('visit_revision'),
                    field=[target[k] for k in ('id','ra_hours','dec_degrees','frame')],
                    mode='simulator',session=uuid4().hex,**visit['capture'])
        self.projects.pin_session(key,link,target)
        return link,target

    def report(self, session, target, accepted, rejected=0, **override):
        folder = self.projects.virtual_root/'recorded-sky'/session['session']
        folder.mkdir(parents=True,exist_ok=True)
        report = dict(source='synthetic_fixture',dataset=target,id=session['session'],
                      plan_visit=session,outcome='stopped',ended_at='2026-09-15T04:42:00+00:00',
                      stats=dict(accepted=accepted,rejected=rejected,integration_seconds=accepted*session['seconds']))
        (folder/'session.json').write_text(json.dumps(report|override))

    def test_programme_links_repeated_goal_and_atomic_multi_project_confirmation(self):
        first = self.detail()
        second = self.detail(self.create())
        def group(project, counts):
            result = {key:project[key] for key in ('version','generation')}
            result.update(project=project['id'],rows=[])
            goal = project['goals'][0]
            for minutes in counts:
                result['rows'].append(dict(goal=goal['id'],visit=dict(
                    id=str(uuid4()),target_id=goal['field'],duration_minutes=minutes,
                    notes='',assignment=None,capture=dict(filter=goal['filter'],seconds=goal['seconds']))))
            return result

        one,two = group(first,(1,1)),group(second,(2,))
        links = lambda: self.projects.links(self.plan,[dict(id=row['visit']['id'],revision=None)
                      for g in (one,two) for row in g['rows']])
        payload = dict(plan=self.plan, mode='simulator', groups=[one,two])
        two['rows'][0]['visit']['capture']['filter']='lp'
        with self.assertRaisesRegex(ValueError,'differ from the pinned'):
            self.write('bind-programme',payload)
        self.assertEqual(links(),{})
        two['rows'][0]['visit']['capture']['filter']=second['goals'][0]['filter']
        one['rows'][0]['visit']['duration_minutes']=2
        with self.assertRaisesRegex(ValueError,'current remaining time'):
            self.write('bind-programme',payload)
        self.assertEqual(links(),{})
        one['rows'][0]['visit']['duration_minutes']=1
        key=uuid4().hex
        result=self.write('bind-programme',payload,key)
        self.assertEqual(self.write('bind-programme',payload,key),result)
        self.assertEqual(len(result['linked']),3)
        badges=links()
        self.assertTrue(all(badges[id]['confirmed'] for id in result['linked']))
        self.assertEqual(self.detail()['goals'],first['goals'])
        self.assertEqual(self.detail(second['id'])['goals'],second['goals'])

    def test_two_nights_surplus_integrity_and_restart(self):
        batch, _ = self.prepare((0,1,2))
        session,target = self.pin(batch['visits'][0])
        self.report(session,target,8,2)
        self.projects.index(session['session'])
        self.projects.index(session['session'])
        # Subsequent night and partial finalization use separate session/visit keys.
        self.plan = str(uuid4())
        after, _ = self.prepare((0,2),excess=True)
        late,target = self.pin(after['visits'][0])
        restarted = Projects(self.compositions,self.projects.virtual_root)
        restarted.recover(self.project)
        self.report(late,target,7)
        restarted.recover(self.project)
        restarted.recover(self.project)
        detail = restarted.detail(self.project)
        self.assertEqual([(g['simulated'],g['remaining'],g['surplus']) for g in detail['goals'][:3]],
                         [(150,0,30),(0,120,0),(0,120,0)])
        self.assertEqual(detail['generation'],2)
        self.assertEqual(detail['sessions'][-1]['captured'],100)
        self.assertEqual(detail['sessions'][-1]['simulated'],80)
        # A changed receipt invalidates that receipt instead of replacing credit.
        self.report(late,target,3)
        with ThreadPoolExecutor(2) as workers:
            list(workers.map(lambda _:restarted.recover(self.project),range(2)))
        self.assertEqual(restarted.detail(self.project)['goals'][0]['simulated'],80)
        self.assertEqual(restarted.detail(self.project)['generation'],3)
        self.assertEqual(restarted.detail(self.project)['sessions'][0]['status'],'review')

    def physical_visit_fixture(self, project, *, second=0, samples=1, goal_index=0, check_centre=False, timed=True):
        from datetime import datetime, timedelta, timezone
        from hashlib import sha256
        from astropy.io import fits
        import numpy as np

        self.plan = str(uuid4())
        batch, _ = self.prepare((goal_index,), project=project)
        visit = batch['visits'][0]
        [field] = self.compositions.fields([visit['target_id']])
        target = as_target(field)
        key = visit_revisions.visit_key(self.plan, visit['id'], visit.get('visit_revision'))
        link = dict(plan=self.plan, entry=visit['id'], revision=visit.get('visit_revision'),
                    field=[target[k] for k in ('id','ra_hours','dec_degrees','frame')],
                    mode='physical', session=uuid4().hex, **visit['capture'])
        if check_centre:
            with self.assertRaises(ValueError):
                self.projects.pin_session(key, dict(link, field=[target['id'],1,45,'J2000']),
                                          target, physical=True)
        self.projects.pin_session(key, link, target, physical=True)
        folder = self.projects.physical_root/link['session']
        originals = folder/'exposures'
        originals.mkdir(parents=True)
        path = originals/(uuid4().hex+'.fits')
        start = datetime(2026,12,17,2,tzinfo=timezone.utc)+timedelta(seconds=second)
        stamp = start.isoformat()
        band = 'LP' if link['filter']=='lp' else 'IR'
        header = fits.Header({'ORIGSRC':'ALPACA','REQEXPT':10,'FILTER':band,
                              'CMDSTART':stamp,'DATE-REC':(start+timedelta(seconds=11)).isoformat()})
        if timed:
            header['EXPTIME'], header['DATE-OBS'] = 10, stamp
        fits.PrimaryHDU(np.full((4,4), samples, dtype=np.uint16),header).writeto(path)
        row = dict(file=path.name,accepted=True,observed_at=stamp if timed else None,commanded_at=stamp,
                   requested_seconds=10,exposure_seconds=10 if timed else None,filter=band,
                   verified_field=dict(file=path.name,state='verified',max_displacement_arcmin=.8,
                                       original_sha256=sha256(path.read_bytes()).hexdigest()))
        (folder/'frames.jsonl').write_text(json.dumps(row)+'\n')
        report = dict(source='alpaca',id=link['session'],plan_visit=link,outcome='stopped',
                      products=['fits'],started_at=stamp,ended_at=(start+timedelta(seconds=15)).isoformat(),
                      stats=dict(accepted=1,rejected=0,integration_seconds=10 if timed else None))
        (folder/'session.json').write_text(json.dumps(report))
        return link['session'], path, row

    def reopen_physical(self):
        return Projects(self.compositions, self.root/'holodeck', self.root/'physical')

    def magic_display_fixture(self, project, receipts):
        from types import SimpleNamespace
        from asterielle.magic import Magic

        detail = self.detail(project)
        goal = detail['goals'][0]
        objective = uuid4().hex
        active = []
        plans = {}
        for path in receipts:
            link = json.loads((path.parent.parent/'session.json').read_text())['plan_visit']
            visit = dict(id=link['entry'], objective=objective, project=project, goal=goal['id'],
                         name='Panel fixture', centre=link['field'], capture=dict(filter=link['filter'],seconds=10))
            plans[link['session']] = link['plan']
            active.append(dict(session=link['session'],visit=visit))
        observe = SimpleNamespace(recorded_root=self.projects.physical_root)
        settings = SimpleNamespace(read=lambda:({'sites':[]},0))
        def reopen():
            return Magic(self.root,observe,self.reopen_physical(),settings,None,background=False)

        magic = reopen()
        basis = dict(projects={project:[detail['version'],detail['generation'],detail['digest'],False,'physical']},
                     withdrawn={project:0})
        programme = dict(visits=[a['visit'] for a in active],
                         request=dict(wishes=[dict(kind='project',id=objective,project=project,goal=goal['id'])]))
        run = dict(id=uuid4().hex,state='running',kind='physical',authorization='active',intent=None,
                   cursor=0,current=None,cleanup=None,records=[],approved_basis=basis,programme=programme)
        magic.persist(dict(version=1,current=run,weather={}))
        for visit in active:
            magic.update(state='pausing',intent='paused',current=visit,binding_plan=plans[visit['session']])
            magic.finish_intent(dict(phase='disconnected',error=None),False)
        return magic,reopen

    def test_magic_visit_results_keep_stack_counts_on_linked_shutter_conflict(self):
        from asterielle import wish

        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        _, first, _ = self.physical_visit_fixture(project, samples=7)
        _, second, _ = self.physical_visit_fixture(project, second=2, samples=9)
        folder = second.parent.parent
        journal, receipt = folder/'frames.jsonl', folder/'session.json'
        journal.write_text(journal.read_text()+json.dumps(dict(accepted=False,rejection='fixture'))+'\n')
        report = json.loads(receipt.read_text())
        report['stats'].update(rejected=1,nominal_integration_seconds=10)
        receipt.write_text(json.dumps(report))
        originals = {p:p.read_bytes() for p in (first,second,journal,receipt)}

        magic,reopen = self.magic_display_fixture(project,[first,second])
        for coordinator in (magic,reopen()):
            run = coordinator.snapshot()['run']
            self.assertEqual((run['state'],run['authorization']),('held','revoked'))
            credited,conflict = run['records']
            self.assertEqual(credited['accepted_seconds'],10)
            self.assertEqual(conflict['accepted_seconds'],0)
            self.assertIn('shutter overlap',conflict['reason'])
            self.assertEqual(conflict['accepted'],1)
            self.assertEqual((conflict['rejected'],conflict['nominal_image_seconds']),(1,10))
            with self.assertRaises(wish.Changed):
                coordinator.command('resume',run['id'])
        g = self.detail(project)['goals'][0]
        self.assertEqual((g['physical'],g['nominal']),(10,20))
        self.assertEqual({p:p.read_bytes() for p in originals},originals)

    def test_magic_physical_frame_counts_require_matching_receipt_provenance(self):
        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        _, original, _ = self.physical_visit_fixture(project)
        receipt = original.parent.parent/'session.json'
        report = json.loads(receipt.read_text())
        report['source'] = 'recorded'
        report['stats']['nominal_integration_seconds'] = 10
        receipt.write_text(json.dumps(report))

        magic,_ = self.magic_display_fixture(project,[original])
        run = magic.snapshot()['run']
        record, = run['records']
        self.assertEqual((run['state'],run['authorization']),('held','revoked'))
        self.assertEqual((record['accepted'],record['rejected'],record['accepted_seconds']),(None,None,0))
        self.assertNotIn('nominal_image_seconds',record)

    def test_magic_paused_display_tracks_project_withdrawal_before_resume_and_restart(self):
        from asterielle import wish

        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        _, original, _ = self.physical_visit_fixture(project)
        journal = original.parent.parent/'frames.jsonl'
        original_bytes = original.read_bytes()
        magic,reopen = self.magic_display_fixture(project,[original])
        run = magic.snapshot()['run']
        self.assertEqual((run['state'],run['authorization'],run['records'][0]['accepted_seconds']),
                         ('paused','active',10))
        journal_bytes = (self.root/'magic-run.json').read_bytes()
        with patch.object(magic.projects,'physical_evidence',side_effect=OSError):
            unreadable = magic.snapshot()['run']
            self.assertEqual(unreadable['state'],'paused')
            self.assertIsNone(unreadable['records'][0]['accepted_seconds'])
            self.assertEqual(unreadable['records'][0]['accepted'],1)
            self.assertIn('could not be read',unreadable['credit_warning'])
        # A separate Projects connection rechecks the retained physical receipt.
        journal.rename(journal.with_suffix('.retained'))
        self.reopen_physical().recover(project)
        goal = self.detail(project)['goals'][0]
        self.assertEqual((goal['physical'],goal['nominal']),(0,0))
        shown = magic.snapshot()['run']
        self.assertEqual(shown['state'],'paused')
        record = shown['records'][0]
        self.assertEqual(record['accepted_seconds'],0)
        self.assertEqual((record['accepted'],record['withdrawn_seconds']),(1,10))
        self.assertIn('Physical project evidence changed',shown['credit_warning'])
        self.assertEqual((self.root/'magic-run.json').read_bytes(),journal_bytes)
        self.assertEqual(magic.run['records'][0]['accepted_seconds'],10)

        # Restart and explicit Resume both perform the existing authorization check.
        stopped = reopen()
        with self.assertRaises(wish.Changed):
            magic.command('resume',run['id'])
        for coordinator in (magic,stopped,reopen()):
            run = coordinator.snapshot()['run']
            self.assertEqual((run['state'],run['authorization']),('held','revoked'))
            self.assertEqual(run['records'][0]['withdrawn_seconds'],10)
            self.assertFalse(coordinator.lease)
        self.assertEqual(original.read_bytes(),original_bytes)

    def test_magic_stop_preserves_withdrawal_with_or_without_a_paused_poll(self):
        from asterielle import wish

        for poll in (False, True):
            with self.subTest(poll=poll):
                self.projects = self.reopen_physical()
                project = self.create(mode='physical')
                start = 60 if poll else 0
                _, first, _ = self.physical_visit_fixture(project, second=start, samples=12+poll)
                _, second, _ = self.physical_visit_fixture(project, second=start+20, samples=33+poll)
                journal = first.parent.parent/'frames.jsonl'
                retained = journal.with_suffix('.retained')
                originals = {path:path.read_bytes() for path in (first, second, journal)}
                magic,reopen = self.magic_display_fixture(project,[first,second])

                journal.rename(retained)
                try:
                    self.reopen_physical().recover(project)
                finally:
                    retained.rename(journal)
                if poll:
                    paused = magic.snapshot()['run']
                    self.assertEqual(paused['state'],'paused')
                    self.assertEqual(paused['records'][0]['withdrawn_seconds'],10)

                def unavailable(*_):
                    # Stop has already saved revocation when the display
                    # attempts to consult the ledger.
                    durable = magic.journal.load()['current']
                    self.assertEqual((durable['state'],durable['authorization']),('stopped','revoked'))
                    raise OSError('fixture ledger unavailable')

                run_id = magic.run['id']
                with patch.object(magic.projects,'physical_evidence',side_effect=unavailable):
                    stopped = magic.command('stop',run_id)['run']
                    self.assertEqual([row['accepted_seconds'] for row in stopped['records']],[None,None])
                    self.assertIn('could not be read',stopped['credit_warning'])
                durable = (self.root/'magic-run.json').read_bytes()
                for coordinator in (magic,reopen()):
                    run = coordinator.snapshot()['run']
                    self.assertEqual((run['state'],run['authorization']),('stopped','revoked'))
                    withdrawn, valid = run['records']
                    self.assertEqual((withdrawn['accepted'],withdrawn['accepted_seconds'],withdrawn['withdrawn_seconds']),
                                     (1,0,10))
                    self.assertEqual(valid['accepted_seconds'],10)
                    self.assertIn('Physical project evidence changed',run['credit_warning'])
                    self.assertEqual(coordinator.run['records'][0]['accepted_seconds'],10)
                    with self.assertRaises(wish.Changed):
                        coordinator.command('resume',run_id)
                    self.assertFalse(coordinator.lease)
                self.assertEqual((self.root/'magic-run.json').read_bytes(),durable)
                goal = self.detail(project)['goals'][0]
                self.assertEqual((goal['physical'],goal['nominal']),(10,10))
                self.assertEqual({path:path.read_bytes() for path in originals},originals)

    def test_magic_slow_display_read_leaves_stop_free_to_revoke(self):
        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        _, original, _ = self.physical_visit_fixture(project)
        magic,_ = self.magic_display_fixture(project,[original])
        read = magic.projects.physical_evidence
        polling, release_poll = Event(), Event()

        def read_evidence(*args):
            if not polling.is_set():
                polling.set()
                if not release_poll.wait(5):
                    raise AssertionError('display fixture did not release the polling read')
            return read(*args)

        with patch.object(magic.projects,'physical_evidence',side_effect=read_evidence):
            with ThreadPoolExecutor(2) as workers:
                poll = workers.submit(magic.snapshot)
                try:
                    self.assertTrue(polling.wait(5))
                    stop = workers.submit(magic.command,'stop',magic.run['id'])
                    stopped = stop.result(timeout=2)['run']
                    self.assertEqual((stopped['state'],stopped['authorization']),('stopped','revoked'))
                    self.assertFalse(poll.done())
                finally:
                    release_poll.set()
                poll.result(timeout=5)
        self.assertEqual(magic.journal.load()['current']['authorization'],'revoked')

    def test_nominal_samples_are_unique_and_do_not_change_verified_balance(self):
        self.projects = self.reopen_physical()
        project, other = self.create(mode='physical'), self.create(mode='physical')
        first, path, row = self.physical_visit_fixture(project, timed=False)
        second, _, _ = self.physical_visit_fixture(other, second=20, timed=False)
        folder = path.parent.parent
        journal, receipt = folder/'frames.jsonl', folder/'session.json'
        journal.write_text(journal.read_text()+json.dumps(dict(accepted=False, rejection='test'))+'\n')
        report = json.loads(receipt.read_text())
        report['stats']['rejected'] = 1
        receipt.write_text(json.dumps(report))
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(self.projects.index, [first, second]))
        self.projects = self.reopen_physical()
        goals = [self.detail(key)['goals'][0] for key in (project, other)]
        self.assertEqual(sum(goal['nominal'] for goal in goals), 10)
        self.assertTrue(all(goal['physical']==0 and goal['remaining']==120 for goal in goals))
        self.assertEqual(sum(goal['nominal_remaining'] for goal in goals), 230)
        self.assertEqual(self.projects.physical_evidence([project,other], [first,second])[1], {})

        # A later device-verified claim takes precedence over any estimate.
        verified, _, _ = self.physical_visit_fixture(other, second=40)
        self.projects.index(verified)
        goals = [self.detail(key)['goals'][0] for key in (project, other)]
        self.assertEqual([goal['nominal'] for goal in goals], [0,10])
        self.assertEqual(goals[1]['physical'], 10)
        self.assertEqual(goals[1]['remaining'], 110)

    def test_physical_programme_binding_keeps_reviewed_wall_and_exact_capture_settings(self):
        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        detail = self.detail(project)
        goal = detail['goals'][0]
        visit = dict(id=str(uuid4()), target_id=goal['field'], duration_minutes=4, notes='', assignment=None,
                     capture=dict(filter=goal['filter'],seconds=goal['seconds']),wall_budget=True)
        group = dict(project=project,version=detail['version'],generation=detail['generation'],
                     rows=[dict(goal=goal['id'],visit=visit)])
        payload = dict(plan=self.plan,mode='physical',groups=[group])
        too_long = deepcopy(payload)
        too_long['groups'][0]['rows'][0]['visit']['duration_minutes']=5
        with self.assertRaisesRegex(ValueError,'estimated frame cadence'):
            self.write('bind-programme',too_long)
        self.assertEqual(self.write('bind-programme',payload)['linked'], [visit['id']])
        explicit = deepcopy(payload)
        transferred = explicit['groups'][0]['rows'][0]['visit']
        transferred.update(id=str(uuid4()),duration_minutes=2,integration_goal_seconds=60)
        self.assertEqual(self.write('bind-programme',explicit)['linked'], [transferred['id']])
        invalid = deepcopy(explicit)
        bad = invalid['groups'][0]['rows'][0]['visit']
        bad.update(id=str(uuid4()),integration_goal_seconds=80)
        with self.assertRaisesRegex(ValueError,'integration goal does not fit'):
            self.write('bind-programme',invalid)
        self.assertEqual(self.detail(project)['goals'][0]['remaining'],120)

    def test_nominal_withdrawal_and_restart_keep_the_original_reserved(self):
        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        session, path, _ = self.physical_visit_fixture(project, timed=False)
        self.projects.index(session)
        self.assertEqual(self.detail(project)['goals'][0]['nominal'], 10)
        original = path.read_bytes()
        journal = path.parent.parent/'frames.jsonl'
        journal.write_text(journal.read_text()+'\n')
        generation = self.detail(project)['generation']
        self.projects = self.reopen_physical()
        self.projects.recover(project)
        self.assertEqual(self.detail(project)['goals'][0]['nominal'], 0)
        self.assertEqual(self.detail(project)['generation'], generation)
        duplicate, _, _ = self.physical_visit_fixture(project, second=20, timed=False)
        self.projects.index(duplicate)
        self.assertEqual(self.detail(project)['goals'][0]['nominal'], 0)
        self.assertEqual(path.read_bytes(), original)

    def test_restart_recovers_pending_receipt_and_checks_current_manual_estimate(self):
        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        _, path, _ = self.physical_visit_fixture(project, timed=False)
        self.assertEqual(self.detail(project)['goals'][0]['nominal'],0)
        self.projects = self.reopen_physical()
        self.projects.recover_pending_physical(project)
        detail = self.detail(project)
        goal = detail['goals'][0]
        self.assertEqual((goal['nominal'],goal['physical'],goal['remaining']), (10,0,120))
        request = dict(project=project, mode='physical', plan=self.plan, version=detail['version'],
                       generation=detail['generation'], rows=[dict(goal=goal['id'],minutes=1,excess=False)],
                       nominal_review={goal['id']:10})
        batch = self.write('prepare',request)
        self.assertEqual(batch['visits'][0]['duration_minutes'],1)
        receipt = path.parent.parent/'session.json'
        receipt.rename(receipt.with_suffix('.saved'))
        self.projects.recover(project)
        with self.assertRaisesRegex(Conflict,'Nominal project progress changed'):
            self.write('prepare',request)
        self.assertEqual(path.read_bytes()[:6],b'SIMPLE')

    def test_nominal_handoff_revalidates_omission_through_retry_resume_and_confirm(self):
        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        session, path, _ = self.physical_visit_fixture(project, timed=False)
        self.projects.index(session)
        detail = self.detail(project)
        omitted, selected = detail['goals'][:2]
        self.assertEqual((omitted['nominal'], omitted['physical']), (10, 0))
        request = dict(project=project, mode='physical', plan=self.plan, version=detail['version'],
                       generation=detail['generation'], rows=[dict(goal=selected['id'], minutes=1, excess=False)],
                       nominal_review={omitted['id']:10})
        attempt = uuid4().hex
        batch = self.write('prepare', request, attempt)
        confirmed_control = self.write('prepare', request)
        self.assertEqual(self.confirm(confirmed_control, detail)['visits'], confirmed_control['visits'])
        resume = dict(batch=batch['batch'], plan=self.plan, version=detail['version'],
                      generation=detail['generation'], mode='physical', excess=False)
        resume_id = uuid4().hex
        self.projects = self.reopen_physical()
        self.assertEqual(self.write('resume', resume, resume_id), batch)
        self.assertEqual(self.write('prepare', request, attempt), batch)

        original = path.read_bytes()
        receipt = path.parent.parent/'session.json'
        receipt.rename(receipt.with_suffix('.saved'))
        self.projects = self.reopen_physical()
        with self.assertRaisesRegex(Conflict, 'Nominal project progress changed'):
            self.write('prepare', request, attempt)
        self.assertEqual(self.detail(project)['generation'], detail['generation'])
        with self.assertRaisesRegex(Conflict, 'Nominal project progress changed'):
            self.write('resume', resume, resume_id)
        with self.assertRaisesRegex(Conflict, 'Nominal project progress changed'):
            self.confirm(batch, detail)
        [pending] = self.projects.handoff(project, self.plan)
        self.assertEqual(pending, batch)
        entry = batch['visits'][0]['id']
        self.assertFalse(self.projects.links(self.plan, [dict(id=entry,revision=None)])[entry]['confirmed'])
        self.assertEqual(self.detail(project)['goals'][0]['nominal'], 0)
        self.assertEqual(path.read_bytes(), original)
        # An already confirmed handoff remains an idempotent receipt.
        self.assertEqual(self.confirm(confirmed_control, detail)['visits'], confirmed_control['visits'])
        ordinary = self.write('prepare', {k:v for k,v in request.items() if k!='nominal_review'})
        self.assertEqual(self.confirm(ordinary, detail)['visits'], ordinary['visits'])

    def test_nominal_review_checks_receipts_beyond_recovery_page(self):
        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        paths = []
        for i in range(14):
            session, path, _ = self.physical_visit_fixture(project, timed=False, second=20*i, samples=i,
                                                           goal_index=int(i==13))
            self.projects.index(session)
            paths.append(path)
        detail = self.detail(project)
        goal = detail['goals'][0]
        self.assertEqual((goal['nominal'], goal['physical']), (130, 0))
        request = dict(project=project, mode='physical', plan=self.plan, version=detail['version'],
                       generation=detail['generation'], rows=[dict(goal=goal['id'],minutes=1,excess=False)],
                       nominal_review={goal['id']:130})
        # Rotating recovery can leave the thirteenth relevant receipt untouched.
        receipt = paths[12].parent.parent/'session.json'
        receipt.rename(receipt.with_suffix('.saved'))
        self.projects = self.reopen_physical()
        with self.assertRaisesRegex(Conflict, 'Nominal project progress changed'):
            self.write('prepare', request)
        self.assertEqual(self.detail(project)['goals'][0]['nominal'], 120)
        self.assertEqual(self.projects.handoff(project, self.plan), [])
        request['nominal_review'][goal['id']] = 120
        self.assertEqual(self.write('prepare',request)['visits'][0]['duration_minutes'],1)

    def test_pending_nominal_confirmation_checks_the_saved_receipt(self):
        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        session, path, _ = self.physical_visit_fixture(project, timed=False)
        self.projects.index(session)
        detail = self.detail(project)
        goal = detail['goals'][0]
        request = dict(project=project, mode='physical', plan=self.plan, version=detail['version'],
                       generation=detail['generation'], rows=[dict(goal=goal['id'],minutes=1,excess=False)],
                       nominal_review={goal['id']:10})
        batch = self.write('prepare', request)
        receipt = path.parent.parent/'session.json'
        receipt.rename(receipt.with_suffix('.saved'))
        self.projects = self.reopen_physical()
        with self.assertRaisesRegex(Conflict, 'Nominal project progress changed'):
            self.confirm(batch, detail)
        self.assertEqual(self.projects.handoff(project, self.plan), [batch])
        self.assertEqual(self.detail(project)['goals'][0]['nominal'], 0)
        self.assertTrue(path.is_file())

    def test_legacy_unconfirmed_physical_handoff_requires_review(self):
        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        request_id = uuid4().hex
        detail = self.detail(project)
        goal = detail['goals'][0]
        request = dict(project=project, plan=self.plan, version=detail['version'], mode='physical',
                       generation=detail['generation'], rows=[dict(goal=goal['id'], minutes=1, excess=False)])
        batch = self.write('prepare', request, request_id)
        with self.projects.db(True) as db:
            db.execute('DELETE FROM project_handoff_reviews WHERE batch=?', (batch['batch'],))
        self.projects = self.reopen_physical()
        with self.assertRaisesRegex(Conflict, 'no saved nominal review'):
            self.write('prepare',request,request_id)
        with self.assertRaisesRegex(Conflict, 'no saved nominal review'):
            self.confirm(batch,detail)
        self.assertEqual(self.projects.handoff(project, self.plan), [batch])
        fresh = self.write('prepare',request)
        self.assertEqual(self.confirm(fresh,detail)['visits'],fresh['visits'])

    def test_nominal_handoff_declines_incomplete_coverage(self):
        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        session, path, _ = self.physical_visit_fixture(project, timed=False)
        self.projects.index(session)
        detail = self.detail(project)
        goal = detail['goals'][0]
        request = dict(project=project, mode='physical', plan=self.plan, version=detail['version'],
                       generation=detail['generation'], rows=[dict(goal=goal['id'],minutes=1,excess=False)],
                       nominal_review={goal['id']:10})
        with patch('asterielle.projects.NOMINAL_REVIEW_LIMIT',0):
            with self.assertRaisesRegex(Conflict, 'Too many relevant receipts'):
                self.write('prepare',request)
        with patch('asterielle.projects.NOMINAL_REVIEW_SECONDS',0):
            with self.assertRaisesRegex(Conflict, 'could not all be checked'):
                self.write('prepare',request)
        refresh = self.projects.refresh_nominal_handoff
        def add_pending(action, key, value, signature):
            checked = refresh(action, key, value, signature)
            if value is request:
                self.physical_visit_fixture(project, timed=False, second=20, samples=2)
            return checked
        with patch.object(self.projects, 'refresh_nominal_handoff', side_effect=add_pending):
            with self.assertRaisesRegex(Conflict, 'could not all be checked'):
                self.write('prepare',request)
        self.assertFalse(self.projects.handoff(project, request['plan']))
        self.assertEqual(self.detail(project)['goals'][0]['nominal'], 10)
        self.assertTrue(path.is_file())

    def test_untimed_physical_pause_and_restart_index_nominal_while_revoking(self):
        from types import SimpleNamespace
        from asterielle import wish
        from asterielle.magic import Magic

        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        session, path, _ = self.physical_visit_fixture(project, timed=False)
        original = path.read_bytes()
        report = json.loads((path.parent.parent/'session.json').read_text())
        link = report['plan_visit']
        goal = self.detail(project)['goals'][0]
        objective = uuid4().hex
        visit = dict(id=link['entry'], objective=objective, project=project, goal=goal['id'],
                     name='Panel fixture', centre=link['field'], capture=dict(filter=link['filter'],seconds=10))
        run = dict(id=uuid4().hex, state='pausing', kind='physical', authorization='active', intent='paused',
                   cursor=0, current=dict(session=session,visit=visit), cleanup=None, records=[],
                   binding_plan=link['plan'], programme=dict(visits=[visit],request=dict(wishes=[])))
        observe = SimpleNamespace(recorded_root=self.projects.physical_root)
        def reopen():
            return Magic(self.root,observe,self.reopen_physical(),None,None,background=False)
        magic = reopen()
        magic.persist(dict(version=1,current=run,weather={}))
        magic = reopen()
        self.assertEqual((magic.run['state'],magic.run['authorization']), ('held','revoked'))
        self.assertEqual(magic.run['records'][0]['accepted_seconds'],0)
        detail = self.detail(project)
        self.assertEqual(detail['sessions'][0]['status'],'review')
        g = detail['goals'][0]
        self.assertEqual((g['nominal'],g['physical'],g['remaining']),(10,0,120))
        with self.assertRaises(wish.Changed):
            magic.command('resume',run['id'])
        self.assertEqual(reopen().run['authorization'],'revoked')
        self.assertEqual(path.read_bytes(),original)

    def test_partial_physical_credit_withdraws_when_timing_evidence_changes(self):
        from hashlib import sha256

        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        _, path, row = self.physical_visit_fixture(project, check_centre=True)
        for _ in range(2):
            self.projects = self.reopen_physical()
            self.projects.recover(project)
            self.assertEqual(self.detail(project)['goals'][0]['physical'],10)
            self.assertEqual(self.detail(project)['goals'][1]['physical'],0)
        journal = path.parent.parent/'frames.jsonl'
        journal.write_text(json.dumps(dict(row,commanded_at=None))+'\n')
        self.projects.recover(project)
        self.assertEqual(self.detail(project)['goals'][0]['physical'],0)
        self.assertEqual(self.detail(project)['sessions'][0]['status'],'review')
        self.assertEqual(sha256(path.read_bytes()).hexdigest(),row['verified_field']['original_sha256'])

    def test_physical_sample_claim_survives_visit_project_and_withdrawal(self):
        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        first, path, _ = self.physical_visit_fixture(project)
        self.projects.index(first)
        before = path.read_bytes()
        for seconds, samples in [(20, 1), (40, 2)]:
            session, _, _ = self.physical_visit_fixture(project, second=seconds, samples=samples)
            self.reopen_physical().index(session)
        self.assertEqual(self.detail(project)['goals'][0]['physical'], 20)
        self.assertEqual([r['status'] for r in self.detail(project)['sessions']], ['final','review','final'])
        self.write('archive', dict(project=project, version=1, archived=True))
        (path.parent.parent/'frames.jsonl').rename(path.parent.parent/'retained-journal.jsonl')
        other = self.create(mode='physical')
        duplicate, _, _ = self.physical_visit_fixture(other, second=60, goal_index=3)
        restored = self.reopen_physical()
        restored.recover(project)
        restored.index(duplicate)
        self.assertEqual(self.detail(project)['withdrawn_receipts'], 1)
        self.assertEqual(self.detail(other)['goals'][3]['physical'], 0)
        self.assertEqual(self.detail(other)['sessions'][0]['status'], 'review')
        self.assertEqual(path.read_bytes(), before)

    def test_distinct_physical_receipts_cannot_claim_one_raster_concurrently(self):
        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        ids = [self.physical_visit_fixture(project, second=second)[0] for second in (0,20)]
        with ThreadPoolExecutor(2) as workers:
            list(workers.map(lambda session: self.reopen_physical().index(session), ids))
        self.reopen_physical().recover(project)
        self.assertEqual(self.detail(project)['goals'][0]['physical'], 10)
        self.assertCountEqual([r['status'] for r in self.detail(project)['sessions']], ['final','review'])

    def test_shutter_chronology_across_visits_projects_and_withdrawal(self):
        self.projects = self.reopen_physical()
        original = self.create(mode='physical')
        first, path, _ = self.physical_visit_fixture(original)
        self.projects.index(first)
        pixels = path.read_bytes()

        other = self.create(mode='physical')
        for second, samples in [(0, 2), (2, 3), (11, 4)]:
            session, _, _ = self.physical_visit_fixture(other, second=second, samples=samples, goal_index=3)
            self.reopen_physical().index(session)
        for _ in range(2):
            restored = self.reopen_physical()
            restored.recover(other)
            detail = restored.detail(other)
            self.assertEqual(detail['goals'][3]['physical'], 10)
            self.assertEqual([s['status'] for s in detail['sessions']], ['final','review','review'])
            self.assertIn('shutter overlap', detail['sessions'][1]['review_reason'])
        self.assertEqual(self.detail(original)['goals'][0]['physical'], 10)

        # Withdrawing credit keeps the old exposure identity and time reserved.
        journal = path.parent.parent/'frames.jsonl'
        journal.rename(journal.with_suffix('.retained'))
        restored.recover(original)
        self.assertEqual(self.detail(original)['withdrawn_receipts'], 1)
        conflict, _, _ = self.physical_visit_fixture(other, second=6, samples=5, goal_index=3)
        restored.index(conflict)
        self.assertEqual(self.detail(other)['goals'][3]['physical'], 10)
        self.assertEqual(self.detail(other)['sessions'][0]['status'], 'review')
        self.assertEqual(path.read_bytes(), pixels)

    def test_overlapping_receipts_cannot_be_credited_concurrently(self):
        from threading import Barrier

        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        sessions = [self.physical_visit_fixture(project, second=i*2, samples=i+1)[0] for i in range(2)]
        ready = Barrier(2, timeout=5)

        def index(session):
            ledger = self.reopen_physical()
            ready.wait()
            ledger.index(session)

        with ThreadPoolExecutor(2) as workers:
            list(workers.map(index, sessions))
        restored = self.reopen_physical()
        restored.recover(project)
        detail = restored.detail(project)
        self.assertEqual(detail['goals'][0]['physical'], 10)
        self.assertCountEqual([r['status'] for r in detail['sessions']], ['final','review'])
        with restored.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM physical_exposure_claims').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT count(*) FROM physical_exposure_times').fetchone()[0], 1)

    def test_raster_only_ledger_recovers_chronology_in_pin_order(self):
        from hashlib import sha256
        from asterielle.physical_visit import accepted_exposures
        from asterielle.projects import digest

        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        first, _, _ = self.physical_visit_fixture(project)
        self.projects.index(first)
        later, path, _ = self.physical_visit_fixture(project, second=2, samples=2)
        folder = path.parent.parent
        body = (folder/'session.json').read_bytes()
        report = json.loads(body)
        seconds, evidence, exposures = accepted_exposures(folder, report, report['plan_visit'])
        signature = digest([sha256(body).hexdigest(), evidence])
        with self.projects.db(True) as db:
            # Reproduce a previously credited, raster-only ledger.
            db.execute('DROP TABLE physical_exposure_times')
            db.execute("UPDATE project_sessions SET status='final',credit=?,digest=?,document='{}' WHERE id=?",
                       (seconds, signature, later))
            db.execute('INSERT INTO physical_exposure_claims VALUES (?,?,?)',
                       (next(iter(exposures)), later, signature))
        restored = self.reopen_physical()
        restored.index(later)
        detail = restored.detail(project)
        self.assertEqual(detail['goals'][0]['physical'], 10)
        self.assertEqual(detail['withdrawn_receipts'], 1)
        self.assertEqual([(row['id'], row['status']) for row in detail['sessions']],
                         [(later,'review'), (first,'final')])
        self.assertIn('shutter overlap', detail['sessions'][0]['review_reason'])

    def test_preupgrade_physical_credit_is_rechecked_before_new_claim(self):
        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        first, _, _ = self.physical_visit_fixture(project)
        self.projects.index(first)
        with self.projects.db(True) as db:
            db.execute('DROP TABLE physical_exposure_times')
            db.execute('DROP TABLE physical_exposure_claims')
        duplicate, _, _ = self.physical_visit_fixture(project, second=20)
        self.reopen_physical().index(duplicate)
        self.assertEqual(self.detail(project)['goals'][0]['physical'], 10)
        self.assertEqual([r['status'] for r in self.detail(project)['sessions']], ['review','final'])
        with self.projects.db() as db:
            self.assertEqual([r[0] for r in db.execute('SELECT session FROM physical_exposure_claims')], [first])

    def test_unlinked_physical_claim_shares_identity_with_projects(self):
        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        session, path, _ = self.physical_visit_fixture(project)
        folder = path.parent.parent
        report = json.loads((folder/'session.json').read_text())
        from asterielle.physical_visit import accepted_exposures
        _, _, exposures = accepted_exposures(folder, report, report['plan_visit'])
        other = uuid4().hex
        self.assertTrue(self.projects.claim_unlinked_physical(other, 'receipt', exposures))
        restored = self.reopen_physical()
        self.assertTrue(restored.claim_unlinked_physical(other, 'receipt', exposures))
        self.assertFalse(restored.claim_unlinked_physical(other, 'changed receipt', exposures))
        restored.index(session)
        self.assertEqual(self.detail(project)['goals'][0]['physical'], 0)
        self.assertEqual(self.detail(project)['sessions'][0]['status'],'review')

    def test_unlinked_and_project_visits_share_camera_chronology(self):
        from asterielle.physical_visit import accepted_exposures

        self.projects = self.reopen_physical()
        project = self.create(mode='physical')
        first, _, _ = self.physical_visit_fixture(project)
        self.projects.index(first)

        def evidence(second, samples):
            session, path, _ = self.physical_visit_fixture(project, second=second, samples=samples)
            folder = path.parent.parent
            report = json.loads((folder/'session.json').read_text())
            _, _, exposures = accepted_exposures(folder, report, report['plan_visit'])
            return session, exposures

        _, overlap = evidence(2, 2)
        self.assertFalse(self.projects.claim_unlinked_physical(uuid4().hex, 'earlier claim', overlap))
        _, clear = evidence(11, 3)
        self.assertTrue(self.projects.claim_unlinked_physical(uuid4().hex, 'later claim', clear))
        conflict, _ = evidence(13, 4)
        self.reopen_physical().index(conflict)
        self.assertEqual(self.detail(project)['goals'][0]['physical'], 10)
        self.assertIn('shutter overlap', self.detail(project)['sessions'][0]['review_reason'])

    def test_inert_receipts_mode_isolation_and_invalid_report(self):
        batch, detail = self.prepare(confirm=False)
        lease, target = self.pin(batch['visits'][0])
        self.report(lease,target,6)
        self.projects.index(lease['session'])
        self.assertEqual(self.detail()['sessions'],[])
        bad = deepcopy(batch)
        bad['visits'][0]['duration_minutes'] = 2
        with self.assertRaises(ValueError):
            self.confirm(bad,detail)
        self.assertEqual(self.projects.handoff(self.project,self.plan),[batch])
        self.confirm(batch,detail)
        link,target=self.pin(batch['visits'][0])
        self.report(link,target,6,source='alpaca')
        self.projects.index(link['session'])
        self.assertEqual(self.detail()['sessions'][0]['status'],'review')
        self.assertEqual(self.detail()['goals'][0]['simulated'],0)
        physical=self.create(mode='physical')
        other,_=self.prepare(project=physical)
        link,target=self.pin(other['visits'][0])
        self.report(link,target,6)
        self.projects.index(link['session'])
        self.assertEqual(self.detail(physical)['sessions'],[])

    def test_compare_and_swap_edit_adopt_and_exact_geometry(self):
        detail=self.detail()
        payload=dict(project=self.project,version=1,name='Renamed goals',goals=self.goals)
        def edit(_):
            try:
                return self.write('edit',payload)['version']
            except Conflict:
                return 'stale'
        with ThreadPoolExecutor(2) as workers:
            self.assertCountEqual(list(workers.map(edit,range(2))),[2,'stale'])
        old=self.detail()
        self.assertEqual([g['id'] for g in old['goals']],[g['id'] for g in detail['goals']])
        updated=self.compositions.save(dict(self.definition,action='revise',base_field=self.record['field_id'],pa_deg=36,
                                       mosaic=dict(width_deg=3.5,height_deg=5.2,overlap=.2)),self.source)
        self.assertEqual(self.detail()['root'],self.record['field_id'])
        self.write('adopt',dict(project=self.project,version=2,name='Coast II',field=updated['field_id'],
                   goals=[dict(g,field=p['field_id']) for g,p in zip(self.goals,updated['mosaic']['panels'])]))
        now=self.detail()
        self.assertEqual(now['root'],updated['field_id'])
        self.assertTrue({g['id'] for g in now['goals']}.isdisjoint(g['id'] for g in detail['goals']))
        self.assertEqual(self.projects.detail(self.project,version=1)['root'],self.record['field_id'])
        self.assertEqual(self.compositions.resolve([self.record['field_id']])[self.record['field_id']][0],self.record)

    def test_split_start_guard_and_reviewed_child_bindings(self):
        batch,_=self.prepare(minutes=2)
        visit=batch['visits'][0]
        key=visit_revisions.visit_key(self.plan,visit['id'])
        split=visit_revisions.commit_split(self.projects.virtual_root,key,2,1,lambda:False)
        new=split['revision']
        with self.assertRaises(RuntimeError):
            self.pin(visit)
        first=dict(visit,duration_minutes=1,visit_revision=new)
        child=dict(visit,id=new,duration_minutes=1)
        with self.assertRaises(ValueError):
            self.write('split',dict(plan=self.plan,entry=visit['id'],revision=new,
                                    visits=[first,dict(child,capture=dict(filter='lp',seconds=60))]))
        request=dict(plan=self.plan,entry=visit['id'],revision=new,visits=[first,child])
        self.assertTrue(self.write('split',request)['linked'])
        self.assertTrue(self.write('split',request)['linked'])
        for candidate in (first,child):
            link,target=self.pin(candidate)
            self.report(link,target,3)
            self.projects.index(link['session'])
        self.assertEqual(self.detail()['goals'][0]['simulated'],60)
        with self.assertRaises(RuntimeError):
            visit_revisions.commit_split(self.projects.virtual_root,
                                         visit_revisions.visit_key(self.plan,first['id'],new),2,1,lambda:False)

    def test_deferred_split_review_verifies_full_lineage(self):
        self.write('edit',dict(project=self.project,version=1,name='Repeated',
                               goals=[dict(goal,minutes=60) for goal in self.goals]))
        visit=self.prepare(minutes=60)[0]['visits'][0]

        def split(item, first):
            key=visit_revisions.visit_key(self.plan,item['id'],item.get('visit_revision'))
            proof=visit_revisions.commit_split(self.projects.virtual_root,key,item['duration_minutes'],first,lambda:False)
            child=proof['revision']
            rest=dict(item,id=child,duration_minutes=proof['total']-first)
            rest.pop('visit_revision',None)
            return dict(item,visit_revision=child,duration_minutes=first),rest

        retained,other=split(visit,40)
        first,second=split(retained,15)
        third,fourth=split(other,8)
        current=[first,second,third,fourth]
        reopened=Projects(self.compositions,self.projects.virtual_root)
        links=reopened.links(self.plan,[dict(id=v['id'],revision=v.get('visit_revision')) for v in current])
        self.assertEqual(len(links),4)
        self.assertTrue(all(row['split_pending'] for row in links.values()))
        request=dict(plan=self.plan,entry=second['id'],revision=None,visits=current)
        with self.assertRaisesRegex(ValueError,'split tree'):
            self.write('split',dict(request,visits=[retained,second,third,fourth]))
        with self.assertRaisesRegex(ValueError,'settings'):
            self.write('split',dict(request,visits=[dict(first,capture={'filter':'lp','seconds':60}),*current[1:]]))
        request_id=uuid4().hex
        with ThreadPoolExecutor(2) as workers:
            self.assertEqual(list(workers.map(lambda _:reopened.mutate('split',request_id,request),range(2))),
                             [{'linked':True}]*2)
        self.assertEqual(sum(v['duration_minutes'] for v in current),60)
        for item in current:
            link,target=self.pin(item)
            self.report(link,target,1)
            self.projects.index(link['session'])
            self.projects.recover(self.project)
        self.assertEqual(self.detail()['goals'][0]['simulated'],40)

    def test_single_field_request_recovery_and_payload_conflict(self):
        field=self.compositions.save(self.definition,self.source)
        key=uuid4().hex
        payload=dict(field=field['field_id'],mode='simulator',reference=None,name='Single',
                     goals=[dict(self.goals[0],field=field['field_id'])])
        result=self.write('create',payload,key)
        self.assertEqual(self.write('create',payload,key),result)
        with self.assertRaises(Conflict):
            self.write('create',dict(payload,name='Another name'),key)
        batch,detail=self.prepare(project=result['id'],confirm=False)
        body=dict(batch=batch['batch'],plan=self.plan,version=1,generation=0,mode='simulator',excess=False)
        self.assertEqual(self.write('resume',body),batch)
        self.confirm(batch,detail)
        self.assertEqual(self.projects.handoff(result['id'],self.plan),[])

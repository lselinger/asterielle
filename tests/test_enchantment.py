# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace
from uuid import uuid4
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
import json

from asterielle import wish
from asterielle.acquisition import bound_exposure_start
from asterielle.compositions import Compositions
from asterielle.environment import DEFAULT_LIMITS, Environment, FRESH_SECONDS, site_binding
from asterielle.equipment_inspector import _identity
from asterielle.magic import Magic
from asterielle.projects import Projects, digest
from asterielle.physical_visit import PhysicalVisit, accepted_exposures
from asterielle.recorded_acquisition import Exposure
from asterielle.settings import SettingsStore, defaults
from asterielle.survey_store import SurveyStore
from asterielle.smart_runner import allocate, runtime
from asterielle.weather_preferences import WeatherPreferences


class WeatherPreferencesTests(TestCase):
    def test_same_site_preferences_persist_and_changed_site_reverts(self):
        with TemporaryDirectory() as root:
            site = dict(id='a',latitude=52,longitude=-106,timezone='America/Regina',elevation_m=500)
            limits = dict(DEFAULT_LIMITS, cloud_max=8)
            store = WeatherPreferences(root)
            self.assertFalse(store.preferences(site)['configured'])
            store.set_preferences(site,limits)
            self.assertEqual(WeatherPreferences(root).preferences(site), dict(configured=True,limits=limits))
            self.assertEqual(store.preferences(dict(site,latitude=51)),
                             dict(configured=False,limits=DEFAULT_LIMITS))
            with self.assertRaises(ValueError):
                store.set_preferences(site,dict(limits,cloud_max=101))
            self.assertEqual(store.preferences(site)['limits'],limits)


class PhysicalEvidenceTests(TestCase):
    def test_device_start_must_belong_to_current_command(self):
        start = datetime(2026,12,17,2,tzinfo=timezone.utc)
        sent = start + timedelta(milliseconds=250)
        received = start + timedelta(seconds=11)
        args = start.isoformat(), sent.isoformat(), received.isoformat(), 10
        self.assertEqual(bound_exposure_start(*args,previous=start-timedelta(seconds=12)),start)
        with self.assertRaises(ValueError):
            bound_exposure_start(*args,previous=start)
        for invalid in (
                (None,*args[1:]),
                (*args[:3],None),
                (*args[:3],float('nan')),
                (start.date().isoformat(),*args[1:]),
                (args[0],args[1],(received-timedelta(seconds=2)).isoformat(),10),
                (args[0],(sent+timedelta(seconds=2)).isoformat(),args[2],10),
                (start.isoformat(timespec='minutes'), *args[1:]),
                (start.isoformat(timespec='microseconds'), *args[1:]),
                (args[0], args[1], (received-timedelta(milliseconds=800)).isoformat(), 10),
                ((start+timedelta(seconds=7)).isoformat(),args[1],args[2],10)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                bound_exposure_start(*invalid)

    def test_camera_fits_preserves_whole_seconds_and_fractional_zero(self):
        from astropy.io import fits
        from asterielle.alpaca_observing import preserve_camera_fits
        from asterielle.preview import Pixels
        from struct import Struct

        with TemporaryDirectory() as directory:
            pixels = Pixels(2,2,memoryview(bytes(range(8))),Struct('<H'))
            for stamp in ('2026-12-17T02:00:00', '2026-12-17T02:00:00.000000'):
                with self.subTest(stamp=stamp):
                    path = Path(directory)/(str(len(stamp))+'.fits')
                    preserve_camera_fits(path, pixels, dict(source='native_alpaca',
                        captured_at=stamp+'+00:00', actual_exposure_seconds=10,
                        requested_exposure_seconds=10, command_sent_at='2026-12-17T02:00:00.900000+00:00',
                        received_at='2026-12-17T02:00:11.000000+00:00'))
                    header = fits.getheader(path)
                    self.assertEqual(header['DATE-OBS'], stamp)
                    if '.' in stamp:
                        with self.assertRaises(ValueError):
                            bound_exposure_start(header['DATE-OBS'], header['CMDSTART'],
                                                 header['DATE-REC'], header['EXPTIME'])
                    else:
                        bound_exposure_start(header['DATE-OBS'], header['CMDSTART'],
                                             header['DATE-REC'], header['EXPTIME'])

    def test_finalized_visit_rejects_unbound_timing_and_duplicate_raster(self):
        from hashlib import sha256
        from astropy.io import fits
        import numpy as np

        with TemporaryDirectory() as directory:
            folder = Path(directory)/('1'*32)
            originals = folder/'exposures'
            originals.mkdir(parents=True)
            link = dict(session=folder.name, seconds=10, filter='lp')
            stamp = datetime(2026,12,17,2,tzinfo=timezone.utc)
            report = dict(id=folder.name, source='alpaca', outcome='stopped', plan_visit=link,
                          stats=dict(accepted=2, integration_seconds=20), products=['fits'],
                          started_at=stamp.isoformat(), ended_at=(stamp+timedelta(seconds=30)).isoformat())
            journal = folder/'frames.jsonl'

            def exposure(name, start, pixel, *, command=None, received=None):
                path = originals/(name*32+'.fits')
                command = command if command is not None else start
                received = received if received is not None else start + timedelta(seconds=11)
                fits.PrimaryHDU(np.full((4,4), pixel, dtype=np.uint16), fits.Header({
                    'ORIGSRC':'ALPACA', 'EXPTIME':10, 'REQEXPT':10, 'FILTER':'LP',
                    'DATE-OBS':start.isoformat(), 'DATE-REC':received.isoformat(),
                    'CMDSTART':command.isoformat()})).writeto(path, overwrite=True)
                return dict(file=path.name, observed_at=start.isoformat(), commanded_at=command.isoformat(),
                            exposure_seconds=10, requested_seconds=10, filter='LP', accepted=True,
                            verified_field=dict(state='verified', file=path.name, max_displacement_arcmin=.6,
                                                original_sha256=sha256(path.read_bytes()).hexdigest()))

            def validate(*rows):
                journal.write_text(''.join(json.dumps(row)+'\n' for row in rows))
                return accepted_exposures(folder,report,link)

            def credit(*rows):
                return validate(*rows)[0]

            later = stamp + timedelta(seconds=12)
            first = exposure('2',stamp,1)
            second = exposure('3',later,2)
            self.assertEqual(credit(first,second),20)
            with self.subTest('journal command does not match original'):
                with self.assertRaises(ValueError):
                    credit(first,dict(second,commanded_at=stamp.isoformat()))
            with self.subTest('exposure metadata precedes this command'):
                with self.assertRaises(ValueError):
                    credit(first,exposure('3',later,2,command=later+timedelta(seconds=3)))
            with self.subTest('different FITS file and timestamps, same sensor raster'):
                with self.assertRaises(ValueError):
                    credit(first,exposure('3',later,1))
            second = exposure('3',later,2)

            with self.assertRaisesRegex(ValueError, 'overlap'):
                credit(first, exposure('5', stamp+timedelta(seconds=2), 2))
            with self.assertRaisesRegex(ValueError, 'overlap'):
                credit(second, first)
            with self.assertRaisesRegex(ValueError, 'outside'):
                credit(exposure('4', stamp-timedelta(seconds=11), 3), first)
            with self.assertRaisesRegex(ValueError, 'outside'):
                credit(first, exposure('3', stamp+timedelta(seconds=22), 2))
            command = later+timedelta(milliseconds=900)
            with self.assertRaisesRegex(ValueError, 'does not match'):
                credit(first, exposure('3', later, 2, command=command,
                                       received=later+timedelta(seconds=10.3)))
            self.assertEqual(credit(first, exposure('3', later, 2, command=command)), 20)
            received = later+timedelta(seconds=10.95)
            exact = later+timedelta(microseconds=910000)
            _, _, coarse_claims = validate(first, exposure('3', later, 2, command=command, received=received))
            _, _, exact_claims = validate(first, exposure('3', exact, 2, command=command, received=received))
            coarse = list(coarse_claims.values())[1]
            measured = list(exact_claims.values())[1]
            self.assertEqual(coarse[1]-coarse[0], 10_050_000)
            self.assertEqual(measured[1]-measured[0], 10_000_000)
            self.assertEqual(measured[0]-coarse[0], 10_000)


    def test_measured_exposure_required_for_finalized_credit(self):
        from astropy.io import fits
        import numpy as np
        with TemporaryDirectory() as directory:
            folder = Path(directory)/('1'*32)
            originals = folder/'exposures'
            originals.mkdir(parents=True)
            original = originals/('2'*32+'.fits')
            start = datetime(2026,12,17,2,tzinfo=timezone.utc)
            time = start.isoformat()
            row = dict(id='entry', centre=['target',1,45,'J2000'], capture=dict(filter='ircut',seconds=10),
                       project=None, composition_digest=None)
            visit = PhysicalVisit('plan',row,folder.name,lambda _:True)
            frame = Exposure(original,time,10,'IR',requested_seconds=10,commanded_at=time)
            fits.PrimaryHDU(np.zeros((4,4),dtype=np.uint16),fits.Header(dict(
                ORIGSRC='ALPACA',EXPTIME=10,REQEXPT=10,FILTER='IR',CMDSTART=time,
                **{'DATE-OBS':time,'DATE-REC':(start+timedelta(seconds=11)).isoformat()}))).writeto(original)
            self.assertIsNone(visit.verify(Exposure(original,requested_seconds=10,filter='IR'),{}).verified_field)
            solution = dict(state='verified',file=original.name,offset_arcmin=.8)
            with patch('asterielle.field_astrometry.verify',return_value=solution):
                verified = visit.verify(frame,{})
                self.assertIsNone(visit.verify(frame,{}).verified_field)
            evidence = dict(file=original.name, observed_at=time, exposure_seconds=10, requested_seconds=10,
                            filter='IR',accepted=True,commanded_at=time,verified_field=verified.verified_field)
            journal = folder/'frames.jsonl'
            journal.write_text(json.dumps(evidence)+'\n')
            report = dict(id=folder.name,source='alpaca',outcome='stopped',plan_visit=visit.link,
                          stats=dict(accepted=1,integration_seconds=10),products=['fits'],
                          started_at=time, ended_at=(start+timedelta(seconds=12)).isoformat())
            self.assertEqual(accepted_exposures(folder,report,visit.link)[0],10)
            for false in (dict(report,source='recorded'),dict(report,plan_visit=dict(visit.link,filter='lp'))):
                with self.assertRaises(ValueError):
                    accepted_exposures(folder,false,visit.link)
            journal.write_text((json.dumps(evidence)+'\n')*2)
            with self.assertRaises(ValueError):
                accepted_exposures(folder,report,visit.link)
            journal.write_text(json.dumps(evidence)+'\n')
            with original.open('ab') as stream:
                stream.write(b'changed')
            with self.assertRaises(ValueError):
                accepted_exposures(folder,report,visit.link)

    def test_position_angle_is_checked_for_pinned_field(self):
        visit = PhysicalVisit('plan',dict(id='entry',centre=['field',1,45,'J2000'],
            capture=dict(filter='lp',seconds=10),project='project',composition_digest='digest'),
            '1'*32,lambda _:True)
        visit.angle = 3
        with TemporaryDirectory() as directory:
            path = Path(directory)/'frame.fits'
            path.write_bytes(b'controlled camera evidence fixture')
            frame = Exposure(path,'2026-12-17T02:00:00Z',10,'LP',
                             requested_seconds=10,commanded_at='2026-12-17T02:00:00Z')
            solution = dict(offset_arcmin=.3,position_angle_deg=92,scale_arcsec_px=3.74)
            with patch('asterielle.field_astrometry.verify',return_value=solution):
                self.assertIn('geometry',visit.verify(frame,{}).invalid)


class PhysicalAuthorizationTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.open_profile(Path(temp.name))
        self.id = uuid4().hex

    def open_profile(self, root):
        self.root = root
        self.settings = SettingsStore(root)
        self.projects = Projects(Compositions(root), root/'virtual', root/'recorded')
        self.observe = SimpleNamespace(release_magic=lambda owner:None)
        self.environment = None
        self.magic = self.reopen()

    def reopen(self):
        return Magic(self.root, self.observe, self.projects, self.settings, self.environment, background=False)

    def pause(self, records, basis=None, wishes=()):
        run = dict(id=self.id, state='pausing', kind='physical', authorization='active', intent='paused', cursor=0,
                   current=None, cleanup=None, records=records, approved_basis=basis,
                   programme=dict(visits=[], request=dict(wishes=wishes)))
        self.magic.persist(dict(version=1, current=run, weather={}))
        self.magic.finish_intent(dict(phase='disconnected', error=None), False)

    def test_pause_cannot_override_unverified_or_missing_receipt(self):
        for outcome in ('interrupted', 'unverified physical evidence'):
            with self.subTest(outcome=outcome):
                self.pause([dict(outcome=outcome, accepted_seconds=0)])
                reopened = self.reopen()
                self.assertEqual((reopened.run['state'], reopened.run['authorization']), ('held', 'revoked'))
                with self.assertRaises(wish.Changed):
                    reopened.command('resume', self.id)

    def test_verified_pause_remains_resumable(self):
        self.pause([dict(outcome='stopped', accepted_seconds=10)])
        reopened = self.reopen()
        self.assertEqual((reopened.run['state'], reopened.run['authorization']), ('paused', 'active'))

    def active_physical_run(self):
        from test_environment import AT, SITE, fixture

        site = dict(SITE, id=str(uuid4()))
        config = self.settings.save(dict(defaults(), sites=[site], active_site_id=site['id']))
        mode = dict(mode='live', simulator_model='s30-pro', simulator_site='prairie')
        record = dict(ip='127.0.0.1', port=39983, alpaca=dict(api_versions=[1], interfaces=[]))
        self.observe.telescope = SimpleNamespace(lock=RLock(), _context=SimpleNamespace(saved=mode),
                                                 _record=lambda profile:record)
        self.weather_time = AT
        self.environment = self.magic.environment = Environment(lambda _:fixture(), now=lambda:self.weather_time,
                                                               clock=lambda:self.weather_time.timestamp())
        forecast = self.environment.weather(site, True)
        visit = dict(session='current fixture')
        run = dict(kind='physical', state='running', authorization='active', intent=None,
                   binding_plan='approved', current=visit, records=[],
                   programme=dict(profile='instrument', mode=mode.copy(), instrument=digest(_identity(record)),
                                  request=dict(wishes=[]), site_binding=site_binding(site), selection='default',
                                  survey=0, forecasts=[forecast['revision'], 'available']))
        self.magic.state = dict(current=run, weather={})
        return run, config, record

    def test_physical_visit_gate_uses_current_run_and_expiry_after_reads(self):
        run, _, _ = self.active_physical_run()
        visit = run['current']
        monitor = self.magic
        monitor.check_authority = Mock()
        now = self.weather_time
        end = now + timedelta(seconds=5)
        with patch('asterielle.magic.clock', return_value=now) as clock:
            def admitted():
                return monitor.physical_visit_allowed(visit, 'approved', now, end, 5)
            clock.return_value -= timedelta(microseconds=1)
            self.assertFalse(admitted())
            clock.return_value = now
            self.assertTrue(admitted())
            clock.return_value += timedelta(microseconds=1)
            self.assertFalse(admitted())
            clock.return_value = now

            def pause_during_reads(_active):
                monitor.state = dict(current=dict(run, state='pausing', intent='paused'), weather={})
            monitor.check_authority.side_effect = pause_during_reads
            self.assertFalse(admitted())
            monitor.check_authority.reset_mock(side_effect=True)
            self.assertFalse(admitted())
            monitor.check_authority.assert_not_called()

            # Outstanding local authorization survives slow checks only while
            # the exact run remains current and covers this exposure.
            with patch.object(monitor, 'physical_evidence_fault', return_value=(None, [])):
                monitor.state = dict(current=run, weather={})
                permit = monitor.physical_visit_admission(visit, 'approved', now, end, 5)
                commit = Mock()
                monitor.persist(dict(current=dict(run, authorization='revoked'), version=1, weather={}))
                self.assertFalse(permit(commit))
                commit.assert_not_called()

                monitor.state = dict(current=run, weather={})
                permit = monitor.physical_visit_admission(visit, 'approved', now, end, 5)
                clock.return_value += timedelta(microseconds=1)
                self.assertFalse(permit(commit))
                commit.assert_not_called()
                clock.return_value = now
                self.assertTrue(permit(commit))
                commit.assert_called_once()

                with patch.object(monitor.journal, 'save_state', side_effect=OSError('simulated failed save')):
                    with self.assertRaises(OSError):
                        monitor.persist(dict(current=dict(run, authorization='revoked'), version=1, weather={}))
                    self.assertFalse(permit(commit))
                commit.assert_called_once()

    def test_survey_publication_during_authoritative_reads_refuses_commit(self):
        run, _, _ = self.active_physical_run()
        authority = self.magic.check_authority

        def read_then_publish(active):
            authority(active)
            SurveyStore(self.root).save(dict(revision=0, entries={}))

        with patch.object(self.magic, 'check_authority', side_effect=read_then_publish), \
                patch('asterielle.magic.clock', return_value=self.weather_time):
            permit = self.magic.physical_visit_admission(run['current'], 'approved', self.weather_time,
                                                        self.weather_time + timedelta(hours=1), 10)
            commit = Mock()
            with self.observe.telescope.lock:
                self.assertFalse(permit(commit))
            commit.assert_not_called()

    def test_other_site_forecast_preserves_reviewed_admission(self):
        from test_environment import OTHER

        run, _, _ = self.active_physical_run()
        with patch('asterielle.magic.clock', return_value=self.weather_time):
            permit = self.magic.physical_visit_admission(run['current'], 'approved', self.weather_time,
                                                        self.weather_time + timedelta(hours=1), 10)
            self.weather_time += timedelta(minutes=3)
            self.environment.weather(OTHER, True)
            commit = Mock()
            with self.observe.telescope.lock:
                self.assertTrue(permit(commit))
            commit.assert_called_once()

    def test_evidence_changes_before_command_commit(self):
        for evidence in ('survey', 'site', 'instrument', 'mode', 'forecast', 'forecast expiry', 'withdrawal'):
            with self.subTest(evidence=evidence), TemporaryDirectory() as directory:
                self.open_profile(Path(directory))
                run, config, record = self.active_physical_run()
                site = config['sites'][0]
                if evidence == 'withdrawal':
                    project, goal, session, wish_id = (uuid4().hex for _ in range(4))
                    run['approved_basis'] = dict(projects={project:[1, 0, 'fixture', 0, 'physical']},
                                                 withdrawn={project:0})
                    run['programme']['request']['wishes'] = [dict(kind='project', id=wish_id, project=project, goal=goal)]
                    run['records'] = [dict(outcome='stopped', objective=wish_id, session=session, accepted_seconds=20)]
                    with self.projects.db(write=True) as db:
                        db.execute("INSERT INTO project_sessions(id,project,goal,binding,digest,credit,status) "
                                   "VALUES (?,?,?,?,?,?,?)", (session, project, goal, '{}', 'fixture', 20, 'final'))
                start = self.weather_time
                if evidence == 'forecast expiry':
                    self.weather_time += timedelta(seconds=FRESH_SECONDS-1)
                with patch('asterielle.magic.clock', return_value=self.weather_time):
                    permit = self.magic.physical_visit_admission(run['current'], 'approved', start,
                                                                start + timedelta(hours=2), 10)
                    self.assertIsNotNone(permit)
                    commit = Mock()
                    with self.observe.telescope.lock:
                        self.assertTrue(permit(commit))
                    if evidence == 'survey':
                        SurveyStore(self.root).save(dict(revision=0, entries={}))
                    elif evidence == 'site':
                        site['elevation_m'] += 1
                        SettingsStore(self.root).save(config)
                    elif evidence == 'instrument':
                        record['port'] += 1
                    elif evidence == 'mode':
                        self.observe.telescope._context.saved = dict(run['programme']['mode'], mode='simulator')
                    elif evidence == 'forecast':
                        self.weather_time += timedelta(minutes=30)
                        self.environment.weather(site, True)
                    elif evidence == 'forecast expiry':
                        self.weather_time += timedelta(seconds=1)
                    elif evidence == 'withdrawal':
                        other = Projects(Compositions(self.root), self.root/'virtual', self.root/'recorded')
                        with other.db(write=True) as db:
                            db.execute("UPDATE project_sessions SET status='review',credit=NULL WHERE id=?", (session,))
                    with self.observe.telescope.lock:
                        self.assertFalse(permit(commit))
                    commit.assert_called_once()

    def test_project_withdrawal_after_pause_reconciles_on_restart(self):
        self.check_project_withdrawal(initially_held=False)

    def test_held_snapshot_shows_withdrawn_credit_without_changing_the_journal(self):
        self.check_project_withdrawal(initially_held=True)

    def check_project_withdrawal(self, *, initially_held):
        project, goal, session, objective = (uuid4().hex for _ in range(4))
        plan = dict(projects={project:[1, 0, 'field-digest', 0, 'physical']}, withdrawn={project:0})
        wishes = [dict(kind='project', id=objective, project=project, goal=goal)]
        with self.projects.db(write=True) as db:
            db.execute(
                "INSERT INTO project_sessions(id,project,goal,binding,digest,credit,status) VALUES (?,?,?,?,?,?,?)",
                (session, project, goal, '{}', 'fixture-digest', 10, 'final'))
        self.pause([dict(outcome='stopped', objective=objective, session=session, accepted_seconds=10)], plan, wishes)
        self.assertEqual(self.magic.run['state'], 'paused')
        if initially_held:
            self.magic.update(state='held', authorization='revoked', reason='Fixture hold')
            self.assertEqual(self.magic.snapshot()['run']['records'][0]['accepted_seconds'], 10)
        # A separate Projects connection represents another authenticated client reindexing.
        recovered = Projects(Compositions(self.root), self.root/'virtual', self.root/'recorded')
        with recovered.db(write=True) as db:
            db.execute("UPDATE project_sessions SET status='review',credit=NULL WHERE id=?", (session,))
        reopened = self.reopen()
        self.assertEqual((reopened.run['state'], reopened.run['authorization']), ('held', 'revoked'))
        if initially_held:
            for magic in (self.magic, reopened):
                shown = magic.snapshot()['run']
                self.assertEqual(shown['reason'], 'Fixture hold')
                self.assertEqual(shown['records'][0]['accepted_seconds'], 0)
                self.assertEqual(shown['records'][0]['withdrawn_seconds'], 10)
                self.assertEqual(magic.run['records'][0]['accepted_seconds'], 10)
        else:
            self.assertEqual(reopened.run['records'][0]['accepted_seconds'], 0)
        record, = reopened.snapshot()['run']['records']
        self.assertEqual((record['outcome'], record['accepted_seconds'], record['withdrawn_seconds']), ('stopped', 0, 10))
        with self.assertRaises(wish.Changed):
            reopened.command('resume', self.id)


@skipUnless(runtime(), 'Portable SMART worker unavailable')
class ServerSmartTests(TestCase):
    def test_disjoint_window_return_and_changed_forecast(self):
        def at(minute):
            return f'2026-12-17T02:{minute:02d}:00Z'
        start,end = at(0),at(45)
        first = dict(id='A',name='A',target='A',centre=['A',1,45,'J2000'], problem=None,
            priority=3,remaining=1200,weather_intervals=[],filter='ircut',seconds=10,clearance='survey',
            intervals=[[at(1),at(11)],[at(24),at(34)]])
        second = dict(first,id='B',name='B',target='B',priority=2,remaining=540,intervals=[[at(13),at(22)]])
        night = dict(window=dict(date='2026-12-16'), start=start,end=end,rows=[first,second])
        assessment = dict(observing_at=start,nights=[night])
        estimates = dict(setup=0,target=2,filter=0,finish=0)
        def sequence():
            return [row['objective'] for row in allocate(assessment,[0],estimates)['nights'][0]['visits']]
        self.assertEqual(sequence(),['A','B','A'])
        first['weather_intervals']=[[at(1),at(11),'unfavourable']]
        self.assertEqual(sequence(),['B','A'])
        first['remaining']=0
        self.assertEqual(sequence(),['B'])

    def test_live_worker_and_server_agree_on_complete_frame_budgets(self):
        from asterielle.acquisition_budget import integration_capacity
        start,end='2026-12-17T02:00:00Z','2026-12-17T02:04:00Z'
        row = dict(id='A',name='A',target='A',centre=['A',1,45,'J2000'],problem=None,
                   priority=3,remaining=600,weather_intervals=[],filter='ircut',clearance='survey',
                   intervals=[[start,end]])
        night = dict(window=dict(date='2026-12-16'),start=start,end=end,rows=[row])
        assessment = dict(observing_at=start,nights=[night],mode='live')
        for seconds in (10,20,30,60,None):
            row['seconds'] = seconds
            visit, = allocate(assessment,[0],dict(setup=1,finish=1,target=0,filter=0))['nights'][0]['visits']
            self.assertEqual(visit['wall_seconds'],120)
            if seconds is None:
                self.assertEqual(visit['cadence']['overhead'],8)
                self.assertIsNone(visit['integration_ceiling_seconds'])
            else:
                self.assertEqual(visit['integration_ceiling_seconds'],integration_capacity(120,seconds))

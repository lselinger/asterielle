# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4
from unittest import TestCase, skipUnless
from unittest.mock import patch
import json

from asterielle import wish
from asterielle.compositions import Compositions
from asterielle.environment import DEFAULT_LIMITS
from asterielle.magic import Magic
from asterielle.projects import Projects
from asterielle.physical_visit import PhysicalVisit, accepted_exposures
from asterielle.recorded_acquisition import Exposure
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
    def test_measured_exposure_required_for_finalized_credit(self):
        from astropy.io import fits
        import numpy as np
        with TemporaryDirectory() as directory:
            folder = Path(directory)/('1'*32)
            originals = folder/'exposures'
            originals.mkdir(parents=True)
            original = originals/('2'*32+'.fits')
            time = datetime(2026,12,17,2,tzinfo=timezone.utc).isoformat()
            row = dict(id='entry', centre=['target',1,45,'J2000'], capture=dict(filter='ircut',seconds=10),
                       project=None, composition_digest=None)
            visit = PhysicalVisit('plan',row,folder.name,lambda _:True)
            frame = Exposure(original,time,10,'IR',requested_seconds=10,commanded_at=time)
            fits.PrimaryHDU(np.zeros((4,4),dtype=np.int16),fits.Header(dict(
                ORIGSRC='ALPACA',EXPTIME=10,REQEXPT=10,FILTER='IR',**{'DATE-OBS':time}))).writeto(original)
            self.assertIsNone(visit.verify(Exposure(original,requested_seconds=10,filter='IR'),{}).verified_field)
            solution = dict(state='verified',file=original.name,offset_arcmin=.8)
            with patch('asterielle.field_astrometry.verify',return_value=solution):
                verified = visit.verify(frame,{})
                self.assertIsNone(visit.verify(frame,{}).verified_field)
            evidence = dict(file=original.name, observed_at=time, exposure_seconds=10, requested_seconds=10,
                            filter='IR',accepted=True,verified_field=verified.verified_field)
            journal = folder/'frames.jsonl'
            journal.write_text(json.dumps(evidence)+'\n')
            report = dict(id=folder.name,source='alpaca',outcome='stopped',plan_visit=visit.link,
                          stats=dict(accepted=1,integration_seconds=10),products=['fits'])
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
        self.root = Path(temp.name)
        self.settings = SimpleNamespace(read=lambda:({'sites':[]}, 0))
        self.projects = Projects(Compositions(self.root), self.root/'virtual', self.root/'recorded')
        self.observe = SimpleNamespace(release_magic=lambda owner:None)
        self.magic = self.reopen()
        self.id = uuid4().hex

    def reopen(self):
        return Magic(self.root, self.observe, self.projects, self.settings, None, background=False)

    def pause(self, records, basis=None, wishes=()):
        run = dict(id=self.id, state='pausing', kind='physical', authorization='active', intent='paused',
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

    def test_physical_visit_gate_uses_current_run_and_expiry_after_reads(self):
        from unittest.mock import Mock

        visit = dict(session='current fixture')
        run = dict(kind='physical', state='running', authorization='active', intent=None,
                   binding_plan='approved', current=visit, records=[])
        monitor = self.magic
        monitor.state = dict(current=run, weather={})
        monitor.check_authority = Mock()
        now = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
        end = now + timedelta(seconds=5)
        with patch('asterielle.magic.clock', return_value=now) as clock:
            def admitted():
                return monitor.physical_visit_allowed(visit, 'approved', now, end, 5)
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

    def test_project_withdrawal_after_pause_reconciles_on_restart(self):
        project, goal, session, objective = (uuid4().hex for _ in range(4))
        plan = dict(projects={project:[1, 0, 'field-digest', 0, 'physical']}, withdrawn={project:0})
        wishes = [dict(kind='project', id=objective, project=project, goal=goal)]
        with self.projects.db(write=True) as db:
            db.execute(
                "INSERT INTO project_sessions(id,project,goal,binding,digest,credit,status) VALUES (?,?,?,?,?,?,?)",
                (session, project, goal, '{}', 'fixture-digest', 10, 'final'))
        self.pause([dict(outcome='stopped', objective=objective, session=session, accepted_seconds=10)], plan, wishes)
        self.assertEqual(self.magic.run['state'], 'paused')
        # A separate Projects connection represents another authenticated client reindexing.
        recovered = Projects(Compositions(self.root), self.root/'virtual', self.root/'recorded')
        with recovered.db(write=True) as db:
            db.execute("UPDATE project_sessions SET status='review',credit=NULL WHERE id=?", (session,))
        reopened = self.reopen()
        self.assertEqual((reopened.run['state'], reopened.run['authorization']), ('held', 'revoked'))
        record, = reopened.run['records']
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

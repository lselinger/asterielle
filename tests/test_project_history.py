# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from asterielle.compositions import Compositions, Conflict
from asterielle.project_history import History
from asterielle.projects import Projects


class HistoricalExposureTest(TestCase):
    def setUp(self):
        from astropy.io import fits
        import numpy as np
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.projects = Projects(Compositions(self.root),self.root/'holodeck')
        self.frame = uuid4().hex+'.fits'
        self.session = self.root/uuid4().hex
        self.archive = self.session/'exposures'
        self.archive.mkdir(parents=True)
        self.exports = self.root/'exports'
        self.exports.mkdir()
        self.history = History(self.projects,{'original':('Original', self.archive),'exports':('Exports',self.exports)})
        self.image = np.arange(256,dtype=np.uint16).reshape(16,16)
        self.hdu = fits.PrimaryHDU(self.image)
        self.hdu.header.update({'ORIGSRC':'ALPACA','REQEXPT':30,'FILTER':'IR'})
        self.hdu.writeto(self.archive/self.frame,checksum=True)
        self.journal()
        self.hdu.header.update({'EXPTIME':30,'EXPSRC':'REQUESTED'})
        self.hdu.writeto(self.exports/'renamed.fits',checksum=True)
        record = self.projects.compositions.save({'action':'create','base_field':None,'subject_id':'NGC7000',
            'name':'Mosaic','centre':{'ra_hours':21,'dec_degrees':44.5},'pa_deg':0,
            'mosaic':{'width_deg':3.5,'height_deg':5.2,'overlap':0.2}},
            {'id':'NGC7000','type':'nebula','ra_hours':21,'dec_degrees':44.5,'frame':'J2000'})
        self.record = record
        self.goals = [dict(field=p['field_id'], filter=b, seconds=30, minutes=1)
                      for p in record['mosaic']['panels'][:2] for b in ('ircut','lp')]
        self.project = self.make_project('physical')

    def journal(self, actual=None, accepted=True):
        session=self.session/'session.json'
        session.write_text(json.dumps({'id':self.session.name,'source':'alpaca'}))
        journal=self.session/'frames.jsonl'
        journal.write_text(json.dumps({'file':self.frame,'requested_seconds':30,'exposure_seconds':actual,
                                      'filter':'IR','accepted':accepted})+'\n')
        (self.session/'SHA256SUMS').write_text(''.join(
            sha256(p.read_bytes()).hexdigest()+'  '+str(p.relative_to(self.session))+'\n'
            for p in (session,journal,self.archive/self.frame)))

    def make_project(self, mode):
        return self.projects.mutate('create',uuid4().hex,dict(name='History',mode=mode,reference=None,
                  field=self.record['field_id'],goals=self.goals))['id']

    def stage(self, archive='original', files=None, goal=0, project=None):
        detail=self.projects.detail(project or self.project)
        request=dict(project=detail['id'],version=detail['version'],generation=detail['generation'],
                     goal=detail['goals'][goal]['id'],archive=archive,files=files or [self.frame])
        return self.history.prepare(uuid4().hex,request)

    def save(self, review, service=None):
        return (service or self.history).commit(review['id'],dict(project=review['selection']['project'],review=review['id']))

    def test_same_samples_unknown_duration_and_no_credit(self):
        original=self.stage()
        self.assertEqual(original['rows'][0]['requested_us'],30_000_000)
        self.assertIsNone(original['rows'][0]['actual_us'])
        self.assertEqual(self.save(original)['saved'],1)
        copy=self.stage('exports',['renamed.fits'])
        a,b=original['rows'][0],copy['rows'][0]
        self.assertEqual(a['fingerprint'],b['fingerprint'])
        self.assertNotEqual(a['file_hash'],b['file_hash'])
        self.assertIsNone(b['actual_us'])
        self.assertEqual(b['status'],'duplicate')
        self.assertEqual(self.save(copy)['saved'],0)
        self.assertEqual(self.save(copy)['aliases'],1)  # identical retry returns its first receipt
        self.assertEqual(self.save(self.stage('exports',['renamed.fits']))['aliases'],0)
        detail=self.projects.detail(self.project)
        counts=detail['historical_exposures'][original['goal']['id']]
        self.assertEqual((counts['samples'],counts['accepted'],counts['unknown_time']),(1,1,1))
        self.assertEqual(detail['goals'][0]['remaining'],60)
        self.assertEqual((counts['captured_us'],counts['accepted_us']),(0,0))

    def test_conflicting_objectives_and_simulator_isolation(self):
        self.assertEqual(self.stage(goal=1)['rows'][0]['status'],'incompatible')
        self.save(self.stage())
        self.assertEqual(self.stage(goal=2)['rows'][0]['status'],'conflict')
        with self.assertRaisesRegex(ValueError,'physical project'):
            self.stage(project=self.make_project('simulator'))

    def test_review_survives_restart_concurrent_commit_and_rolled_back_write(self):
        review=self.stage()
        reopened=History(Projects(Compositions(self.root),self.root/'holodeck'),self.history.archives)
        self.assertEqual(reopened.pending(self.project),review)
        original=reopened.apply
        def interrupted(*args):
            original(*args)
            raise RuntimeError('interrupt before database commit')
        with patch.object(reopened,'apply',interrupted), self.assertRaises(RuntimeError):
            self.save(review,reopened)
        self.assertEqual(self.projects.detail(self.project)['historical_exposures'],{})
        with ThreadPoolExecutor(2) as executor:
            def save(_):
                try:
                    return self.save(review,reopened)
                except Conflict:
                    return None
            saved=list(executor.map(save,range(2)))
        self.assertTrue(any(row and row['saved']==1 for row in saved))
        self.assertEqual(self.save(review,reopened)['saved'],1)
        self.assertEqual(len(reopened.evidence(self.project,0)['exposures']),1)

    def test_changed_file_and_revision_invalidate_review(self):
        review=self.stage('exports',['renamed.fits'])
        self.hdu.header['OBJECT']='Changed'
        self.hdu.writeto(self.exports/'renamed.fits',overwrite=True,checksum=True)
        with self.assertRaisesRegex(Conflict,'Archive evidence changed'):
            self.save(review)
        review=self.stage()
        self.projects.mutate('edit',uuid4().hex,dict(project=self.project,version=1,name='Edited',goals=self.goals))
        with self.assertRaises(Conflict):
            self.save(review)

    def test_verified_time_rejected_and_stack_exclusion(self):
        self.journal(actual=30,accepted=False)
        self.assertEqual(self.save(self.stage())['saved'],1)
        detail=self.projects.detail(self.project)
        counts=next(iter(detail['historical_exposures'].values()))
        self.assertEqual((counts['captured_us'],counts['rejected'],counts['accepted_us']),(30_000_000,1,0))
        self.hdu.header['NCOMBINE']=100
        self.hdu.writeto(self.exports/'stack.fits')
        result=self.stage('exports',['stack.fits'])
        self.assertEqual(result['rows'][0]['status'],'excluded')
        self.assertEqual(self.save(result)['saved'],0)

    def test_concurrent_reviews_cannot_commit_same_samples_to_two_projects(self):
        one=self.stage()
        other=self.stage(project=self.make_project('physical'))
        self.save(one)
        with self.assertRaisesRegex(Conflict,'attribution changed'):
            self.save(other)
        self.assertEqual(self.stage(project=other['selection']['project'])['rows'][0]['status'],'conflict')

    def test_changed_samples_with_same_acquisition_key_dispute_prior_evidence(self):
        self.save(self.stage())
        self.hdu.data=self.image + 1
        self.hdu.writeto(self.archive/self.frame,overwrite=True,checksum=True)
        self.journal()
        newer=self.stage()
        self.assertEqual(newer['rows'][0]['status'],'conflict')
        self.assertEqual(self.save(newer)['saved'],0)
        record=self.projects.detail(self.project)['historical_exposures'][newer['goal']['id']]
        self.assertEqual((record['samples'],record['verified'],record['disputed']),(1,0,1))

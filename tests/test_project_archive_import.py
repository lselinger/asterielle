# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from base64 import b64encode
import json
from concurrent.futures import ThreadPoolExecutor
import os
from unittest import TestCase
from uuid import uuid4

from asterielle.compositions import Conflict
from asterielle.project_archive_import import ArchiveImport
import test_project_history


class BulkArchiveTests(TestCase):
    setUp=test_project_history.HistoricalExposureTest.setUp
    make_project=test_project_history.HistoricalExposureTest.make_project
    journal=test_project_history.HistoricalExposureTest.journal

    def start(self, archive='exports', files=None, scope='archive'):
        detail=self.projects.detail(self.project)
        return ArchiveImport(self.history).start(uuid4().hex,dict(
            project=self.project,version=detail['version'],generation=detail['generation'],
            goal=detail['goals'][0]['id'],archive=archive,files=files or [],scope=scope))

    def next(self, job):
        return ArchiveImport(self.history).next(self.project,job['id'],job['phase'],job['cursor'])

    def finish(self, job):
        while job['phase'] in ('inspect','verify'):
            job=self.next(job)
        return job

    def test_thousand_file_review_resumes_and_commits_once(self):
        for index in range(1004):
            os.link(self.exports/'renamed.fits',self.exports/f'{index:04}.fits')
        result=self.history.list_files('exports',0)
        self.assertEqual((len(result['files']),result['total'],result['more']),(200,1005,True))
        starting=self.start(files=['renamed.fits','0002.fits'])
        step=self.next(starting)
        self.assertEqual(self.next(starting)['cursor'],step['cursor'])
        self.assertEqual(ArchiveImport(self.history).status(self.project)['cursor'],step['cursor'])
        review=self.finish(step)
        self.assertEqual(review['total'],1003)
        self.assertEqual(review['counts'],{'duplicate':1002,'unassessed':1})
        self.assertEqual(len(ArchiveImport(self.history).status(self.project,review['id'],1000)['rows']),3)
        self.assertEqual(self.projects.detail(self.project)['historical_exposures'],{})
        job=ArchiveImport(self.history).begin_commit(self.project,review['id'])
        saved=self.finish(job)
        self.assertEqual(saved['receipt'],{'saved':1,'aliases':1003})
        self.assertEqual(ArchiveImport(self.history).begin_commit(self.project,review['id'])['receipt'],saved['receipt'])

    def test_final_recheck_catches_change_in_earlier_chunk(self):
        for index in range(20):
            self.hdu.writeto(self.exports/f'{index:02}.fits')
        review=self.finish(self.start())
        verifying=self.next(ArchiveImport(self.history).begin_commit(self.project,review['id']))
        self.assertGreater(verifying['cursor'],0)
        self.hdu.header['OBJECT']='Edited after this file was rechecked'
        self.hdu.writeto(self.exports/'00.fits',overwrite=True)
        with self.assertRaisesRegex(Conflict,'file changed'):
            self.finish(verifying)
        self.assertEqual(self.projects.detail(self.project)['historical_exposures'],{})

    def test_concurrent_steps_and_unavailable_archive_retry(self):
        starting=self.start('original')
        offline=self.archive.with_name('offline')
        self.archive.rename(offline)
        self.assertTrue(self.history.list_files('original',0)['unavailable'])
        with self.assertRaisesRegex(Conflict,'unavailable'):
            self.next(starting)
        offline.rename(self.archive)
        def inspect(_):
            try:
                return self.next(starting)
            except Conflict:
                return None
        with ThreadPoolExecutor(2) as workers:
            results=list(workers.map(inspect,range(2)))
        self.assertTrue(any(row and row['phase']=='review' for row in results))
        latest=ArchiveImport(self.history).status(self.project)
        self.assertEqual(latest['counts'],{'unassessed':1})


    def test_large_indexed_selection_and_snapshot_replay(self):
        for index in range(6800):
            os.link(self.exports/'renamed.fits',self.exports/f'{index:032x}.fits')
        listing=self.history.list_files('exports',0)['listing']
        detail=self.projects.detail(self.project)
        packed=b64encode(b''.join(i.to_bytes(3,'big') for i in range(0,6800,2))).decode()
        selection=dict(project=self.project,version=detail['version'],generation=detail['generation'],
                       goal=detail['goals'][0]['id'],archive='exports',scope='selected',listing=listing,positions=packed)
        self.assertLess(len(json.dumps(selection)),14000)
        archive=ArchiveImport(self.history)
        key=uuid4().hex
        job=archive.start(key,selection)
        self.assertEqual(job['total'],3400)
        self.assertEqual(archive.start(key,selection),job)
        step=self.next(job)
        self.assertEqual(step['cursor'],12)
        self.assertEqual(ArchiveImport(self.history).status(self.project),step)
        archive.discard(self.project,key)
        (self.exports/'00000000000000000000000000000000.fits').unlink()
        with self.assertRaisesRegex(ValueError,'list changed'):
            archive.start(uuid4().hex,selection)

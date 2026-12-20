# SPDX-License-Identifier: GPL-3.0-or-later
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from asterielle.settings import Conflict
from asterielle.survey_store import SurveyStore
from test_clear_horizon import survey


class SurveyAuthorityTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        record = survey()['survey']
        record['site_id'] = 'holodeck-prairie'
        self.scope = dict(site_id=record['site_id'], mode='simulator')
        self.row = dict(enabled=True, placement=record['instrument'], history=[record])
        self.store = SurveyStore(self.directory)

    def save(self, revision, row):
        return self.store.save(dict(revision=revision, entries={self.scope['site_id']:row}))

    def test_first_save_invalidation_and_explicit_opt_out(self):
        skyline = {'legacy_skyline': True}
        self.assertEqual(self.store.horizon(0, self.scope, skyline), skyline)
        self.save(0, self.row)
        edition = SurveyStore(self.directory)
        with self.assertRaisesRegex(Conflict, 'Refresh observing windows'):
            edition.horizon(0, self.scope, skyline)
        inactive = deepcopy(self.row)
        inactive['history'].append(dict(self.row['history'][-1], valid=False))
        self.save(1, inactive)
        with self.assertRaises(Conflict):
            edition.horizon(1, self.scope, skyline)
        self.assertFalse(edition.horizon(2, self.scope, skyline)['survey']['valid'])
        self.save(2, dict(inactive, enabled=False))
        self.assertEqual(edition.horizon(3, self.scope, skyline), skyline)
        self.assertEqual(len(edition.snapshot()['entries'][self.scope['site_id']]['history']), 2)
        with self.assertRaises(Conflict):
            self.save(3, self.row)
        with self.assertRaises(ValueError):
            edition.horizon(3, dict(self.scope, mode='live'), skyline)

    def test_malformed_shared_state_and_stale_writes_are_refused(self):
        valid = self.save(0, self.row)
        with self.assertRaises(Conflict):
            self.save(0, self.row)
        self.assertEqual(valid, self.store.snapshot())
        self.assertEqual(self.store.horizon(1, dict(site_id='another-site', mode='live'), None), None)
        path = self.directory / self.store.published
        path.write_bytes(b'{"revision":')
        with self.assertRaises(ValueError):
            self.store.horizon(1, self.scope, None)
        with self.assertRaises(ValueError):
            self.save(1, self.row)
        self.assertEqual(path.read_bytes(), b'{"revision":')

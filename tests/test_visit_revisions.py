# SPDX-License-Identifier: GPL-3.0-or-later
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from uuid import uuid4

from asterielle.visit_revisions import admit_start, commit_split, visit_key


class VisitRevisionTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / 'holodeck'
        self.key = visit_key(str(uuid4()), str(uuid4()))

    def split(self, first=15, legacy=lambda: False):
        return commit_split(self.root, self.key, 60, first, legacy)

    def test_split_replay_and_linked_start(self):
        receipt = self.split()  # Simulate a response lost before the browser saves.
        with self.assertRaisesRegex(RuntimeError, 'revision changed'):
            admit_start(self.root, self.key)
        self.assertEqual(self.split(), receipt)
        with self.assertRaisesRegex(RuntimeError, 'committed at 15 of 60'):
            self.split(20)
        current = visit_key(*self.key[:2], receipt['revision'])
        admit_start(self.root, current)
        admit_start(self.root, current)
        admit_start(self.root, visit_key(self.key[0], receipt['revision']))
        with self.assertRaisesRegex(RuntimeError, 'already started'):
            commit_split(self.root, current, 15, 5, lambda: False)

    def test_legacy_and_failed_operations(self):
        with self.assertRaisesRegex(RuntimeError, 'already started'):
            self.split(legacy=lambda: True)
        def unreadable():
            raise OSError('storage unavailable')
        with self.assertRaisesRegex(OSError, 'storage unavailable'):
            self.split(legacy=unreadable)
        self.assertEqual(self.split()['first'], 15)

    def test_simultaneous_transactions_have_one_winner(self):
        for _ in range(8):
            self.key = visit_key(*[str(uuid4()) for _ in range(2)])
            barrier = Barrier(2)
            def race(operation):
                barrier.wait(timeout=5)
                try:
                    operation()
                except RuntimeError as error:
                    return str(error)
                return 'committed'

            with ThreadPoolExecutor(max_workers=2) as pool:
                split = pool.submit(race, self.split)
                start = pool.submit(race, lambda: admit_start(self.root, self.key))
                results = (split.result(timeout=5), start.result(timeout=5))
            self.assertEqual(results.count('committed'), 1)
            self.assertTrue('already started' in results[0] or 'revision changed' in results[1])

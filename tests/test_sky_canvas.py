# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from asterielle.compositions import nearby_objects
from asterielle.sky_canvas import Busy, MIB, SkyCache, expiry


class CacheTests(TestCase):
    def test_quota_read_only_digest_and_disable(self):
        with TemporaryDirectory() as folder:
            cache = SkyCache(Path(folder))
            raw = b'a' * (MIB // 2 + 1)
            self.assertEqual(cache.settings()['mib'], 256)
            cache.settings('limit', 1)
            with patch('asterielle.sky_canvas.retrieve', return_value=(raw, 0)) as fetch:
                self.assertEqual(cache.tile('dss', 4, 50, True)[2], 'survey')
                self.assertEqual(cache.tile('dss', 4, 50, False)[2], 'disk')
                cache.tile('wise', 4, 50, True)
                self.assertEqual(cache.settings()['used'], len(raw))
                with self.assertRaises(FileNotFoundError):
                    cache.tile('dss', 4, 50, False)
                self.assertEqual(fetch.call_count, 2)
                with cache.opened() as db:
                    db.execute("UPDATE tile SET data=x'4142'")
                with self.assertRaises(FileNotFoundError):
                    cache.tile('wise', 4, 50, False)
                cache.settings('limit', 0)
                cache.tile('dss', 4, 50, True)
                self.assertEqual(cache.settings()['used'], 0)
                with self.assertRaises(FileNotFoundError):
                    cache.tile('dss', 4, 50, False)

    def test_clear_during_transfer_does_not_restore_a_tile(self):
        with TemporaryDirectory() as folder:
            cache = SkyCache(Path(folder))
            def download(*args):
                cache.settings('clear')
                return b'response', 0
            with patch('asterielle.sky_canvas.retrieve', side_effect=download):
                self.assertEqual(cache.tile('dss', 0, 1, True)[2], 'survey')
            self.assertEqual(cache.settings()['used'], 0)

    def test_expiry_and_backoff(self):
        with TemporaryDirectory() as folder:
            cache = SkyCache(Path(folder))
            with patch('asterielle.sky_canvas.retrieve', side_effect=Busy(20)) as fetch:
                for index in (0, 1):
                    with self.assertRaises(Busy):
                        cache.tile('dss', 0, index, True)
                self.assertEqual(fetch.call_count, 1)
                with self.assertRaises(FileNotFoundError):
                    cache.tile('dss', 0, 0, False)
            self.assertEqual(expiry({'Cache-Control':'max-age=60','Age':'5'}, 1000), 1055)
            for control in ('no-store', 'no-cache', 'private', 'must-revalidate', 'max-age=0'):
                with self.subTest(control=control), self.assertRaises(ValueError):
                    expiry({'Cache-Control':control}, 1000)

    def test_regions_include_both_catalogues_and_preserve_uncertain_size(self):
        cases = [
            (21.196,60,['OSS:OU4','WD:Q16605469']),
            (20.9,44.5,['IC5070','NGC7000']),
            (2.76,60.9,['OSS:HEART','OSS:SOUL']),
            (.71,41.3,['NGC0224','NGC0221','NGC0205']),
            (23.99,89,['NGC3172']),
        ]
        for ra,dec,targets in cases:
            result = nearby_objects(dict(ra_hours=ra,dec_degrees=dec),5)
            found = {obj['id']:obj for obj in result['objects']}
            self.assertFalse(result['limited'])
            self.assertTrue(set(targets) <= found.keys(), found.keys())
            if 'OSS:OU4' in found:
                self.assertIsNone(found['OSS:OU4']['axes'])
                self.assertEqual(found['OSS:OU4']['size'],69.6)

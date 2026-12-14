"""Focused offline Open Skies integration tests."""
import json
import os
from contextlib import closing
from pathlib import Path
from unittest import TestCase

from asterielle import catalogue, previous_centres
from asterielle.personal_targets import LocalLibrary
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class OpenSkies(TestCase):
    def test_standalone_sources_and_full_precision(self):
        selected = json.loads((ROOT/'data/sources/open-skies-records.json').read_text())
        with closing(catalogue.connect()) as base, closing(catalogue.connect(catalogue.OPEN_SKIES)) as sky:
            self.assertEqual(base.execute('select count(*) from objects').fetchone()[0],133102)
            self.assertEqual(sky.execute('select count(*) from objects').fetchone()[0],345)
            self.assertIsNone(sky.execute("select 1 from sqlite_master where name='previous_centres'").fetchone())
            with closing(catalogue.open_catalogues()) as db:
                self.assertEqual(db.execute('select count(*) from main.objects join sky.objects using(id)').fetchone()[0],0)
        for row in selected:
            obj = row['record']
            key = obj['id']
            self.assertEqual(catalogue.lookup([key]),[obj])
            self.assertEqual(catalogue.lookup([key], catalogue.OPEN_SKIES),[obj])
            self.assertEqual(obj['frame'],'J2000')
            self.assertNotIn('previous_centre',row)
            self.assertFalse(catalogue.lookup([catalogue.PREVIOUS_CENTRE_PREFIX+key]))
        self.assertEqual(catalogue.search('previous:ATLAS:Q87119603')['total'],0)

    def test_removed_equivalence_and_retained_relationship(self):
        self.assertEqual(catalogue.search('S 171')['total'],0)
        outcome = catalogue.discover('Cederblad 214')
        entries = {m['target']['id']:m for m in outcome['matches']}
        self.assertEqual(entries['WD:Q9185498']['match_kind'],'designation')
        relation = entries['OSS:SH2-171']['via']['relation']
        self.assertEqual(relation,'part_of')
        self.assertEqual(catalogue.search('Sh2-171')['targets'][0]['id'],'OSS:SH2-171')

    def test_gallery_filter_order_pagination_and_previous_centre(self):
        self.assertEqual(catalogue.search('Teddy Bear', page_size=1, page=1)['total'],2)
        keys = ['WD:Q108041','NGC0224','ATLAS:Q87119603']
        total = catalogue.search(ids=keys)
        self.assertEqual(total['total'],3)
        self.assertEqual(total['targets'],[catalogue.search(ids=keys,page=page,page_size=1)['targets'][0]
                                          for page in range(3)])
        with TemporaryDirectory() as tmp:
            library=LocalLibrary(Path(tmp))
            self.assertEqual(library.manifest()['preserved_centre_ids'],[])
            with self.assertRaisesRegex(ValueError,'Original acquisition centre unavailable'):
                library.lookup(['previous:WD:Q108041','WD:Q108041'])
            self.assertFalse((Path(tmp)/previous_centres.RECEIPT).exists())
            self.assertEqual(library.lookup(['WD:Q108041'])[0]['ra_hours'],6.5285801810311845)

    def test_qualified_previous_editions_when_supplied(self):
        sources = [('OPEN_SKIES_PUBLISHED',5),('OPEN_SKIES_CONVERGENCE',296),('OPEN_SKIES_INTERIM',296)]
        if not all(os.environ.get(variable) for variable,_ in sources):
            self.skipTest('Supply the three local qualification catalogue sources')
        prior_rows = None
        for variable, count in sources:
            with self.subTest(source=variable), TemporaryDirectory() as tmp:
                profile = Path(tmp)
                prior = Path(os.environ[variable])
                edition, total = previous_centres.preserve(profile, prior)
                self.assertEqual(count,total)
                path = profile/previous_centres.RECEIPT
                raw = path.read_bytes()
                self.assertEqual(0o600,path.stat().st_mode & 0o777)
                self.assertEqual(previous_centres.preserve(profile, prior),(edition,count))
                self.assertEqual(path.read_bytes(),raw)
                rows = previous_centres.read(profile)['centres']
                if variable == 'OPEN_SKIES_CONVERGENCE':
                    prior_rows = rows
                if variable == 'OPEN_SKIES_INTERIM':
                    self.assertEqual(rows,prior_rows)
                library=LocalLibrary(profile)
                self.assertEqual(set(library.manifest()['preserved_centre_ids']),rows.keys())
                for key, (ra,dec) in rows.items():
                    target,=library.lookup(['previous:'+key])
                    self.assertEqual([target['ra_hours'],target['dec_degrees']],[ra,dec])
                with self.assertRaisesRegex(ValueError,'already belong'):
                    other = sources[1 if variable=='OPEN_SKIES_PUBLISHED' else 0][0]
                    previous_centres.preserve(profile,Path(os.environ[other]))
                self.assertEqual(path.read_bytes(),raw)
                if count==5:
                    with self.assertRaisesRegex(ValueError,'Original acquisition centre unavailable'):
                        library.lookup(['previous:ATLAS:Q87119603'])

    def test_receipt_rejects_modified_or_incomplete_map(self):
        original = os.environ.get('OPEN_SKIES_PUBLISHED')
        if not original:
            self.skipTest('Supply the local published release catalogue')
        with TemporaryDirectory() as tmp:
            profile = Path(tmp)
            previous_centres.preserve(profile, Path(original))
            receipt = profile / previous_centres.RECEIPT
            raw = receipt.read_bytes()
            key = 'WD:Q108041'
            for change in ('coordinate', 'omission', 'source', 'duplicate'):
                with self.subTest(change=change):
                    payload = json.loads(raw)
                    if change == 'coordinate':
                        payload['centres'][key][0] += 1
                    elif change == 'omission':
                        del payload['centres'][key]
                    elif change == 'source':
                        original_digest = payload['source_sha256']
                        payload['source_sha256'] = next(
                            digest for digest in previous_centres.SOURCES if digest != original_digest)
                    altered = json.dumps(payload)
                    if change == 'duplicate':
                        altered = altered.replace(f'"{key}":', f'"{key}": [1, 2], "{key}":')
                    receipt.write_text(altered)
                    lib = LocalLibrary(profile)
                    self.assertNotIn(key, lib.manifest()['preserved_centre_ids'])
                    with self.assertRaisesRegex(ValueError, 'Original acquisition centre unavailable'):
                        lib.lookup(['previous:' + key])
                    self.assertEqual(receipt.read_text(), altered)
            receipt.write_bytes(raw)
            self.assertEqual(LocalLibrary(profile).lookup(['previous:' + key])[0]['ra_hours'],
                             6.527780000000001)

    def test_unsafe_local_receipt_and_unsupported_source(self):
        with TemporaryDirectory() as temp:
            profile=Path(temp)
            dummy=profile/'other.json'
            dummy.write_text('{}')
            (profile/previous_centres.RECEIPT).symlink_to(dummy)
            lib=LocalLibrary(profile)
            self.assertEqual(lib.manifest()['preserved_centre_ids'],[])
            with self.assertRaisesRegex(ValueError,'Original acquisition centre unavailable'):
                lib.lookup(['previous:WD:Q108041'])
            with self.assertRaisesRegex(ValueError,'Cannot verify'):
                previous_centres.preserve(profile,ROOT)
            self.assertEqual(dummy.read_text(),'{}')
            self.assertEqual(lib.search('Rosette')['total'],1)

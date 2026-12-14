"""Exhaustive admission and focused Atlas consumer/asset tests. No hardware."""
from collections import defaultdict
from contextlib import closing
from hashlib import file_digest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from asterielle import catalogue, imaging, visibility
from asterielle.observatory_context import SIMULATOR_SITES
from asterielle.personal_targets import LocalLibrary, manual
from asterielle.pointing_parameters import validate_coordinates
from asterielle.target_gallery import TARGET

ROOT = Path(__file__).resolve().parents[1]


class CelestialAtlas(TestCase):
    def test_catalogue_wide_actionable_and_alias_resolution(self):
        manifest = catalogue.manifest()
        ids = set(manifest['target_ids'])
        ranges = manifest['hyg_id_ranges']
        indexed_aliases = defaultdict(set)
        with closing(catalogue.open_catalogues()) as db:
            for schema in ('main','sky'):
                self.assertEqual(db.execute(f'pragma {schema}.integrity_check').fetchone(), ('ok',))
                self.assertFalse(db.execute(f'SELECT 1 FROM {schema}.identifiers i LEFT JOIN {schema}.objects o ON i.object_id=o.id WHERE o.id IS NULL').fetchone())
                self.assertFalse(db.execute(f'SELECT id FROM {schema}.objects WHERE rowid NOT IN (SELECT rowid FROM {schema}.search_index) LIMIT 1').fetchone())
                for key, target in db.execute(f'SELECT normalized,object_id FROM {schema}.identifiers'):
                    indexed_aliases[key].add(target)
            count = spaced = 0
            batch = []
            for key, raw in db.execute('SELECT id,record FROM main.objects UNION ALL SELECT id,record FROM sky.objects ORDER BY id'):
                record = json.loads(raw)
                self.assertEqual(record['id'], key)
                self.assertIsNotNone(TARGET.fullmatch(key), key)
                spaced += ' ' in key
                self.assertTrue(catalogue.actionable(record), key)
                self.assertTrue(record['name'] and record['type'] in catalogue.TAXONOMY, key)
                pointing = validate_coordinates(dict(ra_hours=record['ra_hours'],
                                                     dec_degrees=record['dec_degrees'], frame=2))
                self.assertEqual(visibility.number(pointing['ra_hours'], 0, 24-1e-12, 'RA'), record['ra_hours'])
                self.assertEqual(visibility.number(pointing['dec_degrees'], -90, 90, 'Dec'), record['dec_degrees'])
                if key.startswith('HYG:'):
                    self.assertTrue(any(lo <= int(key[4:]) <= hi for lo, hi in ranges), key)
                else:
                    self.assertIn(key, ids)
                for alias in catalogue.identifiers(record):
                    self.assertTrue(alias and alias not in catalogue.MOVING_NAMES, (key, alias))
                    self.assertIn(key, indexed_aliases[alias])
                batch.append(key)
                if len(batch) == 100:
                    self.assertEqual([t['id'] for t in catalogue.lookup(batch)], batch)
                    batch.clear()
                count += 1
            self.assertEqual([t['id'] for t in catalogue.lookup(batch)], batch)
            self.assertEqual(count, manifest['total'])
        self.assertEqual(len(indexed_aliases),419060)
        self.assertGreaterEqual(spaced, 362)
        print(f'{count} indexed actionable identities; {spaced} with spaces; {len(indexed_aliases)} validated search keys')

    def test_preservation_against_release_when_supplied(self):
        import os
        release = os.environ.get('ASTERIELLE_ATLAS_BASELINE')
        if not release:
            self.skipTest('Set ASTERIELLE_ATLAS_BASELINE to the verified Alpha.1.2.2 source directory')
        base = Path(release)/'data/library.sqlite'
        with closing(catalogue.open_catalogues()) as db:
            db.execute('attach database ? as old',(base.resolve().as_uri()+'?immutable=1',))
            self.assertEqual(db.execute('select count(*) from old.objects').fetchone()[0], 133103)
            db.execute('CREATE TEMP VIEW combined_objects AS SELECT * FROM main.objects UNION ALL SELECT * FROM sky.objects')
            db.execute('CREATE TEMP VIEW combined_identifiers AS SELECT * FROM main.identifiers UNION ALL SELECT * FROM sky.identifiers')
            self.assertFalse(db.execute('select id from old.objects except select id from combined_objects').fetchall())
            self.assertFalse(db.execute("select * from old.identifiers where normalized!='s171' except select * from combined_identifiers").fetchall())
            compare = """select a.id from old.objects a join combined_objects b using(id)
                         where json_extract(a.record, ?) is not json_extract(b.record, ?)"""
            for field in ('frame','type','name'):
                self.assertFalse(db.execute(compare, ('$.'+field,)*2).fetchall(), field)
            for field in ('ra_hours','dec_degrees'):
                changes={key for key, in db.execute(compare, ('$.'+field,)*2)}
                self.assertLessEqual(changes,set(catalogue.manifest()['previous_centre_ids']))
            old = json.loads((base.parent/'library-manifest.json').read_bytes())
            self.assertEqual(old['redirects'], catalogue.manifest()['redirects'])

    def test_actionable_choices_and_no_prefix_substitution(self):
        cases = {
            'Lobster Claw':['OSS:SH2-157'], 'Teddy Bear':['IC1795','OSS:SH2-171'],
            'Flying Bat':['WD:Q16605469'], 'Giant Squid':['OSS:OU4'],
            'Wizard':['OSS:WIZARD'], 'Heart':['OSS:HEART'], 'Soul':['OSS:SOUL'],
            'Tulip':['ATLAS:Q2475848'], "Wolf's Cave":['ATLAS:Q4009090'],
            'Ink Spot':['ATLAS:Q6860738'], 'Cosmic Question Mark':['OSS:QUESTION-MARK'],
            'Sadr Region':['WD:Q932017'], 'M102':['NGC5457','NGC5866'],
        }
        for query, ids in cases.items():
            with self.subTest(query=query):
                result = catalogue.search(query)
                self.assertEqual(sorted(t['id'] for t in result['targets']), sorted(ids))
                discoveries = catalogue.discover(query)
                self.assertEqual(sorted(m['target']['id'] for m in discoveries['matches'] if m['match_kind']!='related'), sorted(ids))
                if len(ids)>1:
                    self.assertEqual(discoveries['resolution'], 'ambiguous')
        for query in ('Sh2-3','OSS:M102','Planet Mars','Mars','LDN 912'):
            self.assertFalse(catalogue.search(query)['targets'])
        self.assertEqual(catalogue.search('Teddy Bear',page=1,page_size=1)['total'],2)
        self.assertEqual(catalogue.search('Teddy Bear',ids=['IC1795'])['total'],1)

    def test_gallery_and_discovery_share_local_direct_matches(self):
        with TemporaryDirectory() as temp:
            library = LocalLibrary(Path(temp))
            field = library.add_framing('NGC0224', {
                'name': 'Andromeda northern framing', 'ra_hours': .72, 'dec_degrees': 41.45,
                'frame': 'J2000', 'type': 'galaxy', 'source_note': 'Local test framing.',
            })
            cases = {
                'M31': {'NGC0224'}, 'M 31': {'NGC0224'}, 'NGC 224': {'NGC0224'},
                'Andromeda': {'NGC0224', field['id']}, 'M42': {'NGC1976'},
                'Orion Nebula': {'NGC1976'}, 'Sh2-157': {'OSS:SH2-157'},
                'Lobster Claw': {'OSS:SH2-157'}, 'Ou4': {'OSS:OU4'},
                'Squid Nebula': {'OSS:OU4'}, 'Teddy Bear': {'IC1795', 'OSS:SH2-171'},
                'HYG:10': {'HYG:10'}, field['name']: {field['id']},
                field['id']: {field['id']},
            }
            for query, expected in cases.items():
                with self.subTest(query=query):
                    gallery = library.search(query)
                    resolution = library.discover(query)
                    self.assertEqual({t['id'] for t in gallery['targets']}, expected)
                    self.assertEqual({m['target']['id'] for m in resolution['matches']
                                      if m['match_kind'] != 'related'}, expected)
                    self.assertEqual(resolution['direct_total'], gallery['total'])
                    self.assertEqual(resolution['resolution'],
                                     'ambiguous' if len(expected)>1 else 'direct')
            self.assertFalse(library.search('M31', types=['emission_nebula'])['targets'])
            self.assertFalse(library.search('M31', ids=[field['id']])['targets'])
            self.assertEqual(library.lookup([field['id']])[0]['ra_hours'], .72)
            self.assertNotEqual(library.lookup(['NGC0224'])[0]['ra_hours'], .72)

    def test_reserved_names_and_punctuation_do_not_browse_or_match_a_prefix(self):
        with TemporaryDirectory() as directory:
            library = LocalLibrary(Path(directory))
            scopes = (None, ['NGC5055', 'NGC0224'])
            for query in ('Sun', 'S u n', ' Mars ', '*', '???', '  ---  '):
                for ids in scopes:
                    with self.subTest(query=query, ids=ids):
                        self.assertEqual(library.search(query, ids=ids)['total'], 0)
                        self.assertEqual(library.discover(query)['matches'], [])
            for blank in ('', '   '):
                self.assertEqual(library.search(blank)['total'], 133447)
            self.assertEqual(library.search('Sunflower', ids=['NGC5055'])['total'], 1)

    def test_legacy_ra_just_below_24_survives_open_and_planning(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = manual(dict(name='Meridian private fixture', ra_hours=0.0, dec_degrees=58.0,
                                 frame='J2000', type='unknown', source_note='Legacy fixture'))
            target['ra_hours'] = 23.9999999999999
            source = root / 'personal-targets.json'
            source.write_text(json.dumps(dict(schema_version=1, targets=[target])))
            source.chmod(0o600)
            original = source.read_bytes()
            library = LocalLibrary(root)
            self.assertIn(target['id'], library.manifest()['target_ids'])
            self.assertEqual(library.search(target['name'])['targets'], [target])
            self.assertEqual(library.search('M31')['total'], 1)
            self.assertEqual(source.read_bytes(), original)
            site = {k:v for k,v in SIMULATOR_SITES['prairie'].items() if k!='name'}
            session = dict(date='2026-12-10', time='20:00', duration_minutes=1,
                           minimum_altitude=20, sectors=list(visibility.SECTORS))
            result = visibility.calculate(site, session, [target])['targets'][0]
            self.assertEqual(result['status'], 'calculated')
            self.assertEqual(validate_coordinates(dict(ra_hours=target['ra_hours'],
                                dec_degrees=target['dec_degrees'], frame=2))['ra_hours'], target['ra_hours'])

    def test_small_atlas_pages_reach_the_end_of_the_library(self):
        total = catalogue.manifest()['total']
        page, remainder = divmod(total - 1, 8)
        result = catalogue.search(page=page, page_size=8)
        self.assertEqual(result['total'], total)
        self.assertEqual(len(result['targets']), remainder + 1)
        self.assertTrue(all(catalogue.actionable(target) for target in result['targets']))
        self.assertEqual(catalogue.search(page=page + 1, page_size=8)['targets'], [])
        with self.assertRaises(ValueError):
            catalogue.search(page=62_501, page_size=8)

    def test_verified_field_reductions(self):
        from astropy.coordinates import FK4, FK5, SkyCoord
        import numpy as np
        inputs = SkyCoord([20*15+19/4, 23*15+56.6/4, 23*15+59.5/4],
                          [39+56/60, 64+4/60, 66+36/60], unit='deg',
                          frame=FK4(equinox='B1900', obstime='B1900'))
        positions = inputs.transform_to(FK5(equinox='J2000'))
        sadr, question = catalogue.lookup(['WD:Q932017','OSS:QUESTION-MARK'])
        self.assertAlmostEqual(sadr['ra_hours'], positions[0].ra.hour, places=9)
        self.assertAlmostEqual(sadr['dec_degrees'], positions[0].dec.deg, places=9)
        xyz = np.mean(positions.cartesian.xyz[:,1:],axis=1)
        midpoint = SkyCoord(x=xyz[0],y=xyz[1],z=xyz[2],representation_type='cartesian',frame=FK5(equinox='J2000'))
        self.assertAlmostEqual(question['ra_hours'],midpoint.spherical.lon.hour,places=9)
        self.assertAlmostEqual(question['dec_degrees'],midpoint.spherical.lat.deg,places=9)

    def test_site_and_horizon_inputs_invalidate_calculation(self):
        site = {k:v for k,v in SIMULATOR_SITES['prairie'].items() if k!='name'}
        session = dict(date='2026-12-10',time='20:00',duration_minutes=60,
                       minimum_altitude=20,sectors=list(visibility.SECTORS))
        targets = catalogue.lookup(['OSS:SH2-157','OSS:OU4'])
        result = visibility.calculate(site,session,targets,horizon={'simulation_site':'prairie'})
        for target in result['targets']:
            self.assertEqual(target['status'],'calculated')
        first = visibility.calculate(site,session,targets[:1],horizon={'simulation_site':'prairie'})
        self.assertEqual(first['targets'][0],result['targets'][0])
        constrained = visibility.calculate(site,dict(session,minimum_altitude=88),targets[:1])
        self.assertEqual(constrained['targets'][0]['visibility_seconds'],0)
        result['targets'][0]['samples'].clear()
        self.assertEqual(visibility.calculate(site,session,targets[:1],horizon={'simulation_site':'prairie'}),first)

    def test_custom_framing_is_persistent_and_acquisition_uses_its_centre(self):
        with TemporaryDirectory() as directory:
            lib = LocalLibrary(Path(directory))
            source = lib.lookup(['OSS:SH2-157'])[0]
            selection = dict(name='Claw composition', ra_hours=23.26, dec_degrees=59.5,
                             frame='J2000', type='unknown', source_note='User-entered field centre')
            point = lib.add_framing(source['id'], selection)
            self.assertEqual(point['framing_for'],source['id'])
            self.assertEqual(lib.lookup([source['id']]),[source])
            lib = LocalLibrary(Path(directory))
            self.assertEqual(lib.search('Claw composition')['targets'],[point])
            manifest = lib.manifest()
            self.assertIn(point['id'], manifest['target_ids'])
            self.assertEqual(manifest['personal_ids'], [point['id']])
            self.assertNotIn(source['id'], manifest['personal_ids'])
            caps = imaging.synthetic_capabilities(observing_rehearsal=True)
            def plan(key):
                return dict(camera=0,duration_seconds=10,gain=0,count=1,mode='deep_sky',target_id=key)
            with patch('asterielle.personal_targets.LocalLibrary',return_value=lib):
                for target in (point,source):
                    receipt = imaging.review(plan(target['id']),caps,observing_rehearsal=True,directory=directory)
                    self.assertTrue(receipt['valid'])
                    self.assertFalse(receipt['execution_enabled'])
                    self.assertEqual(receipt['target']['ra_hours'],target['ra_hours'])
            for bad in (float('nan'),24,-1,True):
                with self.assertRaises(ValueError):
                    manual(dict(selection,ra_hours=bad))

    def test_all_photo_subjects_and_hashes(self):
        manifest = json.loads((ROOT/'web/target-image-references.json').read_bytes())
        self.assertEqual(len({r['target_id'] for r in manifest['images']}),145)
        licence = {'CC-BY-4.0','CC-BY-2.0','CC-BY-SA-4.0','CC-BY-SA-2.0','CC0-1.0'}
        files = set()
        for row in manifest['images']+manifest['alternates']:
            self.assertTrue(catalogue.lookup([row['target_id']]))
            self.assertIn(row['licence'],licence)
            self.assertTrue(row['credit'] and row['licence_url'].startswith('https://'))
            for item in (row,row.get('detail')):
                if item:
                    name = ROOT/'web'/item['path'].lstrip('/')
                    self.assertTrue(name.is_relative_to(ROOT/'web/visual/targets'))
                    files.add(name)
                    with name.open('rb') as stream:
                        self.assertEqual(file_digest(stream, 'sha256').hexdigest(), item['sha256'])
        self.assertEqual(set((ROOT/'web/visual/targets').glob('*.jpg')),files)

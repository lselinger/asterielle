# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest

from asterielle.compositions import Conflict, FIELD, centre, stars
from asterielle.framing_http import workspace
from asterielle.immediate_observing import ImmediateObserving
from asterielle.personal_targets import LocalLibrary, manual


class CompositionTest(unittest.TestCase):
    def test_immutable_centre_revision_copy_and_membership(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            library = LocalLibrary(path)
            [source] = library.lookup(['NGC0224'])
            first = dict(action='create', base_field=None, subject_id=source['id'],
                         name='Andromeda halo', centre=dict(ra_hours=.7012345678901234,
                         dec_degrees=41.59543210987654), pa_deg=28.12345678901234)
            record = library.compositions.save(first, source)
            old = LocalLibrary(path).compositions.fields([record['field_id']])[0]
            self.assertEqual(record, old)
            self.assertIsNotNone(FIELD.fullmatch(old['field_id']))
            revised = dict(first, action='revise', base_field=old['field_id'], pa_deg=59)
            new = library.compositions.save(revised, source)
            with self.assertRaises(Conflict):
                library.compositions.save(revised, source)
            copy = library.compositions.save(dict(revised, action='duplicate'), source)
            self.assertNotEqual(copy['composition_id'], new['composition_id'])
            self.assertNotEqual(old['field_id'], new['field_id'])
            self.assertEqual(new['composition_id'], old['composition_id'])
            self.assertEqual(new['parent_field'], old['field_id'])
            self.assertEqual(workspace(library, {'field': old['field_id']})['field'], old)
            catalogue = workspace(LocalLibrary(path), {'list': '1'})['compositions']
            self.assertEqual([(item['field_id'], item['revision']) for item in catalogue],
                             [(copy['field_id'], 1), (new['field_id'], 2)])
            self.assertIn(old['field_id'], library.manifest()['field_ids'])
            self.assertNotIn(old['field_id'], library.manifest()['target_ids'])
            self.assertEqual(library.search('Andromeda halo')['total'], 0)
            results = library.lookup([old['field_id'], source['id'], new['field_id']])
            self.assertEqual(results[0]['ra_hours'].hex(), first['centre']['ra_hours'].hex())
            self.assertEqual(results[0]['dec_degrees'].hex(), first['centre']['dec_degrees'].hex())
            self.assertEqual(results[1], source)
            self.assertEqual(results[2]['composition_revision'], 2)
            self.assertEqual(library.manifest()['total'], 133447)

    def test_observe_keeps_the_pinned_panel_name_revision_and_centre(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            library = LocalLibrary(path)
            [source] = library.lookup(['NGC7000'])
            request = dict(action='create', base_field=None, subject_id=source['id'],
                           name='Cygnus Coast', centre=dict(ra_hours=21., dec_degrees=44.5),
                           pa_deg=21., mosaic=dict(width_deg=3.6, height_deg=3.2, overlap=.2))
            mosaic = library.compositions.save(request, source)
            newer = library.compositions.save(dict(request, action='revise', base_field=mosaic['field_id'],
                                                    pa_deg=63.), source)
            observer = SimpleNamespace(telescope=SimpleNamespace(directory=path))
            panel = mosaic['mosaic']['panels'][0]
            target = ImmediateObserving.target(observer, panel['field_id'])
            self.assertEqual(target, dict(id=panel['field_id'], name='Cygnus Coast · Panel 1',
                                          frame='J2000', **panel['centre'], composition_revision=1))
            new_target = ImmediateObserving.target(observer, newer['mosaic']['panels'][0]['field_id'])
            self.assertEqual(new_target['composition_revision'], 2)
            ordinary = ImmediateObserving.target(observer, source['id'])
            self.assertEqual(ordinary['id'], source['id'])
            self.assertNotIn('composition_revision', ordinary)

    def test_existing_personal_frame_and_pole(self):
        with TemporaryDirectory() as directory:
            library = LocalLibrary(Path(directory))
            definition = dict(name='Local framing', ra_hours=23.999999999998, dec_degrees=89.9,
                              frame='J2000', type='galaxy', source_note='User experiment')
            old = library.add_framing('NGC0224', definition)
            self.assertEqual(library.lookup([old['id']]), [old])
            plan = workspace(library, {'target': old['id']})
            self.assertEqual(plan['start']['ra_hours'], definition['ra_hours'])
            self.assertEqual(plan['catalogue_reference']['id'], 'NGC0224')
            with self.assertRaises(ValueError):
                centre(dict(ra_hours=0, dec_degrees=90))
            with self.assertRaises(ValueError):
                centre(dict(ra_hours=24, dec_degrees=30))
            with self.assertRaises(ValueError):
                centre(dict(ra_hours=0, dec_degrees=float('nan')))

    def test_offline_cones_at_wrap_and_poles(self):
        result = stars(dict(ra_hours=23.999, dec_degrees=5), 2)
        self.assertTrue(any(a < 2 for a, _ in result['stars']))
        self.assertTrue(any(a > 358 for a, _ in result['stars']))
        self.assertTrue(stars(dict(ra_hours=0, dec_degrees=90), 2)['stars'])

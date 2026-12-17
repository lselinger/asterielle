# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from asterielle.compositions import Conflict, OPTICS
from asterielle.framing_http import workspace
from asterielle.mosaic import ideal_grid
from asterielle.personal_targets import LocalLibrary


class MosaicTest(TestCase):
    def test_reference_layouts_against_wcslib(self):
        import numpy as np
        from astropy.wcs import WCS

        def wcs(position, angle):
            a = math.radians(angle)
            w = WCS(naxis=2)
            w.wcs.crpix = [1.,1.]
            w.wcs.crval = [15*position['ra_hours'],position['dec_degrees']]
            w.wcs.ctype = ['RA---TAN','DEC--TAN']
            w.wcs.cd = np.rad2deg([[-math.cos(a),math.sin(a)],[math.sin(a),math.cos(a)]])
            return w

        # True TAN detector edge coordinates, independent of the generator.
        half_sensor = np.array([2160,3840])*math.radians(3.6701/3600)/2
        examples = [
            (20.9191,44.465,82,3.8,5.8,.2), (2.7329,60.926,110,4.3,5.8,.21),
            (.7123194444,41.269,35,4.5,5.9,.24), (21.196,59.98,28,3.8,5.8,.2),
            (23.999,36,75,6.8,5.8,0), (.04,89.3,158,4.,5.2,.35),
            (.02,-87.8,250,1.,5.5,.30), (8.,-20.,0,2.,3.5,.2),
        ]
        for ra,dec,pa,width,height,fraction in examples:
            with self.subTest(ra=ra,dec=dec,pa=pa,width=width):
                point = dict(ra_hours=ra,dec_degrees=dec)
                region = dict(width_deg=width,height_deg=height,overlap=fraction)
                result = ideal_grid(point,pa,region,OPTICS)
                self.assertEqual(result,ideal_grid(point,pa,region,OPTICS))
                for overlap in result['overlap_axes']:
                    if overlap is not None:
                        self.assertGreaterEqual(overlap+1e-14,fraction)
                spans = np.tan(np.deg2rad([width,height])/2)
                plane = np.stack(np.meshgrid(*[np.linspace(-d,d,101) for d in spans]),axis=-1).reshape(-1,2)
                sky = wcs(point,pa).all_pix2world(plane,0)
                covered = np.zeros(len(sky),dtype=bool)
                for panel in result['panels']:
                    xy = wcs(panel['centre'],panel['pa_deg']).all_world2pix(sky,0)
                    covered |= np.all(np.abs(xy)<=half_sensor+2e-13,axis=1)
                self.assertTrue(covered.all())
        with self.assertRaisesRegex(ValueError,'15°'):
            ideal_grid(point,pa,dict(width_deg=27,height_deg=27,overlap=.2),OPTICS)
        with self.assertRaisesRegex(ValueError,'limit'):
            ideal_grid(point,pa,dict(width_deg=19,height_deg=19,overlap=.9),OPTICS)

    def test_revision_panel_lookup_and_storage_compatibility(self):
        with TemporaryDirectory() as directory:
            library=LocalLibrary(Path(directory))
            source,=library.lookup(['NGC7000'])
            centre=dict(ra_hours=20.919150123456789,dec_degrees=44.46514012345678)
            request=dict(action='create',base_field=None,subject_id=source['id'],
                         name='North America and Pelican',centre=centre,pa_deg=82.12453)
            single=library.compositions.save(request,source)
            geometry=dict(width_deg=3.8,height_deg=5.8,overlap=.2)
            full=dict(request,mosaic=geometry)
            first=library.compositions.save(full,source)
            root=first['field_id']
            ids=[p['field_id'] for p in first['mosaic']['panels']]
            self.assertEqual(len(ids),4)
            self.assertEqual(library.lookup([root]),[])
            self.assertNotIn(root,library.manifest()['field_ids'])
            self.assertTrue(set(ids+[single['field_id']]) <= set(library.manifest()['field_ids']))
            reopened=LocalLibrary(Path(directory))
            with patch('asterielle.mosaic.ideal_grid',side_effect=AssertionError('Cannot regenerate saved geometry')):
                self.assertEqual(workspace(reopened,{'field':root})['field'],first)
                self.assertEqual(workspace(reopened,{'field':ids[1]})['selected_panel'],ids[1])
                self.assertEqual(reopened.compositions.save(dict(full,action='revise',base_field=root),source),first)
            new=reopened.compositions.save(dict(full,action='revise',base_field=root,pa_deg=91),source)
            self.assertTrue(set(ids).isdisjoint(p['field_id'] for p in new['mosaic']['panels']))
            with self.assertRaises(Conflict):
                reopened.compositions.save(dict(full,action='revise',base_field=root),source)
            self.assertEqual(reopened.lookup([single['field_id']])[0]['ra_hours'].hex(),centre['ra_hours'].hex())
            for got,panel in zip(reopened.lookup(ids),first['mosaic']['panels']):
                self.assertEqual(got['mosaic_root'],root)
                for k in ('ra_hours','dec_degrees'):
                    self.assertEqual(got[k].hex(),panel['centre'][k].hex())
            with reopened.compositions.database(write=True) as db:
                db.execute('UPDATE mosaic_panels SET ordinal=8 WHERE id=?',(ids[0],))
            with self.assertRaisesRegex(ValueError,'could not be verified'):
                reopened.lookup(ids)

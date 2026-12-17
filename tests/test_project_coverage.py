# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
import io
from itertools import product
from math import radians, tan
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import numpy as np
from astropy.coordinates import CartesianRepresentation, FK5, SkyCoord
from astropy.io import fits
from astropy.wcs import WCS

from asterielle import coverage_geometry as geo
from asterielle.compositions import Conflict
from asterielle.mosaic import basis, ideal_grid
from asterielle.project_coverage import Coverage, Group, EXPOSURE_SCHEMA
from asterielle.personal_sky import PersonalSky, preview
from asterielle.projects_http import widget
from hashlib import sha256
from asterielle.projects import Projects, digest
import test_project_history as fixtures


def header(ra,dec,angle=0,sip=False,width=256,height=192,scale=0.01):
    t=radians(angle)
    c,s=np.cos(t),np.sin(t)
    return fits.Header(dict(CTYPE1='RA---TAN'+('-SIP' if sip else ''),
                            CTYPE2='DEC--TAN'+('-SIP' if sip else ''),
                            CRVAL1=ra,CRVAL2=dec,CRPIX1=(width+1)/2,CRPIX2=(height+1)/2,
                            CD1_1=-scale*c,CD1_2=scale*s,CD2_1=scale*s,CD2_2=scale*c,
                            RADESYS='FK5',EQUINOX=2000.,
                            **(dict(A_ORDER=2,B_ORDER=2,A_2_0=1e-4,A_1_1=-2e-5,B_0_2=-2e-4) if sip else {})))


def source(meta, hole=False):
    width,height=int(2*meta['CRPIX1']-1),int(2*meta['CRPIX2']-1)
    pixels=np.ones((height,width),dtype=np.int16)
    hdus=[fits.PrimaryHDU(pixels,meta)]
    if hole:
        mask=np.ones_like(pixels,dtype=np.uint8)
        mask[64:112,96:160]=0
        hdus.append(fits.ImageHDU(mask,name='COVERAGE'))
    output=io.BytesIO()
    fits.HDUList(hdus).writeto(output,checksum=True)
    return geo.source_geometry(output.getvalue())


def group_add(group, pair):
    group.add([geo.pack_mask(mask) for mask in pair])


class CoverageGeometryTests(TestCase):
    def test_support_extension_names_and_validation(self):
        shape = (192, 256)
        values = np.arange(np.prod(shape), dtype=np.uint16).reshape(shape)
        science = fits.ImageHDU(values, header(315, 44.5), name='SCI')
        coverage = fits.ImageHDU(np.ones(shape, dtype=np.int16))
        coverage.header['EXTNAME'] = 'Coverage'
        weights = fits.ImageHDU(np.ones(shape, dtype=np.float32))
        weights.header['EXTNAME'] = 'weights'

        def fits_bytes(*extensions):
            output = io.BytesIO()
            fits.HDUList([fits.PrimaryHDU(), *extensions]).writeto(output, checksum=True)
            return output.getvalue()

        valid = fits_bytes(science, coverage, weights)
        self.assertEqual(preview(valid, 'balanced')[0]['hdu'], 1)
        self.assertEqual(geo.source_geometry(valid)['measured']['support'],
                         'FITS coverage mask and valid pixels')

        duplicate = fits_bytes(science, coverage, fits.ImageHDU(coverage.data, name='COVERAGE'))
        corrupt = bytearray(valid)
        with fits.open(io.BytesIO(valid)) as hdus:
            corrupt[hdus[2].fileinfo()['datLoc']] ^= 1
        for data, message in ((duplicate, 'multiple coverage mask extensions'),
                              (bytes(corrupt), 'coverage mask checksum')):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    preview(data, 'balanced')
                with self.assertRaisesRegex(ValueError, message):
                    geo.source_geometry(data)

    def test_conservative_bounds_against_wcslib_at_wrap_and_high_declination(self):
        for ra,dec,angle,distortion in ((359.96,83,33,True),(40,1,0,False),(223,-36,124,True)):
            with self.subTest(ra=ra,angle=angle):
                meta=header(ra,dec,angle,distortion)
                support=source(meta,hole=True)
                frame=basis(ra/15,dec,angle+12)
                corners,area=geo.cells(frame,(-.024,-.022,.024,.022))
                low,high=geo.inside(support,corners)
                self.assertTrue(low.any())
                self.assertTrue((high&~low).any())
                self.assertTrue((~high).any())
                self.assertTrue((~low|high).all())
                self.assertLess(area.min(),area.max())
                # Independent WCSLIB inversion at nine positions in every TAN cell.
                wcs=WCS(meta)
                for u,v in ((0,0),(.5,.5),(1,1),(0,1),(1,0),(.25,.75),(.75,.25),(0,.75),(1,.25)):
                    p=corners[0]+u*(corners[1]-corners[0])+v*(corners[2]-corners[0])
                    sky=SkyCoord(CartesianRepresentation(*p.reshape(-1,3).T),frame=FK5(equinox='J2000'))
                    x,y=(q.reshape(low.shape) for q in wcs.world_to_pixel(sky))
                    valid=(x>=-.5)&(x<=255.5)&(y>=-.5)&(y<=191.5)&~(
                        (x>=95.5)&(x<159.5)&(y>=63.5)&(y<111.5))
                    self.assertTrue(valid[low].all())
                    self.assertFalse(valid[~high].any())

    def test_exact_offset_rotation_and_common_support(self):
        frame=basis(4,60)
        bounds=tuple(tan(radians(v)) for v in (-1,-.75,1,.75))
        corners,area=geo.cells(frame,bounds)
        whole=geo.inside(source(header(60,60)),corners)
        rotated=geo.inside(source(header(60.9,60,49)),corners)
        group=Group()
        group_add(group,whole)
        group_add(group,rotated)
        totals=group.output(area)
        self.assertEqual(totals['acquired'],[1,1])
        self.assertGreater(totals['common'][0],.55)
        self.assertLess(totals['common'][1],.95)
        self.assertTrue(totals['layers']['common']['gap'])
        with self.assertRaisesRegex(ValueError,'inverse bound'):
            bad=header(60,60,sip=True)
            bad['A_2_0']=.01
            source(bad)

    def test_mosaic_full_and_missing_seams_with_independent_filters(self):
        centre=dict(ra_hours=23.99,dec_degrees=76.)
        optics=dict(arcsec_per_px=36.,width_px=256,height_px=192)
        mosaic=ideal_grid(centre,0,dict(width_deg=3.8,height_deg=1.5,overlap=.3),optics)
        panels=[dict(panel,field_id=str(i)) for i,panel in enumerate(mosaic['panels'])]
        self.assertEqual(len(panels),2)
        record=dict(centre=centre,optics=optics,mosaic=dict(mosaic,panels=panels))
        frame=basis(**centre)
        region=geo.bounds(record)
        corners,area=geo.cells(frame,region)
        seams=Coverage.seams(region,geo.panel_bounds(record,frame,region))
        ir,lp=Group(),Group()
        self.assertTrue(seams.any())
        for i,panel in enumerate(panels):
            p=panel['centre']
            original=header(p['ra_hours']*15,p['dec_degrees'],panel['pa_deg'],scale=.0104)
            group_add(ir,geo.inside(source(original),corners))
            cropped=header(p['ra_hours']*15,p['dec_degrees'],panel['pa_deg'],
                           width=84,height=192)
            group_add(lp,geo.inside(source(cropped),corners))
        self.assertEqual(ir.output(area,seams)['seam'],[1,1])
        self.assertGreater(ir.output(area,seams)['acquired'][0],.99)
        self.assertLess(lp.output(area,seams)['seam'][1],.9)


class CoveragePersistenceTests(TestCase):
    def setUp(self):
        self.env=fixtures.HistoricalExposureTest()
        self.addCleanup(self.env.doCleanups)
        self.env.setUp()
        self.service=Coverage(self.env.projects,None,self.env.history.archives)

    def scan(self,service=None):
        svc=service or self.service
        key=self.env.project
        data=svc.status(key)
        return svc.scan(dict(project=key,version=data['version'],generation=data['generation'],after=''))

    def test_unassessed_then_sensor_identical_registration_and_no_time_credit(self):
        e=self.env
        e.save(e.stage())
        self.scan()
        data=self.service.status(e.project)
        self.assertEqual((data['total'],data['scanned']),(1,1))
        self.assertEqual(data['filters']['ircut']['sources'],0)
        self.assertEqual(sum(data['reasons'].values()),1)
        goal=e.record['mosaic']['panels'][0]
        p=goal['centre']
        e.hdu.header.update(header(p['ra_hours']*15,p['dec_degrees'],goal['pa_deg'],width=16,height=16,scale=.31))
        copies=e.exports/'renamed.fits'
        e.hdu.writeto(copies,overwrite=True,checksum=True)
        before=copies.read_bytes()
        e.save(e.stage('exports',[copies.name]))
        self.assertEqual(self.service.status(e.project)['scanned'],0)
        self.scan()
        data=self.service.status(e.project)
        self.assertEqual((data['total'],data['scanned']),(1,1))
        self.assertEqual(data['filters']['ircut']['sources'],1)
        self.assertEqual(data['filters']['lp']['sources'],0)
        self.assertFalse(data['measurements'][0]['exposure_duration_known'])
        self.assertEqual(data['measurements'][0]['provenance'],'Sensor-identical archive copy')
        self.assertLess(data['filters']['ircut']['acquired'][1],1)
        self.assertEqual(copies.read_bytes(),before)
        reopened=Coverage(Projects(e.projects.compositions,e.root/'holodeck'),None,e.history.archives)
        with patch.object(reopened,'read_source',side_effect=AssertionError('must reuse cache')):
            self.assertEqual(reopened.status(e.project),data)
            self.scan(reopened)
        detail=e.projects.detail(e.project)
        self.assertEqual(detail['goals'][0]['remaining'],60)
        self.assertEqual(e.save(e.stage('exports',[copies.name]))['saved'],0)
        self.assertEqual(self.service.status(e.project)['filters']['ircut']['sources'],1)

    def test_stale_generation_rejects_and_revised_geometry_gets_no_automatic_reuse(self):
        e=self.env
        key=e.project
        stale=self.service.status(key)
        e.save(e.stage())
        with self.assertRaisesRegex(Conflict,'progress changed'):
            self.service.scan(dict(project=key,version=stale['version'],generation=stale['generation'],after=''))
        self.scan()
        new=dict(e.record['centre'])
        new['dec_degrees']+=.2
        revised=e.projects.compositions.save(dict(action='revise',base_field=e.record['field_id'],
            subject_id=e.record['subject_id'],name=e.record['name'],centre=new,pa_deg=0,
            mosaic={k:e.record['mosaic'][k] for k in ('width_deg','height_deg','overlap')}),
            {'id':'NGC7000','type':'nebula','ra_hours':21,'dec_degrees':44.5,'frame':'J2000'})
        current=e.projects.detail(key)
        e.projects.mutate('adopt',uuid4().hex,dict(project=key,version=current['version'],name=current['name'],
            field=revised['field_id'],goals=[dict(field=revised['mosaic']['panels'][0]['field_id'],
                                                seconds=30,minutes=1,filter='ircut')]))
        empty=self.service.status(key)
        self.assertEqual(empty['root'],revised['field_id'])
        self.assertEqual((empty['total'],empty['scanned']),(0,0))
        self.assertIsNone(empty['filters']['ircut']['acquired'])

    def test_concurrent_edit_rejects_commit_and_restart_can_retry(self):
        e=self.env
        e.save(e.stage())
        def changed(*args):
            e.projects.mutate('edit',uuid4().hex,dict(project=e.project,version=1,name='Renamed',goals=e.goals))
            return {'reason':'Unavailable'}
        with patch.object(self.service,'archive_geometry',side_effect=changed):
            with self.assertRaisesRegex(Conflict,'evidence changed'):
                self.scan()
        self.assertEqual(self.service.status(e.project)['scanned'],0)
        self.scan()
        self.assertEqual(self.service.status(e.project)['scanned'],1)


    def test_mask_invalidity_and_old_reference_products(self):
        import cv2
        from asterielle.compositions import encoded

        e=self.env
        gallery=PersonalSky(e.root,{}, {})
        service=Coverage(e.projects,gallery,{})
        for extension, mode in product(('COVERAGE', 'Coverage', 'coverage'),
                                        ('valid', 'zero', 'blank', 'unsigned', 'scaled', 'float')):
            with self.subTest(extension=extension, mode=mode):
                shape=(256,256)
                pixels=np.arange(256**2,dtype=np.uint16).reshape(shape)
                support=fits.ImageHDU(np.ones(shape,dtype={'unsigned':np.uint16,'float':np.float32}.get(mode,np.int16)))
                support.header['EXTNAME'] = extension
                centre=support.data[64:192,64:192]
                if mode=='blank':
                    centre[:]=32767
                    support.header['BLANK']=32767
                elif mode=='scaled':
                    support.data[:]=0
                    centre[:]=2
                    support.header.update({'BSCALE':-2.0,'BZERO':3.0})
                elif mode=='float':
                    centre[:]=np.nan
                elif mode!='valid':
                    centre[:]=0
                binary=io.BytesIO()
                fits.HDUList([fits.PrimaryHDU(pixels,header(315,44.5,width=256,height=256,scale=.1)),support]).writeto(binary,checksum=True)
                raw=binary.getvalue()
                photo=gallery.add(content=raw,name=mode+'.fits')['id']
                _,png=gallery.get(photo,'balanced')
                raster=cv2.imdecode(np.frombuffer(png,dtype=np.uint8),cv2.IMREAD_UNCHANGED)
                valid = int(mode=='valid')
                self.assertEqual(raster[raster.shape[0]//2,raster.shape[1]//2,3],255*valid)
                self.assertEqual(raster[:,:,3].max(),255)
                project=e.projects.mutate('create',uuid4().hex,dict(name='Mask',mode='physical',reference=photo,
                                                                   field=e.record['field_id'],goals=e.goals))['id']
                with e.projects.db(True) as db:
                    _,doc,_,token=service.scope(db,project)
                    old_policy='project-coverage-v1:tan-sip-whole-cell-v2'
                    db.execute('INSERT INTO project_coverage_summary VALUES (?,?,?)',
                               (project,digest([old_policy,token]),encoded({'reference':{'acquired':[1,1]}})))
                for old_policy in (EXPOSURE_SCHEMA, 'project-coverage-v1:tan-sip-whole-cell-v2'):
                    with e.projects.db(True) as db:
                        db.execute('INSERT OR REPLACE INTO project_coverage_products VALUES (?,?,?,?,?,?,?)',
                                   (project,'',doc['digest'],photo,old_policy,'',encoded({'region':'obsolete'})))
                    self.assertIsNone(service.status(project)['reference']['acquired'])
                    self.assertIsNone(widget(e.projects,dict(id=project))['selected']['coverage'])
                data=service.reference(project)
                self.assertEqual(data['reference']['acquired'],[valid,valid])
                reopening=Coverage(Projects(e.projects.compositions,e.root/'holodeck'),gallery,{})
                self.assertEqual(reopening.status(project),data)
                summary=widget(e.projects,dict(id=project))['selected']
                self.assertEqual(summary['coverage']['reference'],[valid,valid])
                self.assertTrue(all(panel['acquired']==[valid,valid] for panel in summary['coverage']['reference_panels']))
                self.assertEqual(sum(goal['remaining'] for goal in summary['goals']),240)
                self.assertEqual(sha256(gallery.original(photo)).hexdigest(),photo)

    def test_contradictory_receipt_quarantines_even_if_goal_does_not_match(self):
        e=self.env
        e.hdu.header.update(header(315,44.5,width=16,height=16,scale=.4))
        e.hdu.writeto(e.archive/e.frame,overwrite=True,checksum=True)
        e.journal(actual=30)
        e.save(e.stage())
        self.scan()
        self.assertEqual(self.service.status(e.project)['filters']['ircut']['sources'],1)
        e.journal(actual=20,accepted=False)
        review=e.stage(goal=1)
        self.assertTrue(review['rows'][0]['receipt_conflict'])
        self.assertEqual(self.service.status(e.project)['filters']['ircut']['sources'],1)
        e.save(review)
        self.assertEqual(self.service.status(e.project)['filters']['ircut']['sources'],0)
        self.scan()
        self.assertEqual(self.service.status(e.project)['filters']['ircut']['sources'],0)
        detail=e.projects.detail(e.project)
        stats=detail['historical_exposures'][detail['goals'][0]['id']]
        self.assertEqual((stats['verified'],stats['disputed'],stats['accepted_us']),(0,1,0))
        self.assertEqual(detail['goals'][0]['remaining'],60)
        self.assertEqual(len(e.history.evidence(e.project,0)['exposures']),2)

    def test_saved_historical_assessment_keeps_exact_revision(self):
        e=self.env
        e.hdu.header.update(header(315,44.5,width=16,height=16,scale=.4))
        e.hdu.writeto(e.archive/e.frame,overwrite=True,checksum=True)
        e.journal(actual=30)
        e.save(e.stage())
        self.scan()
        before=self.service.status(e.project)
        original=e.record
        revision=e.projects.compositions.save(dict(action='revise',base_field=original['field_id'],
            subject_id='NGC7000',name='Mosaic',centre=original['centre'],pa_deg=63.,
            mosaic=dict(width_deg=3.5,height_deg=5.2,overlap=.2)),
            dict(id='NGC7000',type='nebula',ra_hours=21,dec_degrees=44.5,frame='J2000'))
        e.projects.mutate('adopt',uuid4().hex,dict(project=e.project,version=1,field=revision['field_id'],
            name='Mosaic project',goals=[dict(field=revision['mosaic']['panels'][0]['field_id'],filter='lp',seconds=30,minutes=1)]))
        self.assertEqual(self.service.status(e.project,1),before)
        self.assertEqual(self.service.status(e.project)['root'],revision['field_id'])

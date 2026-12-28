# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock

try:
    import cv2
    import numpy as np
    from astropy.io import fits
    from asterielle import photographic_finish as finish
except ImportError:
    finish = None
from asterielle import finish_http

SESSION = '43' * 16


class Handler:
    def __init__(self, root, value=None, allowed=True):
        wire=json.dumps(value or {}).encode()
        self.headers={'Content-Length':str(len(wire)), 'Content-Type':'application/json'}
        self.rfile=io.BytesIO(wire)
        self.allowed=allowed
        self.observation=SimpleNamespace(product_root=lambda:root,state={'phase':'ready'},recorded_source=None)
        self.response_headers={}

    def immediate_observing(self):
        return self.observation

    def post_authorized(self):
        return self.allowed

    def reject_operation_csrf(self,message):
        self.reply(403,{'error':message})

    def reply(self,status,value,mime=None):
        self.response=(status,value,mime)


class RequestTests(TestCase):
    def test_csrf_rejection_without_dispatch(self):
        handler=Handler(None,allowed=False)
        finish_http.post(handler)
        self.assertEqual(handler.response[0],403)
        self.assertEqual(handler.rfile.tell(),0)

    def test_request_checks_and_worker_busy(self):
        for request in ({}, {'session':'../'+SESSION,'action':'preview','settings':{},'revision':None},
                        {'session':SESSION,'action':'export','settings':{},'revision':None}):
            handler=Handler(None,request)
            finish_http.post(handler)
            self.assertEqual(handler.response[0],400)
        with finish_http.WORKER:
            handler=Handler(None,dict(session=SESSION,action='preview',settings={},revision=None))
            finish_http.post(handler)
            self.assertEqual(handler.response[0],429)


class FinishTests(TestCase):
    def setUp(self):
        if finish is None:self.skipTest('Bundled FITS rendering dependencies unavailable')
        finish_http.CACHED=None
        self.addCleanup(setattr,finish_http,'CACHED',None)
        self.temporary=TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name)
        self.folder=self.root/SESSION
        self.folder.mkdir()
        self.color,self.coverage=self.data()
        self.fits_path=self.folder/'integrated.fits'
        self.receipt=self.folder/'session.json'
        self.receipt.write_text(json.dumps(dict(id=SESSION,outcome='completed',products=['fits'],
            dataset={'name':'Test field'},ended_at='2026-12-18T04:20:00Z',source='synthetic_fixture')))
        self.write_fits()

    @staticmethod
    def data():
        y,x=np.mgrid[:160,:128]
        signal=(x*.23+y*.16+1300).astype(np.float32)
        for cx,cy in [(42,45),(76,90),(63,117),(89,49),(36,107)]:
            signal+=np.float32(1000*np.exp(-((x-cx)**2+(y-cy)**2)/3.8))
        color=np.array([signal*1.13,signal,signal*.97],np.float32)
        coverage=np.full(signal.shape,12,np.int32)
        coverage[:4]=0;coverage[-4:]=0;coverage[:,:5]=0;coverage[:,-4:]=0
        coverage[-14,-14]=4
        color[:,coverage==0]=np.nan
        return color,coverage

    def write_fits(self,duplicate=False,**provenance):
        hdr=fits.Header(dict(NCOMBINE=12,CTYPE3='RGB',**provenance))
        masks=[fits.ImageHDU(self.coverage,name='COVERAGE')]
        if duplicate:masks.append(fits.ImageHDU(self.coverage,name='Coverage'))
        fits.HDUList([fits.PrimaryHDU(self.color,hdr),*masks]).writeto(self.fits_path,overwrite=True)

    def request(self,action='preview',settings=None,revision=None):
        return Handler(self.root,dict(session=SESSION,action=action,settings=settings or {},revision=revision))

    def test_legacy_unsigned_coverage_preserves_support_and_count_checks(self):
        with fits.open(self.fits_path, do_not_scale_image_data=True) as hdus:
            expected = finish.Raster(hdus)
        self.coverage = self.coverage.astype(np.uint16)
        self.write_fits()
        with fits.open(self.fits_path, do_not_scale_image_data=True) as hdus:
            self.assertEqual(hdus['COVERAGE'].header['BZERO'], 32768)
            actual = finish.Raster(hdus)
            self.assertEqual(expected.cropped, actual.cropped)
            self.assertTrue(np.array_equal(expected.valid, actual.valid))
            for field, value in [('BZERO', 1), ('BSCALE', 2), ('BLANK', 0)]:
                with self.subTest(field=field):
                    header = hdus['COVERAGE'].header
                    header[field] = value
                    with self.assertRaisesRegex(ValueError, 'unsupported'):
                        finish.Raster(hdus)
                    del header[field]
                    header['BZERO'] = 32768
                    header['BSCALE'] = 1
        self.coverage[10, 10] = 65535
        self.write_fits()
        with fits.open(self.fits_path, do_not_scale_image_data=True) as hdus:
            with self.assertRaisesRegex(ValueError, 'invalid counts'):
                finish.Raster(hdus)

    def test_round_trip_preview_export_reset_and_provenance(self):
        before=hashlib.sha256(self.fits_path.read_bytes()).hexdigest()
        first=self.request()
        finish_http.post(first)
        self.assertEqual(first.response[0],200)
        revision=first.response_headers['X-Asterielle-Finish-Revision']
        cached=self.request()
        finish_http.post(cached)
        self.assertEqual(cached.response[1],first.response[1])
        adjusted=self.request(settings=dict(warmth=.28,stars=0.,denoise=.1))
        finish_http.post(adjusted)
        self.assertEqual(adjusted.response[0],200)
        self.assertNotEqual(adjusted.response[1],first.response[1])
        self.assertEqual(revision,adjusted.response_headers['X-Asterielle-Finish-Revision'])
        derivative=self.request('export',dict(warmth=.28,stars=0.,denoise=.1),revision)
        finish_http.post(derivative)
        self.assertEqual(derivative.response[0],200)
        data=derivative.response[1]
        self.assertEqual(data[:4],b'\xff\xd8\xff\xfe')
        length=int.from_bytes(data[4:6],'big')
        receipt=json.loads(data[6:4+length])
        self.assertEqual(receipt['algorithm'],finish.VERSION)
        self.assertEqual(receipt['source'],'synthetic_fixture')
        self.assertEqual(receipt['parameters']['stars'],0.)
        self.assertEqual(receipt['parameters']['warmth'],.28)
        self.assertEqual(receipt['stellar_processing'], {
            'method':finish.stellar.METHOD, 'version':finish.stellar.VERSION,
            'strength':.48, 'estimated_profiles':receipt['estimated_stellar_cores'],
        })
        self.assertGreater(receipt['estimated_stellar_cores'],0)
        self.assertFalse(receipt['generative_ai'])
        rgb=cv2.imdecode(np.frombuffer(data,np.uint8),cv2.IMREAD_COLOR)
        x,y,r,b=receipt['pixel_bounds_xyxy']
        self.assertEqual(rgb.shape[:2],(b-y,r-x))
        preview=cv2.imdecode(np.frombuffer(adjusted.response[1],np.uint8),cv2.IMREAD_COLOR)
        np.testing.assert_array_equal(preview,rgb)  # 1:1 fixture, same exact evaluator
        returned=self.request(settings=dict(stars=1.))
        finish_http.post(returned)
        self.assertEqual(returned.response[1],first.response[1])
        self.assertEqual(hashlib.sha256(self.fits_path.read_bytes()).hexdigest(),before)

    def test_rendering_mode_cache_and_classic_recipe_identity(self):
        automatic=self.request()
        finish_http.post(automatic)
        self.assertEqual(automatic.response[0], 200)
        self.assertEqual(automatic.response_headers['X-Asterielle-Finish-Algorithm'], finish.VERSION)
        classic=self.request(settings={'look':'classic'})
        finish_http.post(classic)
        self.assertEqual(classic.response[0], 200)
        self.assertEqual(classic.response_headers['X-Asterielle-Finish-Algorithm'], finish.CLASSIC_VERSION)
        self.assertNotEqual(automatic.response[1], classic.response[1])
        repeated=self.request()
        finish_http.post(repeated)
        self.assertEqual(automatic.response[1], repeated.response[1])
        export=self.request('export', revision=automatic.response_headers['X-Asterielle-Finish-Revision'])
        finish_http.post(export)
        self.assertEqual(export.response[0],200)
        data=export.response[1]
        recipe=json.loads(data[6:4+int.from_bytes(data[4:6], 'big')])
        self.assertEqual(recipe['enhancement']['denoise'],'bounded-local-luminance-and-chroma')
        self.assertEqual(recipe['parameters']['look'], 'adaptive')

    def test_artistic_palettes_share_cached_rgb_estimates_and_preserve_natural(self):
        y,x=np.mgrid[:160,:128]
        self.color[0]+=np.float32(260*np.exp(-((x-47)**2+(y-64)**2)/330))
        self.color[1]+=np.float32(165*np.exp(-((x-81)**2+(y-105)**2)/260))
        self.color[2]+=np.float32(230*np.exp(-((x-81)**2+(y-105)**2)/260))
        self.write_fits(ORIGSRC='ARCHIVED',FILTER='LP')
        before=hashlib.sha256(self.fits_path.read_bytes()).digest()

        def run(action='preview', revision=None, **settings):
            handler=self.request(action,settings,revision)
            finish_http.post(handler)
            self.assertEqual(handler.response[0],200,handler.response[1])
            return handler

        with mock.patch.object(finish,'prepare_palette',wraps=finish.prepare_palette) as prepare:
            original=run()
            self.assertEqual(prepare.call_count,0)
            self.assertEqual(original.response_headers['X-Asterielle-Palette-Availability'],'available')
            hoo=run(palette='hoo')
            sho=run(palette='sho',palette_balance=.35)
            self.assertEqual(prepare.call_count,1)
            self.assertEqual(sho.response_headers['X-Asterielle-Palette-State'],'artistic')
            self.assertNotEqual(hoo.response[1],original.response[1])
            self.assertNotEqual(sho.response[1],hoo.response[1])
            self.assertNotEqual(sho.response[1],run(palette='sho',palette_balance=-.35).response[1])
            self.assertEqual(run(palette='natural').response[1],original.response[1])
            data=run('export',sho.response_headers['X-Asterielle-Finish-Revision'],
                     palette='sho',palette_balance=.35).response[1]
            self.assertEqual(prepare.call_count,1)
            recipe=json.loads(data[6:4+int.from_bytes(data[4:6],'big')])
            self.assertEqual(recipe['palette_processing']['version'],finish.palettes.VERSION)
            self.assertEqual(recipe['palette_processing']['recorded_filter'],'LP')
            self.assertEqual(recipe['palette_processing']['cool_emphasis'],.35)
            self.assertEqual(sho.response[1],data[:2]+data[4+int.from_bytes(data[4:6],'big'):])
        self.assertEqual(hashlib.sha256(self.fits_path.read_bytes()).digest(),before)
        prepared=finish_http.CACHED[1]
        a=finish.preview(prepared,finish.Settings())
        b=finish.preview(prepared,finish.Settings(palette='sho'))
        self.assertLessEqual(np.max(np.abs(a@finish.LUMA-b@finish.LUMA)),1.0001)

    def test_palette_requires_recorded_lp_and_weak_signal_falls_back(self):
        for source,filter_,state in [('ARCHIVED','IRCUT','requires-lp'),
                                     ('SYNTHETIC','LP','unverified-source')]:
            finish_http.CACHED=None
            self.write_fits(ORIGSRC=source,FILTER=filter_)
            original=self.request()
            finish_http.post(original)
            self.assertEqual(original.response_headers['X-Asterielle-Palette-Availability'],state)
            invalid=self.request(settings={'palette':'hoo'})
            finish_http.post(invalid)
            self.assertEqual(invalid.response[0],422)

        self.coverage[self.coverage>0]=1
        self.write_fits(ORIGSRC='ARCHIVED',FILTER='LP')
        finish_http.CACHED=None
        sky=finish.palettes.estimate(np.zeros((64,64,3),np.float32),np.ones((64,64),bool),
                                     1.,1.,10)
        self.assertEqual(sky.status,'insufficient-colour')
        with fits.open(self.fits_path,mode='update') as hdus:
            hdus[0].header['NCOMBINE']=1
        original=self.request()
        weak=self.request(settings={'palette':'sho'})
        finish_http.post(original)
        finish_http.post(weak)
        self.assertEqual(weak.response[0],200)
        self.assertEqual(weak.response_headers['X-Asterielle-Palette-State'],'insufficient-colour')
        self.assertEqual(weak.response[1],original.response[1])

    def test_artistic_settings_validate_and_native_sampling_is_stripe_consistent(self):
        for invalid in ({'palette':'sii'}, {'look':'classic','palette':'hoo'}, {'palette_balance':1.1}):
            with self.assertRaises(ValueError):
                finish.Settings.parse(invalid)
        rng=np.random.default_rng(124)
        planes=rng.random((71,62,2),dtype=np.float32)
        shape=(217,181)
        sample=finish.palettes._sample
        whole=sample(planes,0,shape,shape)
        cut=97
        strips=np.concatenate([sample(planes,0,(cut,shape[1]),shape),
                               sample(planes,cut,(shape[0]-cut,shape[1]),shape)])
        np.testing.assert_allclose(whole,strips,atol=.04,rtol=0)

    def test_full_extent_masks_and_stellar_recombination(self):
        with fits.open(self.fits_path,do_not_scale_image_data=True) as hdus:
            raster=finish.Raster(hdus)
            prepared=finish.prepare(raster,False)
            settings=finish.Settings(clean_edges=False,denoise=0)
            output=finish.export(raster,prepared,settings)
            np.testing.assert_array_equal(output[~raster.valid],np.broadcast_to([13,18,26],output[~raster.valid].shape))
            self.assertIsNone(prepared.stars)
            prepared.stars=finish.prepare_stars(raster,prepared)
            model=prepared.stars.model
            self.assertGreater(model.count,0)
            reduced=finish.export(raster,prepared,finish.Settings(clean_edges=False,stars=0,denoise=0))
            self.assertGreater(np.count_nonzero(output!=reduced),0)
            for top,_,plane,valid,_ in raster.samples(raster.full,prepared.noise,lambda:None):
                component=finish.stellar.component(plane,valid,model.stripes[top//finish.STRIPE],top)
                self.assertTrue(np.all(component >= 0))
                self.assertFalse(np.any(component[~valid]))
                np.testing.assert_allclose((plane-component)+component,plane,atol=.00390625,rtol=0)
            np.testing.assert_array_equal(finish.export(raster,prepared,settings),output)

    def test_lazy_model_cache_isolated_by_source_and_geometry(self):
        second='44'*16
        folder=self.root/second
        folder.mkdir()
        row=json.loads(self.receipt.read_text())
        (folder/'session.json').write_text(json.dumps(dict(row,id=second)))
        with fits.open(self.fits_path,memmap=False) as hdus:
            hdus[0].data=np.roll(hdus[0].data,7,axis=2)
            hdus[1].data=np.roll(hdus[1].data,7,axis=1)
            hdus.writeto(folder/'integrated.fits')

        def request(session=SESSION,**settings):
            handler=Handler(self.root,dict(session=session,action='preview',settings=settings,revision=None))
            finish_http.post(handler)
            self.assertEqual(handler.response[0],200)
            return handler

        with mock.patch.object(finish.stellar,'fit',wraps=finish.stellar.fit) as fit:
            original=request()
            self.assertEqual(fit.call_count,0)
            moderate=request(stars=.5)
            maximum=request(stars=0.)
            self.assertNotEqual(moderate.response[1],maximum.response[1])
            self.assertNotEqual(original.response[1],moderate.response[1])
            self.assertEqual(request().response[1],original.response[1])
            self.assertEqual(fit.call_count,1)
            second_source=request(second,stars=0.)
            self.assertNotEqual(second_source.response[1],maximum.response[1])
            self.assertNotEqual(second_source.response_headers['X-Asterielle-Finish-Revision'],
                                original.response_headers['X-Asterielle-Finish-Revision'])
            self.assertEqual(fit.call_count,2)
            self.assertEqual(request(stars=0.).response[1],maximum.response[1])
            self.assertEqual(fit.call_count,3)
            request(stars=0.,clean_edges=False)
            self.assertEqual(fit.call_count,4)

    def test_acquisition_start_interrupts_cold_fit_and_releases_worker(self):
        first=self.request()
        finish_http.post(first)
        handler=self.request(settings={'stars':0.})
        detect=finish.stellar.peaks

        def observing_started(*args):
            detected=detect(*args)
            handler.observation.state['phase']='imaging'
            return detected

        with mock.patch.object(finish.stellar,'peaks',side_effect=observing_started):
            finish_http.post(handler)
        self.assertEqual(handler.response[0],423)
        self.assertIsNone(finish_http.CACHED)
        retry=self.request(settings={'stars':0.})
        finish_http.post(retry)
        self.assertEqual(retry.response[0],200)
        self.assertGreater(finish_http.CACHED[1].stars.model.count,0)

    def test_only_cold_stellar_preparation_gets_the_larger_budget(self):
        elapsed = 0.
        prepare_stars = finish.prepare_stars
        preview = finish.preview

        def slow_model(raster, prepared, check):
            nonlocal elapsed
            elapsed += 40.
            check()
            return prepare_stars(raster, prepared, check)

        def slow_cached_preview(*args):
            nonlocal elapsed
            elapsed += 19.
            return preview(*args)

        with mock.patch.object(finish_http, 'monotonic', side_effect=lambda: elapsed):
            with mock.patch.object(finish, 'prepare_stars', side_effect=slow_model):
                first = self.request(settings={'stars': .5})
                finish_http.post(first)
                self.assertEqual(first.response[0], 200)
                revision = first.response_headers['X-Asterielle-Finish-Revision']
                finish_http.release_idle_cache()
                exported = self.request('export', revision=revision, settings={'stars': .5})
                finish_http.post(exported)
                self.assertEqual(exported.response[0], 200)
            with mock.patch.object(finish, 'preview', side_effect=slow_cached_preview):
                cached = self.request(settings={'stars': .4})
                finish_http.post(cached)
                self.assertEqual(cached.response[0], 423)

    def test_idle_reclamation_rebuilds_identical_export(self):
        import weakref

        request = self.request(settings={'stars':0.})
        finish_http.post(request)
        revision = request.response_headers['X-Asterielle-Finish-Revision']
        selected = weakref.ref(finish_http.CACHED[1])
        export = self.request('export', revision=revision, settings={'stars':0.})
        finish_http.post(export)
        with mock.patch.object(finish_http, '_schedule_expiry'):
            with finish_http.WORKER:
                finish_http._expire()
            self.assertIsNotNone(selected())
        with mock.patch.object(finish_http, '_cache_until', 0.):
            finish_http._expire()
        self.assertIsNone(finish_http.CACHED)
        self.assertIsNone(selected())
        rebuilt = self.request('export', revision=revision, settings={'stars':0.})
        finish_http.post(rebuilt)
        self.assertEqual(rebuilt.response[0], 200)
        self.assertEqual(rebuilt.response[1], export.response[1])

    def test_active_acquisition_and_stale_source(self):
        h=self.request()
        h.observation.state['phase']='imaging'
        finish_http.post(h)
        self.assertEqual(h.response[0],423)
        h=self.request()
        finish_http.post(h)
        rev=h.response_headers['X-Asterielle-Finish-Revision']
        os.utime(self.fits_path,ns=(1,1))
        export=self.request('export',revision=rev)
        finish_http.post(export)
        self.assertEqual(export.response[0],409)
        with mock.patch.object(finish,'Raster',side_effect=AssertionError('active request must not decode')):
            h=self.request()
            h.observation.recorded_source=object()
            finish_http.post(h)
            self.assertEqual(h.response[0],423)

    def test_session_gating_corrupted_support_and_symlinks(self):
        value=json.loads(self.receipt.read_text())
        self.receipt.write_text(json.dumps(dict(value,outcome='stopped')))
        handler=self.request();finish_http.post(handler)
        self.assertEqual(handler.response[0],404)
        self.receipt.write_text(json.dumps(value))
        self.write_fits(duplicate=True)
        handler=self.request();finish_http.post(handler)
        self.assertEqual(handler.response[0],422)
        self.fits_path.rename(self.root/'elsewhere.fits')
        self.fits_path.symlink_to(self.root/'elsewhere.fits')
        handler=self.request();finish_http.post(handler)
        self.assertIn(handler.response[0],(404,422))
        handler=self.request(settings={'denoise':9})
        finish_http.post(handler)
        self.assertEqual(handler.response[0],422)


class EnhancementTests(TestCase):
    def setUp(self):
        if finish is None:
            self.skipTest('Bundled FITS rendering dependencies unavailable')

    def test_repeated_sky_tilt_is_bounded_and_diffuse_emission_is_retained(self):
        y, x = np.mgrid[-1:1:256j, -1:1:256j]
        offset = (24*y + 9*x)[..., None] * np.array([1.8, 1., 1.1], np.float32)
        nebula = np.exp(-((x/.29)**2 + (y/.25)**2))[..., None] * np.array([95., 22., 14.])
        field = np.asarray(1000 + offset + nebula, np.float32)
        valid = np.ones(x.shape, bool)
        estimate = finish.enhancement.sky_tilt(field, valid, 1., 150.)
        self.assertEqual(estimate.reason, 'bounded-tilt')
        correction = estimate.offset(0, x.shape, x.shape)
        self.assertLess(float(np.ptp(correction[..., 0])), float(np.ptp(offset[..., 0])))
        corrected = field - correction
        quiet = nebula[..., 0] < .1
        self.assertLess(float(np.std(corrected[..., 1][quiet])),
                        .6 * float(np.std(field[..., 1][quiet])))
        centre = (128, 128)
        self.assertLess(abs(float(correction[centre][0])), 1.)
        self.assertFalse(np.any(finish.enhancement.sky_tilt(
            np.asarray(1000 + nebula, np.float32), valid, 1., 150.).slopes))
        valid[:128] = False
        self.assertEqual(finish.enhancement.sky_tilt(field, valid, 1., 150.).reason,
                         'insufficient-sky-support')

    def test_chroma_noise_falls_without_suppressing_a_compact_profile(self):
        rng = np.random.default_rng(731)
        y, x = np.mgrid[-80:81, -80:81]
        chroma = rng.normal(0, 5, x.shape).astype(np.float32)
        luminance = rng.normal(0, 1.8, x.shape).astype(np.float32)
        profile = 170*np.exp(-(x*x+y*y)/8.)
        scene = np.asarray(1000 + (profile + luminance)[..., None]
                           + chroma[..., None] * np.array((1., 0., -1.)), np.float32)
        valid = np.ones(x.shape, bool)
        adjusted = scene - .2 * finish.enhancement.texture(scene, valid, 2.5)
        dark = x*x+y*y > 25**2
        before = scene[..., 0] - scene[..., 2]
        after = adjusted[..., 0] - adjusted[..., 2]
        self.assertLess(np.std(after[dark]), .76*np.std(before[dark]))
        center = x*x+y*y <= 6**2
        old_flux = (scene[..., 1][center] - 1000).sum()
        new_flux = (adjusted[..., 1][center] - 1000).sum()
        self.assertLess(abs(new_flux/old_flux - 1), .02)

    def test_adaptive_stripes_match_one_pass_without_hidden_edge_values(self):
        height, width = 275, 156
        rng = np.random.default_rng(481)
        color = rng.normal(1000, 4, (3, height, width)).astype(np.float32)
        count = np.full((height,width), 8, np.int32)
        count[:, :4] = 0
        count[110:140, 70:75] = 0
        color[:, count == 0] = np.nan
        header = fits.Header(dict(NCOMBINE=8, CTYPE3='RGB'))
        hdus = [fits.PrimaryHDU(color, header), fits.ImageHDU(count, name='COVERAGE')]
        raster = finish.Raster(hdus)
        planes = np.moveaxis(np.nan_to_num(color), 0, -1).copy()
        expected = finish.enhancement.texture(planes,raster.valid,3.5)
        stripe = np.concatenate([d for _,_,_,_,d in raster.samples(
            raster.full,3.5,lambda:None,adaptive=True)])
        np.testing.assert_allclose(stripe,expected,rtol=0,atol=.0002)
        self.assertFalse(np.any(stripe[~raster.valid]))

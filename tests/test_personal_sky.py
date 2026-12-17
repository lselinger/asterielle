# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from asterielle.personal_sky import PersonalSky, bayer_display, image_shape, preview, stretch_display


def fixture(*, solved=True, singular=False, reflected=False):
    """Deterministic test pixels, never observational evidence."""
    import numpy as np
    from astropy.io import fits
    from astropy.wcs import WCS

    source=WCS(naxis=2)
    source.wcs.ctype=['RA---TAN','DEC--TAN']
    source.wcs.crpix=[28.3,20.1]
    source.wcs.crval=[359.99,73.1]
    source.wcs.cd=[[-.003,.001],[-.001,-.003]] if not singular else [[0.,0.],[0.,0.]]
    if reflected:
        source.wcs.cd[:,0]*=-1
    source.wcs.radesys='ICRS'
    yy,xx=np.indices((40,56))
    samples=(xx+2*yy).astype(np.float32)
    samples[18:22,24:31]=np.nan
    buffer=BytesIO()
    fits.PrimaryHDU(samples,header=source.to_header() if solved else None).writeto(buffer,checksum=True)
    return buffer.getvalue()


class PersonalSkyTest(unittest.TestCase):
    def test_missing_wcs_and_singular_transform(self):
        with self.assertRaisesRegex(ValueError,'lacks a celestial WCS'):
            preview(fixture(solved=False),'balanced')
        with self.assertRaisesRegex(ValueError,'S30 Pro'):
            preview(fixture(solved=False),'balanced',solve=True)
        with self.assertRaises(ValueError):
            preview(fixture(singular=True),'balanced')

    def test_registered_parity_rotation_and_undefined_pixels(self):
        import cv2
        import numpy as np
        from astropy.coordinates import FK5
        from astropy.io import fits
        from astropy.wcs import WCS

        content=fixture()
        registration,geometry,png=preview(content,'linear')
        self.assertEqual((registration,geometry,png),preview(content,'linear',registration=registration))
        raster=cv2.imdecode(np.frombuffer(png,np.uint8),cv2.IMREAD_UNCHANGED)
        self.assertEqual(raster.shape,(geometry['height'],geometry['width'],4))
        # Independent FITS inverse at each display pixel centre. A deliberately
        # rotated source and a hole must land in the correct positions.
        wcs=WCS(fits.getheader(BytesIO(content)))
        view=WCS(naxis=2)
        view.wcs.ctype=['RA---TAN','DEC--TAN']
        view.wcs.radesys='FK5';view.wcs.equinox=2000
        view.wcs.crval=[geometry['ra_hours']*15,geometry['dec_degrees']]
        view.wcs.crpix=[1,1];view.wcs.cdelt=[-1,1]
        scale,left,top=np.rad2deg([geometry[k] for k in ('step','left','top')])
        y,x=np.indices(raster.shape[:2])
        px,py=wcs.world_to_pixel(view.pixel_to_world(left+(x+.5)*scale,top-(y+.5)*scale))
        mask=(px>25)&(px<29)&(py>19)&(py<21)
        self.assertTrue(mask.any())
        self.assertFalse(raster[mask,3].any())
        finite=(raster[:,:,3]>0)
        values=px+py*2
        self.assertGreater(np.corrcoef(raster[:,:,0][finite],values[finite])[0,1],.999)
        self.assertFalse(raster[0,0,3])
        self.assertTrue(finite.any())

    def test_source_pose_uses_native_axes_and_both_parities(self):
        from astropy.coordinates import FK5
        from astropy.io import fits
        from astropy.wcs import WCS

        frame=FK5(equinox='J2000')
        for reflected in (True,False):
            content=fixture(reflected=reflected)
            _,metadata,_=preview(content,'balanced')
            pose=metadata['alignment']
            reference=WCS(fits.getheader(BytesIO(content)))
            x,y=27.5,19.5
            centre=reference.pixel_to_world(x,y).transform_to(frame)
            up=reference.pixel_to_world(x,y-.5).transform_to(frame)
            down=reference.pixel_to_world(x,y+.5).transform_to(frame)
            right=reference.pixel_to_world(x+.5,y).transform_to(frame)
            left=reference.pixel_to_world(x-.5,y).transform_to(frame)
            self.assertAlmostEqual(metadata['ra_hours'],centre.ra.hour,places=12)
            self.assertAlmostEqual(metadata['dec_degrees'],centre.dec.deg,places=12)
            self.assertAlmostEqual(pose['pa_deg'],centre.position_angle(up).deg,places=7)
            self.assertAlmostEqual(pose['row_arcsec'],up.separation(down).arcsec,places=7)
            self.assertAlmostEqual(pose['column_arcsec'],right.separation(left).arcsec,places=7)
            self.assertAlmostEqual(pose['column_pa_deg'],centre.position_angle(right).deg,places=7)
            left_edge,right_edge=reference.pixel_to_world([0.,55.],[y,y])
            top_edge,bottom_edge=reference.pixel_to_world([x,x],[0.,39.])
            self.assertAlmostEqual(pose['column_span_deg'],left_edge.separation(right_edge).deg,places=10)
            self.assertAlmostEqual(pose['row_span_deg'],top_edge.separation(bottom_edge).deg,places=10)
            self.assertEqual(pose['parity'],-1 if reflected else 1)

    def test_stack_admission_requires_spatial_and_source_evidence(self):
        size=2160*3840*3*4
        header=dict(NAXIS=3,NAXIS1=2160,NAXIS2=3840,NAXIS3=3,BITPIX=-32)
        hdu=SimpleNamespace(header=header,fileinfo=lambda:{'datLoc':2880})
        with self.assertRaisesRegex(ValueError,'unsupported'):
            image_shape(hdu,size+2880)
        header.update(TELESCOP='S30 Pro',ROWORDER='TOP-DOWN',NCOMBINE=308)
        self.assertEqual(image_shape(hdu,size+2880),(2160,3840,'intensity'))
        header['ROWORDER']='BOTTOM-UP'
        with self.assertRaisesRegex(ValueError,'unsupported'):
            image_shape(hdu,size+2880)
        header.update(PROGRAM='Siril 1.4.4',CTYPE1='RA---TAN-SIP',CTYPE2='DEC--TAN-SIP')
        self.assertEqual(image_shape(hdu,size+2880),(2160,3840,'RGB'))
        header['CTYPE3']='FREQ'
        with self.assertRaisesRegex(ValueError,'unsupported'):
            image_shape(hdu,size+2880)

    def test_siril_rgb_and_explicit_parity_of_channel_order(self):
        import cv2
        import numpy as np
        from astropy.io import fits

        header=fits.getheader(BytesIO(fixture()))
        header.pop('CHECKSUM',None)
        header.pop('DATASUM',None)
        h,w=header['NAXIS2'],header['NAXIS1']
        yy,xx=np.indices((h,w),dtype=np.float32)
        red=xx+yy+80
        green=(xx+yy)*.6+20
        blue=(xx+yy)*.4+5
        rgb=np.stack([red,green,blue])
        def render(data, cards):
            buffer=BytesIO()
            fits.PrimaryHDU(data,header=fits.Header(header).copy()).writeto(buffer)
            buffer.seek(0)
            with fits.open(buffer) as hdus:
                hdus[0].header.update(cards)
                output=BytesIO()
                hdus.writeto(output)
            _,metadata,png=preview(output.getvalue(),'balanced')
            return metadata,cv2.imdecode(np.frombuffer(png,np.uint8),cv2.IMREAD_UNCHANGED)

        geometry,siril=render(rgb,{'PROGRAM':'Siril 1.4.4'})
        alternative,bgr=render(rgb[::-1],{'CTYPE3':'RGB','CORDER':'BGR'})
        self.assertEqual(geometry,alternative)
        np.testing.assert_array_equal(siril,bgr)
        valid=siril[:,:,3]>0
        self.assertTrue(np.all(siril[valid,2]>siril[valid,1]))
        self.assertTrue(np.all(siril[valid,1]>siril[valid,0]))
        ambiguous,grey=render(rgb,{'CTYPE3':'RGB','CORDER':'unknown'})
        self.assertIn('unavailable',ambiguous['display'])
        np.testing.assert_array_equal(grey[:,:,2],grey[:,:,0])
        np.testing.assert_array_equal(siril[:,:,3],grey[:,:,3])

    def test_display_stretch_keeps_ratios_at_highlights(self):
        import numpy as np
        signal=np.array([[10.,20.],[6.,12.],[4.,8.]])
        for strength in (0,4,15):
            display=stretch_display(signal,2,9,strength)
            np.testing.assert_allclose(display[0],1)
            np.testing.assert_allclose(display[1:]/display[0],(signal[1:]-2)/(signal[0]-2))

    def test_bayer_colour_respects_stored_phase_and_refuses_ambiguous_raw(self):
        import numpy as np
        from astropy.io import fits
        values=dict(R=45000,G=22000,B=9000)
        for pattern in ('RGGB','GRBG','BGGR','GBRG'):
            with self.subTest(pattern=pattern):
                tile=np.array([values[channel] for channel in pattern],np.uint16).reshape(2,2)
                # An x offset plus bottom-up storage on an even-sized raster.
                raw=np.tile(tile[::-1,::-1],(16,16))
                hdu=fits.PrimaryHDU(raw)
                hdu.header.update(BAYERPAT=pattern,ROWORDER='BOTTOM-UP',XBAYROFF=1)
                buffer=BytesIO()
                hdu.writeto(buffer)
                buffer.seek(0)
                with fits.open(buffer,do_not_scale_image_data=True) as data:
                    stored=data[0]
                    self.assertEqual(tuple(bayer_display(stored)[:,10,10]),tuple(values.values()))
                    del stored.header['ROWORDER']
                    self.assertIsNone(bayer_display(stored))
                    stored.header.update(ROWORDER='BOTTOM-UP',CFAPAT='invalid')
                    self.assertIsNone(bayer_display(stored))

    def test_private_deduplication_and_archive_integrity(self):
        with TemporaryDirectory() as directory:
            root=Path(directory)
            archive=root/'archive'
            archive.mkdir()
            path=archive/'test.fits'
            original=fixture()
            path.write_bytes(original)
            library=PersonalSky(root,{'test':('Archive',archive)},{})
            entry=library.add(name='upload.fits',content=original)
            self.assertEqual(library.add(name='same.fits',content=original),entry)
            self.assertEqual(library.original(entry['id']),original)
            preview=library.get(entry['id'],'balanced')
            with patch.object(library,'db',side_effect=AssertionError('Warm preview reopened FITS storage')):
                self.assertEqual(library.get(entry['id'],'balanced'),preview)
            self.assertEqual(entry['id'],hashlib.sha256(original).hexdigest())
            for stretch in ('linear','faint','balanced'):
                library.get(entry['id'],stretch)
            self.assertLessEqual(len(library.cache),3)
            # A separate profile links without inserting FITS bytes and
            # rejects a replaced archive file even with a cached preview.
            linked=PersonalSky(root/'other',{'test':('Archive',archive)},{})
            result=linked.add(name=path.name,source={'dataset':'test','file':path.name})
            with linked.db() as db:
                self.assertIsNone(db.execute('SELECT bytes FROM image').fetchone()[0])
            self.assertEqual(path.read_bytes(),original)
            with self.assertRaises(FileNotFoundError):
                linked.original(result['id'])
            path.write_bytes(fixture(solved=False))
            with self.assertRaisesRegex(ValueError,'no longer match'):
                linked.get(result['id'],'balanced')

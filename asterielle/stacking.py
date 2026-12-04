# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded, offline stellar registration and mean combination of original FITS.

NumPy/Astropy are optional at application startup. No transport or acquisition is
imported here. A caller supplies immutable bytes, never an arbitrary server path.
"""
from dataclasses import dataclass
from io import BytesIO
import hashlib
import math

MAX_BYTES = 32 * 1024 * 1024
MAX_PIXELS = 9_000_000
MAX_FRAMES = 20
MIN_STARS = 6


class ProcessingError(ValueError):
    pass


def libraries():
    try:
        import numpy as np
        from astropy.io import fits
    except ImportError:
        raise ProcessingError('Offline processing requires the pinned astronomy dependencies') from None
    return np, fits


@dataclass
class Frame:
    pixels: object
    signature: tuple
    metadata: dict
    sha256: str
    pixel_sha256: str


def read_frame(data):
    np, fits = libraries()
    if (type(data) is not bytes or not 2880 <= len(data) <= MAX_BYTES
            or len(data) % 2880 or not data.startswith(b'SIMPLE  ')):
        raise ProcessingError('Original FITS size is outside the processing limit')
    try:
        with fits.open(BytesIO(data), memmap=False, lazy_load_hdus=False) as hdus:
            hdus.verify('exception')
            if len(hdus) != 1:
                raise ProcessingError('A single primary sensor image is required')
            hdu = hdus[0]; h = hdu.header
            # Check dimensions before allowing Astropy to allocate/scalе pixels.
            shape = (h.get('NAXIS2'), h.get('NAXIS1'))
            if (h.get('NAXIS') != 2 or any(type(n) is not int or not 16 <= n <= 8192 for n in shape)
                    or shape[0] * shape[1] > MAX_PIXELS or h.get('BITPIX') != 16
                    or h.get('BSCALE', 1) != 1 or h.get('BZERO') != 32768):
                raise ProcessingError('Processing currently requires a bounded unsigned-16 2-D FITS image')
            if ('CHECKSUM' in h and hdu.verify_checksum() != 1) or ('DATASUM' in h and hdu.verify_datasum() != 1):
                raise ProcessingError('Original FITS checksum failed')
            required = shape[0] * shape[1] * 2
            if len(data) < hdu.fileinfo()['datLoc'] + required:
                raise ProcessingError('Original FITS data is truncated')
            metadata = {}
            for key in ('EXPTIME', 'REQEXPT', 'GAIN'):
                value = h.get(key)
                if value is not None and (type(value) not in (int, float) or not math.isfinite(value)
                                          or value < 0 or (key != 'GAIN' and value > 86400)):
                    raise ProcessingError('Invalid exposure or gain metadata')
                metadata[key] = value
            for key in ('CAMNUM', 'INSTRUME', 'ORIGSRC', 'BAYERPAT', 'XBAYROFF', 'YBAYROFF', 'XBINNING', 'YBINNING'):
                metadata[key] = h.get(key)
            for key in ('INSTRUME','ORIGSRC','BAYERPAT'):
                value=metadata[key]
                if value is not None and (type(value) is not str or len(value)>128 or not value.isascii()):
                    raise ProcessingError('Unsupported sensor text metadata')
            for key in ('CAMNUM','XBAYROFF','YBAYROFF','XBINNING','YBINNING'):
                value=metadata[key]
                if value is not None and (type(value) is not int or not 0<=value<=65535):
                    raise ProcessingError('Unsupported sensor integer metadata')
            pattern = metadata['BAYERPAT']
            if pattern is not None and pattern not in ('RGGB', 'BGGR', 'GRBG', 'GBRG'):
                raise ProcessingError('Unsupported colour filter layout')
            if pattern and (shape[0] % 2 or shape[1] % 2):
                raise ProcessingError('Bayer superpixels require even image dimensions')
            if metadata['ORIGSRC'] == 'ALPACA' and not pattern:
                raise ProcessingError('Native camera colour layout is unknown; supply verified Bayer metadata')
            sensor = np.asarray(hdu.data)
            pixel_sha256 = hashlib.sha256(sensor.astype('<u2',copy=False).tobytes()).hexdigest()
            pixels = np.array(sensor, dtype=np.float64, copy=True)
            if pixels.shape != shape or not np.isfinite(pixels).all():
                raise ProcessingError('Invalid original sensor pixels')
    except ProcessingError:
        raise
    except Exception as error:
        raise ProcessingError('Malformed original FITS image') from error
    if pattern:
        pixels = pixels.reshape(shape[0] // 2, 2, shape[1] // 2, 2).mean(axis=(1, 3))
    signature = (shape, tuple(metadata.items()))
    metadata['representation'] = '2x2 CFA scalar mean' if pattern else 'scalar sensor intensity'
    return Frame(pixels, signature, metadata, hashlib.sha256(data).hexdigest(),pixel_sha256)


def detect_stars(pixels,*,encoding_ceiling=65535,max_stars=60):
    """Robust sky estimate, local maxima and positive-flux centroid/moments.

    This is a detection/registration quality measure, not calibrated photometry.
    Narrow hot pixels and strongly elongated sources are excluded.
    """
    np, _ = libraries()
    if type(max_stars) is not int or not 6<=max_stars<=240:raise ProcessingError('Bounded stellar catalogue required')
    background = float(np.median(pixels))
    noise = max(.5, float(1.4826 * np.median(np.abs(pixels - background))))
    core = pixels[6:-6, 6:-6]
    peaks = core > background + max(8 * noise, 12)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dx or dy:
                peaks &= core > pixels[6+dy:pixels.shape[0]-6+dy, 6+dx:pixels.shape[1]-6+dx]
    yy, xx = np.nonzero(peaks)
    if len(xx) > 20000:
        raise ProcessingError('Excessive candidate detections; frame is unusable')
    order = np.argsort(-pixels[yy+6, xx+6], kind='stable')[:max(300,max_stars*5)]
    stars = []
    gy, gx = np.mgrid[-5:6, -5:6]
    for index in order:
        x, y = int(xx[index]+6), int(yy[index]+6)
        if encoding_ceiling is not None and pixels[y,x] >= encoding_ceiling: continue
        patch = np.maximum(pixels[y-5:y+6, x-5:x+6] - background - 2*noise, 0)
        flux = float(patch.sum())
        if not flux: continue
        cx, cy = float((patch*gx).sum()/flux), float((patch*gy).sum()/flux)
        covariance = np.array([[(patch*(gx-cx)**2).sum(), (patch*(gx-cx)*(gy-cy)).sum()],
                               [(patch*(gx-cx)*(gy-cy)).sum(), (patch*(gy-cy)**2).sum()]])/flux
        eigen = np.linalg.eigvalsh(covariance)
        if eigen[0] < .35 or eigen[1]/eigen[0] > 2.5: continue
        if any((s['x']-x-cx)**2 + (s['y']-y-cy)**2 < 36 for s in stars): continue
        stars.append(dict(x=x+cx, y=y+cy, flux=flux, fwhm=2.35482*math.sqrt(float(eigen.mean()))))
        if len(stars) == max_stars: break
    if len(stars) < MIN_STARS:
        raise ProcessingError('Fewer than six usable stars; registration is not established')
    return dict(background=background, noise=noise, stars=stars,
                star_count=len(stars), median_fwhm=float(np.median([s['fwhm'] for s in stars])))


def register(reference, moving, shape, *, max_rotation_degrees=10, brightest=14,robust=False,model='rigid',minimum_fraction=.5,minimum_matches=6):
    """Measured-star transform: moving XY @ matrix.T + translation.

    The historical ``rotation`` result key contains the full linear matrix for
    an explicitly requested affine fit. Rigid remains the application default.
    """
    np, _ = libraries()
    if type(brightest) is not int or not 6<=brightest<=30 or type(max_rotation_degrees) not in (int,float) or not 0<max_rotation_degrees<=180:
        raise ProcessingError('Unsupported bounded stellar-registration search')
    if type(robust) is not bool or model not in ('rigid','affine') or type(minimum_fraction) not in (int,float) or not .2<=minimum_fraction<=1 or type(minimum_matches) is not int or not 6<=minimum_matches<=60:
        raise ProcessingError('Unsupported registration consensus requirements')
    a = np.array([(s['x'], s['y']) for s in reference['stars']])
    b = np.array([(s['x'], s['y']) for s in moving['stars']])
    minimum = max(12 if model=='affine' else MIN_STARS,minimum_matches, math.ceil(min(len(a), len(b))*minimum_fraction))
    def fit(src,dst):
        sc,dc=src.mean(axis=0),dst.mean(axis=0)
        if model=='affine':
            if len(src)<12:raise ProcessingError('Affine registration requires twelve unique measured stars')
            coefficient,_,rank,_=np.linalg.lstsq(np.column_stack((src-sc,np.ones(len(src)))),dst-dc,rcond=None)
            if rank!=3:raise ProcessingError('Degenerate stellar geometry')
            matrix=coefficient[:2].T
            return matrix,dc+coefficient[2]-sc @ matrix.T
        u,_,vt=np.linalg.svd((src-sc).T @ (dst-dc));matrix=vt.T @ u.T
        if np.linalg.det(matrix)<0:vt[-1]*=-1;matrix=vt.T @ u.T
        return matrix,dc-sc @ matrix.T
    def matches(rotation, translation):
        transformed = b @ rotation.T + translation
        distances = ((transformed[:, None, :] - a[None, :, :])**2).sum(axis=2)
        chosen = distances.argmin(axis=1)
        # Mutual nearest neighbours ensure an individual star is used only once.
        mutual = distances.argmin(axis=0)
        rows = np.array([i for i, j in enumerate(chosen) if distances[i,j] < 2.0**2 and mutual[j] == i], dtype=int)
        return rows, chosen[rows], float(distances[rows, chosen[rows]].sum())
    best = None
    topa, topb = a[:brightest], b[:brightest]
    center=np.array([(shape[1]-1)/2,(shape[0]-1)/2])
    for i in range(len(topa)):
        for j in range(i+1, len(topa)):
            va = topa[j]-topa[i]; da = float(np.linalg.norm(va))
            if da < 12: continue
            for k in range(len(topb)):
                for l in range(k+1, len(topb)):
                    vb = topb[l]-topb[k]
                    if abs(float(np.linalg.norm(vb))-da) > 1: continue
                    angle = math.atan2(va[1], va[0])-math.atan2(vb[1], vb[0])
                    angle = (angle+math.pi) % (2*math.pi)-math.pi
                    if abs(angle) > math.radians(max_rotation_degrees): continue
                    rotation = np.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]])
                    translation = topa[i]-topb[k] @ rotation.T
                    if float(np.linalg.norm(center @ rotation.T+translation-center)) > max(shape)*.3: continue
                    rows, cols, error = matches(rotation, translation)
                    score = (len(rows), -error)
                    if best is None or score > best[0]: best = (score, rows, cols)
    # A noisy pair hypothesis can initially miss stars at the 2-pixel boundary.
    # Refine a valid six-star seed before applying the final catalogue fraction.
    if best is None or best[0][0] < MIN_STARS:
        raise ProcessingError(f'No reliable stellar correspondence within registration search limits ({best[0][0] if best else 0}/{minimum} unique matches)')
    rows, cols = best[1:]
    for _ in range(6 if robust else 3):
        rotation,translation=fit(b[rows],a[cols])
        rows, cols, error = matches(rotation, translation)
        if len(rows) < MIN_STARS: raise ProcessingError('Registration lost sufficient unique stars')
        if robust:
            residual=np.sqrt(((b[rows] @ rotation.T+translation-a[cols])**2).sum(axis=1))
            median=float(np.median(residual));scatter=float(1.4826*np.median(np.abs(residual-median)))
            keep=residual<=min(2,max(.6,median+3*scatter))
            rows,cols=rows[keep],cols[keep]
            if len(rows)<MIN_STARS:raise ProcessingError('Insufficient robust stellar correspondences')
            error=float(((b[rows] @ rotation.T+translation-a[cols])**2).sum())
    rms = math.sqrt(error/len(rows))
    u,scale,vt=np.linalg.svd(rotation);orthogonal=u @ vt
    angle = math.degrees(math.atan2(orthogonal[1,0],orthogonal[0,0]))
    center_displacement=float(np.linalg.norm(center @ rotation.T+translation-center))
    if len(rows)<minimum or rms > .8 or abs(angle) > max_rotation_degrees or center_displacement > max(shape)*.3:
        raise ProcessingError(f'Registration residual or displacement exceeds supported limits ({len(rows)}/{minimum} stars, RMS {rms:.3f} px, rotation {angle:.3f} deg, center shift {center_displacement:.3f} px)')
    result=dict(rotation=rotation.tolist(), translation=translation.tolist(), matched_stars=len(rows), rms_pixels=rms, rotation_degrees=angle,center_displacement_pixels=center_displacement,model=model,axis_scales=scale.tolist())
    if model=='affine':
        if np.linalg.det(rotation)<=0 or scale.min()<.98 or scale.max()>1.02 or scale.max()/scale.min()>1.02:raise ProcessingError('Affine scale/shear exceeds bounded two-percent range')
        held=np.arange(len(rows))%4==0
        if (~held).sum()<12:raise ProcessingError('Insufficient stars for held-out affine validation')
        matrix,shift=fit(b[rows[~held]],a[cols[~held]])
        residual=b[rows[held]] @ matrix.T+shift-a[cols[held]]
        held_rms=float(np.sqrt((residual**2).sum(axis=1).mean()))
        if held_rms>.8:raise ProcessingError('Held-out affine residual exceeds 0.8 pixels')
        result.update(held_out_stars=int(held.sum()),held_out_rms_pixels=held_rms)
    return result


def accumulate(total, coverage, pixels, transform):
    """Inverse bilinear resampling, no wrapping or extrapolation, bounded row tiles."""
    np, _ = libraries()
    rotation, translation = np.array(transform['rotation']), np.array(transform['translation'])
    height, width = total.shape
    for first in range(0, height, 64):
        yy, xx = np.mgrid[first:min(first+64,height), :width]
        points = np.stack((xx, yy), axis=-1)
        original = (points-translation) @ rotation
        x, y = original[...,0], original[...,1]
        ix, iy = np.floor(x).astype(int), np.floor(y).astype(int)
        valid = (ix >= 0) & (iy >= 0) & (ix < pixels.shape[1]-1) & (iy < pixels.shape[0]-1)
        ix, iy = np.clip(ix,0,pixels.shape[1]-2), np.clip(iy,0,pixels.shape[0]-2)
        fx, fy = x-ix, y-iy
        values = ((1-fx)*(1-fy)*pixels[iy,ix] + fx*(1-fy)*pixels[iy,ix+1]
                  + (1-fx)*fy*pixels[iy+1,ix] + fx*fy*pixels[iy+1,ix+1])
        total[first:first+len(yy)] += np.where(valid, values, 0)
        coverage[first:first+len(yy)] += valid.astype(np.uint16)


def stack(sources, *, check=lambda: None, settings=None, masters=None, integration=None):
    """sources: ordered {id, load: () -> immutable FITS bytes}; originals untouched."""
    if settings is not None:
        from .scientific_stack import Integration
        job=integration or Integration(settings,masters=masters)
        for source in sources:
            if source['id'] not in job.ids:job.add(source['id'],source['load'](),check=check)
        return job.product()
    np, fits = libraries()
    if not 1 <= len(sources) <= MAX_FRAMES: raise ProcessingError('Choose 1–20 original frames')
    if len({s['id'] for s in sources}) != len(sources): raise ProcessingError('Duplicate input frame IDs')
    reference = reference_quality = total = coverage = None
    records = []; seen = set(); actual = []; requested = []
    for source in sources:
        check()
        record = dict(id=source['id'], state='rejected')
        try:
            frame = read_frame(source['load']())
            record['sha256'] = frame.sha256
            record['pixel_sha256'] = frame.pixel_sha256
            if frame.pixel_sha256 in seen: raise ProcessingError('Duplicate original sensor content')
            seen.add(frame.pixel_sha256)
            if reference is not None and frame.signature != reference.signature:
                raise ProcessingError('Frame dimensions, exposure, gain or sensor layout differ from reference')
            quality = detect_stars(frame.pixels)
            record['quality'] = {key:value for key,value in quality.items() if key != 'stars'}
            if reference is None:
                reference, reference_quality = frame, quality
                total = frame.pixels.copy(); coverage = np.ones(frame.pixels.shape, dtype=np.uint16)
                transform = dict(rotation=[[1.,0.],[0.,1.]], translation=[0.,0.], matched_stars=quality['star_count'], rms_pixels=0., rotation_degrees=0.)
            else:
                if quality['median_fwhm'] > reference_quality['median_fwhm']*1.8:
                    raise ProcessingError('Stellar widths exceed reference quality limit')
                transform = register(reference_quality, quality, reference.pixels.shape)
                accumulate(total, coverage, frame.pixels, transform)
            actual.append(frame.metadata['EXPTIME']); requested.append(frame.metadata['REQEXPT'])
            record.update(state='accepted', registration=transform)
        except ProcessingError as error:
            record['reason'] = str(error)
        records.append(record)
    accepted = sum(record['state']=='accepted' for record in records)
    report = dict(schema_version=1, algorithm='stellar-rigid-bilinear-mean-v1', frames=records,
                  accepted=accepted, rejected=len(records)-accepted,
                  actual_integration_seconds=sum(actual) if actual and all(v is not None for v in actual) else None,
                  requested_integration_seconds=sum(requested) if requested and all(v is not None for v in requested) else None,
                  combined=accepted >= 2)
    if reference is None: return None, report
    mean = (total/coverage).astype(np.float32)
    header = fits.Header()
    header['ORIGIN'] = 'OpenSeestar'; header['NCOMBINE'] = accepted
    header['COMBMETH'] = 'MEAN'; header['REGMETH'] = 'STELLAR RIGID'
    header['DATAMODE'] = reference.metadata['representation']
    header['ORIGSRC'] = reference.metadata['ORIGSRC'] or 'UNKNOWN'
    header['BUNIT'] = 'ADU'
    for key in ('CAMNUM','INSTRUME','GAIN'):
        if reference.metadata[key] is not None: header[key] = reference.metadata[key]
    for key, value in (('TOTEXP',report['actual_integration_seconds']),('REQINT',report['requested_integration_seconds'])):
        if value is not None: header[key] = value
    header.add_history('Originals unchanged. No calibration, WCS, colour or photometric scaling.')
    header.add_history('Measured stars; rigid registration; bilinear resampling; masked arithmetic mean.')
    header.add_history('COVERAGE gives contributing frames per output pixel. Edges have lower coverage.')
    if reference.metadata['BAYERPAT']: header.add_history('2x2 CFA scalar means; half resolution; no colour reconstruction.')
    output = BytesIO()
    products = fits.HDUList([fits.PrimaryHDU(mean, header), fits.ImageHDU(coverage, name='COVERAGE')])
    for hdu in products: hdu.add_checksum(when='OpenSeestar deterministic product')
    products.writeto(output)
    report.update(width=mean.shape[1], height=mean.shape[0], representation=reference.metadata['representation'],
                  input_source=reference.metadata['ORIGSRC'] or 'UNKNOWN',
                  minimum_coverage=int(coverage.min()), maximum_coverage=int(coverage.max()),
                  sha256=hashlib.sha256(output.getvalue()).hexdigest())
    return output.getvalue(), report


def product_display(data, *, stretch='percentile'):
    """Display-only common transfer; RGB has no automatic channel balance."""
    np, fits = libraries()
    from .scientific_stack import MAX_PRODUCT_BYTES
    if stretch not in ('percentile','asinh','background_asinh'): raise ProcessingError('Choose a supported display stretch')
    if type(data) is not bytes or len(data)>MAX_PRODUCT_BYTES: raise ProcessingError('Invalid processing product')
    try:
        with fits.open(BytesIO(data),memmap=False) as hdus:
            pixels=np.asarray(hdus[0].data,dtype=np.float32)
            colour=pixels.ndim==3 and pixels.shape[0]==3 and hdus[0].header.get('CTYPE3')=='RGB'
            if not (pixels.ndim==2 or colour) or pixels.shape[-2]*pixels.shape[-1]>MAX_PIXELS:raise ProcessingError('Invalid processing pixels')
            valid=np.isfinite(pixels).all(axis=0) if colour else np.isfinite(pixels)
            if not valid.any():raise ProcessingError('No valid processing pixels')
            scalar=pixels.mean(axis=0) if colour else pixels
            finite=scalar[valid]
            display_samples=pixels[:,valid] if colour else finite
            offsets=None
            if stretch=='background_asinh':
                offsets=np.percentile(display_samples,10,axis=1) if colour else np.array([np.percentile(finite,10)])
                adjusted=pixels-offsets[:,None,None] if colour else pixels-offsets[0]
                low=0.;high=float(np.percentile(adjusted[:,valid] if colour else adjusted[valid],99.5))
                normalized=np.clip(np.where(np.isfinite(adjusted),adjusted,0)/max(1,high),0,1)
            else:
                low,high=np.percentile(display_samples,[.5,99.5])
                normalized=np.clip((np.where(np.isfinite(pixels),pixels,low)-low)/max(1,high-low),0,1)
            if stretch in ('asinh','background_asinh'):
                if colour:
                    # A mean-channel driver can clip a strong red/blue channel after
                    # scaling, changing its ratios. The maximum keeps the common
                    # monotone transfer bounded for every channel without that clip.
                    luminance=normalized.max(axis=0)
                    factor=np.divide(np.arcsinh(luminance*10),luminance*np.arcsinh(10),out=np.ones_like(luminance),where=luminance>0)
                    normalized=np.clip(normalized*factor,0,1)
                else:normalized=np.arcsinh(normalized*10)/np.arcsinh(10)
            if colour:normalized[:,~valid]=0
            else:normalized[~valid]=0
            import struct,zlib
            side=768 if colour else 1024;h,w=valid.shape;step=max(1,max(h,w)/side)
            yy=(np.arange(max(1,int(h/step)))*step).astype(int);xx=(np.arange(max(1,int(w/step)))*step).astype(int)
            samples=np.rint(normalized*255).astype(np.uint8)
            rows=samples[:,yy[:,None],xx].transpose(1,2,0) if colour else samples[yy[:,None],xx]
            raw=b''.join(b'\0'+row.tobytes() for row in rows)
            def chunk(kind,value):return struct.pack('>I',len(value))+kind+value+struct.pack('>I',zlib.crc32(kind+value))
            png=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',len(xx),len(yy),8,2 if colour else 0,0,0,0))+chunk(b'IDAT',zlib.compress(raw))+chunk(b'IEND',b'')
            bins,_=np.histogram(finite,bins=64)
            histogram=dict(bins=bins.tolist(),minimum=float(finite.min()),maximum=float(finite.max()),mean=float(finite.mean()),
                           standard_deviation=float(finite.std()),stretch=stretch,display_low=float(low),display_high=float(high),unit='ADU',
                           representation='linear Bayer RGB' if colour else hdus[0].header.get('DATAMODE','scalar intensity'),
                           histogram_source='mean RGB intensity' if colour else 'scalar intensity',valid_pixels=int(valid.sum()),invalid_pixels=int((~valid).sum()),
                           display_policy='Common channel transfer; no white balance; invalid pixels displayed black')
            if colour:histogram['channels']=[dict(name=name,minimum=float(pixels[i][valid].min()),maximum=float(pixels[i][valid].max()),mean=float(pixels[i][valid].mean())) for i,name in enumerate('RGB')]
            if offsets is not None:
                histogram.update(display_channel_offsets=offsets.tolist(),display_background_percentile=10,
                    display_policy='Display-only per-channel 10th-percentile subtraction and common asinh; not sensor black-level subtraction or calibration')
            return png,histogram
    except ProcessingError:raise
    except Exception as error:raise ProcessingError('Malformed scientific product') from error

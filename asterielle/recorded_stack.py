# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Incremental linear RGB integration in the first accepted frame's pixel grid."""

from itertools import chain
from math import atan2, degrees
from pathlib import Path
from unicodedata import normalize
from time import monotonic

from . import detector_defects, exposure_quality, robust_integration

from astropy.io import fits
import cv2
import numpy as np


ALGORITHM = 'Bilinear CFA; rigid star registration; coverage-normalized arithmetic mean'
MIN_STARS = 18
MAX_STARS = 180
MIN_MATCHES = 15
MAX_RMS = 1.25
MAX_FWHM = 12.0
MIN_OVERLAP = 0.65
BAYER = {pattern: getattr(cv2, f'COLOR_Bayer{pattern}2RGB')
         for pattern in ('RGGB', 'GRBG', 'GBRG', 'BGGR')}


class UnusableFrame(ValueError):
    """A known frame-level quality or format rejection."""


def stars(green):
    # Identify PSF-shaped peaks on a denoised image, then centroid the original green plane.
    smooth = cv2.GaussianBlur(green, (5, 5), 1)
    background = cv2.GaussianBlur(smooth, (31, 31), 6)
    contrast = cv2.subtract(smooth, background, dtype=cv2.CV_32F)
    sample = contrast[::9, ::9]
    median = float(np.median(sample))
    noise = 1.4826 * float(np.median(np.abs(sample - median)))
    y, x = np.nonzero((contrast == cv2.dilate(contrast, np.ones((9, 9), np.uint8))) &
                      (contrast > median + max(6 * noise, 4)))
    safe = (x >= 10) & (y >= 10) & (x < green.shape[1] - 10) & (y < green.shape[0] - 10)
    x, y = x[safe], y[safe]
    candidates = np.argsort(contrast[y, x], kind='stable')[::-1][:500]
    centers, widths, eccentricities = [], [], []
    grid_y, grid_x = np.mgrid[-5:6, -5:6]
    for index in candidates:
        a, b = x[index], y[index]
        cut = green[b-5:b+6, a-5:a+6].astype(np.float32)
        if cut.max() >= 65530:
            continue
        sky = np.median(green[b-9:b+10, a-9:a+10])
        weights = np.maximum(cut - sky - max(noise * 2, 1), 0)
        flux = weights.sum()
        if flux <= 0:
            continue
        dx, dy = (weights * grid_x).sum() / flux, (weights * grid_y).sum() / flux
        vx = (weights * (grid_x - dx)**2).sum() / flux
        vy = (weights * (grid_y - dy)**2).sum() / flux
        xy = (weights * (grid_x - dx) * (grid_y - dy)).sum() / flux
        spread = np.linalg.eigvalsh(((vx, xy), (xy, vy)))
        if max(abs(dx), abs(dy)) > 2 or spread[0] < .35 or spread[1] > 4 * spread[0]:
            continue
        centers.append((a + dx, b + dy))
        widths.append(2.355 * np.sqrt((vx + vy) / 2))
        eccentricities.append(np.sqrt(1 - spread[0] / spread[1]))
        if len(centers) == MAX_STARS:
            break
    metrics = {'stars': len(centers), 'background_adu': float(np.median(green[::11, ::11]))}
    if len(widths) >= MIN_STARS:
        metrics['fwhm_px'] = float(np.median(widths))
        metrics['stellar_eccentricity'] = float(np.median(eccentricities))
    return np.asarray(centers, dtype=np.float32).reshape(-1, 2), metrics


def _match(points, reference, guess, radius):
    transformed = points @ guess[:, :2].T + guess[:, 2]
    distances = np.sum((transformed[:, None] - reference)**2, axis=2)
    nearest = distances.argmin(axis=1)
    unique = distances.argmin(axis=0)[nearest] == np.arange(len(points))
    mask = unique & (distances[np.arange(len(points)), nearest] < radius**2)
    return points[mask], reference[nearest[mask]]


def _rigid(source, target):
    a, b = source.mean(axis=0), target.mean(axis=0)
    u, _, vh = np.linalg.svd((source - a).T @ (target - b))
    rotation = vh.T @ u.T
    if np.linalg.det(rotation) < 0:
        vh[-1] *= -1
        rotation = vh.T @ u.T
    return np.column_stack((rotation, b - rotation @ a))


def _offset_guesses(points, reference, angle):
    """Vote for translations between bright stars at a trial rotation."""
    a = np.radians(angle)
    rotation = np.array(((np.cos(a), -np.sin(a)), (np.sin(a), np.cos(a))), np.float32)
    offsets = (reference[:100, None] - points[:100] @ rotation.T).reshape(-1, 2)
    cells = np.rint(offsets / 6).astype(np.int32)
    _, indices, counts = np.unique(cells, axis=0, return_index=True, return_counts=True)
    for index in np.argsort(counts)[-3:][::-1]:
        if counts[index] >= 3:
            yield np.column_stack((rotation, offsets[indices[index]]))


def register(points, reference, previous):
    angles = (0, -1, 1, -3, 3, -7, 7, -15, 15)
    guesses = chain((previous,), (guess for angle in angles
                                  for guess in _offset_guesses(points, reference, angle)))
    for guess in guesses:
        source, target = _match(points, reference, guess, 11)
        if len(source) < MIN_MATCHES:
            continue
        affine, mask = cv2.estimateAffinePartial2D(source, target, method=cv2.RANSAC,
                                                  ransacReprojThreshold=2, maxIters=700)
        if affine is None or mask.sum() < MIN_MATCHES:
            continue
        source, target = _match(points, reference, affine, 2)
        if len(source) < MIN_MATCHES or np.min(np.std(target, axis=0)) < 100:
            continue
        rigid = _rigid(source, target)
        residual = source @ rigid[:, :2].T + rigid[:, 2] - target
        rms = float(np.sqrt(np.mean(np.sum(residual**2, axis=1))))
        if rms <= MAX_RMS:
            return rigid, {'matches': len(source), 'registration_rms_px': rms,
                           'rotation_deg': degrees(atan2(rigid[1, 0], rigid[0, 0])),
                           'offset_px': rigid[:, 2].tolist()}
    raise UnusableFrame('Too few consistent star matches to register this exposure.')


def bayer_pattern(header):
    pattern = str(header.get('BAYERPAT', '')).strip().upper()
    if pattern not in BAYER:
        raise UnusableFrame('Missing or unsupported Bayer pattern.')
    xoff, yoff = header.get('XBAYROFF', 0), header.get('YBAYROFF', 0)
    if xoff or yoff:
        if (header.get('ORIGSRC') not in ('ALPACA','ARCHIVED') or
                type(xoff) is not int or type(yoff) is not int or xoff not in (0,1) or yoff not in (0,1)):
            raise UnusableFrame('Unqualified Bayer offset for this image source.')
        pattern = ''.join(pattern[((y+yoff)%2)*2+(x+xoff)%2] for y in range(2) for x in range(2))
    return pattern


def _unsigned_image(hdu):
    header = hdu.header
    if (header.get('NAXIS') != 2 or header.get('BITPIX') != 16 or
            hdu.size > 32_000_000 or min(header['NAXIS1'], header['NAXIS2']) < 128 or
            header.get('BZERO', 0) != 32768 or header.get('BSCALE', 1) != 1 or 'BLANK' in header):
        raise UnusableFrame('Expected a two-dimensional unsigned 16-bit CFA image.')
    data = hdu.data
    if data is None or data.shape != (header['NAXIS2'], header['NAXIS1']):
        raise UnusableFrame('Missing or incomplete FITS pixels.')
    # The unsigned physical values are the signed storage values plus BZERO.
    unsigned = data.astype(np.uint16)
    np.bitwise_xor(unsigned, np.uint16(0x8000), out=unsigned)
    return unsigned


def common_display_region(coverage, count):
    height, width = coverage.shape
    low = cv2.integral((coverage < .95 * count).astype(np.uint8))
    start, end = 0, min(height, width)
    while start < end:
        scale = (start + end + 1) // 2
        half_height = height * scale // min(height, width) // 2
        half_width = width * scale // min(height, width) // 2
        y0, y1 = height//2 - half_height, height//2 + half_height
        x0, x1 = width//2 - half_width, width//2 + half_width
        if low[y1, x1] - low[y0, x1] - low[y1, x0] + low[y0, x0] == 0:
            start = scale
        else:
            end = scale - 1
    if start < min(height, width) // 3:
        return (slice(None), slice(None))
    half_height = height * start // min(height, width) // 2
    half_width = width * start // min(height, width) // 2
    return (slice(height//2-half_height, height//2+half_height),
            slice(width//2-half_width, width//2+half_width))


class Stack:
    def __init__(self, *, refine_final=False, reject_trails=False, reject_clouds=False, live_camera=False):
        self.live_camera = live_camera
        self.measured_seconds = None
        self.reject_trails = reject_trails
        self.reject_clouds = reject_clouds
        self.transparency = None
        self.reference = None
        self.transform = np.eye(2, 3, dtype=np.float32)
        self.total = None
        self.coverage = None
        self.footprint = None
        self.signature = None
        self.accepted = 0
        self.integration = 0.
        self.requested_integration = 0.
        self.nominal_samples = {}
        self.camera_timestamps = set()
        self.first_command = None
        self.reference_time = None
        self.registrations = [] if refine_final else None
        self.sky_reference = None
        self.normalized_frames = 0
        self.refinement = {'state': 'running-mean'}
        self.pixel_rejection = None
        self.pixel_rejection_counts = None
        self.detector_sites = None
        self.detector_correction = None

    @staticmethod
    def identity(path):
        stat = path.stat()
        return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)

    def warp(self, rgb, transform):
        if transform is None:
            return rgb, self.footprint == 1
        return self.registered_color(rgb, transform), self.registered_support(transform)

    def registered_support(self, transform):
        height, width = self.footprint.shape
        return cv2.warpAffine(self.footprint, transform, (width, height)) >= 1

    def registered_color(self, rgb, transform):
        height, width = self.footprint.shape
        return cv2.warpAffine(rgb.astype(np.float32), transform, (width, height))

    def retained_raw(self, path, identity):
        if self.identity(path) != identity:
            raise UnusableFrame('An accepted original changed before final integration.')
        with fits.open(path, mode='readonly', do_not_scale_image_data=True, memmap=True) as hdus:
            raw = _unsigned_image(hdus[0])
            pattern = bayer_pattern(hdus[0].header)
        if self.identity(path) != identity:
            raise UnusableFrame('An accepted original changed during final integration.')
        if (raw.shape, pattern) != self.signature[:2]:
            raise UnusableFrame('An accepted original no longer matches the integration geometry.')
        return raw

    def registered_pixels(self, path, identity, transform):
        raw = self.retained_raw(path, identity)
        if self.detector_sites is not None:
            raw = self.detector_sites.correct(raw)
        rgb = cv2.demosaicing(raw, BAYER[self.signature[1]])
        del raw
        return self.warp(rgb, transform)

    def refine(self, stopped, progress=lambda _: None):
        if self.registrations is None or self.refinement['state'] != 'running-mean':
            return
        if self.accepted < robust_integration.MIN_SAMPLES:
            self.refinement = {'state': 'insufficient-exposures'}
            return
        if self.coverage.size > robust_integration.MAX_PIXELS:
            self.refinement = {'state': 'outside-memory-budget'}
            return
        self.refinement = {'state': 'processing'}
        try:
            if stopped():
                self.refinement = {'state': 'cancelled'}
                return
            progress('Checking persistent detector sites in accepted exposures')
            self.detector_sites = detector_defects.identify(self.registrations, self.retained_raw, stopped)
            if stopped():
                self.refinement = {'state': 'cancelled'}
                return
            self.refinement = robust_integration.refine(self, stopped, progress)
            if self.detector_sites is not None and self.refinement['state'] == 'complete':
                self.detector_correction = self.detector_sites.provenance()
        except (OSError, ValueError, IndexError, OverflowError, MemoryError, cv2.error):
            self.refinement = {'state': 'unavailable'}
            raise
        finally:
            self.detector_sites = None

    def add(self, exposure, stage, metrics, *, reserve=None):
        stage('Decoding FITS')
        identity = self.identity(exposure.path) if self.registrations is not None else None
        with fits.open(exposure.path, mode='readonly', do_not_scale_image_data=True, memmap=True) as hdus:
            hdu = hdus[0]
            header = hdu.header
            pattern = bayer_pattern(header)
            if 'IMAGETYP' in header and str(header['IMAGETYP']).strip().lower() not in ('light', 'light frame'):
                raise UnusableFrame('This FITS is not a light exposure.')
            raster = None
            if (self.live_camera and exposure.requested_seconds is not None
                    and header.get('ORIGSRC') == 'ALPACA' and header.get('CAMNUM', 0) == 0):
                from .camera_evidence import camera_raster
                try:
                    raster = camera_raster(hdu)
                except ValueError:
                    pass  # An unidentifiable sample earns no nominal time.
                if raster in self.nominal_samples and (
                        not exposure.observed or exposure.seconds is None
                        or exposure.observed in self.camera_timestamps):
                    raise UnusableFrame('The camera returned a raster already in this stack.')
            raw = _unsigned_image(hdu)
        if identity is not None and self.identity(exposure.path) != identity:
            raise UnusableFrame('The FITS original changed during decoding.')
        # A live frame can lack verified shutter timing and still contribute.
        # Keep the camera request fixed and enforce agreement between any
        # measured durations. Recorded Sky retains its original matching rule.
        measured = exposure.seconds
        signature = (raw.shape, pattern, exposure.filter,
                     None if self.live_camera else measured, exposure.requested_seconds)
        measured_mismatch = (self.live_camera and measured is not None and self.measured_seconds is not None
                             and measured != self.measured_seconds)
        if (self.signature is not None and self.signature != signature) or measured_mismatch:
            raise UnusableFrame('Sensor geometry, Bayer pattern, filter or exposure differs from the reference.')
        height, width = raw.shape
        if reserve is not None:
            reserve(width, height)
        rgb = cv2.demosaicing(raw, BAYER[pattern])
        del raw
        # OpenCV's bilinear demosaic replicates its outermost row and column.
        # Exclude that border before accumulating, including after resampling.
        green = cv2.extractChannel(rgb, 1)
        if self.reject_trails:
            stage('Checking for linear streaks')
            started = monotonic()
            trail = exposure_quality.linear_streak(green)
            metrics['trail_check_ms'] = round((monotonic()-started)*1000, 2)
            if trail:
                metrics['trail'] = trail
                raise UnusableFrame(exposure_quality.TRAIL_REASON)
        stage('Measuring stars')
        points, quality = stars(green)
        metrics.update(quality)
        quality_background = quality['background_adu']
        if len(points) < MIN_STARS:
            raise UnusableFrame('Too few measurable stars.')
        if metrics['fwhm_px'] > MAX_FWHM:
            raise UnusableFrame('Star width exceeds the supported quality limit.')
        transform = None
        if self.reference is None:
            self.signature = signature
            self.reference = points
            self.reference_time = exposure.observed
            self.first_command = exposure.commanded_at
            if self.reject_clouds or self.registrations is not None:
                self.transparency = exposure_quality.Transparency(green, points)
            self.total = np.zeros(rgb.shape, np.float64)
            self.coverage = np.zeros((height, width), np.int32)
            self.footprint = np.ones((height, width), np.float32)
            self.footprint[[0, -1], :] = 0
            self.footprint[:, [0, -1]] = 0
            pixels, valid = self.warp(rgb, transform)
        else:
            stage('Registering stars')
            transform, quality = register(points, self.reference, self.transform)
            metrics.update(quality)
            valid = self.registered_support(transform)
            metrics['overlap'] = float(valid.mean())
            if metrics['overlap'] < MIN_OVERLAP:
                raise UnusableFrame('Too little overlap with the reference frame.')
            if self.transparency is not None:
                current, reference = _match(points, self.reference, transform, 2)
                details, obscured = self.transparency.assess(green, current, reference, quality_background)
                metrics.update(details)
                if self.reject_clouds:
                    if obscured:
                        raise UnusableFrame(exposure_quality.CLOUD_REASON)
                    self.transparency.record(details, quality_background)
            pixels = self.registered_color(rgb, transform)
            self.transform = transform
        del green
        if identity is not None:
            if self.sky_reference is None and self.coverage.size <= robust_integration.MAX_PIXELS:
                self.sky_reference = robust_integration.SkyReference.from_frame(pixels)
            offset = None
            if self.sky_reference is not None:
                offset, measured = robust_integration.sky_offset(self.sky_reference, pixels, valid)
                self.normalized_frames += measured
                metrics['relative_sky_offset_adu'] = offset.tolist() if measured else None
            self.registrations.append((exposure.path, identity, transform, offset))
        stage('Integrating exposure')
        cv2.accumulate(pixels, self.total, mask=valid.view(np.uint8))
        self.coverage += valid
        self.accepted += 1
        if measured is not None:
            self.measured_seconds = measured
        if self.integration is not None:
            self.integration = None if exposure.seconds is None else self.integration + exposure.seconds
        if exposure.requested_seconds is not None:
            self.requested_integration += exposure.requested_seconds
        if raster is not None:
            self.nominal_samples.setdefault(raster, exposure.requested_seconds)
            if exposure.observed and exposure.seconds is not None:
                self.camera_timestamps.add(exposure.observed)

    def display_snapshot(self):
        # Downsample sums and coverage separately so uncovered pixels carry no weight.
        height, width = self.coverage.shape
        ratio = min(1, 1024 / max(height, width))
        size = (round(width * ratio), round(height * ratio))
        sums = cv2.resize(self.total, size, interpolation=cv2.INTER_AREA)
        coverage = cv2.resize(self.coverage.astype(np.float32), size, interpolation=cv2.INTER_AREA)
        frame = np.divide(sums, coverage[:, :, None], where=coverage[:, :, None] > 0,
                          out=np.zeros_like(sums))
        # Crop the display to a centered rectangle with consistently high
        # coverage. The full field and coverage remain in the science FITS.
        # Rejection counts reflect real contributions. Use geometric support
        # for the display crop so sparse rejected samples do not move its borders.
        support = (coverage if self.pixel_rejection is None else coverage + cv2.resize(
            self.pixel_rejection.astype(np.float32), size, interpolation=cv2.INTER_AREA))
        rectangle = common_display_region(support, self.accepted)
        frame = frame[rectangle]
        return frame.astype(np.float32), support[rectangle] >= .95 * self.accepted

    def preview(self):
        return DisplayRenderer().render(*self.display_snapshot())['actual']

    def save(self, destination: Path, target, *, source='recorded'):
        height, width = self.coverage.shape
        linear = np.full((3, height, width), np.nan, np.float32)
        for channel in range(3):
            np.divide(self.total[:, :, channel], self.coverage, out=linear[channel],
                      where=self.coverage > 0)
        header = fits.Header()
        # FITS headers allow only printable ASCII. The session report retains
        # the exact operator-provided dataset name, including Unicode.
        ascii_name = normalize('NFKD', target).encode('ascii', 'ignore').decode('ascii')
        label = ''.join(char if ' ' <= char <= '~' else ' ' for char in ascii_name)
        if source != 'alpaca':
            header['OBJECT'] = ' '.join(label.split()) or 'Recorded Sky'
        if self.reference_time:
            header['DATE-OBS'] = self.reference_time.removesuffix('+00:00')
        if self.first_command:
            header['CMDSTART'] = (self.first_command.removesuffix('+00:00'), 'Host command UTC')
        if source != 'recorded':
            header['ACQSRC'] = source
        header['ORIGSRC'] = {'alpaca':'ALPACA', 'synthetic_fixture':'SYNTHETIC'}.get(source, 'ARCHIVED')
        if source == 'synthetic_fixture':
            header['EXPSRC'] = header['TIMESRC'] = 'SIMULATED'
            header['ORIGIN'] = 'Asterielle'
        header['TIMESYS'] = 'UTC'
        if self.integration is not None:
            header['EXPTIME'] = (self.integration, 'Sum of accepted exposure times, seconds')
        if self.requested_integration:
            header['REQTOTAL'] = (self.requested_integration, 'Requested seconds for accepted frames')
        header['NCOMBINE'] = self.accepted
        header['FILTER'] = self.signature[2] or 'UNKNOWN'
        header['BUNIT'] = 'ADU'
        header['CTYPE3'] = ('RGB', 'Planes 1, 2 and 3 are red, green and blue')
        header['HISTORY'] = ALGORITHM
        if self.reject_trails or self.reject_clouds:
            header['TRAILCHK'] = (self.reject_trails, 'Independent linear streak exclusion enabled')
            header['CLOUDCHK'] = (self.reject_clouds, 'Independent transparency and sky gate enabled')
            if self.reject_trails:
                header['HISTORY'] = exposure_quality.TRAIL_METHOD
            if self.reject_clouds:
                header['HISTORY'] = exposure_quality.CLOUD_METHOD
        header['HISTORY'] = 'No calibration applied by Asterielle; input calibration unknown.'
        if self.detector_correction:
            header['HOTMETH'] = self.detector_correction['method']
            header['HOTSITES'] = self.detector_correction['sites']
            header['HOTSAMP'] = self.detector_correction['corrected_samples']
            header['HOTHASH'] = self.detector_correction['sites_sha256']
            header['HISTORY'] = 'Isolated persistent photosites corrected before demosaicing during final integration.'
        header['HISTORY'] = 'NaN indicates no valid samples. COVERAGE gives contributors per pixel.'
        # Both running stacks and retained replays publish unscaled FITS counts.
        coverage = self.coverage.astype(np.int32, copy=False)
        extensions = [fits.ImageHDU(coverage, name='COVERAGE')]
        if self.pixel_rejection is not None:
            header['HISTORY'] = robust_integration.ALGORITHM
            header['HISTORY'] = 'Running previews use the unnormalized arithmetic mean.'
            header['HISTORY'] = 'REJECTED counts discarded RGB samples per image pixel.'
            header['HISTORY'] = 'Additive paired RGB offsets referenced to the first accepted exposure.'
            header['PIXSIGMA'] = robust_integration.SIGMA
            header['PIXMIN'] = robust_integration.MIN_SAMPLES
            header['PIXMIN2'] = robust_integration.TWO_OUTLIERS_AT
            header['PIXFLOOR'] = (robust_integration.MIN_SCALE_ADU, 'Minimum rejection noise scale, ADU')
            header['PIXPSF'] = (robust_integration.PSF_MARGIN, 'Local detail margin for rejection')
            header['PIXREJ'] = self.refinement['rejected_pixel_samples']
            extensions.append(fits.ImageHDU(self.pixel_rejection, name='REJECTED'))
        fits.HDUList([fits.PrimaryHDU(linear, header), *extensions]).writeto(destination, checksum=True)


class DisplayRenderer:
    """Two display products from one linear, coverage-weighted snapshot."""

    def __init__(self):
        self.levels = {}
        self.plane = None
        self.timings = {'actual': [], 'artistic': []}

    def render(self, frame, valid):
        start = monotonic()
        sampled = frame[::3, ::3]
        mask = valid[::3, ::3]
        sample = sampled[mask] if mask.any() else sampled.reshape(-1, 3)
        height, width = frame.shape[:2]
        y, x = np.mgrid[-1:1:complex(height), -1:1:complex(width)].astype(np.float32)
        tiles = []
        for row in range(6):
            for col in range(6):
                ys = slice(row*height//6, (row+1)*height//6, 3)
                xs = slice(col*width//6, (col+1)*width//6, 3)
                pixels = frame[ys, xs][valid[ys, xs]]
                if len(pixels) >= 20:
                    tiles.append(((1, (col+.5)/3-1, (row+.5)/3-1),
                                  np.percentile(pixels, 20, axis=0)))
        if len(tiles) >= 12:
            design, levels = (np.asarray(v) for v in zip(*tiles))
            fit = np.linalg.lstsq(design, levels, rcond=None)[0]
            residual = np.abs(levels - design @ fit).mean(axis=1)
            core = residual <= np.quantile(residual, .75)
            plane = np.linalg.lstsq(design[core], levels[core], rcond=None)[0][1:]
            self.plane = plane if self.plane is None else .75*self.plane + .25*plane
        variation = 0.
        if self.plane is not None:
            limit = .23 * max(20., float(np.percentile(sample, 99) - np.percentile(sample, 15)))
            variation = np.clip(.65*(x[..., None]*self.plane[0] + y[..., None]*self.plane[1]),
                                -limit, limit).astype(np.float32)
        artistic = self.tone('artistic', frame-variation, valid)
        self.timings['artistic'].append(monotonic()-start)
        start = monotonic()
        actual = self.tone('actual', frame, valid)
        self.timings['actual'].append(monotonic()-start)
        return {'actual': actual, 'artistic': artistic}

    def tone(self, mode, frame, valid):
        sample = frame[::3, ::3][valid[::3, ::3]]
        if not len(sample):
            sample = frame[::3, ::3].reshape(-1, 3)
        floor = np.percentile(sample, 5 if mode == 'actual' else 9, axis=0)
        span = max(24., float(np.percentile(sample-floor, 99.85)))
        if mode in self.levels:
            old_floor, old_span = self.levels[mode]
            # Follow additive sky offsets. Smoothing a large sky change would
            # incorrectly present its residual pedestal as astronomical color.
            floor += np.clip(old_floor-floor, -.06*span, .06*span)*.25
            span = .85*old_span + .15*span
        self.levels[mode] = floor, span
        normalized = (frame-floor)/span
        lift = 4 if mode == 'actual' else 5
        scaled = np.arcsinh(lift * np.maximum(normalized, 0)) / np.arcsinh(lift * 1.15)
        display = .035 + .965*scaled
        rgb = np.uint8(np.clip(display*255, 0, 255))
        ok, encoded = cv2.imencode('.jpg', cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR),
                                   [cv2.IMWRITE_JPEG_QUALITY, 91])
        if not ok:
            raise RuntimeError('Could not render the display stack.')
        return encoded.tobytes()

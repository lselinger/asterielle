# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local, position-assisted astrometry on full-resolution S30 Pro telephoto lights.

A requested target or a native FITS pointing supplies the search region only.
The solution uses HYG J2000 positions and centroids measured in the source pixels.
This module has no telescope transport or motion authority.
"""
from hashlib import sha256
from math import hypot, isfinite
from os import fstat
from time import monotonic

import cv2
import numpy as np
from astropy.io import fits
from astropy.wcs import WCS

from .catalogue import connect
from .recorded_sky import open_registered
from .recorded_stack import BAYER, _unsigned_image, bayer_pattern

# Nominal telephoto optical scale determines the pair search interval. The fit
# measures the scale independently. All coordinates here use zero-based pixels.
NOMINAL_SCALE = 3.74
SEARCH_DEGREES = 2.0
MIN_INLIERS = 10


def image_points(raw, pattern):
    green = cv2.demosaicing(raw, BAYER[pattern])[:, :, 1]
    return centroid_points(green)


def centroid_points(plane):
    reduced = cv2.resize(plane, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
    smooth = cv2.GaussianBlur(reduced, (5, 5), 1.2)
    contrast = cv2.subtract(smooth, cv2.GaussianBlur(smooth, (0, 0), 6))
    threshold = max(16, np.percentile(contrast[::9, ::9], 99))
    peaks = (contrast == cv2.dilate(contrast, np.ones((9, 9), np.uint8))) & (contrast > threshold)
    _, _, _, centroids = cv2.connectedComponentsWithStats(peaks.astype(np.uint8))
    candidates = np.rint(centroids[1:]).astype(int)
    if not len(candidates):
        return np.empty((0, 2))
    rank = np.argsort(contrast[candidates[:, 1], candidates[:, 0]])[::-1][:600]
    points = []
    for x, y in candidates[rank] * 2:
        if not (16 <= x < plane.shape[1]-16 and 16 <= y < plane.shape[0]-16):
            continue
        patch = plane[y-9:y+10, x-9:x+10].astype(np.float32)
        # Include bright reference stars with a saturated core. The surrounding
        # measured pixels contribute to the centroid without altering the FITS.
        moments = cv2.moments(np.maximum(patch-np.percentile(patch, 25), 0))
        flux = moments['m00']
        if flux > 0:
            points.append((flux, x-9+moments['m10']/flux, y-9+moments['m01']/flux))
    return np.asarray([(x, y) for _, x, y in sorted(points, reverse=True)[:110]]).reshape(-1, 2)


def catalogue_plane(seed, shape):
    ra, dec = seed
    radius = hypot(*shape)*NOMINAL_SCALE/7200 + SEARCH_DEGREES
    projection = WCS(naxis=2)
    projection.wcs.crpix = [1., 1.]
    projection.wcs.crval = [ra, dec]
    projection.wcs.cdelt = [NOMINAL_SCALE/3600]*2
    projection.wcs.ctype = ['RA---TAN', 'DEC--TAN']
    sql = """SELECT json_extract(record,'$.ra_hours')*15, json_extract(record,'$.dec_degrees')
             FROM objects WHERE type='star' AND id GLOB 'HYG:*'
             AND json_extract(record,'$.dec_degrees') BETWEEN ? AND ?"""
    db = connect()
    try:
        positions = np.asarray(db.execute(sql, (dec-radius, dec+radius)).fetchall(), dtype=float)
    finally:
        db.close()
    plane = projection.all_world2pix(positions.reshape(-1, 2), 0)
    valid = np.isfinite(plane).all(axis=1) & (np.linalg.norm(plane, axis=1) < radius*3600/NOMINAL_SCALE)
    return projection, plane[valid]


def hypotheses(source, reference):
    """Bright-star pairs vote for orientation and translation, in either parity."""
    # A complex coefficient represents rotation and scale in a tangent plane.
    left, right = np.triu_indices(len(reference), 1)
    vector = reference[right]-reference[left]
    order = np.argsort(abs(vector))
    vectors, lengths = vector[order], abs(vector[order])
    ends = reference[left[order]], reference[right[order]]
    left, right = np.triu_indices(min(55, len(source)), 1)
    differences = source[right] - source[left]
    keys, pairs = [], 0
    for i in np.flatnonzero((abs(differences) > 180) & (abs(differences) < 2500)):
        delta = differences[i]
        lo, hi = np.searchsorted(lengths, abs(delta)*np.array([.975, 1.025]))
        for sign, anchor in zip((1, -1), ends):
            rotation = sign*vectors[lo:hi]/delta
            shift = anchor[lo:hi]-source[left[i]]*rotation
            valid = abs(shift) <= SEARCH_DEGREES*3600/NOMINAL_SCALE
            shift = shift[valid]
            pairs += len(shift)
            if pairs > 600_000:
                raise ValueError('This field exceeds the local reference matching budget.')
            angle = np.rint(np.angle(rotation[valid], deg=True)).astype(np.int32) % 360
            dx = np.rint(shift.real/18).astype(np.int32) + 128
            dy = np.rint(shift.imag/18).astype(np.int32) + 128
            keys.append((angle*256 + dx)*256 + dy)
    if keys:
        buckets, votes = np.unique(np.concatenate(keys), return_counts=True)
        for bucket in buckets[np.argsort(votes)[-20:]]:
            angle = np.deg2rad(bucket//65536)
            dx, dy = (bucket//256) % 256 - 128, bucket % 256 - 128
            yield np.exp(1j*angle), (dx + 1j*dy)*18


def correspondences(source, reference, coefficient, shift):
    for radius in (36, 15, 8, 5):
        distances = abs((source*coefficient+shift)[:, None]-reference)
        nearest = distances.argmin(axis=1)
        mutual = distances.argmin(axis=0)[nearest] == np.arange(len(source))
        indices = np.flatnonzero(mutual & (distances.min(axis=1) < radius))
        if len(indices) < MIN_INLIERS:
            return None
        a, b = source[indices], reference[nearest[indices]]
        ac, bc = a.mean(), b.mean()
        coefficient = np.vdot(a-ac, b-bc)/np.vdot(a-ac, a-ac)
        shift = bc-coefficient*ac
    return indices, nearest[indices]


def measured_fit(points, reference, shape):
    height, width = shape
    xy = points - [(width-1)/2, (height-1)/2]
    stars = xy[:, 0] + 1j*xy[:, 1]
    catalogue = reference[:, 0] + 1j*reference[:, 1]
    if len(stars) < MIN_INLIERS or not MIN_INLIERS <= len(reference) <= 400:
        raise ValueError('Insufficient or overly dense stellar reference for this field.')
    solutions = {}
    for source in (stars, stars.conj()):
        for coefficient, shift in hypotheses(source, catalogue):
            matches = correspondences(source, catalogue, coefficient, shift)
            if matches is None:
                continue
            ii, jj = matches
            # Leave alternating matched stars out of the initial affine fit.
            # Held-out centroids must independently predict the same sky field.
            design = np.column_stack((xy[ii], np.ones(len(ii))))
            fit = np.linalg.lstsq(design[::2], reference[jj[::2]], rcond=None)[0]
            validation = np.linalg.norm(design[1::2] @ fit-reference[jj[1::2]], axis=1)
            if np.median(validation) > 2 or np.percentile(validation, 90) > 4:
                continue
            fit = np.linalg.lstsq(design, reference[jj], rcond=None)[0]
            residual = np.linalg.norm(design @ fit-reference[jj], axis=1)
            keep = residual <= 3
            count = int(keep.sum())
            if count < MIN_INLIERS or np.any(np.ptp(xy[ii[keep]], axis=0) < [.35*width, .35*height]):
                continue
            fit = np.linalg.lstsq(design[keep], reference[jj[keep]], rcond=None)[0]
            scales = np.linalg.svd(fit[:2], compute_uv=False)
            rms = float(np.sqrt(np.mean((np.linalg.norm(design[keep] @ fit-reference[jj[keep]], axis=1))**2)))
            if (rms > 2 or min(scales) < .965 or max(scales) > 1.035 or
                    abs(complex(*fit[2])) > SEARCH_DEGREES*3600/NOMINAL_SCALE):
                continue
            key = tuple(zip(ii[keep], jj[keep]))
            solutions[key] = (count, rms, fit, float(np.median(validation)))
    if not solutions:
        raise ValueError('Catalogue stars could not verify the pointing in this exposure.')
    best, *alternates = sorted(solutions.values(), key=lambda result: (-result[0], result[1]))
    if any(count >= best[0]-2 and np.linalg.norm(fit[2]-best[2][2]) > 15
           for count, _, fit, _ in alternates):
        raise ValueError('Two different sky positions matched. Pointing remains unverified.')
    return best


def file_identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def verify(path, target=None, *, identity=None, measure_focus=False, fingerprint=False):
    start = monotonic()
    with open_registered(path) as stream, fits.open(
            stream, mode='readonly', do_not_scale_image_data=True, memmap=False) as hdus:
        def check_original():
            stat = fstat(stream.fileno())
            if stat.st_size > 64*1024*1024 or (identity is not None and
                    file_identity(stat) != tuple(identity)):
                raise ValueError('The accepted exposure changed or exceeds the field verification limit.')
        check_original()
        hdu = hdus[0]
        if hdu.shape != (3840, 2160):
            raise ValueError('Field verification requires a full S30 Pro telephoto exposure.')
        if target:
            seed = target['ra_hours']*15, target['dec_degrees']
        elif str(hdu.header.get('TELESCOP','')).lower().startswith(('s30 pro','seestar s30 pro')):
            seed = hdu.header.get('RA'), hdu.header.get('DEC')
        else:
            raise ValueError('Select the expected catalogue target to search this field.')
        if not all(type(v) in (float, int) and isfinite(v) for v in seed) or not (0<=seed[0]<360 and -90<=seed[1]<=90):
            raise ValueError('This exposure needs a valid approximate J2000 pointing.')
        pattern = bayer_pattern(hdu.header)
        shape = hdu.shape
        raw = _unsigned_image(hdu)
        points = image_points(raw, pattern)
        raster = sha256(np.ascontiguousarray(raw)).hexdigest() if fingerprint else None
        if measure_focus:
            from .recorded_stack import stars
            _, metrics = stars(cv2.demosaicing(raw, BAYER[pattern])[:, :, 1])
            if metrics['stars'] < 20 or 'fwhm_px' not in metrics:
                raise ValueError('Too few measurable stellar profiles for autofocus.')
        check_original()
    projection, references = catalogue_plane(seed, shape)
    count, rms, fit, held_out = measured_fit(points, references, shape)
    ra, dec = projection.all_pix2world([fit[2]], 0)[0]
    separation = float(np.rad2deg(np.arctan(np.deg2rad(np.linalg.norm(fit[2])*NOMINAL_SCALE/3600)))*60)
    result = dict(state='verified', file=path.name, ra_degrees=float(ra)%360, dec_degrees=float(dec),
                catalogue='HYG v4.1 · J2000', stars=count, rms_px=round(rms, 3),
                check_median_px=round(held_out, 3), scale_arcsec_px=round(float(np.sqrt(abs(np.linalg.det(fit[:2])))*NOMINAL_SCALE), 4),
                parity=int(np.sign(np.linalg.det(fit[:2]))),
                position_angle_deg=float(np.degrees(np.arctan2(*fit[1])) % 180),
                offset_arcmin=round(separation, 3), seed=target['name'] if target else 'FITS pointing',
                seconds=round(monotonic()-start, 3))
    if raster is not None:
        result['raster_sha256'] = raster
    if measure_focus:
        result['stellar_fwhm_px'] = metrics['fwhm_px']
    return result

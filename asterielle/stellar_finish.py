# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded stellar excess from measured pixels for photographic presentation."""

from dataclasses import dataclass
from math import sqrt

import cv2
import numpy as np

METHOD = 'multiscale-moffat-bounded-subtraction'
VERSION = 'photon-stellar-1'
MAX_REDUCTION = .48  # Phase III-B moderate reference, qualified on three fields.
LUMA = np.array([.28, .59, .13], np.float32)
SCALES = (.9, 1.35, 1.9, 2.65)
WIDTHS = np.arange(1.8, 6.81, .35, dtype=np.float32)
BETA = 2.55
RADIUS = 14
CANDIDATE_LIMIT = 28_000
Y, X = np.mgrid[-RADIUS:RADIUS+1, -RADIUS:RADIUS+1].astype(np.float32)
DISTANCE = np.hypot(X, Y)
ANNULUS = (DISTANCE >= 8.3) & (DISTANCE <= 13.)
DESIGN = np.stack((np.ones_like(X), X/RADIUS, Y/RADIUS), axis=-1)


@dataclass(frozen=True, slots=True)
class Profile:
    x: int
    y: int
    floor: np.ndarray
    width: float
    amplitude: float
    sigma: float
    dx: float
    dy: float


@dataclass(frozen=True, slots=True)
class Model:
    count: int
    stripes: tuple


def ellipse(radius):
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2*radius+1, 2*radius+1))


def mad(values):
    return 1.4826 * np.median(np.abs(values-np.median(values)))


def local_noise(band, valid):
    """Use the field's lower noise quantile and account for local texture."""
    h, w = band.shape
    tile = 128
    lookup = np.zeros(((h+tile-1)//tile, (w+tile-1)//tile), np.float32)
    for row, y in enumerate(range(0, h, tile)):
        for col, x in enumerate(range(0, w, tile)):
            region = np.s_[y:y+tile:3, x:x+tile:3]
            values = band[region][valid[region]]
            if len(values) > 100:
                lookup[row, col] = mad(values)
    estimates = lookup[lookup > 0]
    reference = max(.16, float(np.percentile(estimates, 20))) if estimates.size else .16
    return cv2.resize(np.maximum(lookup, reference), (w, h), interpolation=cv2.INTER_LINEAR)


def peaks(luma, valid, check):
    scores = np.zeros_like(luma)
    for scale in SCALES:
        check()
        response = cv2.GaussianBlur(luma, (0, 0), scale)
        response -= cv2.GaussianBlur(luma, (0, 0), scale*1.85)
        noise = local_noise(response, valid)
        if scale == SCALES[0]:
            fine_noise = noise
        response /= noise
        np.maximum(scores, response, out=scores)
    interior = cv2.erode(valid.astype(np.uint8), ellipse(RADIUS),
                         borderType=cv2.BORDER_CONSTANT, borderValue=0)
    maxima = (scores == cv2.dilate(scores, ellipse(2))) & (scores >= 5.5) & (interior != 0)
    y, x = np.nonzero(maxima)
    if len(x) > CANDIDATE_LIMIT:
        raise ValueError('This stellar field exceeds the finishing profile limit.')
    order = np.argsort(-scores[y, x], kind='stable')
    seeds = np.zeros(luma.shape, np.uint8)
    seeds[y, x] = 1
    blocked = cv2.dilate(seeds, ellipse(3)) != 0
    return x[order], y[order], blocked, fine_noise


def background(data, good):
    if np.count_nonzero(good) < 63:
        return None
    coordinates = DESIGN[good]
    pixels = data[good]
    selected = np.ones(len(pixels), bool)
    for _ in range(2):
        floor = np.linalg.lstsq(coordinates[selected], pixels[selected], rcond=None)[0]
        residual = (pixels-coordinates@floor)@LUMA
        center = float(np.median(residual))
        sigma = max(.22, float(mad(residual)))
        selected = (residual >= center-3*sigma) & (residual <= center+2.3*sigma)
        if np.count_nonzero(selected) < 50:
            return None
    return floor.astype(np.float32), sigma


def moffat(distance, width):
    alpha = width/(2*sqrt(2**(1/BETA)-1))
    return (1.+(distance/alpha)**2)**(-BETA)


def fit_profile(data, valid, blocked, noise, x, y):
    estimated = background(data, ANNULUS & valid & ~blocked)
    if estimated is None:
        return None
    floor, sigma = estimated
    residual = (data-DESIGN@floor)@LUMA
    peak = float(residual[RADIUS-1:RADIUS+2, RADIUS-1:RADIUS+2].max())
    if peak < max(5*sigma, 8*noise, 2.):
        return None
    moment = np.maximum(residual-2*sigma, 0)*(DISTANCE <= 2.6)
    total = moment.sum()
    if total <= 0:
        return None
    cx = float(np.sum(X*moment)/total)
    cy = float(np.sum(Y*moment)/total)
    if max(abs(cx), abs(cy)) > 1.15:
        return None

    dx, dy = X-cx, Y-cy
    distance = np.hypot(dx, dy)
    usable = (distance <= 6.2) & valid & ((distance <= 2.4) | ~blocked)
    signal = residual[usable]
    basis = moffat(distance[None, ...], WIDTHS[:, None, None])[:, usable]
    weights = 1./(1.+np.maximum(signal, 0)/max(5*sigma, .16*peak))
    norm = np.sum(weights*basis**2, axis=1)
    amplitude = np.maximum(np.sum(weights*basis*signal, axis=1)/norm, 0.)
    error = np.sum(weights*(signal-amplitude[:, None]*basis)**2, axis=1)
    best = int(np.argmin(error))
    relative_error = sqrt(float(error[best])/max(float(np.sum(weights*signal**2)), 1e-6))
    if relative_error > .54 or amplitude[best] < max(6*sigma, 9*noise, 3.):
        return None
    core = np.maximum(residual-2*sigma, 0)*(distance <= 2.7)
    mass = core.sum()
    if mass <= 0:
        return None
    cross = np.sum(core*dx*dy)
    moments = np.linalg.eigvalsh(np.array([[np.sum(core*dx*dx), cross],
                                          [cross, np.sum(core*dy*dy)]])/mass)
    if moments[0] < .22 or moments[1] > 2.5*moments[0]:
        return None
    return Profile(x, y, floor, float(WIDTHS[best]), float(amplitude[best]), sigma, cx, cy)


def fit(color, valid, stripe, check):
    """Fit crop-local profiles without keeping another full-resolution RGB stack."""
    height, width = valid.shape
    bands = [[] for _ in range((height+stripe-1)//stripe)]
    luminance = np.empty((height, width), np.float32)
    for top in range(0, height, stripe):
        check()
        rows = slice(top, top+stripe)
        stripe_rgb = np.moveaxis(color[:, rows].astype(np.float32), 0, -1)
        stripe_rgb[~valid[rows]] = 0
        luminance[rows] = stripe_rgb@LUMA
    xs, ys, blocked, fine_noise = peaks(luminance, valid, check)
    del luminance
    count = 0
    for index, (x, y) in enumerate(zip(xs.tolist(), ys.tolist())):
        if index % 32 == 0:
            check()
        area = np.s_[y-RADIUS:y+RADIUS+1, x-RADIUS:x+RADIUS+1]
        good = valid[area]
        pixels = np.moveaxis(color[:, area[0], area[1]].astype(np.float32), 0, -1)
        pixels[~good] = 0
        overlaps = blocked[area].copy()
        overlaps[DISTANCE <= 3.7] = False
        profile = fit_profile(pixels, good, overlaps, float(fine_noise[y, x]), x, y)
        if profile is not None:
            count += 1
            for band in range((y-RADIUS)//stripe, (y+RADIUS)//stripe+1):
                bands[band].append(profile)
    check()
    return Model(count, tuple(tuple(profiles) for profiles in bands))


def component(rgb, valid, profiles, top):
    """Redistribute no light. Bound removal by measured positive RGB excess."""
    result = np.zeros_like(rgb)
    maximum = np.zeros(valid.shape, np.float32)
    for profile in profiles:
        left = profile.x-RADIUS
        y = profile.y-RADIUS-top
        first, last = max(y, 0), min(y+2*RADIUS+1, rgb.shape[0])
        area = np.s_[first:last, left:left+2*RADIUS+1]
        grid = np.s_[first-y:last-y]
        distance = np.hypot(X[grid]-profile.dx, Y[grid]-profile.dy)
        width = profile.width
        inner = min(4.9, max(2.1, width*.68))
        outer = min(10.6, max(5.2, width*1.6))
        fraction = np.clip((distance-inner)/(outer-inner), 0, 1)
        taper = (.5+.5*np.cos(np.pi*fraction)).astype(np.float32)
        limit = np.float32(profile.amplitude)*moffat(distance, np.float32(width))
        support = taper*np.clip((limit-.45*profile.sigma)/(1.5*profile.sigma), 0, 1)*valid[area]
        excess = np.maximum(rgb[area]-DESIGN[grid]@profile.floor, 0)
        light = excess@LUMA
        candidate = np.minimum(light, 1.18*limit)*support
        # Competing fits can overlap. The largest supported estimate owns the
        # pixel so blended stars can never cause double subtraction.
        current = maximum[area]
        owns = candidate > current
        ratio = candidate[owns]/light[owns]
        result[area][owns] = excess[owns]*ratio[:, None]
        current[owns] = candidate[owns]
    return result

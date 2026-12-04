# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded single-exposure evidence for significant linear streaks."""

from collections import deque

import cv2
import numpy as np


TRAIL_REASON = 'Significant linear streak detected.'
TRAIL_METHOD = 'long-ridge-hough-v1'
CLOUD_REASON = 'Severe star signal loss with a brighter sky (possible cloud).'
CLOUD_METHOD = 'relative-stellar-flux-and-sky-v1'
MAX_DIMENSION = 960


def linear_streak(green):
    """Require a long, thin, substantially continuous positive ridge.

    Measurements use a reduced green plane, leaving the input and integration
    pixels untouched. Hough proposals alone never reject an exposure.
    """
    height, width = green.shape
    scale = min(1., MAX_DIMENSION / max(green.shape))
    shape = (round(width * scale), round(height * scale))
    if min(shape) < 72:
        return None
    plane = cv2.resize(green, shape, interpolation=cv2.INTER_AREA).astype(np.float32)
    residual = plane - cv2.GaussianBlur(plane, (0, 0), 5)
    subsample = residual[::5, ::5]
    center = np.median(subsample)
    noise = max(1., 1.4826 * np.median(np.abs(subsample - center)))
    mask = (residual > center + 5.5 * noise).astype(np.uint8)
    mask[:7] = mask[-7:] = 0
    mask[:, :7] = mask[:, -7:] = 0
    minimum = max(36, round(.27 * min(shape)))
    if np.count_nonzero(mask) < minimum:
        return None
    lines = cv2.HoughLinesP(mask, 1, np.pi/720, minimum//3,
                           minLineLength=minimum, maxLineGap=round(minimum*.14))
    if lines is None:
        return None
    segments = lines[:, 0].astype(np.float32)
    lengths = np.linalg.norm(segments[:, 2:] - segments[:, :2], axis=1)
    for index in np.argsort(-lengths, kind='stable')[:24]:
        x0, y0, x1, y1 = segments[index]
        length = lengths[index]
        count = int(length) + 1
        dx, dy = (x1-x0)/length, (y1-y0)/length
        # Extend the bright-star veto past both endpoints to catch detached
        # fragments of diffraction spikes around a saturated source.
        span = np.linspace(-.75, 1.75, round(length*2.5)+1, dtype=np.float32)
        margin = np.array([-6, 0, 6], np.float32)[:, None]
        bright = cv2.remap(plane, x0+(x1-x0)*span-dy*margin, y0+(y1-y0)*span+dx*margin,
                           cv2.INTER_LINEAR)
        if bright.max() >= 48000:
            continue
        along = np.linspace(0, 1, count, dtype=np.float32)
        across = np.arange(-9, 10, dtype=np.float32)[:, None]
        x = x0 + (x1-x0)*along - dy*across
        y = y0 + (y1-y0)*along + dx*across
        grid = cv2.remap(residual, x, y, cv2.INTER_LINEAR)
        ridge = grid[7:12].max(axis=0)
        shoulders = .5 * (np.median(grid[:4],axis=0) + np.median(grid[-4:],axis=0))
        excess = ridge - shoulders
        strong = (excess >= 5.5 * noise) & (ridge > center + 4 * noise)
        support = float(strong.mean())
        if support < .72 or min(float(chunk.mean()) for chunk in np.array_split(strong, 5)) < .52:
            continue
        profile = np.median(grid, axis=1)
        peak = float(profile[7:12].max())
        width_bins = int(np.count_nonzero(profile > peak * .5))
        if not 1 <= width_bins <= 7 or peak < 5 * noise or np.median(excess) < 8 * noise:
            continue
        return dict(length_px=round(float(length / scale),1), support=round(support,3),
                    contrast_sigma=round(float(np.median(excess) / noise),1),
                    reduced_width=width_bins, segment=[round(float(value / scale),1)
                                                       for value in segments[index]])
    return None


def stellar_flux(green, points):
    """Local-background-subtracted aperture sums in the measured green plane."""
    y, x = np.mgrid[-7:8, -7:8]
    radius = x*x+y*y
    aperture = radius <= 25
    ring = radius >= 49
    sampled = cv2.remap(green, (points[:, 0, None]+x.ravel()).astype(np.float32),
                        (points[:, 1, None]+y.ravel()).astype(np.float32), cv2.INTER_LINEAR)
    local = np.median(sampled[:, ring.ravel()], axis=1)
    return sampled[:, aperture.ravel()].sum(axis=1, dtype=np.float64)-local*aperture.sum()


class Transparency:
    """Require corroborating temporal changes before excluding a whole exposure."""

    def __init__(self, green, points):
        self.flux = dict(zip(map(tuple, points), stellar_flux(green, points), strict=True))
        self.history = deque(maxlen=16)

    def assess(self, green, current, reference, background):
        if len(current) < 24:
            return {}, False
        previous_flux = np.asarray([self.flux[tuple(point)] for point in reference])
        measured = stellar_flux(green, current)
        useful = (previous_flux > 200) & (measured > 0)
        if useful.sum() < 24:
            return {}, False
        ratios = measured[useful] / previous_flux[useful]
        ratio = float(np.median(ratios))
        details = {'relative_stellar_flux': round(ratio, 4), 'photometry_stars': len(ratios)}
        obscured = False
        if len(self.history) >= 6:
            history = np.asarray(self.history)
            typical_flux = max(.0001, np.percentile(history[:, 0], 75))
            typical_background = np.median(history[:, 1])
            support = float(np.mean(ratios < .68 * typical_flux))
            details.update(transparency_vs_recent=round(ratio / typical_flux, 4),
                           dim_star_fraction=round(support, 3),
                           background_rise_adu=round(float(background-typical_background), 1))
            obscured = (ratio < .55 * typical_flux and support >= .75
                        and background > typical_background + max(12., .12 * typical_background))
        return details, obscured

    def record(self, details, background):
        if details:
            self.history.append((details['relative_stellar_flux'], background))

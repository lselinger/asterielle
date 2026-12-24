# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Conservative, deterministic presentation estimates for completed integrations."""
from dataclasses import dataclass

import cv2
import numpy as np

from .stellar_finish import LUMA
from . import photographic_palette as palettes


@dataclass(frozen=True)
class SkyTilt:
    slopes: np.ndarray
    reason: str

    def offset(self, top, shape, full_shape):
        height, width = shape
        full_height, full_width = full_shape
        x = (2 * (np.arange(width, dtype=np.float32) + .5) / full_width - 1)[:, None]
        y = (2 * (np.arange(top, top + height, dtype=np.float32) + .5) / full_height - 1)[:, None]
        return (y * self.slopes[1])[:, None, :] + (x * self.slopes[0])[None, :, :]


def _plane(design, levels, noise):
    weights = np.ones(len(levels))
    for _ in range(5):
        model = np.linalg.lstsq(design * weights[:, None], levels * weights[:, None], rcond=None)[0]
        error = (levels - design @ model) @ LUMA
        scale = max(noise, 1.4826 * np.median(np.abs(error - np.median(error))))
        # Downweight bright departures so fields with extended emission do not
        # pull the lower envelope toward the object.
        weights = np.sqrt(np.minimum(1, 1.5 * scale / np.maximum(np.abs(error), .1))
                          * np.where(error > 0, .35, 1))
    return model


def sky_tilt(rgb, valid, noise, white):
    """Require spatially replicated lower-envelope evidence for an RGB tilt."""
    height, width = valid.shape
    positions, percentiles, groups = [], [], []
    for iy, ys in enumerate(np.array_split(np.arange(height), 8)):
        for ix, xs in enumerate(np.array_split(np.arange(width), 8)):
            if not len(xs) or not len(ys):
                continue
            region = (slice(ys[0], ys[-1] + 1), slice(xs[0], xs[-1] + 1))
            support = valid[region]
            if support.mean() < .9 or support.sum() < 25:
                continue
            positions.append((1, (ix - 3.5) / 4, (iy - 3.5) / 4))
            percentiles.append(np.percentile(rgb[region][support], (22, 42), axis=0))
            groups.append((ix + iy) % 2)
    flat = SkyTilt(np.zeros((2, 3), np.float32), 'insufficient-sky-support')
    if len(positions) < 32:
        return flat
    design = np.asarray(positions)
    levels = np.asarray(percentiles)
    groups = np.asarray(groups, bool)
    for group in (groups, ~groups):
        if group.sum() < 12 or np.linalg.matrix_rank(design[group]) < 3:
            return flat
        if np.any(np.ptp(design[group, 1:], axis=0) < 1.25):
            return flat
    split = []
    for train in (groups, ~groups):
        check = ~train
        model = _plane(design[train], levels[train, 0], noise)
        plain = np.abs((levels[check, 0] - model[0]) @ LUMA)
        residual = np.abs((levels[check, 0] - design[check] @ model) @ LUMA)
        if np.median(residual) > .78 * np.median(plain):
            return SkyTilt(flat.slopes, 'no-repeatable-tilt')
        split.append(model[1:])
    model = _plane(design, levels[:, 0], noise)
    upper = _plane(design, levels[:, 1], noise)
    # A fit to only one brightness cut or one set of tiles is too ambiguous.
    direction = model[1:] @ LUMA
    amplitude = float(np.linalg.norm(direction))
    if amplitude < max(2. * noise, .006 * white):
        return SkyTilt(flat.slopes, 'no-material-tilt')
    for fit in (*split, upper[1:]):
        if np.linalg.norm(fit @ LUMA - direction) > .58 * amplitude:
            return SkyTilt(flat.slopes, 'uncertain-tilt')
    if any(np.dot(model[1:, band], direction) <= 0 for band in (1, 2)):
        return SkyTilt(flat.slopes, 'inconsistent-colour-tilt')
    # Use only the common direction. Keep a conservative fraction of the
    # estimated tilt, and limit variation even when the fit looks convincing.
    unit = direction / amplitude
    projection = np.maximum(unit @ model[1:], 0)
    projection = np.minimum(projection, 3. * min(projection[1:]))
    max_span = float((2 * np.abs(unit[:, None] * projection).sum(axis=0)).max())
    scale = min(.80, .42 * white / max(max_span, .1))
    return SkyTilt(np.asarray(scale * unit[:, None] * projection, np.float32), 'bounded-tilt')


def native_noise(raster, box):
    """Measure adjacent green-pixel differences in supported faint areas."""
    x0, y0, x1, y1 = box
    first = (slice(y0, y1, 5), slice(x0, x1 - 1, 5))
    second = (first[0], slice(x0 + 1, x1, 5))
    good = raster.valid[first] & raster.valid[second]
    a = raster.color[1][first][good]
    b = raster.color[1][second][good]
    if a.size < 24:
        return .35
    dark = .5 * (a + b)
    diff = (a - b)[dark <= np.percentile(dark, 45)]
    return max(.35, float(1.4826 * np.median(np.abs(diff - np.median(diff))) / np.sqrt(2.)))


def texture(rgb, valid, noise):
    """Split local residuals into restrained luma and stronger chroma smoothing."""
    residual = cv2.GaussianBlur(rgb, (9, 9), 1.38)
    np.subtract(rgb, residual, out=residual)
    luma = residual @ LUMA
    edge = np.abs(luma) / (3.5 * noise)
    gentle = 1. / (1. + edge * edge)
    np.subtract(residual, luma[..., None], out=residual)
    red, green, blue = np.moveaxis(residual, -1, 0)
    colour_edge = np.maximum(np.abs(red), np.abs(green))
    np.maximum(colour_edge, np.abs(blue), out=colour_edge)
    colour_edge /= 8. * noise
    np.square(colour_edge, out=colour_edge)
    colour_edge += 1.
    support = cv2.erode(valid.astype(np.uint8), np.ones((9, 9), np.uint8))
    residual *= 2.72
    residual /= colour_edge[..., None]
    residual += (1.30 * luma)[..., None]
    residual *= (gentle * support)[..., None]
    return residual

def render(signal, valid, floor, white, noise, settings, *, palette=None):
    """Smooth toe, protected highlights and signal-dependent chroma restraint."""
    balance = np.array((1. + .17 * settings.warmth, 1., 1. - .17 * settings.warmth), np.float32)
    rgb = signal - floor
    rgb *= balance
    luma = rgb @ LUMA
    exposure = max(.01, .72 * white)
    lift = 5.6 * settings.contrast
    level = luma - (.38 * noise + .055 * exposure * settings.background)
    toe = max(1.15 * noise, exposure * .0025)
    # The toe has a finite derivative around the measured floor and rolls
    # smoothly into the middle tones, including when values lie below it.
    positive = .5 * (level + np.sqrt(level * level + toe * toe)) / exposure
    mixed = .79 * np.arcsinh(lift * positive) / np.arcsinh(lift)
    shoulder = .30 - .10 * settings.highlights
    knee = .945 - shoulder
    value = np.minimum(mixed, knee) - shoulder * np.expm1(-np.maximum(mixed - knee, 0.) / shoulder)
    # Estimate colour from the measured RGB differences. Dark neutral areas
    # and very bright cores receive less saturation than midtone signal.
    np.subtract(rgb, luma[..., None], out=rgb)
    signal_strength = np.maximum(luma, 0.)
    low = signal_strength / (signal_strength + 3.3 * noise + .014 * exposure)
    high = np.clip((value - .34) / .54, 0., 1.)
    high = 1. - .68 * high * high * (3. - 2. * high)
    gain = settings.saturation * low * high * value
    denom = np.maximum(signal_strength, 4.5 * noise + .019 * exposure)
    rgb *= (gain / denom)[..., None]
    if palette is not None:
        palettes.recolour(rgb, value, settings, *palette)
    red, green, blue = np.moveaxis(rgb, -1, 0)
    upper, lower = np.maximum(red, green), np.minimum(red, green)
    np.maximum(upper, blue, out=upper)
    np.minimum(lower, blue, out=lower)
    np.maximum(upper, 1e-6, out=upper)
    np.negative(lower, out=lower)
    np.maximum(lower, 1e-6, out=lower)
    scale = np.minimum(1., np.minimum(np.maximum(.96 - value, 0.) / upper, value / lower))
    rgb *= scale[..., None]
    rgb += value[..., None]
    rgb *= .967
    rgb += .033
    rgb *= 255
    rgb += .5
    np.clip(rgb, 0, 255, out=rgb)
    output = rgb.astype(np.uint8)
    output[~valid] = (13, 18, 26)
    return output

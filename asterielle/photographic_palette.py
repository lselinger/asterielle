# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Luminance-preserving artistic mappings of a recorded dual-band RGB image."""
from dataclasses import dataclass

import cv2
import numpy as np

from .stellar_finish import LUMA

VERSION = 'chroma-lp-mix-1'
PALETTES = ('natural', 'hoo', 'sho')
GREEN_WEIGHT = .60
MAX_RED_SUBTRACTION = .35


def eligibility(header):
    if header.get('ORIGSRC') not in ('ARCHIVED', 'ALPACA'):
        return 'unverified-source'
    if str(header.get('FILTER', '')).strip().upper() != 'LP':
        return 'requires-lp'
    return 'available'


def _hues(*colors):
    rgb = np.array(colors, np.float32)
    return rgb / (rgb @ LUMA)[:, None] - 1.


HOO = _hues((1., .24, .14), (.10, .80, 1.))
SHO = _hues((1., .56, .14), (.10, .82, .78), (.13, .43, 1.))


@dataclass(frozen=True)
class Mix:
    red_subtraction: float
    cool_gain: float
    noise: float
    diffuse_samples: int
    cool_samples: int
    status: str
    red_sky: float = 0.
    cool_sky: float = 0.
    planes: np.ndarray | None = None

    def recipe(self, palette, balance):
        return dict(version=VERSION, palette=palette, cool_emphasis=balance,
                    recorded_filter='LP', interpretation='artistic RGB proxies',
                    green_fraction=GREEN_WEIGHT, red_subtraction=self.red_subtraction,
                    cool_gain=self.cool_gain, noise_adu=self.noise,
                    diffuse_samples=self.diffuse_samples, cool_samples=self.cool_samples,
                    red_sky_adu=self.red_sky, cool_sky_adu=self.cool_sky,
                    status=self.status)


def _cool(rgb):
    return GREEN_WEIGHT * rgb[..., 1] + (1. - GREEN_WEIGHT) * rgb[..., 2]


def _residual(red, cool, subtraction):
    # Keep at least 65% of the measured positive cool channel. An RGB
    # overlap estimate cannot distinguish coincident red and cool emission.
    return cool - np.minimum(subtraction * red, MAX_RED_SUBTRACTION * np.maximum(cool, 0.))


def estimate(rgb, valid, noise, native_noise, frame_count):
    """Estimate a bounded display mix from supported diffuse RGB samples."""
    scale = max(.35, noise, .7 * native_noise)
    if frame_count < 2:
        return Mix(0., 1., scale, 0, 0, 'insufficient-colour')
    smoothed = cv2.GaussianBlur(cv2.medianBlur(rgb, 5), (5, 5), 1.1)
    inside = cv2.erode(valid.astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool)
    red, cool = smoothed[..., 0], _cool(smoothed)
    detail = (rgb - smoothed) @ LUMA
    diffuse = inside & (np.abs(detail) < 3.5 * scale)
    if not diffuse.any():
        return Mix(0., 1., scale, 0, 0, 'insufficient-colour')
    diffuse_luma = (smoothed @ LUMA)[diffuse]
    sky = diffuse_luma <= np.percentile(diffuse_luma, 40)
    red_sky = float(np.median(red[diffuse][sky]))
    cool_sky = float(np.median(cool[diffuse][sky]))
    red = np.maximum(red - red_sky, 0.)
    cool -= cool_sky
    reliable_red = diffuse & (red > 4. * scale)
    count = int(reliable_red.sum())
    k = 0.
    if count >= 48:
        ratio = np.percentile(cool[reliable_red] / red[reliable_red], 30)
        k = float(np.clip(.64 * ratio, 0., .30))
    residual = _residual(np.maximum(red, 0.), cool, k)
    reliable_cool = diffuse & (residual > 2.8 * scale)
    cool_count = int(reliable_cool.sum())
    # Without enough coherent cool-channel evidence, keep augmentation
    # conservative. A near-black residual must not become a cyan detection.
    gain = 1.
    if count >= 48 and cool_count >= 48:
        high_red = np.percentile(red[reliable_red], 78)
        high_cool = np.percentile(residual[reliable_cool], 78)
        gain = float(np.clip(.75 * high_red / high_cool, .80, 2.35))
    enough = max(48, inside.size // 1600)
    status = ('insufficient-colour' if max(count, cool_count) < enough else
              'limited-cool' if cool_count < enough else 'artistic')
    planes = None
    if status != 'insufficient-colour':
        red = np.maximum(red - 1.4 * scale, 0.)
        cool_floor = 2.8 if status == 'limited-cool' else 1.65
        cool = np.maximum(residual - cool_floor * scale, 0.)
        planes = np.stack((red, cool), axis=-1)
        planes[~inside] = 0.
    return Mix(k, gain, scale, count, cool_count, status, red_sky, cool_sky, planes)


def _sample(planes, top, stripe_shape, shape):
    if planes.shape[:2] == shape:
        return planes[top:top + stripe_shape[0]]
    height, width = stripe_shape
    sy, sx = planes.shape[0] / shape[0], planes.shape[1] / shape[1]
    grid = np.array(((sx, 0., .5 * sx - .5),
                     (0., sy, (top + .5) * sy - .5)), np.float32)
    return cv2.warpAffine(planes, grid, (width, height),
                          flags=cv2.WARP_INVERSE_MAP | cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_REPLICATE)


def recolour(chroma, luminance, settings, mix, top, shape):
    """Blend a bounded hue into the rendered chroma, leaving lightness fixed."""
    if mix.planes is None or not settings.saturation:
        return
    red, cool = np.moveaxis(_sample(mix.planes, top, luminance.shape, shape), -1, 0)
    blend = np.clip((np.maximum(red, cool) / mix.noise - 1.2) / 5., 0., 1.)
    cool = cool * mix.cool_gain * 2.**settings.palette_balance
    fraction = cool / np.maximum(red + cool, .01)

    # Colour is supported by the cached, smoothed evidence. Retain Natural
    # chroma in weak areas and at bright peaks, including bright star cores.
    blend *= 1. - np.clip((luminance - .31) / .39, 0., 1.)
    blend *= .94 * np.clip((luminance - .024) / .10, 0., 1.)
    strength = luminance * min(settings.saturation, 1.4) * blend
    if settings.palette == 'hoo':
        cyan = np.clip(1.30 * fraction, 0., 1.)
        hue = HOO[0] + cyan[..., None] * (HOO[1] - HOO[0])
    else:
        middle = np.clip(fraction * 2.45, 0., 1.)
        blue = np.clip((fraction - .42) / .58, 0., 1.)
        hue = SHO[0] + middle[..., None] * (SHO[1] - SHO[0])
        hue += blue[..., None] * (SHO[2] - SHO[1])
    chroma *= (1. - blend)[..., None]
    chroma += hue * strength[..., None]

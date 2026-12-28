# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Presentation only, with a common native-pixel treatment for review and export."""
from dataclasses import dataclass, fields
from math import ceil, sqrt

import cv2
import numpy as np

from .recorded_stack import common_display_region
from . import stellar_finish as stellar
from . import photographic_enhancement as enhancement
from . import photographic_palette as palettes

VERSION = 'photon-finish-3'
CLASSIC_VERSION = 'photon-finish-2'
MAX_PIXELS = 8_500_000  # The released full-resolution S30 Pro RGB stack.
MAX_BYTES = 170 * 1024 * 1024
PREVIEW_EDGE = 1024
STRIPE = 128
LUMA = stellar.LUMA
BANDS = {
    'background': (-1., 1.), 'contrast': (.55, 1.6), 'warmth': (-1., 1.),
    'saturation': (0., 1.65), 'highlights': (0., 1.), 'denoise': (0., .35), 'stars': (0., 1.), 'gradient': (0., 1.), 'palette_balance': (-1., 1.),
}


@dataclass(frozen=True)
class Settings:
    background: float = 0.
    contrast: float = 1.
    warmth: float = 0.
    saturation: float = 1.05
    highlights: float = .2
    denoise: float = .2
    stars: float = 1.
    clean_edges: bool = True
    look: str = 'adaptive'
    gradient: float = .72
    palette: str = 'natural'
    palette_balance: float = 0.

    @classmethod
    def parse(cls, value):
        if not isinstance(value, dict) or set(value) - {f.name for f in fields(cls)}:
            raise ValueError('Unknown finishing settings.')
        for name, item in value.items():
            if name == 'clean_edges':
                if type(item) is not bool:
                    raise ValueError('Choose a supported edge presentation.')
            elif name == 'look':
                if item not in ('adaptive', 'classic'):
                    raise ValueError('Choose a supported photographic finish.')
            elif name == 'palette':
                if item not in palettes.PALETTES:
                    raise ValueError('Choose a supported photographic palette.')
            else:
                low, high = BANDS[name]
                if type(item) not in (int, float) or not low <= item <= high:
                    raise ValueError('A finishing adjustment is out of range.')
        settings = cls(**value)
        if settings.look == 'classic' and settings.palette != 'natural':
            raise ValueError('Artistic palettes require Automatic finishing.')
        return settings


def version(settings):
    return VERSION if settings.look == 'adaptive' else CLASSIC_VERSION


def stellar_strength(settings):
    return round((1-settings.stars)*stellar.MAX_REDUCTION, 6)


def sky_levels(rgb, valid):
    h, w = valid.shape
    levels, noise = [], []
    for ys in np.array_split(np.arange(h), 8):
        for xs in np.array_split(np.arange(w), 6):
            data = rgb[ys[0]:ys[-1]+1, xs[0]:xs[-1]+1]
            good = valid[ys[0]:ys[-1]+1, xs[0]:xs[-1]+1]
            if good.mean() < .90 or good.sum() < 20:
                continue
            levels.append(np.percentile(data[good], 16, axis=0))
            luminance = data @ LUMA
            pairs = good[:, 1:] & good[:, :-1]
            difference = np.diff(luminance, axis=1)[pairs]
            noise.append(1.4826*np.median(np.abs(difference-np.median(difference)))/sqrt(2)
                         if len(difference) else 0.)
    if not levels:
        raise ValueError('This stack has insufficient supported area for finishing.')
    tiles = np.asarray(levels)
    dark = np.argsort(tiles@LUMA, kind='stable')[:max(5, len(tiles)//4)]
    floor = np.median(tiles[dark], axis=0).astype(np.float32)
    noise = max(.35, float(np.median(np.asarray(noise)[dark])))
    white = max(10., float(np.percentile((rgb[valid]-floor) @ LUMA, 99.78)))
    return floor, white, noise


def render(rgb, valid, component, detail, floor, white, noise, settings):
    # Original stellar contribution bypasses subtraction exactly.
    signal = rgb
    if settings.stars != 1:
        signal = signal - stellar_strength(settings)*component
    if settings.denoise:
        signal = signal - settings.denoise*detail
    signal = (signal-floor)/white + (.9*noise/white - .058*settings.background)
    signal *= np.array([1.+.17*settings.warmth, 1., 1.-.17*settings.warmth],np.float32)
    positive = np.maximum(signal, 0.)
    span = np.maximum(positive @ LUMA, 1e-8)
    lift = 7.2 * settings.contrast
    mixed = .80 * np.arcsinh(lift*span) / np.arcsinh(lift)
    shoulder = .25 - .13*settings.highlights
    knee = .96 - .09*settings.highlights - shoulder
    value = np.where(mixed<=knee, mixed, knee - shoulder*np.expm1(-(mixed-knee)/shoulder))
    saturation = settings.saturation*np.clip(span/(.035+span), .36, 1.)
    chroma = value[...,None]*(positive/span[...,None]-1.)*saturation[...,None]
    upper = np.maximum(1e-6, np.max(chroma,axis=2))
    lower = np.maximum(1e-6, -np.min(chroma,axis=2))
    scale = np.minimum(1., np.minimum(np.maximum(.955-value,0)/upper,value/lower))
    rgb8 = np.uint8(np.clip((.038 + .962*(value[...,None]+chroma*scale[...,None]))*255+.5,0,255))
    rgb8[~valid] = (13,18,26)
    return rgb8


class Raster:
    """A validated view of a bounded Asterielle RGB FITS and geometric support."""
    def __init__(self, hdus, check=lambda: None):
        header = hdus[0].header
        self.count = header.get('NCOMBINE')
        self.palette_availability = palettes.eligibility(header)
        shape = hdus[0].shape
        if (len(shape) != 3 or shape[0] != 3 or min(shape[1:]) < 64 or max(shape[1:]) > 4096
                or shape[1]*shape[2] > MAX_PIXELS or header.get('BITPIX') != -32
                or header.get('BSCALE',1) != 1 or header.get('BZERO',0) != 0 or header.get('CTYPE3') != 'RGB'
                or type(self.count) is not int or not 1 <= self.count <= 1_000_000):
            raise ValueError('Finishing requires a supported Asterielle RGB integration.')
        self.color = hdus[0].data
        self.shape = self.color.shape[1:]
        masks = {}
        for key in ('COVERAGE','REJECTED'):
            found = [h for h in hdus[1:] if h.name.upper() == key]
            if len(found)>1 or (key=='COVERAGE' and not found):
                raise ValueError('The stack support map is missing or ambiguous.')
            if found:
                mask = found[0]
                bits = mask.header.get('BITPIX')
                zero = mask.header.get('BZERO', 0)
                # Early retained stacks used the FITS unsigned 16-bit convention.
                # Photon opens unscaled HDUs. Decode only this exact convention.
                unsigned = key == 'COVERAGE' and bits == 16 and zero == 32768
                if (getattr(mask,'shape',None) != self.shape or bits not in (8,16,32)
                        or mask.header.get('BSCALE',1) != 1 or (zero != 0 and not unsigned)
                        or 'BLANK' in mask.header):
                    raise ValueError('The stack support map is unsupported.')
                values = mask.data
                if unsigned and values.dtype.kind == 'i':
                    values = np.add(values, 32768, dtype=np.int32)
                if np.min(values) < 0 or np.max(values) > self.count:
                    raise ValueError('The stack support map contains invalid counts.')
                masks[key] = values
        votes = masks['COVERAGE']
        geo = votes
        if 'REJECTED' in masks:
            geo = np.add(votes,masks['REJECTED'],dtype=np.int32)
            if geo.max()>self.count:
                raise ValueError('The stack contribution counts are inconsistent.')
        self.valid = (geo >= ceil(.95*self.count)) & (votes > 0)
        for plane in self.color:
            self.valid &= np.isfinite(plane)
        check()
        rect = common_display_region(self.valid.astype(np.uint8),1)
        h,w=self.shape
        self.full = (0,0,w,h)
        proposed=(rect[1].start or 0,rect[0].start or 0,rect[1].stop or w,rect[0].stop or h)
        # The production crop helper may return a full-frame fallback.
        # Keep the presentation mask when an entirely supported crop is unavailable.
        self.cropped = proposed if self.valid[rect].all() else self.full

    def samples(self, box, noise, check, *, adaptive=False, measure_only=False):
        x0,y0,x1,y1 = box
        for start in range(y0,y1,STRIPE):
            check()
            end=min(y1,start+STRIPE)
            top=max(0,start-4)
            bottom=min(self.shape[0],end+4)
            left=max(0,x0-4)
            right=min(self.shape[1],x1+4)
            data=np.moveaxis(np.asarray(self.color[:,top:bottom,left:right],np.float32),0,-1).copy()
            mask=self.valid[top:bottom,left:right]
            data[~mask]=0.
            window=(slice(start-top,end-top),slice(x0-left,x1-left))
            signal=data[window]
            valid=mask[window]
            if measure_only:
                yield start-y0,end-y0,signal,valid,None
                continue
            if adaptive:
                yield start-y0,end-y0,signal,valid,enhancement.texture(data,mask,noise)[window]
                continue
            delta=data-cv2.GaussianBlur(data,(0,0),.75)
            res=np.max(np.abs(delta),axis=2)
            confidence=np.exp(-.5*(res/(2.8*noise))**2).astype(np.float32)
            local=cv2.erode(mask.astype(np.uint8),np.ones((5,5),np.uint8)).astype(bool)
            attenuate=(delta*(confidence*local)[...,None])[window]
            yield start-y0,end-y0,signal,valid,attenuate


@dataclass(frozen=True)
class PreparedStars:
    model: stellar.Model
    preview: np.ndarray


@dataclass
class Prepared:
    box: tuple
    floor: np.ndarray
    white: float
    noise: float
    rgb: np.ndarray
    valid: np.ndarray
    detail: np.ndarray
    stars: PreparedStars | None = None
    tilt: enhancement.SkyTilt | None = None
    corrected_floor: np.ndarray | None = None
    corrected_white: float | None = None
    native_noise: float | None = None
    palette_availability: str = 'requires-lp'
    palette_exposures: int = 0
    palette_mix: palettes.Mix | None = None


def reduced_stripes(raster, box, noise, check, **sampling):
    x0, y0, x1, y1 = box
    width, height = x1-x0, y1-y0
    # A power-of-two block divides the native stripes. Only the last bin
    # can differ in size from uniform downsampling.
    factor = 1 << (ceil(max(width, height)/PREVIEW_EDGE)-1).bit_length()
    for top, _, pixels, valid, detail in raster.samples(box, noise, check, **sampling):
        size = (max(1, round(width/factor)), max(1, round(pixels.shape[0]/factor)))
        support = cv2.resize(valid.astype(np.float32), size, interpolation=cv2.INTER_AREA)
        yield top, pixels, valid, detail, size, support


def area_average(plane, valid, size, support):
    average = cv2.resize(plane*valid[..., None], size, interpolation=cv2.INTER_AREA)
    np.divide(average, support[..., None], out=average, where=support[..., None] > 0)
    return average


def reduced(raster, box, noise, check, *, measured=None, **sampling):
    rgb, detail, masks = [], [], []
    for _, pixels, valid, texture, size, support in reduced_stripes(raster, box, noise, check, **sampling):
        if measured is None:
            rgb.append(area_average(pixels, valid, size, support))
            masks.append(support >= .995)
        if texture is not None:
            detail.append(area_average(texture, valid, size, support))
    image, valid = measured if measured is not None else (np.concatenate(rgb), np.concatenate(masks))
    return image, np.concatenate(detail) if detail else None, valid


def prepare(raster, clean_edges, check=lambda: None, *, adaptive=True):
    box = raster.cropped if clean_edges else raster.full
    rgb, _, valid = reduced(raster, box, 2., check, measure_only=True)
    floor, white, noise = sky_levels(rgb, valid)
    if not adaptive:
        _, detail, _ = reduced(raster, box, noise, check, measured=(rgb, valid))
        return Prepared(box, floor, white, noise, rgb, valid, detail)

    check()
    tilt = enhancement.sky_tilt(rgb, valid, noise, white)
    corrected_floor, corrected_white = floor, white
    if tilt.reason == 'bounded-tilt':
        corrected = rgb - tilt.offset(0, rgb.shape[:2], rgb.shape[:2])
        corrected_floor, corrected_white, _ = sky_levels(corrected, valid)
    sensor_noise = enhancement.native_noise(raster, box)
    _, detail, _ = reduced(raster, box, sensor_noise, check, measured=(rgb, valid), adaptive=True)
    return Prepared(box, floor, white, noise, rgb, valid, detail, tilt=tilt,
                    corrected_floor=corrected_floor, corrected_white=corrected_white,
                    native_noise=sensor_noise, palette_availability=raster.palette_availability,
                    palette_exposures=raster.count)

def prepare_stars(raster, prepared, check=lambda: None):
    x0, y0, x1, y1 = prepared.box
    model = stellar.fit(raster.color[:, y0:y1, x0:x1], raster.valid[y0:y1, x0:x1], STRIPE, check)
    reduced = []
    for top, pixels, valid, _, size, support in reduced_stripes(raster, prepared.box, prepared.noise, check, measure_only=True):
        component = stellar.component(pixels, valid, model.stripes[top//STRIPE], top)
        reduced.append(area_average(component, valid, size, support))
    return PreparedStars(model, np.concatenate(reduced))


def prepare_palette(prepared, check=lambda: None):
    if prepared.palette_availability != 'available':
        raise ValueError('Artistic palettes need a saved integration with recorded LP filter provenance.')
    check()
    rgb, floor = prepared.rgb, prepared.floor
    if prepared.tilt.reason == 'bounded-tilt':
        amount = Settings.gradient
        rgb = rgb - amount * prepared.tilt.offset(0, rgb.shape[:2], rgb.shape[:2])
        floor = floor + amount * (prepared.corrected_floor - floor)
    mix = palettes.estimate(rgb - floor, prepared.valid, prepared.noise,
                            prepared.native_noise, prepared.palette_exposures)
    check()
    prepared.palette_mix = mix


def apply_finish(prepared, rgb, valid, component, detail, settings, top, shape):
    if prepared.tilt is None:
        return render(rgb, valid, component, detail, prepared.floor, prepared.white,
                      prepared.noise, settings)
    signal = rgb
    if settings.stars != 1.:
        signal = signal - stellar_strength(settings) * component
    if settings.denoise:
        signal = signal - settings.denoise * detail
    amount = settings.gradient
    floor, white = prepared.floor, prepared.white
    if amount and prepared.tilt.reason == 'bounded-tilt':
        signal = signal - amount * prepared.tilt.offset(top, rgb.shape[:2], shape)
        floor = floor + amount * (prepared.corrected_floor - floor)
        white = white + amount * (prepared.corrected_white - white)
    if settings.palette != 'natural':
        if prepared.palette_mix is None:
            raise ValueError('The artistic palette source has not been prepared.')
        return enhancement.render(signal, valid, floor, white, prepared.noise, settings,
                                  palette=(prepared.palette_mix, top, shape))
    return enhancement.render(signal, valid, floor, white, prepared.noise, settings)


def preview(prepared, settings):
    component = prepared.stars.preview if settings.stars != 1. else None
    return apply_finish(prepared, prepared.rgb, prepared.valid, component, prepared.detail,
                        settings, 0, prepared.rgb.shape[:2])


def export(raster, prepared, settings, check=lambda: None):
    x0,y0,x1,y1 = prepared.box
    shape = y1-y0, x1-x0
    output = np.empty((*shape, 3), np.uint8)
    adaptive = prepared.tilt is not None
    noise = prepared.native_noise if adaptive else prepared.noise
    for top, bottom, pixels, valid, detail in raster.samples(
            prepared.box, noise, check, adaptive=adaptive, measure_only=not settings.denoise):
        component = (stellar.component(pixels, valid, prepared.stars.model.stripes[top//STRIPE], top)
                     if settings.stars != 1. else None)
        output[top:bottom] = apply_finish(prepared, pixels, valid, component, detail,
                                          settings, top, shape)
    return output

def enhancement_recipe(prepared, settings):
    if prepared.tilt is None:
        return None
    return {
        'sky_tilt': prepared.tilt.reason,
        'tilt_adu_xy': prepared.tilt.slopes.tolist(),
        'floor_adu': prepared.floor.tolist(),
        'corrected_floor_adu': prepared.corrected_floor.tolist(),
        'white_adu': prepared.white,
        'corrected_white_adu': prepared.corrected_white,
        'display_noise_adu': prepared.noise,
        'native_green_noise_adu': prepared.native_noise,
        'denoise': 'bounded-local-luminance-and-chroma',
        'applied_gradient': settings.gradient if prepared.tilt.reason == 'bounded-tilt' else 0.,
    }


def jpeg(rgb, comment=None):
    ok,data=cv2.imencode('.jpg',cv2.cvtColor(rgb,cv2.COLOR_RGB2BGR),[cv2.IMWRITE_JPEG_QUALITY,95])
    if not ok:
        raise ValueError('Could not encode the photographic result.')
    image=data.tobytes()
    if comment is None:
        return image
    note=comment.encode('ascii')
    if not 0 < len(note) <= 2048:
        raise ValueError('Invalid finishing export metadata.')
    return image[:2]+b'\xff\xfe'+(2+len(note)).to_bytes(2,'big')+note+image[2:]

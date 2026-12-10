# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Deterministic terrain and sky for Holodeck's virtual camera."""
from functools import lru_cache
import json
from math import atan, degrees, hypot, radians, tan
from pathlib import Path

# Width, height and manufacturer-published field angle. Where ZWO reports
# one angle, the virtual projection treats it as the diagonal.
OPTICS = {
    's30': ((1080,1920,2.46),(1920,1080,23.2)),
    's30-plus': ((1440,2560,3.),(1440,2560,43.5)),
    's30-pro': ((2160,3840,4.6),(2160,3840,63.)),
    's50': ((1080,1920,2*degrees(atan(hypot(tan(radians(.73)/2),tan(radians(1.29)/2))))),),
    's50-pro': ((2160,3840,2.8),(2160,3840,63.)),
}


def _crest(azimuth, bearing, width, np):
    distance = (azimuth - bearing + 180) % 360 - 180
    return np.exp(-.5 * (distance / width)**2)


def _ridges(azimuth, site, np):
    """Angular silhouettes of distant terrain, near land, and fixed landmarks."""
    wave = lambda rate, phase=0: np.sin(np.deg2rad(azimuth * rate + phase))
    if site == 'coastal':
        distant = .4 + _crest(azimuth, 235, 27, np) * (4.1 + wave(9) + .3 * wave(29))
        near = -3.4 + _crest(azimuth, 291, 22, np) * (11. + 1.8 * wave(12) + .6 * wave(33))
        return distant, near, near - 1.2
    if site == 'desert':
        distant = 2.1 + _crest(azimuth, 82, 43, np) * (7. + 2.3 * wave(7) + .6 * wave(36))
        distant += _crest(azimuth, 285, 24, np) * (8.4 + 2.4 * wave(5, 20))
        near = -.6 + _crest(azimuth, 195, 35, np) * (8.5 + 2.1 * wave(8) + .7 * wave(25))
        return distant, near, near + 1.9 * _crest(azimuth, 154, .9, np)
    distant = .45 + .28 * wave(6) + .20 * wave(19)
    near = .9 + .75 * wave(4, 90) + .30 * wave(11)
    groves = .85 * _crest(azimuth, 55, 27, np) + .92 * _crest(azimuth, 305, 30, np)
    groves += .55 * _crest(azimuth, 165, 13, np)
    treetops = near + groves * (9. + 1.8 * wave(17) + 1.6 * wave(63) + .65 * wave(121))
    return distant, near, treetops


@lru_cache(maxsize=3)
def terrain_asset(site):
    """The prepared atlas stores rows from +24 to −31 degrees altitude."""
    import cv2
    import numpy as np

    directory = Path(__file__).resolve().parent.parent / 'data' / 'holodeck'
    try:
        elevations = np.asarray(json.loads((directory / f'{site}-horizon.json').read_text()), dtype=np.float32)
    except FileNotFoundError:
        return None
    matte = directory / f'{site}.png'
    raster = cv2.imread(str(matte if matte.is_file() else directory / f'{site}.jpg'), cv2.IMREAD_UNCHANGED)
    if (raster is None or raster.ndim != 3 or raster.shape[2] not in (3, 4)
            or elevations.ndim != 1 or raster.shape[1] != len(elevations)):
        raise ValueError(f'Invalid Holodeck terrain asset for {site}.')
    conversion = cv2.COLOR_BGRA2RGBA if raster.shape[2] == 4 else cv2.COLOR_BGR2RGB
    return cv2.cvtColor(raster, conversion), elevations


def _column(azimuth, width):
    return ((azimuth + 180) % 360) * (width / 360)


def _asset_horizon(azimuth, elevations, np):
    column = _column(azimuth,len(elevations))
    left = np.floor(column).astype(np.int32)
    fraction = column-left
    return elevations[left]*(1-fraction)+elevations[(left+1)%len(elevations)]*fraction


def terrain_shape(azimuth, np, site='prairie'):
    asset = terrain_asset(site)
    if asset is not None:
        return _asset_horizon(azimuth,asset[1],np)
    return np.maximum.reduce(_ridges(azimuth, site, np))


def horizon(azimuth, site='prairie'):
    """Use the exact same skyline for camera occlusion and target visibility."""
    import numpy as np

    return float(terrain_shape(azimuth % 360, np, site))


@lru_cache(maxsize=1)
def star_texture():
    import numpy as np

    return np.random.default_rng(981).random((1800,3600),dtype=np.float32)


def scenery(optics, azimuth, altitude, *, defocus, sky_brightness, clouds, seconds, filter_name, site, roll=0.):
    """Ray-project a stationary panoramic scene through the selected camera."""
    import cv2
    import numpy as np

    native_width, native_height, fov = optics
    scale = 480 / max(native_width, native_height)
    width, height = round(native_width*scale), round(native_height*scale)
    diagonal = np.hypot(width,height)
    horizontal = tan(radians(fov)/2) * np.linspace(-width/diagonal,width/diagonal,width)[None,:]
    vertical = tan(radians(fov)/2) * np.linspace(height/diagonal,-height/diagonal,height)[:,None]
    twist = radians(roll)
    horizontal, vertical = (horizontal*np.cos(twist)-vertical*np.sin(twist),
                            vertical*np.cos(twist)+horizontal*np.sin(twist))
    pitch = radians(altitude)
    forward, up = np.cos(pitch)-vertical*np.sin(pitch), np.sin(pitch)+vertical*np.cos(pitch)
    az = (azimuth+np.degrees(np.arctan2(horizontal,forward)))%360
    alt = np.degrees(np.arctan2(up,np.hypot(horizontal,forward)))

    rgb = landscape(az, alt, site, sky_brightness, clouds)
    if filter_name=='Dark':
        rgb = np.full_like(rgb, 3.)
    elif filter_name=='LP':
        rgb *= np.array((.71,.61,.85))
    rgb *= min(2.2, max(.35, (seconds/.2)**.26))
    rgb = cv2.GaussianBlur(rgb.astype(np.float32),(0,0),.50+defocus)
    return np.rint(np.clip(rgb*255,0,65535)).astype(np.uint16)


# All detail is sampled in horizontal coordinates, so it stays fixed while the
# view moves or the camera changes. Colors are RGB in display-intensity units.
PALETTES = {
    'prairie': ((92,115,116), (137,119,64), (24,58,41)),
    'coastal': ((98,125,143), (95,103,76), (53,68,67)),
    'desert': ((124,120,142), (172,117,75), (128,77,53)),
}


def landscape(az, alt, site, daylight, clouds):
    import numpy as np

    def wave(a, b=0, offset=0):
        return np.sin(np.deg2rad(a*az+b*alt+offset))

    distance = np.maximum(alt, 0)
    haze = np.exp(-distance/11)
    horizon_tint = np.array((225,218,202))
    zenith_tint = np.array((37,92,160))
    sky = zenith_tint + haze[...,None]*(horizon_tint-zenith_tint)
    vapour = .48*wave(7, 19, 90) + .28*wave(17, 38) + .14*wave(23, 72, 35) + .10*wave(53, 99)
    cover = np.clip((vapour-(.57-clouds*.007))*2.8,0,.83)
    cover *= np.clip((alt-1)/9, 0, 1) * min(1.,clouds/65)
    sky = sky*(1-cover[...,None]) + cover[...,None]*np.array((235,232,224))
    marks = star_texture()
    noise = marks[(np.clip(alt,-90,89.9)*10+900).astype(int),(az*10).astype(int)%3600]
    light = .14+.86*daylight
    sky *= light
    sky += ((noise > .9988)*max(0.,1-2.8*daylight)*(1-cover)*120)[...,None]

    asset = terrain_asset(site)
    if asset is not None:
        import cv2

        texture, elevations = asset
        u = _column(az,len(elevations)).astype(np.float32)
        v = ((24-alt)*(texture.shape[0]-1)/55).astype(np.float32)
        np.clip(v,0,texture.shape[0]-1,out=v)
        ground = cv2.remap(texture,u,v,cv2.INTER_LINEAR,borderMode=cv2.BORDER_WRAP)
        if ground.shape[2] == 4:
            # The skyline is derived from this matte’s half-opacity contour.
            # Keep fractional coverage and gaps in trees visible during steering.
            return ground[..., :3] * light + sky * (1 - ground[..., 3:4] / 255)
        skyline = _asset_horizon(az, elevations, np)
        return np.where((alt <= skyline)[..., None], ground * light, sky)

    far, near, top = _ridges(az,site,np)
    distance_shade = .94+.12*wave(11,3)+.07*wave(25,48)
    far_color, near_color, feature_color = map(np.array, PALETTES[site])
    result = np.where((alt <= far)[...,None], far_color*distance_shade[...,None]*light, sky)
    depth = np.maximum(near-alt,0)
    grain = .52 + .28*wave(32,19) + .10*wave(113,191) + .10*(noise-.5)
    ground_shade = .75+.17*np.tanh(depth/8)+.26*grain
    if site=='coastal':
        # Water covers the open bearings; pale surf and exposed rock follow the headland.
        ripples = .13*wave(9,190) + .08*wave(16,390) + .11*wave(5,63)
        sea = np.array((47,107,135))*(1+ripples[...,None])
        surf = np.exp(-((alt-near+.65)/.24)**2)*np.clip((near+2)/5,0,1)
        rock = near_color*ground_shade[...,None]+surf[...,None]*np.array((104,106,102))
        result = np.where((alt < -.2)[...,None],sea*light,result)
        ground = rock
    elif site=='desert':
        strata = .11*wave(3,67) + .08*wave(16,135) + .05*wave(32,280)
        ground = near_color*(ground_shade+strata)[...,None]
    else:
        grass = .11*wave(19,31) + .11*wave(77,182) + .12*wave(173,409)
        track = _crest(az,112,1.1+depth*.22,np)*np.clip(depth/8,0,1)
        ground = near_color*(ground_shade+grass)[...,None]
        ground = ground*(1-track[...,None]) + np.array((129,106,76))*track[...,None]
    result = np.where((alt<=near)[...,None],ground*light,result)
    foliage = .78+.22*wave(59,32)+.12*wave(151,193)+.18*noise
    if site=='prairie':
        lower_canopy = near - 3.8
        tree = (alt<=top)&(alt>lower_canopy)&((top-near)>1)
    else:
        tree = (alt<=top)&(alt>near)
    return np.where(tree[...,None],feature_color*foliage[...,None]*light,result)

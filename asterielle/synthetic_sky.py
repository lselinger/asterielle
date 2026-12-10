# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Deterministic Gaussian-star camera fixture; never an astronomical observation."""
import math


def raster(index, camera=0, *, shape=None, angle=None, shift=None, noise=10, blur=1.25, strength=1., grid=(3, 4), seed=4217):
    from .stacking import libraries
    np, _ = libraries()
    if shape is None: shape = ((96,128),(90,160))[camera]
    height,width = shape
    rng = np.random.default_rng(seed)
    stars = []
    scatter = (3, 3) if grid == (3, 4) else (width/grid[1]*.38, height/grid[0]*.38)
    for y in np.linspace(15,height-16,grid[0]):
        for x in np.linspace(16,width-17,grid[1]):
            stars.append((x+rng.uniform(-scatter[0],scatter[0]), y+rng.uniform(-scatter[1],scatter[1]),rng.uniform(1200,4500)))
    theta = math.radians(angle if angle is not None else ((index-1)%7)*.3)
    rotation = np.array([[math.cos(theta),-math.sin(theta)],[math.sin(theta),math.cos(theta)]])
    offset = np.array(shift if shift is not None else [((index-1)%5)*.7, -((index-1)%4)*.6])
    yy,xx = np.mgrid[:height,:width]
    image = np.full(shape,900.,dtype=np.float64)
    for x,y,amplitude in stars:
        px,py = np.array([x,y]) @ rotation.T+offset
        image += strength*amplitude*np.exp(-((xx-px)**2+(yy-py)**2)/(2*blur**2))
    image += np.random.default_rng(7612+index+camera*1000).normal(0,noise,size=shape)
    return np.rint(np.clip(image,0,65535)).astype(np.uint16)


def training_nebula(image, target_id, shift, blur, strength):
    """Illustrative emissions for virtual targets only, on the synthetic CFA."""
    import cv2
    import numpy as np

    palette = {
        'NGC7023': (48, 105, 230),   # Iris reflection nebula
        'NGC2237': (215, 46, 93),    # Rosette emission nebula
        'NGC6543': (49, 183, 149),   # Cat's Eye planetary nebula
    }.get(target_id)
    if palette is None or strength <= 0:
        return image
    y, x = np.ogrid[:image.shape[0], :image.shape[1]]
    u = (x-image.shape[1]/2-shift[0])/image.shape[1]
    v = (y-image.shape[0]/2-shift[1])/image.shape[0]
    theta = np.arctan2(v,u)
    radius = np.hypot(u, v*1.08)
    petals = .71+.21*np.cos(4*theta+.6)+.08*np.cos(11*theta)
    if target_id=='NGC7023':
        plume = np.exp(-((radius-.046)/(.05+.044*petals))**2)*petals
        shadow = 1-.73*np.exp(-((v-u*.48-.024)/.019)**2)*np.clip(u*10,0,1)
        detail = plume*shadow + .18*np.exp(-radius/.22)
    else:
        chamber = .15 if target_id=='NGC2237' else .052
        shell = chamber*(1+.20*np.sin(3*theta+.8))
        detail = np.exp(-((radius-shell)/(.39*chamber))**2)*petals
        detail += .24*np.exp(-((radius-shell*1.65)/(.25*chamber))**2)
    detail *= .81+.19*np.sin(79*u + 24*v)*np.sin(54*v-14*u)
    detail = cv2.GaussianBlur(detail,(0,0),blur)
    cfa = np.empty_like(image, dtype=np.float32)
    red, green, blue = palette
    cfa[::2,::2] = cfa[1::2,1::2] = green
    cfa[::2,1::2], cfa[1::2,::2] = red, blue
    return np.rint(np.clip(image + detail*cfa*strength,0,65535)).astype(np.uint16)


def catalogue_raster(direction, *, offset=(0, 0), cloudy=False):
    """Render catalogue positions for the ordinary solver's S30 Pro geometry."""
    from .field_astrometry import catalogue_plane
    from .stacking import libraries

    np, _ = libraries()
    shape = (3840, 2160)
    frame = np.full(shape, 512, np.uint16)
    if cloudy:
        return frame
    _, positions = catalogue_plane(direction, shape)
    positions = positions + np.array([(shape[1]-1)/2, (shape[0]-1)/2]) + offset
    positions = positions[np.all((positions >= 18) & (positions < np.array(shape[::-1])-18), axis=1)]
    weights = np.random.default_rng(4217).uniform(1200, 6000, len(positions))
    yy, xx = np.mgrid[-6:7, -6:7]
    for (x, y), weight in zip(positions, weights):
        cx, cy = round(x), round(y)
        sample = weight * np.exp(-((xx+cx-x)**2+(yy+cy-y)**2)/5)
        frame[cy-6:cy+7, cx-6:cx+7] += np.rint(sample).astype(np.uint16)
    return frame


def focus_scan(samples, origin, maximum):
    """Select five legal initial positions, then extend only an edge minimum."""
    if not samples:
        if maximum < 4 or not 0 <= origin <= maximum:
            raise ValueError('The focuser does not provide a usable sampling range.')
        step=min(10, maximum//4)
        start=max(0,min(origin-2*step,maximum-4*step))
        return list(range(start,start+5*step,step))
    ordered=sorted(samples)
    best=min(ordered,key=lambda value:value[1])
    edge=min((ordered[0],ordered[-1]),key=lambda value:value[1])
    if edge[1]-best[1]>=.2 or len(ordered)>=11:
        return []
    at=edge[0]+(-10 if edge==ordered[0] else 10)
    if 0<=at<=maximum and abs(at-origin)<=80:
        return [at]
    return []


def solve_virtual_field(raw, seed):
    """Measure a synthetic exposure with the published Alpha catalogue fitter."""
    import numpy as np

    from .field_astrometry import NOMINAL_SCALE, catalogue_plane, image_points, measured_fit

    projection, references = catalogue_plane(seed, raw.shape)
    count, rms, fit, held_out = measured_fit(image_points(raw, 'GRBG'), references, raw.shape)
    ra, dec = projection.all_pix2world([fit[2]], 0)[0]
    return dict(state='verified', ra_degrees=float(ra) % 360, dec_degrees=float(dec),
                catalogue='HYG v4.1 · J2000', stars=count, rms_px=round(rms, 3),
                check_median_px=round(held_out, 3),
                scale_arcsec_px=round(float(np.sqrt(abs(np.linalg.det(fit[:2]))) * NOMINAL_SCALE), 4))

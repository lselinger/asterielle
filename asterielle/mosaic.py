# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Certified ideal-detector mosaic geometry in a shared FK5 J2000 TAN plane."""
from math import atan2, ceil, cos, degrees, hypot, radians, sin, tan

METHOD = 'transported-tan-inscribed-strips-v1'
MAX_PANELS = 100


def dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def basis(ra_hours, dec_degrees, pa_deg=0):
    a, d, t = radians(ra_hours*15), radians(dec_degrees), radians(pa_deg)
    centre = (cos(d)*cos(a), cos(d)*sin(a), sin(d))
    east = (-sin(a), cos(a), 0.)
    north = cross(centre, east)
    right = tuple(-cos(t)*e+sin(t)*n for e, n in zip(east, north))
    up = tuple(sin(t)*e+cos(t)*n for e, n in zip(east, north))
    return centre, right, up


def read_axes(axes):
    centre, _, up = axes
    x, y, z = centre
    ra = degrees(atan2(y,x)) % 360 / 15
    dec = degrees(atan2(z,hypot(x,y)))
    if abs(dec) >= 90 - 1e-9:
        raise ValueError('A panel falls at a celestial pole. Shift the region to define its angle.')
    ra %= 24
    _, west, north = basis(ra,dec)
    return dict(centre=dict(ra_hours=ra,dec_degrees=dec),
                pa_deg=(degrees(atan2(-dot(up,west),dot(up,north))) % 360) % 360)


def region(value):
    from .compositions import number
    if type(value) is not dict or set(value) != {'width_deg','height_deg','overlap'}:
        raise ValueError('Enter the region width, height and minimum overlap.')
    return dict(width_deg=number(value['width_deg'],.1,30),
                height_deg=number(value['height_deg'],.1,30),
                overlap=number(value['overlap'],0,.9000000000000001))


def ideal_grid(pointing, angle, dimensions, optics):
    """Certify all seams using half-plane inequalities, not sampled coverage."""
    region_values = region(dimensions)
    span = tuple(2*tan(radians(region_values[key])/2) for key in ('width_deg','height_deg'))
    if hypot(*span)/2 > tan(radians(15)):
        raise ValueError('Keep each region corner within 15° of the centre.')
    root = basis(**pointing, pa_deg=angle)
    step = radians(optics['arcsec_per_px']/3600)
    detector = (optics['width_px']*step/2,optics['height_px']*step/2)
    half = detector
    fraction = region_values['overlap']
    for _ in range(12):
        counts = [1+ceil(max(0,length-2*h)/(2*h*(1-fraction))) for length,h in zip(span,half)]
        nx, ny = counts
        if nx*ny > MAX_PANELS:
            raise ValueError(f'This region needs {nx*ny} panels. Use a smaller region or lower overlap (limit {MAX_PANELS}).')
        pitch = [(length-2*h)/(n-1) if n>1 else 0.
                 for length,h,n in zip(span,half,counts)]
        panels, ratio = [], 1.
        for row in range(ny):
            for col in range(nx):
                u,v = (col-(nx-1)/2)*pitch[0], ((ny-1)/2-row)*pitch[1]
                ray = tuple(c+u*r+v*t for c,r,t in zip(*root))
                length = hypot(*ray)
                p = tuple(q/length for q in ray)
                axis = cross(root[0],p)
                denominator = 1+dot(root[0],p)
                transported = []
                for direction in root[1:]:
                    first = cross(axis,direction)
                    second = cross(axis,first)
                    transported.append(tuple(a+b+c/denominator for a,b,c in zip(direction,first,second)))
                right,up = transported
                # Store the reconstructed panel axes via its exact RA/Dec/PA.
                panel = read_axes((p,right,up))
                p,right,up = basis(**panel['centre'],pa_deg=panel['pa_deg'])
                normals = [tuple(h*c+sign*d for c,d in zip(p,direction))
                           for h,direction in zip(detector,(right,up)) for sign in (-1,1)]
                for normal in (*normals,p):
                    reach = sum(h*abs(dot(normal,axis)) for h,axis in zip(half,root[1:]))
                    room = dot(normal,ray)
                    if room <= 0:
                        raise ValueError('A panel has no valid inner footprint. Adjust the region.')
                    if reach:
                        ratio = min(ratio,room/reach)
                panels.append(dict(panel, row=row+1, column=col+1, number=len(panels)+1))
        if ratio >= 1-2e-14:
            return dict(**region_values, method=METHOD, columns=nx, rows=ny, panels=panels,
                        overlap_axes=[1-p/(2*h) if n>1 else None for p,h,n in zip(pitch,half,counts)],
                        certified_inner_half=list(half), ideal_coverage='full')
        half = tuple(h*ratio*(1-1e-10) for h in half)
    raise ValueError('A gap-free ideal layout could not be verified. Try different dimensions or overlap.')

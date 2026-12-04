# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Measure and bound independent observing feedback before a mount/focus request."""
from math import isfinite


def recenter(commanded, measured, target, *, max_arcmin):
    """Apply one bounded rotation to the prior ICRS command.

    All three positions are ICRS degrees. The returned correction is a fresh
    sky direction, to be converted and admitted by the normal motion preflight.
    """
    import numpy as np

    if type(max_arcmin) not in (float, int) or not 0 < max_arcmin <= 120:
        raise ValueError('A bounded sky correction budget is required.')

    def direction(position):
        ra, dec = position
        if not 0 <= ra < 360 or not -90 <= dec <= 90:
            raise ValueError('An ICRS direction is required.')
        ra, dec = np.deg2rad((ra, dec))
        return np.array([np.cos(dec)*np.cos(ra), np.cos(dec)*np.sin(ra), np.sin(dec)])

    previous, actual, wanted = (direction(p) for p in (commanded, measured, target))
    axis = np.cross(actual, wanted)
    sine = float(np.linalg.norm(axis))
    cosine = float(np.clip(actual @ wanted, -1., 1.))
    offset = float(np.degrees(np.arctan2(sine, cosine))*60)
    if offset > max_arcmin:
        raise ValueError('The solved field is outside the correction budget.')
    if sine > 1e-12:
        axis /= sine
        previous = previous*cosine + np.cross(axis, previous)*sine + axis*(axis @ previous)*(1-cosine)
    x, y, z = previous
    return dict(ra_degrees=float(np.degrees(np.arctan2(y, x)) % 360),
                dec_degrees=float(np.degrees(np.arctan2(z, np.hypot(x, y)))),
                offset_arcmin=offset)


def stellar_focus(samples):
    """Propose a bounded focus position only when the observed minimum is bracketed.

    Inputs are focus encoder positions and measured median stellar FWHM. Each
    sample must have an independently qualified field and enough usable stars.
    A fresh exposure at the proposed position must still verify improvement.
    """
    import numpy as np

    if not 5 <= len(samples) <= 11:
        raise ValueError('Focus requires five to eleven independent stellar measurements.')
    samples = sorted(samples, key=lambda sample: sample[0])
    positions, widths = zip(*samples)
    if (any(type(p) is not int or p < 0 for p in positions)
            or len(set(positions)) != len(positions)
            or any(not isfinite(v) or not 0 < v <= 12 for v in widths)):
        raise ValueError('Invalid or duplicated stellar focus measurement.')
    index = int(np.argmin(widths))
    if index in (0, len(widths)-1):
        raise ValueError('The stellar focus minimum was not bracketed.')
    centre, radius = (positions[0]+positions[-1])/2, (positions[-1]-positions[0])/2
    axis = (np.array(positions)-centre)/radius
    a, b, c = np.polynomial.polynomial.polyfit(axis, widths, 2)[::-1]
    if a <= 0:
        raise ValueError('No convex stellar focus curve was measured.')
    vertex = -b/(2*a)
    fit = a*axis**2+b*axis+c
    rms = float(np.sqrt(np.mean((fit-widths)**2)))
    improvement = min(widths[0], widths[-1])-min(widths)
    if not axis[index-1] <= vertex <= axis[index+1] or improvement <= max(.15, 3*rms):
        raise ValueError('The stellar minimum is too uncertain for an automatic adjustment.')
    return dict(position=round(centre+radius*vertex), measured_best=positions[index],
                curve_rms_px=rms, measured_improvement_px=improvement)

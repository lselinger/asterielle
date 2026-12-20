# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline alignment and review of Wide Angle survey imagery."""
from hashlib import sha256
from json import dumps
from math import acos, cos, degrees, radians

import numpy as np

from .clear_horizon import _identity, _utc
from .horizon import finite
from .wide_angle_geometry import Lens, align_rays, local_to_pixel, pixel_to_local, platform_to_enu, rotation


def lens_model(value):
    if not isinstance(value, dict) or set(value) != set(Lens.__dataclass_fields__):
        raise ValueError('Supply a measured Brown–Conrady lens profile with dimensions and fitted radius.')
    if (any(type(value[k]) not in (float, int) for k in ('fx', 'fy', 'cx', 'cy', 'radius'))
            or not all(isinstance(value[k], list) and len(value[k]) == n
                       and all(type(x) in (int, float) for x in value[k])
                       for k, n in (('radial', 3), ('tangential', 2)))):
        raise ValueError('Lens coefficients must be finite numeric values.')
    return Lens(**value)


def pose(value, north_offset=0):
    if (not isinstance(value, list) or len(value) != 2
            or not finite(value[0], 0, 360) or not finite(value[1], 0, 80)):
        raise ValueError('Two valid mount encoder coordinates are required.')
    return ((value[0]+north_offset)%360, value[1], 0)


def calibration_id(value):
    def canonical(item):
        if type(item) is float and item.is_integer():
            return int(item)  # JavaScript reserializes 1.0, 1 and -0.0 as integral values.
        if isinstance(item, dict):
            return {key:canonical(value) for key,value in item.items()}
        if isinstance(item, (tuple, list)):
            return [canonical(value) for value in item]
        return item

    return sha256(dumps(canonical(value), separators=(',', ':'), sort_keys=True, allow_nan=False).encode()).hexdigest()


def align(lens, rows, source, uncertainty, measured, expires, instrument, north_offset, site, placement):
    if (source not in ('controlled', 'indoor', 'outdoor_reference')
            or not finite(uncertainty, .01, 15) or not _identity(instrument)
            or not finite(north_offset, -180, 180) or not _identity(site) or not _identity(placement)
            or _utc(expires) <= _utc(measured)
            or not isinstance(rows, list) or not 5 <= len(rows) <= 40):
        raise ValueError('Use three fitting points and two independent checks, a validity interval, and an angular error bound.')
    model = lens_model(lens)
    groups = {'fit':[], 'check':[]}
    marks = set()
    for row in rows:
        if not isinstance(row, list) or len(row) != 7:
            raise ValueError('Use x, y, encoder bearing, encoder elevation, true bearing, true elevation, fit or check.')
        x, y, encoder_a, encoder_e, bearing, altitude, kind = row
        if (type(kind) is not str or kind not in groups or not finite(x, 0, model.width-1)
                or not finite(y, 0, model.height-1) or not finite(bearing, 0, 360) or not finite(altitude, -90, 90)):
            raise ValueError('Invalid calibration tie point.')
        mark = tuple(row[:4])
        if mark in marks:
            raise ValueError('Use independent calibration points.')
        marks.add(mark)
        reference = platform_to_enu(bearing, altitude, 0)[:, 2]
        groups[kind].append((model.ray((x,y)), platform_to_enu(*pose([encoder_a,encoder_e], north_offset)).T @ reference))
    if len(groups['fit']) < 3 or len(groups['check']) < 2:
        raise ValueError('At least three fitting and two held-out reference points are required.')
    fitted = align_rays(*zip(*groups['fit']))

    def residual(pairs):
        return max(degrees(acos(float(np.clip((fitted @ a) @ b, -1, 1)))) for a, b in pairs)

    result = dict(lens=lens, rotation=fitted.tolist(), fit_residual=residual(groups['fit']),
                  check_residual=residual(groups['check']), reference_uncertainty=uncertainty,
                  source=source, instrument=instrument, measured_utc=measured, expires_utc=expires,
                  north_offset=north_offset, site=site, placement=placement, reference_digest=calibration_id(rows))
    result['id'] = calibration_id(result)
    return result


def calibration(value):
    fields = {'lens','rotation','fit_residual','check_residual','reference_uncertainty',
              'source','instrument','measured_utc','expires_utc','north_offset','id','site','placement','reference_digest'}
    from .captures import HASH

    if (not isinstance(value, dict) or set(value) != fields
            or not all(_identity(value[key]) for key in ('instrument','site','placement'))
            or not isinstance(value['reference_digest'], str) or not HASH.fullmatch(value['reference_digest'])
            or value['source'] not in ('controlled', 'indoor', 'outdoor_reference')
            or not all(finite(value[k], 0, 180) for k in ('fit_residual', 'check_residual'))
            or not finite(value['reference_uncertainty'], .01, 15)
            or not finite(value['north_offset'], -180, 180)
            or _utc(value['expires_utc']) <= _utc(value['measured_utc'])
            or calibration_id({k:v for k,v in value.items() if k != 'id'}) != value['id']):
        raise ValueError('Calibration identity or validity could not be verified.')
    return lens_model(value['lens']), rotation(value['rotation'])


def preview_region(model, encoder, pixels, overlap=None):
    from .survey import difference
    lens, matrix = calibration(model)
    mount = pose(encoder, model['north_offset'])
    if not isinstance(pixels, list) or len(pixels) != 2 or any(
            not isinstance(p, list) or len(p) != 2 or not all(finite(v, 0, 8192) for v in p) for p in pixels):
        raise ValueError('Select two pixels in the native raster.')
    directions = [pixel_to_local(lens, p, mount, matrix) for p in pixels]
    first, second = directions
    if any(bearing is None for bearing, _ in directions):
        raise ValueError('Bearing is undefined at zenith.')
    shift = difference(second[0], first[0])
    low, high = sorted((first[1], second[1]))
    if abs(shift) < .01 or low < 0 or high >= 90 or high-low < .01:
        raise ValueError('Choose an angular rectangle above the horizon and away from zenith.')
    start, span = (first[0] if shift > 0 else second[0]), abs(shift)
    # Convert a spherical angular estimate to a conservative axis margin at
    # the rectangle's highest edge. Near zenith it may leave no usable cell.
    angle = model['reference_uncertainty'] + max(model['fit_residual'], model['check_residual'])
    max_altitude = min(90, high+angle)
    margin = angle / max(1e-6, cos(radians(max_altitude)))
    points = [(start + span*i/16, low) for i in range(17)]
    points += [(start + span, low + (high-low)*i/16) for i in range(1,17)]
    points += [(start + span*(1-i/16), high) for i in range(1,17)]
    points += [(start, high - (high-low)*i/16) for i in range(1,17)]
    outline = [local_to_pixel(lens, a, e, mount, matrix) for a,e in points]
    shared = None
    if overlap is not None:
        other = pose(overlap, model['north_offset'])
        try:
            shared = [local_to_pixel(lens, a, e, other, matrix) for a,e in points]
        except ValueError:
            pass  # The selected rectangle is not fully contained in that view.
    return dict(azimuth=start, span=span, lower=low, upper=high, uncertainty=margin,
                usable=margin<=20 and 2*margin<min(span, high-low), outline=outline, overlap=shared)


def review(request):
    if not isinstance(request, dict):
        raise ValueError('Expected an optical review object.')
    fields = set(request) - {'action'}
    if request.get('action') == 'fit' and fields == {
            'lens','rows','source','uncertainty','measured','expires','instrument','north_offset','site','placement'}:
        return align(**{k:request[k] for k in fields})
    if request.get('action') == 'validate' and fields == {'model'}:
        calibration(request['model'])
        return request['model']
    if request.get('action') == 'preview' and fields == {'model','encoder','pixels','overlap'}:
        return preview_region(**{k:request[k] for k in fields})
    raise ValueError('Choose a supported optical review action.')

def validate_evidence(record):
    from .captures import ID

    evidence = record['evidence']
    if not isinstance(evidence, dict) or set(evidence) != {'calibration','frames'}:
        raise ValueError('Identify the surveyed frames and optical calibration.')
    model, frames = evidence['calibration'], evidence['frames']
    calibration(model)
    if (record['source'] != 'observer' or model['source'] != 'outdoor_reference'
            or model['site'] != record['site_id'] or model['placement'] != record['instrument']
            or _utc(record['measured_utc']) < _utc(model['measured_utc'])
            or _utc(record['expires_utc']) > _utc(model['expires_utc'])
            or not isinstance(frames, list) or not 1 <= len(frames) <= 32
            or any(not isinstance(frame, str) or not ID.fullmatch(frame) for frame in frames)
            or len(set(frames)) != len(frames)):
        raise ValueError('Only outdoor-reference alignment within its validity dates can support projected survey measurements.')

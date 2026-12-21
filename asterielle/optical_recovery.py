# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Numbers and geometry for an optically measured, supervised recovery."""
from .alpaca import AlpacaError
from .pointing_parameters import outdoor_geometry, reported_separation_degrees, safe_catalogue_geometry, validate_coordinates


SYNC_READBACK_TOLERANCE_DEGREES = .25


def distinguishable_sync(pose, coordinates):
    """Require the old pointing to be outside twice the verification tolerance."""
    error = reported_separation_degrees(pose, coordinates)
    return error, error >= 2 * SYNC_READBACK_TOLERANCE_DEGREES


def target_direction(target):
    return tuple(target.get(key) for key in ('id', 'frame', 'ra_hours', 'dec_degrees'))


def review_sync(solution, target, site, now, altitude):
    from astropy.coordinates import SkyCoord
    from astropy import units as u

    selection = validate_coordinates(dict(frame=1, ra_hours=solution['ra_degrees'] / 15,
                                          dec_degrees=solution['dec_degrees']))
    measured = dict(selection, frame='ICRS')
    measured_sky = SkyCoord(measured['ra_hours'] * u.hourangle, measured['dec_degrees'] * u.deg)
    desired_sky = SkyCoord(target['ra_hours'] * u.hourangle, target['dec_degrees'] * u.deg,
                           frame='icrs' if target['frame'] == 'ICRS' else 'fk5')
    if not 1 / 3 < measured_sky.separation(desired_sky).deg <= 20:
        raise AlpacaError('The measured field is outside the optical Sync recovery range.')
    geometry_site = {key: site[key] for key in ('latitude','longitude','elevation_m','timezone')}
    actual = outdoor_geometry(measured, geometry_site, now)
    planned = outdoor_geometry(target, geometry_site, now)
    delta_az = (actual['azimuth_degrees'] - planned['azimuth_degrees'] + 180) % 360 - 180
    if (not all(safe_catalogue_geometry(row) for row in (actual, planned))
            or abs(actual['altitude_degrees'] - altitude) > 2 or abs(delta_az) > 60):
        raise AlpacaError('Measured pointing cannot establish a bounded correction. Verify the setup and sky clearance.')
    # Bound both the great-circle arc and the range of altitude/azimuth if the
    # mount moves its axes independently. Require supervision for clearance.
    midpoint = actual['azimuth_degrees'] - delta_az / 2
    half_width = abs(delta_az) / 2
    max_alt = max(actual['altitude_degrees'], planned['altitude_degrees'])
    min_alt = min(actual['altitude_degrees'], planned['altitude_degrees'])
    from math import cos, degrees, radians, tan, atan
    upper = degrees(atan(tan(radians(max_alt)) / cos(radians(half_width))))
    if upper > 80 or min_alt < 20 or min_alt - actual['sun_altitude_degrees'] < 30:
        raise AlpacaError('Optical recovery cannot verify altitude and Sun clearance throughout the proposed corridor.')
    return dict(coordinates=actual['conversion']['selection'], target_geometry=planned,
                measured_geometry=actual, azimuth_range=[midpoint-half_width, midpoint+half_width],
                altitude_range=[min_alt, upper])

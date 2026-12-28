# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Numbers and geometry for an optically measured, supervised recovery."""
from math import cos, isfinite, radians
from .alpaca import AlpacaError
from .survey import difference
from .pointing_parameters import outdoor_geometry, reported_separation_degrees, safe_catalogue_geometry, validate_coordinates


SYNC_READBACK_TOLERANCE_DEGREES = .25


def _tracking_sample(sample):
    if sample is None:
        return False
    pose = sample.values
    return (pose.get('tracking') is True and pose.get('slewing') is False
            and pose.get('atpark') is False and pose.get('athome') is False
            and pose.get('alignmentmode') == 0
            and all(type(x) in (int, float) and isfinite(x) for x in
                    (pose.get('altitude'), pose.get('azimuth'), sample.sampled_since, sample.sampled_until))
            and 0 <= pose['altitude'] <= 80 and 0 <= pose['azimuth'] <= 360
            and sample.sampled_since <= sample.sampled_until)


def tracking_continuity(samples, current):
    """Bound encoder motion between observations of the same tracking field."""
    if not samples or not _tracking_sample(current):
        return False
    pose = current.values
    for sample in samples:
        if not _tracking_sample(sample) or current.sampled_since < sample.sampled_until:
            return False
        prior = sample.values
        # Sidereal motion on the sphere bounds altitude. At higher
        # elevations the same angular motion spans more azimuth.
        elapsed = current.sampled_until - sample.sampled_since
        sky_motion = .0042 * elapsed
        highest = min(80.5, max(prior['altitude'], pose['altitude']) + sky_motion)
        if (abs(pose['altitude'] - prior['altitude']) > .02 + sky_motion
                or abs(difference(pose['azimuth'], prior['azimuth']))
                > .02 + sky_motion / cos(radians(highest))):
            return False
    return True


def observe_tracking(samples, current):
    """Extend one recovery across workers. A contradicted trajectory cannot resume."""
    if not tracking_continuity(samples, current):
        if samples:
            samples.clear()
        raise AlpacaError('The mount pose changed beyond expected tracking. Reacquire the field.')
    samples.append(current)


def distinguishable_sync(pose, coordinates):
    """Require the old pointing to be outside twice the verification tolerance."""
    error = reported_separation_degrees(pose, coordinates)
    return error, error >= 2 * SYNC_READBACK_TOLERANCE_DEGREES


def sync_reference_matches(report, measured):
    """Screen the relabelled encoder coordinates before taking another exposure."""
    altitude = report.get('altitude')
    azimuth = report.get('azimuth')
    if not all(type(value) in (int, float) for value in (altitude, azimuth)):
        return False
    delta_az = (azimuth - measured['azimuth_degrees'] + 180) % 360 - 180
    return (abs(altitude - measured['altitude_degrees']) <= SYNC_READBACK_TOLERANCE_DEGREES
            and abs(delta_az) <= SYNC_READBACK_TOLERANCE_DEGREES)


def stationary_field_shift(first, second, site):
    """Compare optical positions in the same physical axes at frame midpoints."""
    from datetime import datetime, timedelta
    from astropy import units as u
    from astropy.coordinates import SkyCoord

    geometry_site = {key: site[key] for key in ('latitude', 'longitude', 'elevation_m', 'timezone')}

    def horizontal(record):
        exposure = record['exposure']
        at = datetime.fromisoformat(exposure['commanded_at'])
        at += timedelta(seconds=exposure['requested_seconds'] / 2)
        optical = record['optical']
        target = dict(frame='ICRS', ra_hours=optical['ra_degrees'] / 15,
                      dec_degrees=optical['dec_degrees'])
        coords = outdoor_geometry(target, geometry_site, at)
        return SkyCoord(coords['azimuth_degrees'] * u.deg, coords['altitude_degrees'] * u.deg), coords

    prior, _ = horizontal(first)
    current, actual = horizontal(second)
    return float(prior.separation(current).arcmin), actual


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

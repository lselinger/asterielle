# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline pointing review and explicit catalogue-frame conversion; no command authority."""
from datetime import datetime,timezone
from copy import deepcopy
from math import isfinite

FRAMES={0:'Unknown/custom',1:'Topocentric of date',2:'J2000 / ICRS',3:'J2050',4:'B1950 / FK4'}
FIELDS={'ra_hours','dec_degrees','frame'}

def safe_catalogue_geometry(geometry):
    return (20 <= geometry['altitude_degrees'] <= 80
            and geometry['sun_altitude_degrees'] <= -6
            and geometry['sun_separation_degrees'] >= 30)

def reported_separation_degrees(pose, target):
    """Compare driver readback with a target expressed in the same frame."""
    from math import atan2, cos, degrees, hypot, radians, sin
    delta_ra = radians((pose['rightascension'] - target['ra_hours']) * 15)
    dec = radians(pose['declination'])
    target_dec = radians(target['dec_degrees'])
    cross = hypot(cos(target_dec) * sin(delta_ra),
                  cos(dec) * sin(target_dec) - sin(dec) * cos(target_dec) * cos(delta_ra))
    dot = sin(dec) * sin(target_dec) + cos(dec) * cos(target_dec) * cos(delta_ra)
    return degrees(atan2(cross, dot))

def native_catalogue_coordinates(target,site,at):
    """ALP's explicit FK5-of-date native convention, not ASCOM apparent frame 1."""
    # Reuse epoch/identity/site/Earth-orientation validation, keeping wire frames distinct.
    checked=catalogue_coordinates(target,2,site,at)
    from astropy import units as u
    from astropy.coordinates import FK5,ICRS,SkyCoord
    from astropy.time import Time
    source=FK5(equinox=Time('J2000')) if target['frame']=='J2000' else ICRS()
    result=SkyCoord(target['ra_hours']*u.hourangle,target['dec_degrees']*u.deg,frame=source).transform_to(FK5(equinox=Time(at)))
    selection=dict(ra_hours=float(result.ra.hour)%24,dec_degrees=float(result.dec.deg),frame='native_fk5_of_date')
    return dict(checked,selection=selection,
                method='ALP referenced native FK5/equinox of date; not ASCOM apparent coordinates',
                qualification='Protocol reference; physical native coordinate convention awaits qualification')


def catalogue_coordinates(target, driver_frame, site, at):
    """Convert a fixed catalogue direction, never an unknown epoch or a mount reading.

    ASCOM frame 1 is apparent true equator/equinox of date, including annual
    aberration and nutation, not simply precessed FK5. TETE uses the supplied
    observer location. Atmospheric refraction is deliberately excluded.
    """
    from astropy import units as u
    from astropy.coordinates import EarthLocation, FK5, ICRS, SkyCoord, TETE
    from astropy.time import Time
    from importlib.metadata import version
    from .visibility import offline_data, site_inputs
    if type(target) is not dict or target.get('frame') not in ('J2000','ICRS'):
        raise ValueError('An explicit catalogue J2000/FK5 or ICRS frame is required')
    if (target.get('identification_status')=='uncertain' or
            target.get('coordinate_quality') not in (None,'verified','published','source_reported')):
        raise ValueError('Uncertain catalogue coordinates cannot be converted for pointing')
    original=validate_coordinates(dict(ra_hours=target.get('ra_hours'),dec_degrees=target.get('dec_degrees'),frame=2))
    if type(driver_frame) is not int or driver_frame not in (1,2):
        raise ValueError('Only explicit topocentric-of-date or J2000 driver frames are supported')
    if not isinstance(at,datetime) or at.tzinfo is None or at.utcoffset() is None:
        raise ValueError('An explicit timezone-aware instant is required')
    lat,lon,_=site_inputs(site)
    _,first,end,last,manifest=offline_data()
    at=at.astimezone(timezone.utc)
    mjd=(at-datetime(1858,11,17,tzinfo=timezone.utc)).total_seconds()/86400
    if not first<=mjd<end:
        raise ValueError('Pointing time is outside the reviewed offline Earth-orientation data')
    instant=Time(at)
    frame=FK5(equinox=Time('J2000')) if target['frame']=='J2000' else ICRS()
    coord=SkyCoord(original['ra_hours']*u.hourangle,original['dec_degrees']*u.deg,frame=frame)
    location=EarthLocation.from_geodetic(lon*u.deg,lat*u.deg,site.get('elevation_m',0)*u.m)
    if driver_frame==1:
        result=coord.transform_to(TETE(obstime=instant,location=location))
        method='Astropy TETE: apparent true equator/equinox of date at observing site; no atmospheric refraction'
        selection=dict(ra_hours=float(result.ra.hour)%24,dec_degrees=float(result.dec.deg),frame=1)
    else:
        # ASCOM calls frame 2 J2000/ICRS. Preserve the catalogue's explicit
        # FK5-versus-ICRS distinction rather than introducing a hidden frame bias.
        selection=original.copy();method='Unchanged explicit catalogue frame; ASCOM J2000/ICRS family'
    validate_coordinates(selection)
    return dict(selection=selection,original=original,input_frame=target['frame'],
                at_utc=at.astimezone(timezone.utc).isoformat(),method=method,
                refraction_applied=False,earth_orientation='predicted' if instant.mjd>last else 'observed',
                astropy_version=version('astropy'),erfa_version=version('pyerfa'),
                iers_package=manifest['package_version'],iers_sha256=manifest['iers_a']['sha256'],
                limitations=['Fixed catalogue direction: no invented proper motion or distance',
                             'Driver coordinate semantics and physical pointing still require live qualification'])


def catalogue_review(target, capabilities, site, at):
    device=next((d for d in capabilities['devices'] if (d['device_type'],d['number'])==('telescope',0)),None)
    prop=(device or {}).get('properties',{}).get('equatorialsystem',{})
    if prop.get('state')!='supported':raise ValueError('A current reported driver coordinate frame is required')
    conversion=catalogue_coordinates(target,prop.get('value'),site,at)
    result=review(conversion['selection'],capabilities)
    result.update(catalogue_id=target['id'],catalogue_name=target['name'],catalogue_provenance=deepcopy(target.get('provenance')),conversion=conversion)
    result['note']='Offline catalogue/site/time review only. No tracking, GoTo, location setter or other telescope command was sent.'
    return result


def outdoor_geometry(target,site,at):
    """Unrefracted instantaneous geometry for a bounded night qualification.

    These are test-envelope limits, not telescope travel limits or a horizon survey.
    Physical obstruction clearance and initialized orientation remain operator checks.
    """
    from astropy import units as u
    from astropy.coordinates import AltAz,EarthLocation,FK5,ICRS,SkyCoord,get_sun
    from astropy.time import Time
    from .visibility import site_inputs
    conversion=catalogue_coordinates(target,1,site,at)
    lat,lon,_=site_inputs(site);instant=Time(at)
    location=EarthLocation.from_geodetic(lon*u.deg,lat*u.deg,site.get('elevation_m',0)*u.m)
    horizontal=AltAz(obstime=instant,location=location,pressure=0*u.hPa)
    coord=SkyCoord(target['ra_hours']*u.hourangle,target['dec_degrees']*u.deg,
                   frame=ICRS() if target['frame']=='ICRS' else FK5(equinox=Time('J2000')))
    sky=coord.transform_to(horizontal);sun=get_sun(instant).transform_to(horizontal)
    return dict(conversion=conversion,altitude_degrees=float(sky.alt.deg),azimuth_degrees=float(sky.az.deg),
                sun_altitude_degrees=float(sun.alt.deg),sun_separation_degrees=float(sky.separation(sun).deg),
                obstruction_clearance='operator_confirmation_required',heading_calibration='not_established_by_this_calculation')


def validate_coordinates(selection):
    if type(selection) is not dict or set(selection)!=FIELDS:
        raise ValueError('Exact pointing selection fields are required')
    ra,dec,frame=(selection[k] for k in ('ra_hours','dec_degrees','frame'))
    if type(ra) not in (int,float) or not 0<=ra<24 or not isfinite(ra):
        raise ValueError('Right ascension must be in decimal hours, 0 inclusive to 24 exclusive')
    if type(dec) not in (int,float) or not -90<=dec<=90 or not isfinite(dec):
        raise ValueError('Declination must be in decimal degrees from -90 to 90')
    if type(frame) is not int or frame not in (1,2,3,4):
        raise ValueError('Choose an explicit coordinate frame')
    return selection.copy()


def review(selection,capabilities):
    validate_coordinates(selection)
    ra,dec,frame=(selection[k] for k in ('ra_hours','dec_degrees','frame'))
    device=next((d for d in capabilities['devices'] if (d['device_type'],d['number'])==('telescope',0)),None)
    errors=[];facts={}
    def value(member,required=True):
        p=device['properties'].get(member,{}) if device else {}
        facts[member]={k:p.get(k) for k in ('state','value','provenance','received_at','age_seconds','path')}
        if p.get('state')!='supported':
            if required:errors.append(member+' is unavailable, stale or unsupported')
            return None
        return p.get('value')
    if not device:errors.append('Telescope 0 is not advertised')
    if not device or not device['connected']:errors.append('A current mount connection reading is required')
    if device and not device['driver_version']:errors.append('Driver version must be current')
    for member,expected,message in (
        ('canslewasync',True,'The driver does not advertise asynchronous equatorial GoTo'),
        ('slewing',False,'The driver reports that the mount is moving'),
        ('atpark',False,'The driver reports parked; a separately qualified transition is required'),
        ('tracking',True,'Tracking must be established through a separately qualified transition')):
        v=value(member)
        if v is not None and v is not expected:errors.append(message)
    reported=value('equatorialsystem')
    if reported==0:errors.append('The driver coordinate frame is unknown')
    elif reported is not None and reported!=frame:
        errors.append('Target and driver coordinate frames differ. A verified coordinate transformation is required; these coordinates will not be forwarded.')
    # Advertised tracking support is a fact, never permission to set Tracking.
    value('cansettracking',False)
    return dict(valid=not errors,errors=list(dict.fromkeys(errors)),execution_enabled=False,
        mode='deep_sky',selected=selection.copy(),driver_frame=FRAMES.get(reported,'Not read'),
        driver_version=device['driver_version'] if device else None,
        capability_generation=device['connection_generation'] if device else None,
        created_at=datetime.now(timezone.utc).isoformat(),facts=facts,
        command_preview=dict(method='PUT',path='/api/v1/telescope/0/slewtocoordinatesasync',
            parameters=dict(RightAscension=ra,Declination=dec)) if not errors else None,
        requirements=['Physical arm deployment must be confirmed independently',
                      'Fresh identity, ownership, clock, site and coordinate-frame verification',
                      'Target visibility, Sun separation and mechanical clearance checks',
                      'Separately authorized and supervised GoTo qualification'],
        note='Offline review only. No Unpark, tracking change, GoTo or automatic cleanup is sent. Terrestrial Alt/Az operation is a separate unqualified mode.')

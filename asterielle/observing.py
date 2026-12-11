# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline solar suggestions and local window resolution; no execution/adapters."""
from datetime import datetime, timedelta
import numpy as np
from astropy import units as u
from astropy.coordinates import AltAz, EarthLocation, get_sun
from astropy.time import Time

from .visibility import UTC, Track, local_instant, number, offline_data, site_inputs, PREDICTION_LIMITS

THRESHOLDS = {'sun': -50/60, 'civil': -6., 'nautical': -12., 'astronomical': -18.}


def stamp(instant, zone):
    local = instant.astimezone(zone)
    try: rounded=(instant+timedelta(seconds=30)).replace(second=0,microsecond=0).astimezone(zone)
    except OverflowError: rounded=local
    return {'utc': instant.isoformat().replace('+00:00','Z'), 'local': local.isoformat(),
            'rounded_local':rounded.isoformat(), 'fold':local.fold}


def resolve_window(site, window):
    """Resolve start and end independently; never assume a 24-hour local day."""
    _, _, zone = site_inputs(site)
    fields = {'date','time','end_time','end_next_day'}
    if not isinstance(window,dict) or not fields <= set(window) or set(window)-fields-{'fold','end_fold'}:
        raise ValueError('Window needs date, time, end_time and explicit end_next_day')
    if type(window['end_next_day']) is not bool: raise ValueError('Next-day rollover must be true or false')
    try: start = local_instant(zone,window['date'],window['time'],window.get('fold'))
    except ValueError as error: raise ValueError(f'Start: {error}') from None
    try: end_date = (datetime.fromisoformat(window['date'])+timedelta(days=int(window['end_next_day']))).date().isoformat()
    except (ValueError,OverflowError): raise ValueError('Window end date is outside the supported range') from None
    try: end = local_instant(zone,end_date,window['end_time'],window.get('end_fold'))
    except ValueError as error: raise ValueError(f'End: {error}') from None
    minutes = (end-start).total_seconds()/60
    if minutes <= 0: raise ValueError('End must follow start; select next day for an overnight window, or resolve DST occurrences')
    number(minutes,1,2880,'Elapsed window minutes')
    session = {'date':window['date'],'time':window['time'],'duration_minutes':minutes}
    if window.get('fold') is not None: session['fold']=window['fold']
    return {'source':'calculated','physical_control':False,'timezone':zone.key,
            'start':stamp(start,zone),'end':stamp(end,zone),
            'ambiguous':{name:local.replace(fold=0).utcoffset()!=local.replace(fold=1).utcoffset()
                         for name,local in [('start',start.astimezone(zone)),('end',end.astimezone(zone))]},
            'duration_minutes':minutes,'session':session}


class SolarTrack(Track):
    def __init__(self, lat, lon, start, duration, elevation_m=0):
        self.location=EarthLocation.from_geodetic(lon*u.deg,lat*u.deg,height=elevation_m*u.m)
        self.start,self.duration,self.base=start,duration,Time(start)

    def angles(self,seconds):
        times=self.base+np.asarray(seconds)*u.s
        sun=get_sun(times).transform_to(AltAz(obstime=times,location=self.location,pressure=0*u.hPa))
        return np.asarray(sun.alt.deg),np.asarray(sun.az.deg)

    def functions(self,seconds):
        alt,_=self.angles(seconds)
        return alt[:,None]-np.array(list(THRESHOLDS.values()))


def below_intervals(bounds, values, threshold):
    """Combine adjacent event-grid spans below a geometric threshold."""
    intervals = []
    for a, b, below in zip(bounds[:-1], bounds[1:], values < threshold):
        if below:
            if intervals and abs(intervals[-1][1] - a) < .001:
                intervals[-1][1] = float(b)
            else:
                intervals.append([float(a), float(b)])
    return intervals


def astronomical_darkness(track):
    sun = SolarTrack(track.location.lat.deg, track.location.lon.deg, track.start,
                     track.duration, track.location.height.to_value(u.m))
    bounds, _ = sun.events()
    alt, _ = sun.angles((bounds[:-1] + bounds[1:]) / 2)
    return below_intervals(bounds, alt, THRESHOLDS['astronomical'])


def solar_events(site,date):
    lat,lon,zone=site_inputs(site)
    start=local_instant(zone,date,'12:00')
    try: tomorrow=(datetime.fromisoformat(date)+timedelta(days=1)).date().isoformat()
    except (ValueError,OverflowError): raise ValueError('Solar date is outside supported range') from None
    end=local_instant(zone,tomorrow,'12:00')
    _,first,last,observed,info=offline_data()
    epoch=datetime(1858,11,17,tzinfo=UTC)
    mjds=[(t-epoch).total_seconds()/86400 for t in (start,end)]
    response={'source':'calculated','physical_control':False,'date':date,'timezone':zone.key,
              'range_start':stamp(start,zone),'range_end':stamp(end,zone),'data_version':info['package_version'],
              'data_valid_until_utc':Time(last,format='mjd').utc.isot,
              'prediction_uncertainty_limits':PREDICTION_LIMITS,
              'status':'calculated','data_status':'observed' if max(mjds)<=observed else 'predicted',
              'events':{},'thresholds':{},'presets':{},
              'assumptions':[f'Local noon to next local noon; site height {site.get("elevation_m",0)} m; unobstructed horizon, no terrain/dip model.',
                  'Sun centre -0.833333 degrees for conventional sunset/sunrise (mean refraction + solar radius); not weather-adjusted.',
                  'Geometric Sun centre -6/-12/-18 degrees for twilight; builtin Astropy solar ephemeris; no downloads.'],
              'boundary_tolerance_seconds':.25}
    valid=min(mjds)>=first and max(mjds)<last
    if not valid: response.update(status='offline_data_out_of_range',data_status='out_of_range')
    track=SolarTrack(lat,lon,start,(end-start).total_seconds(),site.get('elevation_m',0)) if valid else None
    if valid:
        bounds,extrema=track.events()
        middle,_=track.angles((bounds[:-1]+bounds[1:])/2)
        extremes,_=track.angles(extrema)
    for name,threshold in THRESHOLDS.items():
        dusk_name='sunset' if name=='sun' else name+'_dusk'
        dawn_name='sunrise' if name=='sun' else name+'_dawn'
        dusk=dawn=None;crossings=[]
        if valid:
            for i in range(1,len(bounds)-1):
                if (middle[i-1]>=threshold)!=(middle[i]>=threshold):
                    kind='dusk' if middle[i]<threshold else 'dawn'
                    instant=start+timedelta(seconds=float(bounds[i]))
                    crossings.append({'kind':kind,**stamp(instant,zone)})
            dusk=next((c for c in crossings if c['kind']=='dusk'),None)
            dawn=next((c for c in crossings if c['kind']=='dawn' and (dusk is None or c['utc']>dusk['utc'])),None)
            state=('crossings' if dusk and dawn else 'partial' if crossings else
                   'always_above' if min(extremes)>threshold else 'always_below' if max(extremes)<threshold else 'no_crossing')
        else: state='offline_data_out_of_range'
        response['events'][dusk_name]=dusk
        response['events'][dawn_name]=dawn
        below = below_intervals(bounds, middle, threshold) if valid else []
        response['thresholds'][name]={'altitude_degrees':threshold,'status':state,'crossings':crossings,
            'below_intervals':[{'start':stamp(start+timedelta(seconds=a),zone),
                                'end':stamp(start+timedelta(seconds=b),zone)} for a,b in below]}
        preset={'available':False,'reason':f'No complete dusk-to-dawn pair in this local noon-to-noon interval ({state}).'}
        if dusk and dawn:
            # Populate minute controls by rounding UTC instants, preserving DST folds.
            rounded=[]
            for event in (dusk,dawn):
                instant=datetime.fromisoformat(event['utc'].replace('Z','+00:00'))
                rounded.append((instant+timedelta(seconds=30)).replace(second=0,microsecond=0).astimezone(zone))
            a,b=rounded
            if a.date().isoformat()==date and b.date().isoformat() in (date,tomorrow):
                window={'date':date,'time':a.strftime('%H:%M'),'end_time':b.strftime('%H:%M'),
                        'end_next_day':b.date()!=a.date(),'fold':a.fold,'end_fold':b.fold}
                try:
                    resolve_window(site,window)
                    preset={'available':True,'window':window,'reason':None}
                except ValueError:
                    preset['reason']='Rounded solar endpoints do not form a supported window of at least one elapsed minute; use Custom.'
            else: preset['reason']='Solar pair does not start on the observing date in this timezone; use Custom.'
        response['presets'][name]=preset
    return response

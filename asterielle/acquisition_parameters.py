# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure selection validation and dry-run description. No transport or execution path."""
from decimal import Decimal,InvalidOperation
from math import isfinite
from datetime import datetime,timezone
import hashlib
import json

FIELDS={'camera','duration_seconds','bin_x','bin_y','start_x','start_y','num_x','num_y','gain','offset','readout_mode'}
POLICY_SECONDS=30
POLICY_PIXELS=9_000_000


def finite_number(value):
    if type(value) not in (int,float):return False
    try:return isfinite(value)
    except OverflowError:return False


def validation_signature(device):
    """Bind a review to its readings and authority; elapsed age alone is not an edit."""
    state={k:device.get(k) for k in ('connection_generation','connected','owned','driver_version')}
    state['properties']={k:{f:p.get(f) for f in ('state','value','received_at')} for k,p in device['properties'].items()}
    return hashlib.sha256(json.dumps(state,sort_keys=True,allow_nan=False).encode()).hexdigest()


def exposure_presets(properties):
    """Planning suggestions from this camera's current typed limits, never commands."""
    values=[]
    for member in ('exposuremin','exposuremax','exposureresolution'):
        p=properties.get(member,{})
        value=p.get('value')
        if p.get('state')!='supported' or not finite_number(value) or value<0:
            return []
        values.append(Decimal(str(value)))
    minimum,maximum,resolution=values
    if maximum<=0 or minimum>maximum:return []
    result=[]
    for seconds in (.01,.05,.1,.5,1,5,10,30):
        duration=Decimal(str(seconds))
        if not minimum<=duration<=min(maximum,Decimal(POLICY_SECONDS)):continue
        if resolution:
            ticks=duration/resolution
            if ticks!=ticks.to_integral_value():continue
        result.append(seconds)
    return result


def validate(selection,capabilities,*,simulation=False):
    if type(selection) is not dict or set(selection)!=FIELDS:
        raise ValueError('Exact acquisition selection fields are required')
    number=selection['camera']
    if type(number) is not int or number not in (0,1):raise ValueError('Select one camera')
    device=next((d for d in capabilities['devices'] if (d['device_type'],d['number'])==('camera',number)),None)
    errors=[]
    if not device:return dict(valid=False,errors=['Camera is not advertised'],execution_enabled=False)
    if not device['connected']:errors.append('Camera connection must be current')
    if not device['owned']:errors.append('Current OpenSeestar camera ownership is required for hardware preparation')
    if not device['driver_version']:errors.append('Driver version must be current')
    props=device['properties']
    def value(member,required=True):
        p=props.get(member,{})
        if p.get('state')!='supported':
            if required:errors.append(member+' is unavailable, stale or inconsistent')
            return None
        return p['value']
    def integer(field,minimum):
        v=selection[field]
        if type(v) is not int or v<minimum:
            errors.append(field+' must be an integer of at least '+str(minimum));return None
        return v
    duration=selection['duration_seconds']
    if not finite_number(duration) or duration<=0:
        errors.append('Exposure duration must be a finite positive number');duration=None
    minimum,maximum,resolution=value('exposuremin'),value('exposuremax'),value('exposureresolution')
    if duration is not None:
        if minimum is not None and duration<minimum or maximum is not None and duration>maximum:
            errors.append('Exposure duration is outside driver-reported limits')
        seconds_limit=60 if simulation and capabilities.get('source')=='synthetic_fixture' else POLICY_SECONDS
        if duration>seconds_limit:errors.append(f'Application dry-run policy caps exposure at {seconds_limit} seconds')
        if resolution is not None and resolution>0:
            try:
                ticks=Decimal(str(duration))/Decimal(str(resolution))
                if ticks!=ticks.to_integral_value():errors.append('Exposure duration is not a multiple of driver resolution')
            except InvalidOperation:errors.append('Exposure resolution cannot be validated')
    bins={axis:integer('bin_'+axis,1) for axis in ('x','y')}
    for axis in ('x','y'):
        maximum_bin=value('maxbin'+axis)
        if bins[axis] and maximum_bin is not None and bins[axis]>maximum_bin:errors.append('Binning exceeds driver maximum for '+axis)
    asymmetric=value('canasymmetricbin')
    if asymmetric is False and all(bins.values()) and bins['x']!=bins['y']:errors.append('Driver requires matching X/Y binning')
    area=1
    for axis in ('x','y'):
        start,count=integer('start_'+axis,0),integer('num_'+axis,1)
        size=value('camera'+axis+'size')
        if all(v is not None for v in (start,count,size,bins[axis])) and start+count>size//bins[axis]:errors.append('ROI exceeds binned sensor geometry on '+axis)
        if count is not None:area*=count
    if area>POLICY_PIXELS:errors.append('Application image-reader policy caps images at 9 million pixels')
    for field,names,low,high in (('gain','gains','gainmin','gainmax'),('offset','offsets','offsetmin','offsetmax')):
        selected=selection[field]
        if selected is None:continue  # Explicitly leave this parameter unchanged.
        if type(selected) is not int:errors.append(field+' must be an integer');continue
        choices=value(names,False)
        if choices:
            if not 0<=selected<len(choices):errors.append(field+' index is outside the driver choices')
        else:
            lower,upper=value(low),value(high)
            if lower is not None and upper is not None and not lower<=selected<=upper:errors.append(field+' is outside the driver-reported range')
    mode=selection['readout_mode']
    if mode is not None:
        modes=value('readoutmodes')
        if type(mode) is not int or modes is not None and not 0<=mode<len(modes):errors.append('Readout mode is outside the driver choices')
    state=value('camerastate')
    if state is not None and state!=0:errors.append('Camera must be Idle')
    return dict(valid=not errors,errors=list(dict.fromkeys(errors)),execution_enabled=False,
                validation_signature=validation_signature(device),created_at=datetime.now(timezone.utc).isoformat(),
                camera=number,capability_generation=device['connection_generation'],driver_version=device['driver_version'],
                selected=selection.copy(),application_policy=dict(max_exposure_seconds=POLICY_SECONDS,max_image_pixels=POLICY_PIXELS),
                stages=['selection','driver_capability_validation','application_safety_policy','explicit_hardware_authorization_required','driver_dispatch_unimplemented','readback_verification_required'],
                command_preview=dict(method='PUT',path=f'/api/v1/camera/{number}/startexposure',parameters=dict(Duration=duration,Light=True)) if not errors else None,
                authorization='required',image_ready=value('imageready',False),
                note='Dry run only. Parameter changes and acquisition require separate hardware qualification and authorization.')

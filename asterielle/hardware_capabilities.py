# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Typed, source-aware capability projection. Observation never grants command authority."""
from dataclasses import dataclass,asdict,replace
from enum import Enum
from datetime import datetime,timezone
import hashlib
import re
from uuid import uuid4

from .alpaca import COMMON,PROPERTIES,_property,AlpacaError
from .equipment_inspector import _identity

CAMERA_FIELDS=tuple('''connected interfaceversion driverversion name supportedactions camerastate
cameraxsize cameraysize pixelsizex pixelsizey sensortype bayeroffsetx bayeroffsety exposuremin exposuremax exposureresolution
maxbinx maxbiny binx biny canasymmetricbin gain gainmin gainmax gains offset offsetmin offsetmax offsets
readoutmode readoutmodes startx starty numx numy canabortexposure canstopexposure cangetcoolerpower
cansetccdtemperature cooleron coolerpower ccdtemperature heatsinktemperature imageready'''.split())
MOUNT_FIELDS=tuple('''connected interfaceversion driverversion supportedactions tracking slewing
rightascension declination altitude azimuth equatorialsystem alignmentmode trackingrate trackingrates
atpark athome canpark canunpark canfindhome canslewasync canslewaltazasync cansettracking'''.split())
STATIC=frozenset('''interfaceversion cameraxsize cameraysize pixelsizex pixelsizey sensortype bayeroffsetx bayeroffsety
exposuremin exposuremax exposureresolution maxbinx maxbiny canasymmetricbin gainmin gainmax gains
offsetmin offsetmax offsets readoutmodes canabortexposure canstopexposure cangetcoolerpower
cansetccdtemperature equatorialsystem alignmentmode trackingrates canpark canunpark canfindhome
canslewasync canslewaltazasync cansettracking'''.split())
PERSISTABLE=STATIC-{'gains','offsets','readoutmodes'}
UNITS={'exposuremin':'s','exposuremax':'s','exposureresolution':'s','ccdtemperature':'°C',
       'heatsinktemperature':'°C','pixelsizex':'µm','pixelsizey':'µm','rightascension':'h',
       'declination':'°','altitude':'°','azimuth':'°','coolerpower':'%',
       **{m:'px' for m in ('cameraxsize','cameraysize','startx','starty','numx','numy')}}


class Provenance(str,Enum):
    HARDWARE='observed_hardware'
    DOCUMENTED='documented'
    SIMULATED='simulated'
    INFERRED='inferred'
    UNKNOWN='unknown'


class Availability(str,Enum):
    SUPPORTED='supported'
    UNSUPPORTED='unsupported'
    DISCONNECTED='disconnected'
    UNAVAILABLE='unavailable'
    INCONSISTENT='inconsistent'
    STALE='stale'
    UNTESTED='untested'
    HISTORICAL='historical'


@dataclass(frozen=True)
class Capability:
    member:str
    state:Availability
    provenance:Provenance
    value:object=None
    unit:str=''
    received_at:str|None=None
    age_seconds:float|None=None
    driver_version:str|None=None
    connection_generation:str|None=None
    error_number:int|None=None
    reason:str|None=None
    path:str|None=None
    static:bool=False
    fresh_for_seconds:float=30

    def payload(self):return asdict(self)


@dataclass(frozen=True)
class DeviceCapabilities:
    device_type:str
    number:int
    role:str
    driver_version:str|None
    connection_generation:str
    connected:bool
    connection_state:str
    owned:bool
    properties:tuple

    def payload(self):
        result=asdict(self)
        result['properties']={p.member:p.payload() for p in self.properties}
        return result


def safe_driver(value):
    return type(value) is str and re.fullmatch(r'[0-9]{1,5}(?:[.\-][0-9]{1,5}){1,7}',value) is not None


def _typed(kind,member,value):
    schema=(COMMON|PROPERTIES[kind])[member]
    if schema in ('texts','tracking_rates') and type(value) is tuple:value=list(value)
    value=_property(value,schema)
    if member in ('pixelsizex','pixelsizey') and not 0<value<=1000:raise AlpacaError('implausible_pixel_size')
    if member in ('cameraxsize','cameraysize') and value>65536:raise AlpacaError('geometry_ingestion_limit')
    if member=='sensortype' and value not in range(6):raise AlpacaError('unknown_sensor_type')
    if member in ('ccdtemperature','heatsinktemperature') and not -100<=value<=150:raise AlpacaError('temperature_sanity_limit')
    return value


def normalize(kind,member,reading,*,driver,generation,connected,anchor=None,connection_state='unknown'):
    sample=reading.get('last_success')
    source=(sample or {}).get('source',reading.get('source','not_observed'))
    provenance=(Provenance.HARDWARE if source=='native_http_observation' else Provenance.SIMULATED
                if source=='synthetic_fixture' else Provenance.DOCUMENTED if source in ('documented','manufacturer_specification')
                else Provenance.INFERRED if source=='inferred' else Provenance.UNKNOWN)
    state=reading.get('state','not_verified')
    mapping={'unsupported':Availability.UNSUPPORTED,'connection_required':Availability.DISCONNECTED,
             'not_verified':Availability.UNTESTED,'stale':Availability.STALE,
             'available':Availability.SUPPORTED,'cached':Availability.SUPPORTED}
    availability=mapping.get(state,Availability.UNAVAILABLE)
    static=member in STATIC
    requires=member not in ('connected','interfaceversion','driverversion','name','supportedactions')
    if requires and not connected and availability!=Availability.UNSUPPORTED:
        if connection_state=='disconnected':availability=Availability.DISCONNECTED
        elif connection_state=='stale':availability=Availability.STALE
        elif availability==Availability.SUPPORTED:availability=Availability.UNAVAILABLE
    received=(sample or {}).get('received_at')
    if not static and requires and received and anchor and received<anchor and availability==Availability.SUPPORTED:
        availability=Availability.STALE
    reason=reading.get('qualification_note') if state=='not_verified' else None
    value=None
    if availability==Availability.SUPPORTED:
        try:
            value=_typed(kind,member,reading['value'])
            if provenance not in (Provenance.HARDWARE,Provenance.SIMULATED):
                value=None;availability=Availability.UNTESTED;reason='Observation source is unqualified.'
        except (ValueError,TypeError,KeyError):
            availability=Availability.INCONSISTENT;reason='Driver value failed schema or sanity validation.'
    return Capability(member,availability,provenance,value,UNITS.get(member,''),received,
                      reading.get('age_seconds'),driver,generation,reading.get('error_number'),reason,
                      reading.get('path'),static,reading.get('fresh_for_seconds',600 if static else 30))


def crosscheck(kind,properties):
    result={p.member:p for p in properties}
    def value(member):
        p=result.get(member)
        return p.value if p and p.state==Availability.SUPPORTED else None
    def invalid(members,reason):
        for member in members:
            p=result.get(member)
            if p and p.state==Availability.SUPPORTED:
                result[member]=replace(p,state=Availability.INCONSISTENT,value=None,reason=reason)
    for low,high in (('exposuremin','exposuremax'),('gainmin','gainmax'),('offsetmin','offsetmax')):
        a,b=value(low),value(high)
        if a is not None and b is not None and a>b:invalid((low,high),'Driver minimum exceeds maximum.')
    for axis in ('x','y'):
        binning,maximum=value('bin'+axis),value('maxbin'+axis)
        if binning is not None and maximum is not None and binning>maximum:
            invalid(('bin'+axis,'maxbin'+axis),'Current binning exceeds the reported maximum.')
        start,count,size=value('start'+axis),value('num'+axis),value('camera'+axis+'size')
        if all(v is not None for v in (start,count,size,binning)) and start+count>size//binning:
            invalid(('start'+axis,'num'+axis),'Current ROI exceeds the binned sensor geometry.')
    if value('canasymmetricbin') is False and value('binx') is not None and value('biny') is not None and value('binx')!=value('biny'):
        invalid(('binx','biny'),'Asymmetric binning is not supported by this driver.')
    for member,names,low,high in (('gain','gains','gainmin','gainmax'),('offset','offsets','offsetmin','offsetmax')):
        current,choices=value(member),value(names)
        minimum,maximum=value(low),value(high)
        if current is not None:
            if choices and not 0<=current<len(choices):invalid((member,names),'Current index exceeds reported choices.')
            elif not choices and minimum is not None and maximum is not None and not minimum<=current<=maximum:
                invalid((member,low,high),'Current setting is outside reported limits.')
    mode,modes=value('readoutmode'),value('readoutmodes')
    if mode is not None and modes is not None and not 0<=mode<len(modes):
        invalid(('readoutmode','readoutmodes'),'Current readout index exceeds reported modes.')
    return tuple(result.values())


class CapabilityRegistry:
    def __init__(self,service):
        self.service=service
        self.contexts={}
        self.drafts={}
        from .capability_history import CapabilityHistory
        self.history=CapabilityHistory(service.directory)

    def clear(self,key=None):
        if key is None:
            self.contexts.clear();self.drafts.clear();self.history.rows=[]
            self.history.status='empty';self.history.blocked=False
        else:
            self.contexts={k:v for k,v in self.contexts.items() if k[0]!=key}
            self.drafts={k:v for k,v in self.drafts.items() if k[0]!=key}
            self.history.forget(key)

    def view(self,record,inspection):
        devices=[]
        signature=hashlib.sha256(repr(_identity(record)).encode()).hexdigest()
        for group in inspection['groups']:
            kind,number=group['device_type'],group['number']
            if kind not in ('camera','telescope') or kind=='camera' and number not in (0,1):continue
            props=group['properties'];connection=props.get('connected',{})
            connected=connection.get('state')=='available' and connection.get('value') is True
            connection_state='connected' if connected else 'disconnected' if connection.get('state')=='available' and connection.get('value') is False else 'stale' if connection.get('state')=='stale' else 'unknown'
            driver=props.get('driverversion',{})
            driver_value=driver.get('value') if driver.get('state') in ('available','cached') else None
            driver_value=driver_value if safe_driver(driver_value) else None
            owner=self.service._live if kind=='telescope' and number==0 else self.service._equipment.owners.get((kind,number))
            owned=bool(owner and owner.owns(record))
            lease=owner._leases.get(record['id']) if owned else None
            key=record['id'],kind,number
            previous=self.contexts.get(key)
            context=(signature,driver_value,connected,lease)
            if not previous or previous[:3]!=context[:3] or previous[3] is not lease:
                anchor=(driver.get('last_success') or {}).get('received_at')
                if previous and previous[0]==signature and previous[1]==driver_value:anchor=previous[5]
                volatile=(connection.get('last_success') or {}).get('received_at')
                if previous and (previous[0]!=signature or previous[3] is not lease):
                    volatile=datetime.now(timezone.utc).isoformat()
                elif previous and previous[1]!=driver_value:
                    # Driver metadata precedes dynamic GETs in the shared reader.
                    # A later browser snapshot must not invalidate those responses
                    # merely because it first sees the new driver version now.
                    volatile=(driver.get('last_success') or {}).get('received_at') if driver_value else None
                    if not volatile:volatile=datetime.now(timezone.utc).isoformat()
                previous=(*context,uuid4().hex,anchor,volatile)
                self.contexts[key]=previous
            generation=previous[4]
            # A successful heartbeat is not a new connection epoch. Using its timestamp
            # here invalidates ROI fields collected in earlier bounded read batches.
            anchor=previous[6]
            fields=CAMERA_FIELDS if kind=='camera' else MOUNT_FIELDS
            properties=crosscheck(kind,tuple(normalize(kind,m,props.get(m,{}),driver=driver_value,
                                      generation=generation,connected=connected,anchor=anchor,connection_state=connection_state) for m in fields))
            if previous[5]:
                properties=tuple(replace(p,state=Availability.STALE,value=None,reason='Driver capabilities require revalidation.')
                                 if p.static and p.member!='interfaceversion' and p.state==Availability.SUPPORTED
                                 and p.received_at and p.received_at<previous[5] else p for p in properties)
            role=group.get('interface_role') or ('mount' if kind=='telescope' else 'unidentified')
            device=DeviceCapabilities(kind,number,role,driver_value,generation,connected,connection_state,owned,properties)
            payload=device.payload()
            if kind=='camera':
                from .acquisition_parameters import exposure_presets
                payload['exposure_presets_seconds']=exposure_presets(payload['properties'])
            draft=self.drafts.get((record['id'],number)) if kind=='camera' else None
            from .acquisition_parameters import validation_signature
            fresh_draft=False
            if draft and draft.get('created_at'):
                age=(datetime.now(timezone.utc)-datetime.fromisoformat(draft['created_at'])).total_seconds()
                fresh_draft=0<=age<30 and draft.get('validation_signature')==validation_signature(payload)
            payload['acquisition_dry_run']=draft if fresh_draft else None
            payload['historical_facts']=self.history.for_device(record,kind,number,driver_value)
            devices.append(payload)
        return dict(schema_version=1,devices=devices,persistence_status=self.history.status,
                    application_limits=dict(exposure_seconds=30,image_bytes=32*1024*1024,image_pixels=9_000_000,
                                            display_cache_bytes=4*1024*1024),acquisition_execution_enabled=False)

    def capture(self,record,inspection):
        projection=self.view(record,inspection)
        self.history.capture(record,projection)
        return projection

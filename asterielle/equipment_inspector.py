# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Capability-driven GET observations. No connection authority or device setters."""
from copy import deepcopy
from datetime import datetime,timezone
import time
from .alpaca import AlpacaEndpoint,AlpacaDevice,ReadPermit,confirmation_token,property_path,switch_path,MAX_SWITCH_CHANNELS
from .camera_observation import camera_role,project_camera_groups

# These seven standard GETs responded after release and during native tracking
# on the S30 Pro with onboard driver 1.3.4. Explicit snapshots are diagnostic.
PASSIVE_MOUNT_FIELDS=('athome','atpark','tracking','slewing','altitude','azimuth','alignmentmode')
PASSIVE_MOUNT_TTL=30

META=('interfaceversion','driverinfo','driverversion','supportedactions')
SUMMARY={
 'telescope':('slewing','tracking','rightascension','declination','altitude','azimuth','equatorialsystem','atpark'),
 'camera':('camerastate','ccdtemperature','cameraxsize','cameraysize','pixelsizex','pixelsizey','sensorname','cangetcoolerpower','cansetccdtemperature','cooleron','coolerpower','exposuremin','exposuremax','exposureresolution','maxbinx','maxbiny'),
 'focuser':('absolute','position','temperature'), 'filterwheel':('names','position'),
 'switch':('maxswitch',)}
DETAILS={
 'telescope':('supportedactions','canpark','canunpark','canslew','canslewasync','canslewaltaz','canslewaltazasync','cansettracking','alignmentmode','aperturediameter','focallength'),
 'camera':('supportedactions','sensorname','sensortype','cangetcoolerpower','cansetccdtemperature','cooleron','coolerpower','heatsinktemperature','pixelsizex','pixelsizey','exposuremin','exposuremax','exposureresolution','maxbinx','maxbiny','binx','biny','gain','canabortexposure'),
 'focuser':('supportedactions','absolute','position','ismoving','maxstep','maxincrement','tempcompavailable','tempcomp'),
 'filterwheel':('supportedactions',), 'switch':('supportedactions','getswitchdescription:0','getswitchdescription:1')}
MOUNT_STATE_CAPABILITIES=('canpark','canunpark','canfindhome','canslewasync','canslewaltazasync','cansettracking')
STATIC=set(META)|{'name','description','supportedactions','cameraxsize','cameraysize','sensorname','sensortype','pixelsizex','pixelsizey','exposuremin','exposuremax','exposureresolution','maxbinx','maxbiny','gainmin','gainmax','gains','absolute','names','maxswitch','equatorialsystem','alignmentmode','aperturediameter','focallength','tempcompavailable'}
LABELS={'cooleron':'Cooler enabled (reported)','coolerpower':'Cooler power','cangetcoolerpower':'Can report cooler power','cansetccdtemperature':'Can set sensor temperature','heatsinktemperature':'Heat sink temperature','connected':'Connection','interfaceversion':'Interface version','driverinfo':'Driver information','driverversion':'Driver version','camerastate':'Camera state','ccdtemperature':'Camera sensor temperature','rightascension':'Right ascension','declination':'Declination','athome':'Home switch (reported)','atpark':'Park state (reported)','maxstep':'Maximum focus position','maxincrement':'Maximum focus increment','cameraxsize':'Sensor width','cameraysize':'Sensor height','pixelsizex':'Pixel width','pixelsizey':'Pixel height','exposuremin':'Minimum exposure','exposuremax':'Maximum exposure','focallength':'Focal length','aperturediameter':'Aperture'}
UNITS={'ccdtemperature':'°C','heatsinktemperature':'°C','coolerpower':'%','temperature':'°C','rightascension':'h','declination':'°','altitude':'°','azimuth':'°','cameraxsize':'px','cameraysize':'px','pixelsizex':'µm','pixelsizey':'µm','exposuremin':'s','exposuremax':'s','exposureresolution':'s','aperturediameter':'m','focallength':'m','position':'reported steps/index'}
def utc():return datetime.now(timezone.utc).isoformat()
def _identity(record):
 return (record['ip'],record['port'],record.get('model_key'),tuple(record['alpaca']['api_versions']),
         tuple(sorted((d['device_type'],d['number'],d['name']) for d in record['alpaca']['interfaces'])))
def path(kind,number,member):
 return switch_path(number,*[member.split(':')[0],int(member.split(':')[1])]) if ':' in member else property_path(kind,number,member)
def static(member):return member in STATIC or member.startswith(('can','getswitchname','getswitchdescription','minswitchvalue','maxswitchvalue','switchstep'))
def reading(kind,number,member):
 return dict(label=LABELS.get(member,member.replace(':',' · ')),unit=UNITS.get(member,''),path=path(kind,number,member),
  outcome='not_read',error_number=None,attempted_at=None,source='not_observed',network_attempted=False,last_success=None,
  cache_policy='static' if static(member) else 'dynamic',requires_connection=member not in ('connected',*META,'supportedactions'))

def reconcile_connection(group,member,stamp,value,error):
 """A newer direct read supersedes loss evidence, while an older read stays historical."""
 stamp=stamp or utc()
 loss=group.get('connection_lost_at')
 if member=='connected' and error is None and (not loss or stamp>=loss):
  group['connection_lost']=False
  group.pop('connection_lost_at',None)
  if value is True:group.pop('passive_mount',None)
 elif error==1031 and group['properties'][member]['requires_connection']:
  observed=group['properties'].get('connected',{}).get('last_success')
  if (not observed or observed['value'] is True and stamp>=observed['received_at']) and (not loss or stamp>=loss):
   group.update(connection_lost=True,connection_lost_at=stamp)

def interrupted_reading(group):
 from .alpaca_telemetry import STOP_ERRORS
 # A driver can still answer Connected while its instrument is silent.
 # Keep that flag separate from essential, independently polled state.
 required={'telescope':('slewing','tracking','altitude','azimuth'), 'camera':('camerastate',)}
 return any(group['properties'].get(name,{}).get('outcome') in STOP_ERRORS
            for name in required.get(group['device_type'],()))

class EquipmentInspector:
 def interrupted(self,key,kind,number):
  return any(g['device_type']==kind and g['number']==number and interrupted_reading(g)
             for g in self.snapshots.get(key,{}).get('groups',()))
 def __init__(self,service):self.service=service;self.snapshots={};self.generation=0;self.slow_due={};self.backoff={};self.optional_cursor={};self.identities={}
 def forget(self,key):
  self.snapshots.pop(key,None);self.slow_due.pop(key,None)
  self.optional_cursor.pop(key,None)
  self.identities.pop(key,None)
  self.backoff={k:v for k,v in self.backoff.items() if k[0]!=key}
 def reset(self):self.generation+=1;self.snapshots.clear();self.slow_due.clear();self.backoff.clear();self.optional_cursor.clear();self.identities.clear()
 def poll_ready(self,record):
  now=time.monotonic();key=record['id'];slow=now>=self.slow_due.get(key,0)
  return any((slow or (d['device_type'],d['number']) in (('telescope',0),('camera',0)))
             and now>=self.backoff.get((key,f"{d['device_type']}:{d['number']}"),0)
             for d in record['alpaca']['interfaces'])
 def _sample_group(self,record,kind,number):
  key=record['id'];signature=_identity(record)
  if not any(r['id']==key and _identity(r)==signature for r in self.service._store['devices']):return None
  if self.identities.get(key)!=signature:self.forget(key)
  if key not in self.snapshots:
   self.snapshots[key]=dict(generation=0,state='complete',started_at=None,finished_at=None,requests=0,
       groups=[dict(key=f"{d['device_type']}:{d['number']}",**d,properties={},connection_lost=False)
               for d in record['alpaca']['interfaces']],outcome='complete')
   self.identities[key]=signature
  return next((g for g in self.snapshots[key]['groups'] if (g['device_type'],g['number'])==(kind,number)),None)
 def connection_readback(self,record,kind,number,link):
  """Reuse a verified lifecycle read, never a setter acknowledgement."""
  if type(link.get('connected')) is bool and link.get('observed_at'):
   self.record_readback(record,kind,number,'connected',link['connected'],link['observed_at'],link['source'])
 def record_readback(self,record,kind,number,member,value,stamp,source,*,error=None,client_tx=None,server_tx=None):
  """Merge a typed, correlated GET without adding a wire request. Caller holds the service lock."""
  stamp=stamp or utc()
  group=self._sample_group(record,kind,number)
  if group is None:return
  sample=group['properties'].setdefault(member,reading(kind,number,member))
  if sample['attempted_at'] and sample['attempted_at']>stamp:return
  outcome={None:'success',1024:'not_implemented',1031:'not_connected'}.get(error,'alpaca_error')
  sample.update(outcome=outcome,error_number=error or 0,source=source,attempted_at=stamp,
                network_attempted=True,client_transaction_id=client_tx,server_transaction_id=server_tx)
  if error is None:
   sample['last_success']=dict(value=value,received_at=stamp,source=source)
  reconcile_connection(group,member,stamp,value,error)
 def property_readback(self,record,kind,number,member,result):
  if result.outcome=='success' or result.error_number in (1024,1031):
   self.record_readback(record,kind,number,member,result.value,result.received_utc,result.source,
                        error=result.error_number or None,client_tx=result.client_transaction_id,
                        server_tx=result.server_transaction_id)
 def view(self,record):
  if record['id'] in self.identities and self.identities[record['id']]!=_identity(record):self.forget(record['id'])
  # Legacy expert lifecycle routes share the same verified readbacks. A newer
  # confirmed false observation must also supersede this collector's cached true.
  for g in self.snapshots.get(record['id'],{}).get('groups',[]):
   owner=self.service._live if (g['device_type'],g['number'])==('telescope',0) else self.service._equipment.owners.get((g['device_type'],g['number']))
   link=owner.links.get(record['id'],{}) if owner else {};p=g['properties'].get('connected',{})
   stamp=p.get('attempted_at')
   if link.get('connected') is False and link.get('error') is None and link.get('observed_at') and (not stamp or datetime.fromisoformat(link['observed_at'])>datetime.fromisoformat(stamp)):
    self.connection_readback(record,g['device_type'],g['number'],link)
  snapshot=deepcopy(self.snapshots.get(record['id']))
  if not snapshot:
   snapshot=dict(generation=0,state='not_checked',started_at=None,finished_at=None,requests=0,groups=[dict(key=f"{d['device_type']}:{d['number']}",**d,properties={},connection_lost=False) for d in record['alpaca']['interfaces']],outcome='not_checked')
  now=datetime.now(timezone.utc)
  for g in snapshot['groups']:
   for member,p in g['properties'].items():
    sample=p['last_success'];age=max(0,(now-datetime.fromisoformat(sample['received_at'])).total_seconds()) if sample else None
    ttl=600 if p['cache_policy']=='static' else 30 if (g['device_type'],g['number']) in (('telescope',0),('camera',0)) else 120
    p.update(value=None,age_seconds=round(age,1) if age is not None else None,fresh_for_seconds=ttl)
    p['state']='unsupported' if p['outcome'] in ('not_implemented','capability_false') else 'connection_required' if p['outcome'] in ('not_connected','disconnected','relative_position_unavailable') else 'not_verified' if p['outcome'] in ('not_read','connection_unknown','capability_unavailable') else 'not_exposed' if p['outcome']=='channel_not_advertised' else 'unavailable'
    if p['outcome']=='success' and sample:
     p['state']='stale' if age>=ttl else 'cached' if p['cache_policy']=='static' else 'available'
     if p['state'] in ('cached','available'):p['value']=sample['value']
   connection=g['properties'].get('connected',{})
   if g['connection_lost'] and connection:
    connection.update(value=None,state='connection_unknown',invalidated_at=g.get('connection_lost_at'))
   g['device_connected']=connection.get('value') if connection.get('state')=='available' else None
   for p in g['properties'].values():
    if p['requires_connection'] and g['device_connected'] is not True and p['state'] in ('available','cached'):
     p.update(value=None,state='connection_required')
   g['status']='checking' if snapshot['state']=='running' and not g['properties'] else 'responding' if g['device_connected'] is True else 'disconnected' if g['device_connected'] is False else 'unavailable'
   g['availability']='connection_required' if g['device_connected'] is False else 'responding' if g['device_connected'] is True else 'stale' if connection.get('state')=='stale' else 'unavailable' if connection.get('network_attempted') else 'advertised'
   g['telemetry_interrupted']=g['device_connected'] is True and interrupted_reading(g)
   if g['telemetry_interrupted']:
    g.update(status='unavailable',availability='unavailable')
   g['read_only_observation']=g['device_connected'] is True
   passive=g.get('passive_mount')
   if passive:
    last_link=(connection.get('last_success') or {}).get('value')
    if g['device_connected'] is not False and not (connection.get('state')=='stale' and last_link is False):
     g.pop('passive_mount')
    else:
     age=max(0,(now-datetime.fromisoformat(passive['observed_at'])).total_seconds())
     passive.update(age_seconds=round(age,1),stale=age>=PASSIVE_MOUNT_TTL)
  project_camera_groups(record,snapshot['groups'])
  return snapshot
 def run(self,record,*,mode,cancel,budget,target=None):
  """One serial worker, shared session budget/lease, progressive generation-safe publication."""
  key=record['id'];endpoint=AlpacaEndpoint(record['ip'],record['port'])
  with self.service.lock:
   signature=_identity(record)
   if self.identities.get(key)!=signature:self.forget(key)
   self.identities[key]=signature
   self.generation+=1;generation=self.generation
   old=self.snapshots.get(key,{})
   advertised={f"{d['device_type']}:{d['number']}":d for d in record['alpaca']['interfaces']}
   groups=[g for g in deepcopy(old.get('groups',[])) if g['key'] in advertised];bykey={g['key']:g for g in groups}
   for g in groups:
    g['name']=advertised[g['key']]['name']
    if mode=='state':g.pop('passive_mount',None)
    for p in g['properties'].values():p['network_attempted']=False
   for d in record['alpaca']['interfaces']:
    identity=f"{d['device_type']}:{d['number']}"
    if identity not in bykey:
     g=dict(key=identity,**d,connection_lost=False,properties={});groups.append(g);bykey[identity]=g
   snapshot=dict(generation=generation,state='running',started_at=utc(),finished_at=None,requests=0,groups=groups,outcome='complete')
   self.snapshots[key]=deepcopy(snapshot)
  retired=False
  def publish():
   nonlocal retired
   with self.service.lock:
    if cancel.is_set() or self.generation!=generation or not any(r['id']==key and _identity(r)==signature for r in self.service._store['devices']):retired=True;return False
    self.snapshots[key]=deepcopy(snapshot);return True
  ordered=sorted(groups,key=lambda g:({'telescope':0,'camera':1,'focuser':2,'filterwheel':3,'switch':4}.get(g['device_type'],5),g['number']))
  snapshot['groups']=ordered
  slow=mode!='poll' or time.monotonic()>=self.slow_due.get(key,0)
  # Core telemetry always comes first. Rotate optional interfaces on slow passes
  # so a request ceiling cannot indefinitely starve the last advertised interface.
  core=[g for g in ordered if (g['device_type'],g['number']) in (('telescope',0),('camera',0))]
  optional=[g for g in ordered if g not in core]
  if slow and optional:
   offset=self.optional_cursor.get(key,0)%len(optional)
   ordered=core+optional[offset:]+optional[:offset]
   self.optional_cursor[key]=(offset+1)%len(optional)
  count_limit=28 if mode=='poll' else 20 if mode in ('details','capabilities') else 64
  for g in ordered:
   kind,number=g['device_type'],g['number']
   if mode=='poll' and time.monotonic()<self.backoff.get((key,g['key']),0):continue
   if target and (kind,number)!=target:continue
   if mode=='poll' and not slow and (kind,number) not in (('telescope',0),('camera',0)):continue
   if number>255:continue
   dynamic=tuple(m for m in SUMMARY.get(kind,()) if not static(m))
   if mode=='poll' and (kind,number)==('telescope',0) and not slow:dynamic=('slewing','tracking','atpark','rightascension','declination','altitude','azimuth')
   members=('connected',)+(DETAILS.get(kind,()) if mode=='details' else META+SUMMARY.get(kind,()) if mode in ('summary','state') or mode=='poll' and slow else dynamic)
   passive_check=mode=='state' and (kind,number,record.get('model_key'))==('telescope',0,'s30-pro')
   if mode=='state' and (kind,number)==('telescope',0):
    # Put current state and the capabilities shown beside it ahead of
    # descriptive metadata in the bounded first inspection.
    pose=PASSIVE_MOUNT_FIELDS if passive_check else ('athome',)
    members=tuple(dict.fromkeys(('connected','driverversion',*pose,*SUMMARY[kind],*MOUNT_STATE_CAPABILITIES,*META)))
   if kind=='camera' and number==1 and record.get('model_key')=='s30-pro' and camera_role(record,number)=='wide_angle':
    if mode in ('summary','details') or slow:members=members[:1]+('name','description')+members[1:]
   if kind=='switch':
    count=(g['properties'].get('maxswitch',{}).get('last_success') or {}).get('value',2)
    channels=tuple(f'{m}:{i}' for i in range(min(count,MAX_SWITCH_CHANNELS)) for m in ('getswitchname','getswitchdescription','canwrite','minswitchvalue','maxswitchvalue','switchstep','getswitch','getswitchvalue'))
    offset=g.get('channel_cursor',0)%len(channels) if channels else 0
    members=('connected',)+META+('maxswitch',)+channels[offset:]+channels[:offset]
   if mode=='capabilities' and kind in ('camera','telescope'):
    from .hardware_capabilities import CAMERA_FIELDS,MOUNT_FIELDS
    members=tuple(dict.fromkeys(('connected',*META)+ (CAMERA_FIELDS if kind=='camera' else MOUNT_FIELDS)))
   planned=[]
   for member in members:
    p=g['properties'].setdefault(member,reading(kind,number,member));p['network_attempted']=False
    sample=p['last_success'];age=(datetime.now(timezone.utc)-datetime.fromisoformat(sample['received_at'])).total_seconds() if sample else None
    if mode=='poll' and time.monotonic()<self.backoff.get((key,g['key'],member),0):continue
    fresh_check=passive_check and member in ('driverversion',*PASSIVE_MOUNT_FIELDS)
    if not fresh_check and (p['outcome']=='not_implemented' or p['cache_policy']=='static' and p['outcome']=='success' and age is not None and age<600):continue
    planned.append(member)
   if mode=='capabilities' and len(planned)>20:
    fixed=[m for m in planned if m in ('connected',*META)]
    rotating=[m for m in planned if m not in fixed]
    cursor=g.get('details_cursor',0)%len(rotating) if rotating else 0
    room=20-len(fixed)
    planned=fixed+(rotating[cursor:]+rotating[:cursor])[:room]
    g['details_cursor']=(cursor+room)%len(rotating) if rotating else 0
   planned=planned[:20] # One connection and at most twenty permitted GETs per group.
   if not planned:continue
   paths=tuple(g['properties'][m]['path'] for m in planned)
   permit=ReadPermit(endpoint,paths,True,confirmation_token(endpoint,paths,20),20)
   failures=0;connected=None
   passive=None
   with self.service._setup.client_factory(endpoint,permit=permit) as client:
    client.use_verified_inventory(tuple(AlpacaDevice(d['device_type'],d['number'],d['name']) for d in record['alpaca']['interfaces']),tuple(record['alpaca']['api_versions']))
    device=next(d for d in client.devices if (d.device_type,d.number)==(kind,number))
    for member in planned:
     if retired or self.generation!=generation or cancel.is_set() or time.monotonic()>=budget.deadline or snapshot['requests']>=count_limit or budget.requests>=budget.limit:break
     p=g['properties'][member]
     passive_member=passive is not None and member in PASSIVE_MOUNT_FIELDS
     if p['requires_connection'] and connected is not True and not passive_member:
      p['outcome']='disconnected' if connected is False else 'connection_unknown';publish();continue
     if kind=='camera' and member=='coolerpower':
      cap=g['properties'].get('cangetcoolerpower',{});sample=cap.get('last_success') if cap.get('outcome')=='success' else None
      supported=sample and sample['value'] is True and (datetime.now(timezone.utc)-datetime.fromisoformat(sample['received_at'])).total_seconds()<600
      if not supported:
       p['outcome']='capability_false' if sample and sample['value'] is False else 'capability_unavailable';publish();continue
     if kind=='camera' and number==0 and member=='heatsinktemperature' and record.get('model_key')=='s30-pro' and (g['properties'].get('driverversion',{}).get('last_success') or {}).get('value')=='1.3.1-1':
      p.update(outcome='not_implemented',error_number=1024,source='historical_hardware_evidence',evidence='phase-1ae-camera0-independent');publish();continue
     if kind=='focuser' and member=='position' and (g['properties'].get('absolute',{}).get('last_success') or {}).get('value') is not True:
      p['outcome']='relative_position_unavailable';publish();continue
     if ':' in member:
      count=g['properties'].get('maxswitch',{});sample=count.get('last_success') if count.get('outcome')=='success' else None
      if not sample:p['outcome']='capability_unavailable';publish();continue
      if int(member.split(':')[1])>=sample['value']:p['outcome']='channel_not_advertised';publish();continue
     client.timeout=min(5,max(.001,budget.deadline-time.monotonic()))
     if not passive_member:p['attempted_at']=utc()
     before=budget.requests
     from .alpaca_connection import read_interface_property
     result = read_interface_property(self.service, record, client, device, member)
     if result.network_attempted and budget.requests==before:
      snapshot['outcome']='bounded_partial';break # Local budget refusal is not a failed device read.
     snapshot['requests']+=int(result.network_attempted)
     if cancel.is_set() or self.generation!=generation:break
     if passive_member:
      passive['outcomes'][member]=result.outcome
      if result.outcome=='success':
       passive['values'][member]=result.value
      elif result.outcome not in ('not_implemented','alpaca_error','invalid_value'):
       failures+=1
       if failures>=2:break
      # Do not feed unowned pose values into the connected telemetry,
      # capability cache, or the acquisition and motion state machines.
      continue
     if kind=='switch' and ':' in member:g['channel_cursor']=(channels.index(member)+1)%len(channels)
     p.update(outcome=result.outcome,error_number=result.error_number,source=result.source,network_attempted=result.network_attempted,
      client_transaction_id=result.client_transaction_id,server_transaction_id=result.server_transaction_id)
     if result.outcome=='success':
      self.backoff.pop((key,g['key'],member),None)
      if member=='driverversion' and p['last_success'] and p['last_success']['value']!=result.value:
       # A firmware/driver update may implement previously rejected properties.
       # Invalidate observations, not connection authority, and requalify on a
       # subsequent bounded pass rather than repeatedly retrying unsupported GETs.
       for name,old_reading in g['properties'].items():
        if name not in ('connected',*META):
         old_reading.update(outcome='not_read',last_success=None,error_number=None,source='not_observed',network_attempted=False)
      p['last_success']=dict(value=result.value,received_at=result.received_utc,source=result.source)
      if member=='connected':
       reconcile_connection(g,member,result.received_utc,result.value,None)
       connected=None if g['connection_lost'] else result.value
      if member=='driverversion' and passive_check and connected is False and result.value=='1.3.4':
       passive=dict(driver=result.value,observed_at=result.received_utc,source=result.source,
                    values={},outcomes={})
      if member=='slewing' and result.value is True or member=='camerastate' and result.value in (1,2,3,4,5) or member=='ismoving' and result.value is True:
       snapshot['outcome']='activity_detected';publish();break
     elif result.error_number==1031:
      if p['requires_connection'] and connected is True:
       reconcile_connection(g,member,result.received_utc,None,1031)
       connected=None;failures+=1
     elif result.outcome not in ('not_implemented','alpaca_error','invalid_value'):failures+=1
     if member!='connected' and result.outcome not in ('success','not_implemented'):self.backoff[(key,g['key'],member)]=time.monotonic()+60
     if not publish():break
     if failures>=2 or member=='connected' and failures:break
   if passive and not cancel.is_set() and not retired:
    g['passive_mount']=passive
   if connected is None or failures>=2 or g['connection_lost']:self.backoff[(key,g['key'])]=time.monotonic()+60
   else:self.backoff.pop((key,g['key']),None)
   if snapshot['outcome']=='activity_detected' or cancel.is_set() or retired:break
  snapshot.update(state='complete',finished_at=utc())
  if cancel.is_set():snapshot['outcome']='cancelled'
  elif time.monotonic()>=budget.deadline or snapshot['requests']>=count_limit or budget.requests>=budget.limit:snapshot['outcome']='bounded_partial'
  # Cancelled late replies never replace a newer generation or refresh cached evidence.
  with self.service.lock:
   if self.generation==generation and key in self.snapshots and self.identities.get(key)==signature and any(r['id']==key and _identity(r)==signature for r in self.service._store['devices']):
    if cancel.is_set():self.snapshots[key].update(state='complete',outcome='cancelled',finished_at=utc())
    else:self.snapshots[key]=deepcopy(snapshot)
  if slow:self.slow_due[key]=time.monotonic()+60
  return self.view(record)

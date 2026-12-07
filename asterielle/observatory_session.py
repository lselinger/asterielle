# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""One deliberate logical session, independent interface owners, one read-only scheduler."""
from copy import deepcopy
from datetime import datetime,timezone
from threading import Event,Lock,Thread
import re
import logging
import time

from .alpaca import AlpacaError

def utc():return datetime.now(timezone.utc).isoformat()


class OperationBudget:
    def __init__(self,record,action,limit,seconds,cancel,*,preview_camera=None,preview_native=False,
                 prepare_live_view=False):
        self.endpoint=(record['ip'],record['port']);self.action=action;self.limit=limit
        self.deadline=time.monotonic()+seconds;self.cancel=cancel;self.requests=0
        self.lock=Lock();self.inflight=False;self.history=[]
        self.preview_camera=preview_camera
        self.preview_native=preview_native
        self.prepare_live_view=prepare_live_view
    def call(self,raw,method,endpoint,path,timeout,invoke):
        base=path.partition('?')[0]
        management=base in ('/management/v1/configureddevices','/management/v1/description','/management/apiversions')
        telescope=re.fullmatch(r'/api/v1/telescope/0/(?:connected|interfaceversion|tracking|slewing|rightascension|declination|atpark|equatorialsystem|altitude|azimuth)',base)
        camera=re.fullmatch(r'/api/v1/camera/0/(?:connected|interfaceversion|camerastate|ccdtemperature|sensorname|cameraxsize|cameraysize)',base)
        allowed=method in ('GET','PUT') and bool(management or telescope or camera)
        if self.action=='session_field_camera':
            from .acquisition import allowed as acquisition_allowed
            allowed=(acquisition_allowed(method,base,0,workbench=True) or
                     (method,base) in {('GET','/api/v1/camera/0/canabortexposure'),
                                      ('PUT','/api/v1/camera/0/abortexposure'),
                                      ('GET','/api/v1/filterwheel/0/names'),('GET','/api/v1/filterwheel/0/position')})
        if self.action=='session_acquire':
            from .acquisition import allowed as acquisition_allowed
            allowed=acquisition_allowed(method,base,self.preview_camera)
        if self.action=='session_workbench_photo':
            from .acquisition import allowed as acquisition_allowed
            allowed=acquisition_allowed(method,base,0,workbench=True) or (
                method=='GET' and (management or base=='/api/v1/camera/0/interfaceversion')
                or method=='PUT' and base=='/api/v1/camera/0/connected')
        if self.action in ('session_image_status','session_qualify_exposure'):
            from .first_light_qualification import plan
            paths=({path for _,path in plan(self.preview_camera,'frame')} if self.action=='session_qualify_exposure'
                   else {f'/api/v1/camera/{self.preview_camera}/'+name for name in ('connected','camerastate','interfaceversion','driverversion','imageready')})
            allowed=method=='GET' and base in paths
        if self.action=='session_preview_existing':
            prefix=f'/api/v1/camera/{self.preview_camera}/'
            members=('connected','camerastate','imageready','imagearray')
            if self.preview_native:members+=('interfaceversion','driverversion')
            allowed=(type(self.preview_camera) is int and self.preview_camera in (0,1) and method=='GET'
                     and base in {prefix+name for name in members})
        if self.action in ('session_arm_open','session_arm_close') and method=='PUT' and base in ('/api/v1/camera/1/connected','/api/v1/camera/0/connected'):allowed=True
        if self.action=='session_recover_idle' and method=='PUT' and base in ('/api/v1/camera/1/connected','/api/v1/camera/0/connected','/api/v1/telescope/0/connected'):allowed=True
        if method in ('GET','PUT') and self.action in ('session_wide_camera_connect','session_wide_camera_disconnect','session_disconnect','session_reconcile','session_review') and base=='/api/v1/camera/1/connected':allowed=True
        if self.prepare_live_view and self.action=='session_disconnect' and method=='GET' and base=='/api/v1/camera/1/camerastate':allowed=True
        if self.action in ('session_read_state','session_inspect','session_capabilities','session_capability_matrix','session_observe_poll','session_guided_connect','session_guided_continue','session_camera_connect','session_wide_camera_connect','session_wide_camera_disconnect','session_recover_idle','session_arm_open','session_arm_close') and method=='GET':
            from .alpaca import _validate_path
            from urllib.parse import parse_qs
            query=parse_qs(path.partition('?')[2])
            try:_validate_path(base+('?Id='+query['Id'][0] if 'Id' in query else ''));allowed=True
            except (ValueError,KeyError,IndexError):allowed=False
        with self.lock:
            if self.action in ('session_arm_open','session_arm_close') and method=='PUT' and base not in ('/api/v1/camera/0/connected','/api/v1/camera/1/connected'):raise AlpacaError('arm_preparation_camera_disconnect_only')
            if self.action in ('session_camera_connect','session_camera_disconnect') and method=='PUT' and base!='/api/v1/camera/0/connected':raise AlpacaError('camera_only_setter_scope')
            if self.action in ('session_wide_camera_connect','session_wide_camera_disconnect') and method=='PUT' and base!='/api/v1/camera/1/connected':raise AlpacaError('wide_camera_only_setter_scope')
            if self.action in ('session_reconcile','session_review') and (method!='GET' or not base.endswith('/connected')):
                raise AlpacaError('connection_check_scope')
            if (not allowed or (endpoint.host,endpoint.port)!=self.endpoint or self.inflight or self.cancel.is_set()
                    or self.requests>=self.limit or time.monotonic()>=self.deadline):raise AlpacaError('session_budget_or_scope')
            if method=='PUT' and self.action not in ('session_acquire','session_workbench_photo','session_field_camera') and (self.action not in ('session_connect','session_disconnect','session_guided_connect','session_guided_continue','session_camera_connect','session_camera_disconnect','session_wide_camera_connect','session_wide_camera_disconnect','session_recover_idle','session_arm_open','session_arm_close') or not base.endswith('/connected')):
                raise AlpacaError('session_setter_refused')
            self.requests+=1;self.inflight=True;bounded=min(5,timeout,self.deadline-time.monotonic())
        try:return invoke(bounded)
        finally:
            with self.lock:
                self.inflight=False;self.history.append(dict(method=method,path=base,at=utc(),closed=raw.closed,bytes=raw.received))


class SessionTransport:
    """Decorates existing transports; never implements a socket or response parser."""
    def __init__(self,service,raw):self.service,self.raw=service,raw;self.fixture_only=getattr(raw,'fixture_only',None) is True
    @property
    def received(self):return self.raw.received
    @property
    def closed(self):return self.raw.closed
    def call(self,method,endpoint,path,timeout,invoke):
        session=getattr(self.service,'_session',None);budget=session.budget if session else None
        started=time.monotonic()
        contacted=False
        def measured(t):
            nonlocal contacted
            contacted=True
            return invoke(t)
        try:
            result=budget.call(self.raw,method,endpoint,path,timeout,measured) if budget else measured(timeout)
        except Exception as error:
            if contacted:
                self.service._contacts.record(endpoint,started,False,self.fixture_only)
                logging.getLogger('asterielle.hardware').warning('Hardware communication failed: %s %s (%s)',method,path.partition('?')[0],type(error).__name__)
            raise
        if contacted:self.service._contacts.record(endpoint,started,True,self.fixture_only)
        return result
    def get(self,endpoint,path,timeout):return self.call('GET',endpoint,path,timeout,lambda t:self.raw.get(endpoint,path,t))
    def set_connected(self,endpoint,value,transaction,timeout):
        return self.call('PUT',endpoint,'/api/v1/telescope/0/connected',timeout,lambda t:self.raw.set_connected(endpoint,value,transaction,t))
    def set_interface_connected(self,endpoint,kind,number,value,transaction,timeout):
        session=self.service._session
        if session.budget and session.budget.action in ('session_arm_open','session_arm_close') and value is not False:raise AlpacaError('arm_preparation_disconnect_only')
        if (kind=='camera' and number==1 and value is True and session.budget
                and session.budget.action=='session_wide_camera_connect'
                and not session.wide_core_observation_current(session.profile_id)):
            raise AlpacaError('wide_camera_core_observation_expired')
        return self.call('PUT',endpoint,f'/api/v1/{kind}/{number}/connected',timeout,lambda t:self.raw.set_interface_connected(endpoint,kind,number,value,transaction,t))


class ObservatorySession:
    def __init__(self,service,*,scheduler=True,poll_limit=None):
        if poll_limit is not None and (type(poll_limit) is not int or not 0<=poll_limit<=20):raise ValueError('Bounded polling limit must be 0–20')
        self.poll_limit=poll_limit;self.poll_count=0
        self.service=service;self.scheduler=scheduler;self.clock=time.monotonic
        self.profile_id=None;self.active=False;self.automatic=True;self.paused=False;self.safety=False
        self._automatic_revision=0
        self.job=None;self.thread=None;self.ticker=None;self.stop=Event();self.cancel=Event();self.budget=None
        self._wide_core_proof=None
        self.read_retry=False
        self.samples={};self.unsupported=set();self.clients={};self.due=0;self.failures=0;self.error=None;self.history=[];self.pending_disconnect=None;self.guided={};self.observation=False;self.target=None
    def busy(self):return bool(self.job and self.job['state']=='running')
    def owned(self,record):
        result=[]
        if self.service._live.owns(record):result.append(('telescope',0))
        for number in (0,1):
            camera=self.service._equipment.owners.get(('camera',number))
            if camera and camera.owns(record):result.append(('camera',number))
        return result
    def _record(self,key):
        r=self.service._record(key)
        if r['source']!='alpaca':raise ValueError('Remembered native Alpaca profile required')
        return r
    def _event(self,text):
        self.history=(self.history+[dict(at=utc(),message=text)])[-20:]
        logging.getLogger('asterielle.lifecycle').info('%s',text)
    def visible(self):
        now=self.clock();self.clients={k:v for k,v in self.clients.items() if v['expires']>now}
        return any(v['profile_id']==self.profile_id for v in self.clients.values())
    def recovery(self, record):
        """Local evidence only: activity, driver state and authority are separate."""
        key=record['id'];rows=[];unmatched=False
        owners=[self.service._live,*self.service._equipment.owners.values()]
        for owner in owners:
            if owner.marker.exists() or owner.marker.is_symlink():
                try:
                    guard=owner.marker_data()
                    matches=guard['profile_id']==key or (guard.get('ip'),guard.get('port'))==(record['ip'],record['port'])
                    unmatched|=not matches
                except (OSError,ValueError,KeyError,TypeError):unmatched=True
            proof=owner.ownership(record);link=owner.links.get(key,owner.empty())
            primary=owner is self.service._live or (owner.kind=='camera' and owner.number==0 and any(d['device_type']=='camera' and d['number']==0 for d in record['alpaca']['interfaces']))
            if not primary and proof['status']=='none' and link['phase']!='safety_stop':continue
            age=max(0,(datetime.now(timezone.utc)-datetime.fromisoformat(link['observed_at'])).total_seconds()) if link['observed_at'] else None
            rows.append(dict(interface=f'{owner.kind}:{owner.number}',connected=link['connected'],
                             ownership=proof['status'],observed_at=link['observed_at'],age_seconds=age,
                             safety_stop=link['phase']=='safety_stop',error=link['error']))
        safety=(self.profile_id==key and self.safety) or any(r['safety_stop'] for r in rows)
        unknown=any(r['ownership']=='unknown' for r in rows)
        failed=bool(self.profile_id==key and self.error and not self.owned(record))
        other=[r['interface'] for r in rows if r['interface'] not in ('telescope:0','camera:0')]
        from .camera_observation import wide_camera_identity
        unhandled=[name for name in other if name!='camera:1' or not wide_camera_identity(record)]
        return dict(required=bool(safety or unmatched or unknown or failed or unhandled),other_interfaces=other,
            kind='safety_stop' if safety else 'unmatched_record' if unmatched else 'unknown_connection' if unknown else 'check_failed' if failed else 'none',
            physical_activity='not_established_by_connection_state',interfaces=rows,
            unmatched_record=unmatched,can_forget=not safety and not self.busy() and not any(o.busy() and o.job['record_id']==key for o in owners) and not any(o.owns(record) for o in owners))
    def view(self,key=None):
        from .alpaca_telemetry import view
        visible=self.visible();record=self._record(key) if key else None
        owns=self.owned(record) if record else []
        running=self.active and self.profile_id==key
        relevant=self.profile_id==key or bool(self.job and self.job['record_id']==key)
        unresolved=bool(record and any(o.links.get(key,{}).get('intent','none')!='none' or o.links.get(key,{}).get('connected') is True
                       for o in [self.service._live,*self.service._equipment.owners.values()]))
        core_owned=sum(item in (('telescope',0),('camera',0)) for item in owns)
        status=('connecting' if self.busy() and self.job['record_id']==key and self.job['action'] in ('session_connect','session_guided_connect','session_guided_continue','session_camera_connect','session_wide_camera_connect') else
                'disconnecting' if self.busy() and self.job['record_id']==key and self.job['action'] in ('session_disconnect','session_camera_disconnect','session_wide_camera_disconnect') else
                'attention' if (relevant and self.safety) else
                'connected' if core_owned==2 else 'partial' if owns else 'attention' if unresolved else 'disconnected')
        recovery=self.recovery(record) if record else None
        if recovery and recovery['required'] and not owns and status=='disconnected':status='attention'
        telemetry=view(record,self.samples.get(key),verified=bool(record and running and owns)) if record else None
        if telemetry:
            if status in ('connected','partial') and any(g['properties']['connected']['state']=='stale' for g in telemetry['groups'] if (g['device_type'],g['number']) in owns):status='stale'
            for group in telemetry['groups']:
                if (group['device_type'],group['number']) not in owns:
                    for p in group['properties'].values():p.update(value=None,state='unavailable')
        if record and self.observation and self.profile_id==key:
            telemetry=self.service._inspector.view(record)
            if status not in ('connecting','disconnecting') and not self.safety:
                core=[g for g in telemetry['groups'] if (g['device_type'],g['number']) in (('telescope',0),('camera',0))]
                connected=sum(g['device_connected'] is True for g in core)
                stale=any(g['properties'].get('connected',{}).get('state')=='stale' for g in core)
                disconnected=bool(core) and all(g['device_connected'] is False for g in core)
                status='connected' if connected==2 else 'partial' if connected else 'stale' if stale else 'disconnected' if disconnected else 'attention'
        observe=getattr(self.service,'immediate_observing',None)
        control_blocked=bool(record and observe and getattr(getattr(observe,'adapter',None),'key',None)==key
                             and observe.state['phase']=='action_required')
        control_state = ('attention' if control_blocked or status == 'connected' and core_owned != 2 else status)
        result=dict(control_blocked=control_blocked,control_state=control_state,profile_id=self.profile_id,active=running,state=status,automatic=self.automatic,
            observation_session=self.observation and self.profile_id==key,
            supervised_poll_limit=self.poll_limit,automatic_cycles=self.poll_count,
            polling='stopped' if self.safety or not running else 'paused' if self.paused or not self.automatic or not visible else 'backoff' if self.failures else 'watching',
            next_read_seconds=max(0,round(self.due-self.clock(),1)) if running and visible else None,
            interval_seconds=15 if self.observation else min(60,10*2**min(self.failures,3)),owned_interfaces=[f'{k}:{n}' for k,n in owns],
            error=self.error if relevant else None,safety_stop=recovery['kind']=='safety_stop' if recovery else False,recovery=recovery,
            guided=deepcopy(self.guided) if self.guided.get('record_id')==key else {},
            job=deepcopy(self.job) if relevant else None,history=deepcopy(self.history) if relevant else [],telemetry=telemetry,
            unsupported_paths=sorted(self.unsupported) if relevant else [],visible_views=len(self.clients))
        from .observatory_readiness import readiness
        result['readiness']=readiness(result)
        result['optional_camera']=self._wide_control(record) if record else None
        result['telephoto_disconnect_enabled']=self._telephoto_disconnect_enabled(record)
        result['idle_connection_recovery']=dict(available=bool(self.service.experimental_motion and record and record['model_key']=='s30-pro' and not owns and recovery and recovery['kind'] not in ('safety_stop','unmatched_record')),report=deepcopy(getattr(self,'idle_recovery_report',None)) if relevant else None)
        return result
    def _telephoto_disconnect_enabled(self,record):
        # Arm/manual mode needs the same explicit idle camera cleanup as pointing.
        # This exposes an existing action; ownership and fresh admission remain below.
        return bool(record and record['model_key']=='s30-pro' and
                    (self.service.supervised_pointing or self.service.experimental_motion))
    def _wide_control(self,record):
        from .camera_observation import qualified_wide_camera,wide_camera_identity
        group=next((g for g in self.service._inspector.view(record)['groups'] if g['device_type']=='camera' and g['number']==1),None)
        if not group or not wide_camera_identity(record):return None
        owner=self.service._equipment.owners.get(('camera',1));owned=bool(owner and owner.owns(record))
        local_link=owner.links.get(record['id'],{}) if owner else {}
        optional_job=self.job if self.job and self.job['record_id']==record['id'] and self.job['action'] in ('session_wide_camera_connect','session_wide_camera_disconnect') else None
        error=local_link.get('error') or (self.error if optional_job else None)
        if error=='already_connected_no_takeover':error=None  # Expected read-only observation, retained in raw diagnostics.
        return dict(number=1,owned=owned,qualified=qualified_wide_camera(record,group['properties']),
                    connected=group['device_connected'],busy=self.busy(),
                    pending=optional_job['action'] if optional_job and self.busy() else None,
                    error=error,requires_idle_core=True)
    def action(self,value,*,observing=False,field_handoff=None,independent_recovery=False):
        action=value.get('action');fields={'session_connect':{'action','id'},'session_disconnect':{'action','id'},
            'session_refresh':{'action','id'},'session_stop':{'action','id'},'session_auto':{'action','id','enabled'},
            'session_view':{'action','id','view_id','visible'},'session_reconcile':{'action','id'},
            'session_arm_open':{'action','id','supervised','no_other_controller'},'session_arm_close':{'action','id','supervised','no_other_controller'},
            'session_recover_idle':{'action','id','supervised','no_other_controller'},
            'session_review':{'action','id','confirmed_idle'},'session_guided_connect':{'action','id'},
            'session_guided_continue':{'action','id','after_restart'},'session_inspect':{'action','id'},'session_read_state':{'action','id'},
            'session_capabilities':{'action','id','device_type','number'},'session_capability_matrix':{'action','id','device_type','number'},'session_end_observation':{'action','id'},'session_camera_connect':{'action','id'},
            'session_camera_disconnect':{'action','id'},'session_wide_camera_connect':{'action','id'},'session_wide_camera_disconnect':{'action','id'},
            'session_preview_existing':{'action','id','number'},
            'session_image_status':{'action','id','number'},
            'session_qualify_exposure':{'action','id','number','confirmed','dry_run_confirmed'},
            'session_accept_first_light':{'action','id','number','confirmed'},
            'session_acquire':{'action','id','selection','confirmed'}}
        allowed_fields=fields.get(action,set())|({'preserve_existing'} if action=='session_acquire' and 'preserve_existing' in value else set())
        mount_only=value.get('mount_only',False) if action=='session_connect' else False
        if action=='session_connect' and 'mount_only' in value:
            if type(mount_only) is not bool:raise ValueError('Mount-only selection must be boolean')
            allowed_fields=allowed_fields|{'mount_only'}
        if action not in fields or set(value)!=allowed_fields:raise ValueError('Exact observatory action required')
        with self.service.lock:
            if self.service._stopped or self.service._resetting:raise RuntimeError('Observatory unavailable')
            record=self._record(value['id']);key=record['id']
            if action=='session_view':
                if type(value['view_id']) is not str or not re.fullmatch(r'[a-zA-Z0-9_-]{8,64}',value['view_id']) or type(value['visible']) is not bool:raise ValueError('Bounded view registration required')
                self.visible()
                if value['visible']:
                    if len(self.clients)>=8 and value['view_id'] not in self.clients:raise RuntimeError('Too many active views')
                    self.clients[value['view_id']]=dict(profile_id=key,expires=self.clock()+20)
                else:self.clients.pop(value['view_id'],None)
                return self.service.snapshot()
            if action=='session_stop':
                self._automatic_revision+=1
                self.paused=True;self.automatic=False;self.cancel.set()
                for owner in [self.service._live,*self.service._equipment.owners.values()]:
                    if owner.busy():owner.cancel.set()
                arm=self.service._native_arm
                if self.busy() and self.job['action'] in ('session_arm_open','session_arm_close') and arm.busy() and arm.state['profile_id']==key:
                    arm.action(dict(action='native_arm_cancel',id=key,operation_id=arm.state['operation_id']))
                self._event('Automatic observation paused. No motor stop or disconnect sent.')
                return self.service.snapshot()
            if action=='session_end_observation':
                if self.busy():raise RuntimeError('Stop pending observation requests first')
                if self.owned(record):raise PermissionError('Disconnect locally opened interfaces explicitly')
                self.active=False;self.automatic=False;self.paused=True;self._event('Observation ended. Device connections were left unchanged.')
                return self.service.snapshot()
            if action=='session_auto':
                if type(value['enabled']) is not bool or key!=self.profile_id or not self.active:raise ValueError('An existing live session is required')
                if self.safety:raise PermissionError('Inspect the safety stop before further requests')
                self._automatic_revision+=1
                self.automatic=value['enabled'];self.paused=not value['enabled']
                return self.service.snapshot()
            if self.busy() and action=='session_disconnect' and self.job['record_id']==key and self.job['action'] in ('session_poll','session_refresh','session_observe_poll','session_preview_existing','session_image_status','session_qualify_exposure'):
                self.cancel.set();self.automatic=False;self.paused=True;self.pending_disconnect=key
                return self.service.snapshot()
            if self.busy() or self.service._live.busy() or self.service._equipment.busy() or self.service._hardware_lease is not None or self.service._setup.job and self.service._setup.job['state'] in ('running','cancelling'):
                raise RuntimeError('An equipment operation is already pending')
            motion = self.service._motion
            if motion.unsafe() and not (action == 'session_guided_connect' and not self.safety
                                       and motion.released_marker(record) is not None):
                raise PermissionError('Check the telescope and verify that the previous movement has stopped.')
            if self.active and self.profile_id!=key:raise PermissionError('Disconnect the current telescope first')
            if action in ('session_read_state','session_inspect','session_capabilities','session_capability_matrix'):
                if self.safety:raise PermissionError('Inspect the safety stop before further hardware requests')
                self.target=None
                if action in ('session_capabilities','session_capability_matrix'):
                    if type(value['number']) is not int or not any((d['device_type'],d['number'])==(value['device_type'],value['number']) for d in record['alpaca']['interfaces']):raise ValueError('Advertised interface required')
                    self.target=(value['device_type'],value['number'])
                self._start(action,key,observing=observing);return self.service.snapshot()
            if action in ('session_reconcile','session_review'):
                if action=='session_review' and value['confirmed_idle'] is not True:raise PermissionError('Inspect the telescope and confirm it is stationary and not acquiring before a read-only review')
                if self.recovery(record)['kind']=='safety_stop' and action!='session_review':raise PermissionError('Inspect the telescope before a read-only safety review')
                self._start(action,key)
                return self.service.snapshot()
            if self.safety and action!='session_connect':raise PermissionError('Safety stop: inspect the telescope; no blind cleanup')
            if action in ('session_arm_open','session_arm_close'):
                if value['supervised'] is not True or value['no_other_controller'] is not True:raise PermissionError('Explicit attended arm request and no competing controller required')
                if not (self.service.experimental_motion or observing) or record['model_key']!='s30-pro':raise PermissionError('S30 Pro arm controls are not armed')
                if self.service._native_arm.unsafe():raise PermissionError('Resolve the previous uncertain arm operation before a new request')
            if action=='session_recover_idle':
                if independent_recovery:
                    from threading import current_thread
                    observe = getattr(self.service, 'immediate_observing', None)
                    if (not observing or observe is None or current_thread() is not observe.worker
                            or observe.state['source'] != 'alpaca' or observe.state['phase'] != 'recovering'):
                        raise PermissionError('Independent recovery requires its owning Observe worker.')
                if value['supervised'] is not True or value['no_other_controller'] is not True:raise PermissionError('Attended authorization and no competing controller required')
                if not (self.service.experimental_motion or observing) or record['model_key']!='s30-pro' or self.owned(record):raise PermissionError('Recovery requires an armed idle unowned S30 Pro; use ordinary Disconnect for locally owned links')
                if self.recovery(record)['kind'] in ('safety_stop','unmatched_record'):raise PermissionError('Resolve safety stop or mismatched connection record before recovery')
            if field_handoff is not None:
                from threading import current_thread
                observe = getattr(self.service,'immediate_observing',None)
                if (action != 'session_camera_disconnect' or observe is None or observe.adapter is not field_handoff
                        or current_thread() is not observe.worker or record['id'] != field_handoff.key
                        or not field_handoff.managing_mount or record['model_key'] != 's30-pro'):
                    raise PermissionError('Camera handoff requires its owning independent Observe worker.')
            if action=='session_camera_disconnect':
                camera=self.service._equipment.owner('camera',0)
                if field_handoff is None and not self._telephoto_disconnect_enabled(record):
                    raise PermissionError('Attended arm/manual or pointing mode required')
                if not self.service._live.owns(record) or not camera.owns(record):raise PermissionError('Current local mount and Camera 0 ownership required')
            if action=='session_acquire':
                target=self.service._acquisition.prepare(record,value['selection'],value['confirmed'],preserve_existing=value.get('preserve_existing',False))
                self.automatic=False;self.paused=True
                self._start(action,key,preview=target)
                return self.service.snapshot()
            if action in ('session_image_status','session_qualify_exposure','session_accept_first_light'):
                number=value['number']
                if type(number) is not int or number not in (0,1):raise ValueError('Select one advertised camera')
                if action=='session_accept_first_light':
                    self.service._first_light.accept(record,number,value['confirmed'])
                    return self.service.snapshot()
                if action=='session_qualify_exposure':
                    if value['confirmed'] is not True or value['dry_run_confirmed'] is not True:
                        raise PermissionError('Review the dry run and confirm the current supervised transfer')
                    target=self.service._first_light.prepare(record,number)
                    self.automatic=False;self.paused=True
                else:target=self.service._first_light.target(record,number)
                self._start(action,key,preview=target)
                return self.service.snapshot()
            if action=='session_preview_existing':
                number=value['number']
                if type(number) is not int or number not in (0,1):raise ValueError('Select one advertised camera')
                preview=self.service._preview
                if preview.fixture is None and preview.qualification(record,number) is None:
                    raise PermissionError('This camera needs an explicit First Light qualification')
                if self.recovery(record)['kind']=='safety_stop':raise PermissionError('Resolve the safety stop before reading a frame')
                target=preview.context(record,number,self.service._inspector.view(record))
                if target is None:raise PermissionError('A locally owned camera is required')
                self._start(action,key,preview=target)
                return self.service.snapshot()
            if action=='session_connect' and self.safety:raise PermissionError('Resolve the safety stop before connecting')
            if action in ('session_guided_connect','session_guided_continue'):
                phase=self.guided.get('phase') if self.guided.get('record_id')==key else None
                if action=='session_guided_continue':
                    if type(value['after_restart']) is not bool or phase not in ('controller','restart') or value['after_restart']!=(phase=='restart'):
                        raise PermissionError('Follow the current recovery step before continuing')
                # A previous bookkeeping failure cannot prohibit a new read-only first contact.
            if action=='session_refresh' and not self.owned(record):raise PermissionError('No locally owned interface to refresh')
            self._start(action,key,mount_only=mount_only,observing=observing,
                        sky_handoff=field_handoff is not None and field_handoff.tracked,
                        independent_recovery=independent_recovery)
        return self.service.snapshot()
    def _start(self,action,key,*,preview=None,prepare_live_view=False,photo_duration=.05,mount_only=False,sky_handoff=False,observing=False,observing_photo=None,independent_recovery=False):
        self.cancel=Event();self.job=dict(state='running',action=action,record_id=key,requests=0,error=None,started_at=utc())
        if prepare_live_view:self.job['prepare_live_view']=True
        if observing:self.job['observing']=True
        if independent_recovery:self.job['independent_recovery']=True
        if observing_photo:self.job['observing_photo']=observing_photo
        self.thread=Thread(target=self._run,args=(action,key,preview,prepare_live_view,photo_duration,mount_only,sky_handoff),daemon=True)
        try:self.thread.start()
        except Exception:
            self.job.update(state='complete',error='worker_unavailable');raise RuntimeError('Could not start operation; no request sent') from None
    def _owner_action(self,owner,record,action,*,camera=False):
        owner.action(dict(action=action,id=record['id']),independent_camera=camera)
        owner.thread.join(96)
        if owner.thread.is_alive():self.cancel.set();raise AlpacaError('owner_worker_deadline')
        link=owner.links.get(record['id'],{})
        if link.get('phase')=='safety_stop':self.safety=True;raise AlpacaError(link.get('error') or 'safety_stop')
        return link
    def _ensure_management(self,record,*,fresh_for=0):
        key=record['id']
        current=self.service._setup.current_for(record['ip'],record['port'])
        age=(datetime.now(timezone.utc)-datetime.fromisoformat(record['alpaca']['last_verified_at'])).total_seconds()
        if not current or not current['management_verified'] or not 0 <= age < 300 - fresh_for:
            self.service._setup.action(dict(action='reverify_alpaca',id=key));self.service._setup.thread.join(24)
            current=self.service._setup.current_for(record['ip'],record['port'])
            record=deepcopy(self._record(key))
            age=(datetime.now(timezone.utc)-datetime.fromisoformat(record['alpaca']['last_verified_at'])).total_seconds()
            if (not current or not current['management_verified'] or not 0 <= age < 300 - fresh_for
                    or self.service._setup.job.get('error')):
                raise AlpacaError('management_verification_required')
        return record

    def _stage(self,record,phase,message):
        with self.service.lock:
            self.guided=dict(record_id=record['id'],phase=phase,message=message)
            if self.job:self.job['stage']=message

    def _guided_connect(self,record,continuing=False):
        self.profile_id=record['id'];self.error=None
        motion = self.service._motion
        if motion.unsafe():
            self._stage(record, 'checking', 'Verifying the telescope is folded and idle…')
            motion.reconcile_released(record, cancelled=self.cancel.is_set)
        self._stage(record,'verifying','Finding your saved telescope…')
        record=self._ensure_management(record)
        self._stage(record,'checking','Checking your telescope…')
        try:self._reconcile(record)
        except AlpacaError:
            if self.cancel.is_set() or self.safety:raise
            pass # Failed mount checks cannot prohibit independent camera GETs.
        if not self.safety and record['model_key']=='s30-pro':
            self._stage(record,'connecting','Connecting telescope…')
            owners=(self.service._live,self.service._equipment.owner('camera',0))
            if self.job.get('observing') and any(not o.owns(record) and o.links.get(record['id'],{}).get('connected') is True for o in owners):
                self._stage(record,'observing','Disconnect the controlling observatory before connecting here.')
            else:
                self._connect(record,initial=False)
        # Existing open links are observation sources, not proof of exclusive ownership.
        # No setter or marker takeover is needed to inspect driver-permitted GET properties.
        self._observe(record,mode='summary')
        core=[g for g in self.service._inspector.view(record)['groups'] if (g['device_type'],g['number']) in (('telescope',0),('camera',0))]
        responding=sum(g['device_connected'] is True for g in core)
        phase='partial' if responding==1 else 'unavailable' if not responding else 'observing' if not self.owned(record) else 'connected'
        self._stage(record,phase,'Available equipment is responding.' if responding else 'Equipment readings are unavailable. Check power and the network connection.')

    def _connect(self,record,initial=True,*,mount_only=False):
        if initial:self.observation=False
        record=self._ensure_management(record);key=record['id']
        self.profile_id=key;self.paused=False;self.automatic=True;self.error=None;self.failures=0;self.poll_count=0;self.read_retry=False
        self.samples.pop(key,None);self.unsupported.clear()
        # Each owner makes its own compatible-version/false-baseline decision. An
        # open mount is an observation source, never a veto on qualified Camera 0.
        self._connect_interface(record,self.service._live,camera=False)
        if self.cancel.is_set() or self.safety:raise AlpacaError('operator_safety_stop')
        mount=self.service._live
        camera=self.service._equipment.owners.get(('camera',0))
        if self.job and self.job.get('observing') and (
                not mount.owns(record) and mount.links.get(key,{}).get('connected') is True
                or camera and not camera.owns(record) and camera.links.get(key,{}).get('connected') is True):
            self.error='control_in_use_or_unresolved'
            self._event('Another connection is still open. Disconnect the controlling observatory before connecting here.')
            return
        if not mount_only and not self.service.supervised_pointing and record['model_key']=='s30-pro' and any(d['device_type']=='camera' and d['number']==0 for d in record['alpaca']['interfaces']):
            if self.job and self.job['action'] in ('session_guided_connect','session_guided_continue'):self._stage(record,'connecting_camera','Connecting telephoto camera…')
            self._connect_interface(record,self.service._equipment.owner('camera',0),camera=True)
        self.active=bool(self.owned(record))
        if mount_only:
            self._event('Telescope connected. Camera setup is handled by the selected operation.' if self.service._live.owns(record)
                        else 'Telescope responds, but another connection must be resolved before control.')
        else:
            self._event('Equipment connected.' if len(self.owned(record))==2 else 'Partial connection. Available interfaces can still be monitored.')
        if self.service.supervised_pointing and self.service._live.owns(record):
            self._event('Mount connected. Connect the telephoto camera explicitly after deployment and pointing; camera connections were left unchanged.')
        if initial and self.active and self.budget.deadline-time.monotonic()>=20:self._cycle(record,static=True)
    def _connect_interface(self,record,owner,*,camera):
        if owner.owns(record):return
        try:
            if owner.marker.exists() or owner.links.get(record['id'],{}).get('intent') in ('uncertain','external'):
                link=self._owner_action(owner,record,'live_reconcile',camera=camera)
                if link.get('error') or type(link.get('connected')) is not bool:return
            if owner.links.get(record['id'],{}).get('connected') is True:return
            link=self._owner_action(owner,record,'live_connect',camera=camera)
        except (PermissionError,RuntimeError):
            self._event(('Camera' if camera else 'Mount')+' connection was not changed. Available interfaces can still be read.')
            return
        # A setter with an ambiguous acknowledgement is a stop, never a soft
        # component failure. No further inspection, retry or cleanup is started.
        if link.get('intent')=='uncertain' and link.get('error'):
            raise AlpacaError('camera_connection_ambiguous' if camera else 'mount_connection_ambiguous')

    def _camera_connect(self,record):
        if record['model_key']!='s30-pro' or not any(d['device_type']=='camera' and d['number']==0 for d in record['alpaca']['interfaces']):
            raise AlpacaError('camera_connection_not_qualified')
        record=self._ensure_management(record)
        self._connect_interface(record,self.service._equipment.owner('camera',0),camera=True)
        if self.safety or self.cancel.is_set():raise AlpacaError('operator_safety_stop')
        self._observe(record,target=('camera',0) if self.service._acquisition.enabled else None)

    def _arm_stage(self,message):
        with self.service.lock:self.job['stage']=message
        if self.cancel.is_set():raise AlpacaError('Arm preparation cancelled; no new arm command sent')
        if self.budget.deadline<=time.monotonic():raise AlpacaError('Arm preparation timed out; inspect retained receipts before retry')

    def _arm_native_step(self,record,action,**extra):
        arm=self.service._native_arm
        observing=self.job.get('observing',False)
        arm.action(dict(action=action,id=record['id'],**extra),coordinated=True,observing=observing)
        deadline=min(time.monotonic()+145,self.budget.deadline)
        cancelled=False
        while arm.thread and arm.thread.is_alive():
            if (self.cancel.is_set() or time.monotonic()>=deadline) and not cancelled:
                arm.action(dict(action='native_arm_cancel',id=record['id'],operation_id=arm.state['operation_id']),observing=observing)
                cancelled=True
            arm.thread.join(.05)
            if time.monotonic()>deadline+6:raise AlpacaError('Arm reader did not finish; keep clear and inspect its receipt. No retry sent')
        if self.cancel.is_set():raise AlpacaError('Arm request cancelled. Read the original arm receipt; cancellation is not a motor emergency stop')
        if arm.unsafe() or arm.state.get('error'):raise AlpacaError(arm.state.get('error') or 'Arm outcome uncertain; use the existing read/reconcile controls')
        return arm.view(record)

    def _prepare_arm(self,record,*,closing):
        self.profile_id=record['id'];self.automatic=False;self.paused=True;self.error=None
        self._arm_stage('Reading fresh native arm state')
        pose=self._arm_native_step(record,'native_arm_inspect')
        state=pose.get('native_state') or {}
        if not pose.get('qualified_firmware') or state.get('equ_mode') is not False or state.get('tracking') is not False or type(state.get('close')) is not bool:
            raise AlpacaError('Arm preparation requires qualified Alt/Az state with tracking off. Read arm state and resolve the reported mode/activity')
        if state['close'] is (not closing):
            if not self.service._live.owns(record):raise AlpacaError('Mount is connected without current local authority. Use explicit Recover idle connections; this arm request will not take over or release unowned links')
            self._arm_stage('Checking idle mount and both camera interfaces')
            record=self._ensure_management(record)
            arm=self.service._native_arm
            # Validate every connected camera before disconnecting any of them.
            arm._admission(record,allow_owned_idle_cameras=True,purpose='arm preparation')
            connected={g['number']:g['device_connected'] for g in self.service._inspector.view(record)['groups'] if g['device_type']=='camera' and g['number'] in (0,1)}
            if connected.get(1) is True:
                self._arm_stage('Disconnecting owned idle Camera 1; mount preserved')
                self._wide_camera(record,disconnect=True)
            if connected.get(0) is True:
                self._arm_stage('Disconnecting owned idle Camera 0; mount preserved')
                self._camera_disconnect(record)
            self._arm_stage('Verifying deployment prerequisites')
            if self.cancel.is_set():raise AlpacaError('Arm preparation cancelled before movement')
            # Refresh again if cleanup took long enough to age the native read.
            if not 0<=time.time()-arm.state.get('observed_epoch',0)<20:self._arm_native_step(record,'native_arm_inspect')
            if self.budget.deadline-time.monotonic()<140:raise AlpacaError('Not enough bounded time remains for arm completion; cameras left in their verified state. No arm command sent')
            if not self.service._live.owns(record):raise AlpacaError('Mount authority expired during preparation. Read/recover ownership; no arm command sent')
            self._arm_stage('Closing arm' if closing else 'Opening arm')
            result=self._arm_native_step(record,'native_arm_close' if closing else 'native_arm_open',supervised=True,no_other_controller=True,confirmation='CLOSE ARM' if closing else 'OPEN ARM')
            phases=('complete','telemetry_verified','reconciled_by_telemetry')
            if result.get('phase') not in phases or result.get('native_state')!=dict(close=closing,tracking=False,equ_mode=False):raise AlpacaError('Arm did not reach the requested verified pose. Inspect the preserved arm receipt; no retry sent')
            self._arm_stage('Arm pose verified by readback; original receipt preserved' if result.get('phase')=='reconciled_by_telemetry' else 'Arm operation finished; inspect verified pose and receipt')
        else:
            self._arm_stage('Arm already reported stowed; no movement sent' if closing else 'Arm already reported open; no movement sent')
        self.active=bool(self.owned(record))

    def _camera_disconnect(self,record,*,sky_handoff=False):
        """Explicit attended cleanup; retain the mount owner needed for Park."""
        from .alpaca import AlpacaEndpoint,AlpacaDevice,ReadPermit,confirmation_token
        camera=self.service._equipment.owner('camera',0)
        expected={('telescope','connected'):True,('telescope','tracking'):sky_handoff,
                  ('telescope','slewing'):False,('camera','connected'):True,('camera','camerastate'):0}
        endpoint=AlpacaEndpoint(record['ip'],record['port'])
        paths=tuple(f'/api/v1/{kind}/0/{name}' for kind,name in expected)
        permit=ReadPermit(endpoint,paths,True,confirmation_token(endpoint,paths,5),5)
        self.automatic=False;self.paused=True
        with self.service.lock:self.service._begin_hardware()
        try:
            with self.service._setup.client_factory(endpoint,permit=permit) as client:
                client.use_verified_inventory(tuple(AlpacaDevice(d['device_type'],d['number'],d['name']) for d in record['alpaca']['interfaces']),tuple(record['alpaca']['api_versions']))
                for (kind,name),value in expected.items():
                    if self.cancel.is_set():raise AlpacaError('operator_safety_stop')
                    device=next((d for d in client.devices if (d.device_type,d.number)==(kind,0)),None)
                    if device is None:raise AlpacaError('camera_disconnect_inventory_changed')
                    result=client.read_property(device,name)
                    with self.service.lock:self.service._inspector.property_readback(record,kind,0,name,result)
                    if result.outcome!='success' or type(result.value) is not type(value) or result.value!=value:
                        raise AlpacaError('camera_disconnect_requires_idle_mount_and_camera')
        finally:
            with self.service.lock:self.service._end_hardware()
        if self.cancel.is_set():raise AlpacaError('operator_safety_stop')
        if not self.service._live.owns(record) or not camera.owns(record):raise AlpacaError('camera_disconnect_ownership_expired')
        # The independent owner rechecks authority and both connections, sends one
        # Camera 0 setter, verifies false and checks the mount sentinel again.
        link=self._owner_action(camera,record,'live_disconnect',camera=True)
        with self.service.lock:self.service._inspector.connection_readback(record,'camera',0,link)
        if link.get('error') or link.get('connected') is not False or link.get('intent')!='none':
            raise AlpacaError('camera_disconnect_unverified')
        # A previous background read can exhaust its budget. The camera
        # release and mount sentinel just passed their own bounded checks.
        with self.service.lock:
            if self.error == 'bounded_partial':
                self.error = None
        self._event('Telephoto camera disconnected and checked. Mount connection retained for supervised Park.')

    def _wide_core_check(self,record):
        """Fresh GET-only evidence of the qualified, idle dual-camera baseline.

        Does not adopt/renew/clear core owners. Camera 1 setters remain in LiveDashboard.
        """
        from .alpaca import AlpacaEndpoint,AlpacaDevice,ReadPermit,confirmation_token
        expected={('telescope',0,'connected'):True,('telescope',0,'tracking'):False,
                  ('telescope',0,'slewing'):False,('camera',0,'connected'):True,
                  ('camera',0,'camerastate'):0,('camera',0,'cameraxsize'):2160,
                  ('camera',0,'cameraysize'):3840}
        endpoint=AlpacaEndpoint(record['ip'],record['port'])
        paths=tuple(f'/api/v1/{kind}/{number}/{name}' for kind,number,name in expected)
        permit=ReadPermit(endpoint,paths,True,confirmation_token(endpoint,paths,7),7)
        with self.service.lock:self.service._begin_hardware()
        try:
            with self.service._setup.client_factory(endpoint,permit=permit) as client:
                client.use_verified_inventory(tuple(AlpacaDevice(d['device_type'],d['number'],d['name']) for d in record['alpaca']['interfaces']),tuple(record['alpaca']['api_versions']))
                for (kind,number,name),value in expected.items():
                    if self.cancel.is_set():raise AlpacaError('operator_safety_stop')
                    client.timeout=min(5,max(.001,self.budget.deadline-time.monotonic()))
                    device=next((d for d in client.devices if (d.device_type,d.number)==(kind,number)),None)
                    if device is None:raise AlpacaError('wide_camera_core_inventory_changed')
                    result=client.read_property(device,name)
                    if self.cancel.is_set():raise AlpacaError('operator_safety_stop')
                    self.job.setdefault('wide_core_checks',[]).append(dict(path=result.path,outcome=result.outcome,
                        value=result.value,error_number=result.error_number,at=result.received_utc,source=result.source))
                    if result.outcome!='success':raise AlpacaError('wide_camera_core_check_failed')
                    with self.service.lock:self.service._inspector.property_readback(record,kind,number,name,result)
                    if result.value!=value:
                        if name=='connected' and result.value is False:
                            owner=self.service._live if kind=='telescope' else self.service._equipment.owner(kind,number)
                            if owner.owns(record):
                                link=owner.links[record['id']];owner._lose(record['id'],link,'wide_camera_core_connection_changed')
                                link.update(connected=False,observed_at=result.received_utc,source=result.source)
                        raise AlpacaError('wide_camera_idle_core_required')
                self._wide_core_proof=(record['id'],self.job,self.clock())
        finally:
            with self.service.lock:self.service._end_hardware()

    def wide_core_observation_current(self,key):
        proof=self._wide_core_proof
        return bool(proof and proof[0]==key and proof[1] is self.job and self.job
                    and self.job['record_id']==key and self.job['action']=='session_wide_camera_connect'
                    and self.job['state']=='running' and not self.safety
                    and 0<=self.clock()-proof[2]<30)

    def _wide_camera(self,record,*,disconnect=False):
        from .camera_observation import wide_camera_identity
        if not wide_camera_identity(record):raise AlpacaError('wide_camera_identity_not_qualified')
        self._wide_core_proof=None
        self.profile_id=record['id']
        if not disconnect:record=self._ensure_management(record)
        if not wide_camera_identity(record):raise AlpacaError('wide_camera_identity_not_qualified')
        owner=self.service._equipment.owner('camera',1)
        if disconnect and not owner.owns(record):raise AlpacaError('wide_camera_not_owned_no_disconnect')
        if not disconnect and not owner.owns(record) and (owner.marker.exists() or owner.links.get(record['id'],{}).get('connected') is True):
            link=self._owner_action(owner,record,'live_reconcile',camera=True)
            if link.get('error') or type(link.get('connected')) is not bool:raise AlpacaError('wide_camera_connection_check_failed')
            self.service._inspector.connection_readback(record,'camera',1,link)
            if link['connected'] is True:
                self._event('Wide-angle camera already open. Read-only observation; no ownership adopted.')
                self._observe_wide(record);return
        # A fresh idle core observation supports independent Camera 1 work; it
        # does not settle old setter ownership or grant any core setter authority.
        self._wide_core_check(record)
        if not disconnect and self.service._equipment.conflict(record['id'],observe_core=True):
            raise AlpacaError('wide_camera_connection_conflict')
        if self.cancel.is_set():raise AlpacaError('operator_safety_stop')
        if self.budget.deadline-time.monotonic()<60:raise AlpacaError('wide_camera_insufficient_preservation_budget')
        try:
            if disconnect:
                link=self._owner_action(owner,record,'live_disconnect',camera=True)
                if link.get('connected') is not False or link.get('intent')!='none':raise AlpacaError('wide_camera_disconnect_unverified')
            else:
                self._connect_interface(record,owner,camera=True)
                link=owner.links.get(record['id'],{})
                if link.get('error') not in (None,'already_connected_no_takeover'):
                    raise AlpacaError(link['error'])
            if self.cancel.is_set():raise AlpacaError('operator_safety_stop')
            self._wide_core_check(record)
        except Exception:
            # No blind rollback after ambiguous mutation or failed preservation.
            if any(h['method']=='PUT' and h['path']=='/api/v1/camera/1/connected' for h in self.budget.history):self.safety=True
            if owner.owns(record):owner._lose(record['id'],owner.links[record['id']],'wide_camera_preservation_unverified')
            raise
        with self.service.lock:self.service._inspector.connection_readback(record,'camera',1,link)
        if disconnect:
            self.active=bool(self.owned(record)) or self.observation
            self._event('Wide-angle camera disconnected and checked. Core connections were left unchanged.')
        else:
            self._event('Wide-angle camera connected here.' if owner.owns(record) else 'Wide-angle camera observed without taking ownership.')
            self._observe_wide(record)

    def _observe_wide(self,record):
        # Adding optional equipment must respect an existing user-requested pause.
        paused=self.active and self.profile_id==record['id'] and (self.paused or not self.automatic)
        self._observe(record,target=('camera',1))
        if paused:self.paused=True;self.automatic=False

    def _observe(self,record,mode='summary',target=None,*,automatic=True):
        preference_revision=self._automatic_revision
        self.profile_id=record['id'];self.observation=True;self.active=True;self.paused=not automatic;self.automatic=automatic
        with self.service.lock:self.service._begin_hardware()
        try:
            result=self.service._inspector.run(record,mode=mode,cancel=self.cancel,budget=self.budget,target=target if target else self.target if mode=='details' else None)
            with self.service.lock:
                if not self.cancel.is_set():self.service._capabilities.capture(record,result)
        finally:
            with self.service.lock:self.service._end_hardware()
        with self.service.lock:
            owners = (self.service._live, *self.service._equipment.owners.values())
            # Read-only observation can see another observatory moving its mount.
            # Preserve an existing guard or any local ownership evidence, but do
            # not create a local recovery latch for a controller we do not own.
            locally_responsible = (self.service._motion.unsafe() or any(
                owner.owns(record) or owner.marker.exists() or owner.marker.is_symlink()
                for owner in owners))
            for group in result['groups']:
                owner=self.service._live if group['device_type']=='telescope' and group['number']==0 else self.service._equipment.owners.get((group['device_type'],group['number']))
                if not owner or not owner.owns(record):continue
                p=group['properties'].get('connected',{});link=owner.links[record['id']]
                if p.get('outcome')=='success' and p.get('network_attempted'):
                    link.update(connected=p['last_success']['value'],observed_at=p['last_success']['received_at'],source=p['source'])
                    if p['last_success']['value'] is False:owner._clear(record['id']);link.update(intent='none',phase='idle',connected=False)
                    else:owner._renew(record,link)
                elif p.get('network_attempted'):owner._lose(record['id'],link,'connection_read_failed')
                if group['connection_lost']:owner._lose(record['id'],link,'connection_lost')
            self.error=None if result['outcome']=='complete' else result['outcome']
            if result['outcome']=='activity_detected' and locally_responsible:
                self.safety=True
                for owner in owners:
                    if owner.owns(record):owner._lose(record['id'],owner.links[record['id']],'activity_detected')
            if result['outcome'] in ('activity_detected','cancelled'):
                self.paused=True;self.automatic=False
            elif self._automatic_revision==preference_revision:
                self.paused=not automatic;self.automatic=automatic
            self.due=self.clock()+15
    def _cycle(self,record,*,static=False):
        if self.observation:return self._observe(record,mode='summary' if static else 'poll',automatic=self.automatic and not self.paused)
        from .alpaca_telemetry import collect,STOP_ERRORS
        owned=self.owned(record)
        if not owned:self.active=False;self.error='ownership_needs_attention';return
        copy=deepcopy(record);copy['alpaca']['interfaces']=[d for d in record['alpaca']['interfaces'] if (d['device_type'],d['number']) in owned]
        with self.service.lock:self.service._begin_hardware()
        try:
            result=collect(copy,client_factory=self.service._setup.client_factory,previous=self.samples.get(record['id']),
                cancel=self.cancel,deadline=self.budget.deadline,progress=lambda *args:None,
                observatory=True,include_static=static,skip_paths=self.unsupported)
        finally:
            with self.service.lock:self.service._end_hardware()
        with self.service.lock:
            self.samples[record['id']]=result;soft=False
            for group in result['groups']:
                owner=self.service._live if group['device_type']=='telescope' else self.service._equipment.owner(group['device_type'],group['number'])
                link=owner.links[record['id']];props=group['properties'];connected=props['connected']
                if connected['outcome']=='success':
                    link.update(connected=connected['last_success']['value'],observed_at=connected['last_success']['received_at'],source=connected['source'])
                    if link['connected'] is False:owner._clear(record['id']);link.update(intent='none',phase='idle')
                    else:owner._renew(record,link)
                elif connected['network_attempted']:owner._lose(record['id'],link,'connection_read_failed')
                for p in props.values():
                    if p['error_number']==1024:self.unsupported.add(p['path'])
                    if p['error_number'] in (1026,1035):soft=True
                if group['connection_lost']:owner._lose(record['id'],link,'connection_lost')
            cancelled_safely=result['outcome']=='cancelled' and not any(p['network_attempted'] and p['outcome'] in STOP_ERRORS for g in result['groups'] for p in g['properties'].values())
            if cancelled_safely:
                self.paused=True;self.automatic=False;self.error=None
                self._event('Automatic observation paused. Existing connection ownership is unchanged.')
            elif (result['outcome'] in ('timeout','transport_error','connection_refused',
                                       'peer_closed_or_invalid_transport')
                  and not self.read_retry and self.automatic and not self.paused
                  and len(result['groups'])==len(owned)
                  and all(g['properties']['connected']['outcome']=='success'
                          and g['properties']['connected']['last_success']['value'] is True
                          and not g['connection_lost'] for g in result['groups'])):
                # Retry a later telemetry field once. Never reopen a connection
                # or retry when authoritative connection status itself was lost.
                self.read_retry=True
                self.error='reading_temporarily_unavailable'
                self.due=self.clock()+15
                self._event('A reading was interrupted. Checking again automatically.')
            elif result['outcome'] not in ('complete','no_interfaces'):
                self.error=result['outcome'];self.paused=True;self.automatic=False
                for kind,number in owned:
                    owner=self.service._live if kind=='telescope' else self.service._equipment.owner(kind,number)
                    link=owner.links[record['id']]
                    if result['outcome'] in ('unexpected_slewing','camera_acquisition_active','camera_reported_error'):
                        self.safety=True;link.update(phase='safety_stop')
                        owner._lose(record['id'],link,result['outcome'])
                self._event('Connection needs attention. Automatic observation stopped; no device command sent.')
            else:
                self.read_retry=False
                self.failures=self.failures+1 if soft else 0;self.error='reading_temporarily_unavailable' if soft else None
            self.active=bool(self.owned(record));self.due=self.clock()+min(60,10*2**min(self.failures,3))
    def _disconnect(self,record):
        self.paused=True;self.automatic=False;self.error=None
        if self._wide_relevant(record):
            wide=self.service._equipment.owner('camera',1)
            if wide.owns(record):self._wide_camera(record,disconnect=True)
            else:
                # A true observation is not authority to tear down its core parents.
                link=self._owner_action(wide,record,'live_reconcile',camera=True)
                self.service._inspector.connection_readback(record,'camera',1,link)
                if link.get('connected') is not False or link.get('intent')!='none':
                    self.error='wide_camera_unowned_core_preserved';self.active=bool(self.owned(record)) or self.observation
                    self._event('The wide-angle camera is open without local ownership. All connections were left unchanged. Close its controller, then check it again.')
                    return
        for owner,camera in [(self.service._equipment.owner('camera',0),True),(self.service._live,False)]:
            if not owner.owns(record):continue
            if not camera and self.service._equipment.unsafe():
                self.error='unowned_equipment_requires_attention';self.active=True
                self._event('The mount remains connected because an unowned equipment link needs attention. No takeover or disconnect was sent.')
                return
            link=self._owner_action(owner,record,'live_disconnect',camera=camera)
            if link.get('connected') is not False or link.get('intent')!='none':raise AlpacaError(link.get('error') or 'disconnect_unverified')
            with self.service.lock:self.service._inspector.connection_readback(record,owner.kind,owner.number,link)
        if self.guided.get('record_id')==record['id']:self.guided={}
        self.active=False;self.observation=False;self._event('Locally owned interfaces disconnected and checked. Unowned interfaces were left unchanged.')
    def _wide_relevant(self,record):
        from .camera_observation import wide_camera_identity
        owner=self.service._equipment.owners.get(('camera',1))
        # A changed identity must stop teardown before any core setter, not hide
        # a still-owned optional link from the coordinator.
        if owner and owner.owns(record):return True
        if not wide_camera_identity(record):return False
        if owner and (record['id'] in owner.links or owner.marker.exists() or owner.marker.is_symlink()):return True
        group=next((g for g in self.service._inspector.view(record)['groups'] if g['device_type']=='camera' and g['number']==1),None)
        return bool(group and group['device_connected'] is True)
    def _reconcile(self,record,*,review=False):
        key=record['id'];self.profile_id=key;self.paused=True;self.automatic=False;self.error=None
        owners=[(self.service._live,False)]
        if record['model_key']=='s30-pro' and any(d['device_type']=='camera' and d['number']==0 for d in record['alpaca']['interfaces']):
            owners.append((self.service._equipment.owner('camera',0),True))
        if self._wide_relevant(record):owners.append((self.service._equipment.owner('camera',1),True))
        reviewing=review and self.recovery(record)['kind']=='safety_stop'
        if reviewing:
            self.safety=True
            for owner,_ in owners:
                link=owner.links.get(key)
                if link and link['phase']=='safety_stop':
                    owner._leases.pop(key,None);link.update(phase='unknown',intent='uncertain')
        try:
            for owner,camera in owners:
                link=self._owner_action(owner,record,'live_reconcile',camera=camera)
                if link.get('error') or type(link.get('connected')) is not bool:raise AlpacaError(link.get('error') or 'connection_check_failed')
                for group in self.samples.get(key,{}).get('groups',[]):
                    if group['device_type']==owner.kind and group['number']==owner.number:
                        p=group['properties']['connected'];p.update(outcome='success',source=link['source'],
                            last_success=dict(value=link['connected'],received_at=link['observed_at'],source=link['source']))
                self.service._inspector.connection_readback(record,owner.kind,owner.number,link)
            if all(owner.links[key]['connected'] is False for owner,_ in owners):
                self.safety=False;self._event('Connections are closed. You can now choose Connect.')
                if self.job and self.job['action'] in ('session_reconcile','session_review'):self.guided={}
            else:self._event('Connection checked. Existing unowned connections were left unchanged.')
        finally:
            if reviewing and self.safety:
                for owner,_ in owners:
                    link=owner.links.get(key)
                    if link and link.get('connected') is not False:link.update(phase='safety_stop',intent='uncertain')
            self.active=bool(self.owned(record))
    def _workbench_photo(self, record, duration):
        service=self.service
        key=record['id']
        tracked=self.job.get('observing_photo')=='outdoor'
        self.profile_id=key
        self.error=None
        self.automatic=False
        self.paused=True
        camera=service._equipment.owner('camera',0)
        record=self._ensure_management(record)
        self._connect_interface(record,camera,camera=True)
        if not camera.owns(record):
            raise AlpacaError('Telephoto connection could not be verified')
        with service.lock:
            self.active=True
            self.observation=False
            service._inspector.connection_readback(record,'camera',0,camera.links[key])
        try:
            with service.lock:target=service._acquisition.prepare_workbench(record,duration)
            service._acquisition.run(record,target,self.budget)
        finally:
            report=service._acquisition.report or {}
            if (tracked or report.get('exposure_started')) and not report.get('final_state_verified'):
                self.safety=True
            else:
                if not report.get('final_state_verified'):
                    with service.lock:service._begin_hardware()
                    try:
                        service._native_arm._admission(record,allow_owned_idle_cameras=True,
                            purpose='photo cleanup',allow_disconnected_mount=True,require_owned_mount=True,
                            allow_cancelled=True)
                    finally:
                        with service.lock:service._end_hardware()
                link=self._owner_action(camera,record,'live_disconnect',camera=True)
                if link.get('connected') is not False or link.get('intent')!='none':
                    raise AlpacaError('Telephoto disconnect could not be verified')
                with service.lock:
                    service._inspector.connection_readback(record,'camera',0,link)
                    self.active=bool(self.owned(record))

    def _run(self,action,key,preview=None,prepare_live_view=False,photo_duration=.05,mount_only=False,sky_handoff=False):
        capability_automatic=self.active and self.automatic and not self.paused
        capability_revision=self._automatic_revision
        arm_policy=(self.automatic,self.paused)
        record=deepcopy(self._record(key));limit,seconds=(80,150) if action in ('session_guided_connect','session_guided_continue','session_camera_connect') else (68,135) if action=='session_inspect' else (28,60) if action=='session_observe_poll' else (20,45) if action=='session_capabilities' else (32,90) if action=='session_connect' else (8,45) if action=='session_disconnect' else (15,45) if action=='session_refresh' else (4,25) if action in ('session_reconcile','session_review') else (10,25)
        if action=='session_read_state':limit,seconds=64,90
        if action=='session_wide_camera_connect':limit,seconds=44,210
        elif action in ('session_arm_open','session_arm_close'):limit,seconds=90,240
        elif action=='session_recover_idle':limit,seconds=90,180
        elif action=='session_camera_disconnect':limit,seconds=12,60
        elif action=='session_wide_camera_disconnect':limit,seconds=24,150
        elif action=='session_disconnect' and (prepare_live_view or self._wide_relevant(record)):
            limit,seconds=(48 if prepare_live_view else 32),150
        elif action in ('session_reconcile','session_review') and self._wide_relevant(record):limit,seconds=8,45
        native=bool(preview and preview.qualification)
        if action=='session_image_status':limit,seconds=5,25
        elif action=='session_acquire':
            from .acquisition import LIMIT,PRESERVE_LIMIT,SECONDS
            limit,seconds=PRESERVE_LIMIT if preview.preserve_existing else LIMIT,SECONDS
            if preview.measure_pointing:limit+=10
        elif action=='session_workbench_photo':limit,seconds=90,255
        elif action=='session_field_camera':limit,seconds=125,255
        elif action=='session_qualify_exposure':limit,seconds=21,105
        elif action=='session_capability_matrix':limit,seconds=60,150
        elif preview is not None:limit,seconds=(6,30) if native else (4,20)
        self.budget=OperationBudget(record,action,limit,seconds,self.cancel,
                                    preview_camera=preview.number if preview is not None else None,preview_native=native,
                                    prepare_live_view=prepare_live_view)
        try:
            if action in ('session_arm_open','session_arm_close'):
                self._prepare_arm(record,closing=action=='session_arm_close')
            elif action=='session_recover_idle':
                self.profile_id=key
                from .connection_recovery import ConnectionRecovery,AUTHORIZATION
                runner=ConnectionRecovery(self.service,key,stop=self.cancel,coordinated=True)
                self.idle_recovery_report=runner.run(authorization=AUTHORIZATION,no_other_controller=True)
                if self.idle_recovery_report['outcome']=='uncertain':self.safety=True
                try:runner.save_receipt(self.idle_recovery_report)
                except OSError:
                    self.safety=True
                    raise AlpacaError('Recovery receipt could not be saved; in-memory result and guards retained. Inspect Equipment before continuing.') from None
                self.active=bool(self.owned(record));self.observation=False
                if self.idle_recovery_report['outcome']!='complete':raise AlpacaError('Idle connection recovery: '+str(self.idle_recovery_report['error'])+'. No automatic retry. Review the retained recovery receipt.')
                self.error=None
                self._event('Residual idle connections released and verified.' if runner.release_only else
                            'Residual idle connections released and verified. Mount reconnected through normal ownership; cameras disconnected.')
                for owner in (self.service._live,self.service._equipment.owner('camera',0),self.service._equipment.owner('camera',1)):
                    self.service._inspector.connection_readback(record,owner.kind,owner.number,owner.links.get(key,owner.empty()))
            elif action in ('session_acquire','session_field_camera'):self.service._acquisition.run(record,preview,self.budget)
            elif action=='session_workbench_photo':self._workbench_photo(record,photo_duration)
            elif action=='session_image_status':self.service._first_light.run_status(record,preview,self.budget)
            elif action=='session_qualify_exposure':self.service._first_light.run_qualification(record,preview,self.budget)
            elif preview is not None:self.service._preview.run(record,preview,self.budget)
            elif action in ('session_wide_camera_connect','session_wide_camera_disconnect'):self._wide_camera(record,disconnect=action=='session_wide_camera_disconnect')
            elif action=='session_camera_connect':self._camera_connect(record)
            elif action=='session_camera_disconnect':self._camera_disconnect(record,sky_handoff=sky_handoff)
            elif action=='session_connect':self._connect(record,mount_only=mount_only)
            elif action in ('session_guided_connect','session_guided_continue'):self._guided_connect(record,continuing=action=='session_guided_continue')
            elif action in ('session_read_state','session_inspect','session_capabilities','session_capability_matrix','session_observe_poll'):
                if action in ('session_read_state','session_inspect'):record=self._ensure_management(record)
                if action=='session_capability_matrix':
                    for _ in range(3):
                        auto=capability_automatic if self._automatic_revision==capability_revision else self.automatic and not self.paused
                        self._observe(record,mode='capabilities',target=self.target,automatic=auto)
                        if self.cancel.is_set() or self.safety or self.budget.requests>=self.budget.limit:break
                else:self._observe(record,mode='state' if action=='session_read_state' else 'details' if action=='session_capabilities' else 'poll' if action=='session_observe_poll' else 'summary',automatic=action!='session_read_state')
            elif action=='session_disconnect':
                if prepare_live_view:
                    pose=self._arm_native_step(record,'native_arm_inspect')
                    state=pose.get('native_state') or {}
                    if not pose.get('qualified_firmware') or state.get('tracking') is not False or state.get('equ_mode') is not False:
                        raise AlpacaError('Live View needs a stationary telescope in Alt/Az mode with tracking off.')
                    if state.get('close') is not False:
                        raise AlpacaError('Open the telescope arm before starting Live View.')
                    with self.service.lock:self.service._begin_hardware()
                    try:
                        self.service._native_arm._admission(record,allow_owned_idle_cameras=True,
                            purpose='Live View',allow_disconnected_mount=True,require_owned_mount=True,
                            allow_cancelled=True)
                    finally:
                        with self.service.lock:self.service._end_hardware()
                    if self.cancel.is_set():raise AlpacaError('Live View preparation cancelled')
                self._disconnect(record)
            elif action in ('session_reconcile','session_review'):self._reconcile(record,review=action=='session_review')
            else:self._cycle(record,static=action=='session_refresh')
        except Exception as exc:
            if action in ('session_arm_open','session_arm_close') and self.cancel.is_set():self.error='Arm request cancelled. Inspect state and receipts before continuing; no movement was repeated.'
            else:self.error=str(exc) if (isinstance(exc,(PermissionError,RuntimeError)) and (prepare_live_view or action in ('session_arm_open','session_arm_close','session_workbench_photo')
                    or action == 'session_guided_connect' and self.service._motion.unsafe())) or isinstance(exc,AlpacaError) else 'session_operation_failed'
            if action in ('session_guided_connect','session_guided_continue'):self._stage(record,'assistance' if self.safety or any(o.marker.exists() or o.marker.is_symlink() for o in [self.service._live,*self.service._equipment.owners.values()]) else 'unavailable',"Couldn’t connect — here’s what to try.")
            self.paused=True;self.automatic=False;self.active=bool(self.owned(record)) or (self.observation and self.profile_id==key);self._event('Connection needs attention. Review Equipment for recovery.')
        finally:
            with self.service.lock:
                self.job.update(state='complete',requests=self.budget.requests,error=self.error if preview is None else None,finished_at=utc(),requests_detail=self.budget.history)
                self.budget=None
                if action in ('session_poll','session_observe_poll'):self.poll_count+=1
                if self.poll_limit is not None and self.poll_count>=self.poll_limit:
                    self.automatic=False;self.paused=True
                if (action in ('session_arm_open','session_arm_close') and not self.error and not self.cancel.is_set()
                        and not self.service._native_arm.unsafe() and not self.safety and not self.service._stopped
                        and not self.service._resetting and self._automatic_revision==capability_revision):
                    self.automatic,self.paused=arm_policy
                    self.due=self.clock()
                pending,self.pending_disconnect=self.pending_disconnect,None
                if pending and not self.safety:
                    self._start('session_disconnect',pending)
                # Observe still needs the lease for its encoder check. It requests
                # the same optional sample after that check releases the lease.
                if (not pending and action in ('session_connect','session_guided_connect','session_guided_continue','session_read_state')
                        and not (self.job.get('observing') and action in ('session_guided_connect','session_read_state'))
                        and self.error in (None,'bounded_partial') and not self.safety and not self.cancel.is_set()
                        and not self.stop.is_set() and self.profile_id==key
                        and self.native_status_ready(record)):
                    self.service._native_arm.observe_after_connection(record)
                elif (not pending and action in ('session_poll','session_observe_poll')
                        and self.error in (None,'bounded_partial') and not self.safety
                        and not self.cancel.is_set() and not self.stop.is_set()
                        and self.active and self.automatic and not self.paused and self.visible()
                        and self.native_status_ready(record)):
                    self.service._native_arm.observe_after_connection(record,periodic=True)
                if self.active:self.ensure_ticker()
    def native_status_ready(self,record):
        """A read-only source need not be a locally owned control interface."""
        if self.service._live.owns(record):return True
        if not self.observation or not self.active or self.profile_id!=record['id']:return False
        for group in self.service._inspector.view(record)['groups']:
            if (group['device_type'],group['number'])!=('telescope',0):continue
            prop=group.get('properties',{}).get('connected',{});age=prop.get('age_seconds')
            return (prop.get('value') is True and prop.get('state') in ('available','cached')
                    and type(age) in (int,float) and 0<=age<(prop.get('fresh_for_seconds') or 30))
        return False

    def ensure_ticker(self):
        if self.scheduler and not self.stop.is_set() and (not self.ticker or not self.ticker.is_alive()):
            self.ticker=Thread(target=self._loop,daemon=True);self.ticker.start()

    def maintain_ownership(self):
        # No network I/O, browser presence, telemetry update or adoption. The same
        # live process/epoch/marker must already own each independent interface.
        with self.service.lock:
            if self.stop.is_set() or self.service._stopped:return
            for record in self.service._store['devices']:
                if record['source']=='alpaca':
                    for owner in [self.service._live,*self.service._equipment.owners.values()]:owner.maintain(record)

    def tick(self):
        with self.service.lock:
            if self.poll_limit is not None and self.poll_count>=self.poll_limit:self.automatic=False;self.paused=True
            if self.stop.is_set() or not self.active or not self.automatic or self.paused or self.safety or self.busy() or not self.visible() or self.clock()<self.due:return False
            if self.service._scenery_live.state['phase'] in ('starting','live','stopping','capturing','reconnecting'):return False
            observe=getattr(self.service,'immediate_observing',None)
            if (observe and observe.state.get('source')=='alpaca' and observe.hardware_reserved.is_set()
                    and observe.worker and observe.worker.is_alive()):return False
            if self.service._hardware_lease is not None or self.service._live.busy() or self.service._equipment.busy() or self.service._setup.job and self.service._setup.job['state'] in ('running','cancelling'):return False
            record=self._record(self.profile_id)
            if self.observation and not self.service._inspector.poll_ready(record):return False
            if not self.observation and not self.owned(record):self.active=False;self.error='ownership_needs_attention';return False
            self._start('session_observe_poll' if self.observation else 'session_poll',self.profile_id);return True
    def _loop(self):
        while not self.stop.wait(.5):
            try:
                self.maintain_ownership();self.tick()
            except Exception:
                with self.service.lock:self.paused=True;self.automatic=False;self.error='observation_stopped'
    def reset(self):
        self.service._preview.clear()
        self.service._first_light.clear()
        self.service._capabilities.clear()
        self.active=False;self.profile_id=None;self.clients.clear();self.samples.clear();self.unsupported.clear();self.job=None;self.error=None;self.safety=False;self.guided={};self.observation=False
    def forget(self,key):
        self.service._preview.clear(key)
        self.service._first_light.clear(key)
        self.service._capabilities.clear(key)
        if self.guided.get('record_id')==key:self.guided={}
        self.samples.pop(key,None)
        self.clients={k:v for k,v in self.clients.items() if v['profile_id']!=key}
        if self.job and self.job['record_id']==key:self.job=None
        if self.profile_id==key:
            self.observation=False
            self.profile_id=None;self.active=False;self.automatic=False;self.paused=True
            self.error=None;self.history.clear();self.unsupported.clear();self.safety=False;self.pending_disconnect=None
    def shutdown(self):
        with self.service.lock:
            self.stop.set();self.cancel.set();self.active=False
            self.service._preview.clear()
            self.service._first_light.clear()
            self.service._capabilities.clear()

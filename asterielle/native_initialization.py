# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""One bounded firmware AutoGoto/solving workflow. No ALP/SeestarPy runtime code.

Wire references, limitations and authority boundary: decision D022. This operation
is not a bare slew: the firmware moves, tracks and takes internal preview images.
"""
from copy import deepcopy
import json
from math import isfinite
import re
from threading import Event

from .native_arm import NativeArmOperation,ArmStop
from .native_autofocus import settings_reply
from .pointing_parameters import reported_separation_degrees
from .seestar_protocol import _Rejected


def idle_or_sleeping_second_view(view):
    return isinstance(view, dict) and (
        view.get('state') in ('idle','cancel','complete') or
        (view.get('state'),view.get('mode'),view.get('cam_id'),view.get('stage')) == ('working','star',1,'Sleep')
    )


def target_input(value):
    if type(value) is not dict or set(value)!={'name','ra_hours','dec_degrees','frame'}:
        raise ValueError('Exact native target fields required')
    if (type(value['name']) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 .+_-]{0,63}',value['name'])
            or value['frame']!='native_fk5_of_date'):
        raise ValueError('Canonical target and explicit native coordinate convention required')
    for key,lo,hi in [('ra_hours',0,24),('dec_degrees',-90,90)]:
        v=value[key]
        if type(v) not in (int,float) or not isfinite(v) or not lo<=v<=hi or key=='ra_hours' and v==24:
            raise ValueError('Finite native RA hours / declination degrees required')
    return deepcopy(value)


class NativeInitializationOperation(NativeArmOperation):
    MAX_SECONDS=210
    MAX_FRAMES=768
    MAX_BYTES=1048576
    MAX_FRAME_BYTES=16384

    def __init__(self,*args,cancel_requested=None,progress=lambda value:None,**kwargs):
        kwargs.setdefault('expected_equ_mode',False)
        super().__init__(*args,**kwargs)
        self.cancel_requested=Event() if cancel_requested is None else cancel_requested
        self.progress=progress;self.sequence=4;self.setting_requests=0;self.start_requests=0
        self.preview_stop_requests=0;self.cancel_requests=0;self.settings_before=None;self.settings_after=None
        self.settings_attempted=[];self.goto_complete=False;self.solve_seen=False;self.last_view=None
        self.last_solve=None
        self.slew_active=False
        self.tracking_transition_fault=False
        self.centering_retry_deadline=None
        self.centering_errors=[]
        self.cancel_receipt=None;self.changes_started=False
        self.recovery_cancel=False
        self.camera_idle_after_preview=False

    def notify(self,phase):
        self.phase=phase
        self.progress(dict(phase=phase,goto_acknowledged=self.accepted,
                           goto_complete_reported=self.goto_complete,solve_activity_observed=self.solve_seen))

    def event(self,data):
        if type(data) is not dict or 'Event' not in data:return False
        name=data['Event'];state=data.get('state')
        if (self.recovery_cancel and name=='Stack' and state=='frame_complete'
                and data.get('code')==0 and data.get('error')=='no error'
                and data.get('jsonrpc','2.0')=='2.0'
                and not any(k in data for k in ('id','method','result'))):
            self.rows.append(dict(event=name,state=state,scope='cancel_observation_only'))
            return True
        if (self.recovery_cancel and name in ('Initialise','3PPA','Stack')
                and state in ('start','working','complete','cancel')
                and data.get('route') in (None,[],['View'],['View','Initialise'])
                and data.get('code',0)==0 and data.get('jsonrpc','2.0')=='2.0'
                and not any(k in data for k in ('id','method','error','result'))):
            self.rows.append(dict(event=name,state=state,scope='cancel_observation_only'))
            return True
        if name in ('ScopeMoveToHorizon','ScopeHome','MountMode','AutoFocus','3PPA','DarkLibrary','Stack'):
            raise ArmStop('unexpected_operation_during_initialization')
        quiet=('PiStatus','DiskSpace','Client','Setting','Exposure','ContinuousExposure','SelectCamera',
               'BalanceSensor','GSensorMove','Temp','AIProcess','WheelMove')
        operations=('AutoGoto','AutoGotoStep','ScopeGoto','PlateSolve','ScopeTrack','View')
        if name in ('SecondView','Sleep'):
            if (not (self.dispatched or self.recovery_cancel)
                    or data.get('jsonrpc','2.0')!='2.0' or data.get('code',0)!=0
                    or any(field in data for field in ('error','id','method','result'))
                    or not (state=='working' or name=='Sleep' and state=='cancel' and (self.cancel_requests or self.recovery_cancel))
                    or (name=='SecondView' and (data.get('cam_id'),data.get('mode'),data.get('route'))!=(1,'star',[]))
                    or (name=='Sleep' and data.get('route')!=['SecondView'])):
                raise ArmStop('native_initialization_unexpected_auxiliary_view')
            self.rows.append(dict(event=name,state=state,scope='auxiliary_status_only'))
            return True
        if name not in quiet+operations:
            return super().event(data)  # Warnings, unknown events and unrelated arm activity fail closed.
        valid_event_identity=(self.dispatched or self.recovery_cancel) and not any(
            key in data for key in ('id','method','result')) and data.get('jsonrpc','2.0')=='2.0'
        if name=='ScopeTrack' and valid_event_identity:
            code=data.get('code',0)
            if state=='on' and data.get('tracking') is True and type(code) is int and code==0 and 'error' not in data:
                self.rows.append(dict(event=name,state='on',scope='tracking_status_only'))
                return True
            if (state=='off' and data.get('tracking') is False and type(code) is int and code==207
                    and data.get('error')=='fail to operate' and data.get('route')==[]):
                if self.cancel_requests or self.recovery_cancel:
                    self.rows.append(dict(event=name,state='off',code=207,scope='own_cancellation_status_only'))
                    return True
                if self.slew_active and not self.tracking_transition_fault:
                    # This intermediate firmware reply does not verify the slew
                    # or tracking. Both still require their normal final checks.
                    self.tracking_transition_fault=True
                    self.rows.append(dict(event=name,state='off',code=207,scope='slew_transition_status_only'))
                    return True
        if (name=='AutoGotoStep' and state=='fail' and data.get('code')==252
                and data.get('error')=='auto goto failed' and data.get('page')=='preview'
                and data.get('func')=='goto_ra_dec' and self.dispatched and self.last_solve is not None
                and valid_event_identity and not self.cancel_requests and not self.recovery_cancel):
            separation = reported_separation_degrees(
                dict(rightascension=self.last_solve['ra_hours'],declination=self.last_solve['dec_degrees']),
                self.target_task)
            prior = self.centering_errors[-1] if self.centering_errors else None
            if (len(self.centering_errors)>=3 or prior is not None and prior-separation<max(.05, .1*prior)):
                raise ArmStop('native_centering_step_failed')
            # The firmware owns its corrections. Continue only while successive
            # sky solves show meaningful progress within the original session deadline.
            self.centering_errors.append(separation)
            self.centering_retry_deadline=self.now()+45
            self.rows.append(dict(event=name,state='fail',code=252,scope='centering_retry_status_only',
                                  solved_separation_degrees=round(separation,4)))
            return True
        if (name=='AutoGotoStep' and state=='fail' and data.get('code')==501
                and data.get('error')=='mount goto failed' and data.get('page')=='preview'
                and data.get('func')=='goto_ra_dec' and valid_event_identity
                and self.slew_active and self.centering_retry_deadline is not None
                and not self.cancel_requests and not self.recovery_cancel):
            self.rows.append(dict(event=name,state='fail',code=501))
            raise ArmStop('native_centering_mount_failed')
        if ('error' in data or 'code' in data and (type(data['code']) is not int or data['code']!=0)
                or data.get('jsonrpc','2.0')!='2.0'):
            raise ArmStop('native_initialization_failed_event')
        if name=='Client' and data.get('is_master') is False:raise ArmStop('native_control_not_master')
        if name in operations:
            if not self.dispatched and not self.recovery_cancel:raise ArmStop('native_operation_already_active')
            if 'id' in data or 'method' in data or name=='AutoGoto' and 'result' in data:
                raise ArmStop('native_event_rpc_metadata_unqualified')
            if name=='ScopeTrack' and state=='off':
                self.rows.append(dict(event=name,state=state))
                return True  # Observation only; never target/solve completion.
            solving_progress = name=='PlateSolve' and data.get('page')=='preview' and state=='solving'
            if state not in ('start','working','complete','cancel','fail') and not solving_progress:
                raise ArmStop('native_initialization_event_state_unknown')
            if state in ('fail','cancel') and not (state=='cancel' and (self.cancel_requests or self.recovery_cancel)):
                raise ArmStop('native_initialization_event_failed_or_cancelled')
            self.rows.append(dict(event=name,state=state))
            if state=='cancel':return True
            if name=='ScopeGoto' and data.get('route')==['View','AutoGoto']:
                self.slew_active=state in ('start','working')
            if name=='PlateSolve':
                self.solve_seen=True
                if state=='complete':
                    result = data.get('result') if isinstance(data.get('result'),dict) else {}
                    pair = data.get('ra_dec',result.get('ra_dec'))
                    if (type(pair) is list and len(pair)==2 and all(type(x) in (int,float) and isfinite(x) for x in pair)
                            and 0<=pair[0]<24 and -90<=pair[1]<=90):
                        stars=result.get('star_number')
                        self.last_solve=dict(ra_hours=pair[0],dec_degrees=pair[1],
                                             stars=stars if type(stars) is int and stars>=0 else (self.last_solve or {}).get('stars'))
            # Inner page/sub-step completion is not overall AutoGoto completion.
            outer=('page' not in data and
                   (type(data.get('lapse_ms')) in (int,float) and isfinite(data['lapse_ms']) and data['lapse_ms']>=0
                    or type(data.get('route')) is list and len(data['route'])<=8
                    and all(type(x) is str and len(x)<=64 for x in data['route'])))
            if (name=='AutoGoto' and state=='complete' and outer and not self.cancel_requests
                    and not self.recovery_cancel and not self.cancel_requested.is_set()):
                self.goto_complete=True
            if name in ('AutoGoto','PlateSolve'):self.notify('solving' if name=='PlateSolve' else 'firmware_goto')
        return True  # Notifications never satisfy a pending RPC.

    def rpc(self,method,params=None):
        reads=('get_setting','get_view_state','get_camera_state','get_wheel_state','get_wheel_position','get_device_state')
        if method not in reads+('set_setting','iscope_start_view','iscope_stop_view'):
            raise ArmStop('initialization_method_refused')
        if method in reads and params is not None:raise ArmStop('initialization_read_params_refused')
        if method=='set_setting':
            if (type(params) is not dict or len(params)!=1 or next(iter(params)) not in ('auto_af','stack_after_goto')
                    or next(iter(params.values())) is not False or self.setting_requests>=2):
                raise ArmStop('initialization_settings_scope')
            self.setting_requests+=1;self.changes_started=True
        elif method=='iscope_start_view':
            if self.start_requests or type(params) is not dict or set(params)!={'mode','target_ra_dec','target_name','lp_filter'}:
                raise ArmStop('initialization_start_scope')
            if (params['mode']!='star' or type(params['lp_filter']) is not bool
                    or params['target_name']!=self.target_task['name']
                    or params['target_ra_dec']!=[self.target_task['ra_hours'],self.target_task['dec_degrees']]):
                raise ArmStop('initialization_start_target_mismatch')
            self.start_requests=1;self.dispatched=True
        elif method=='iscope_stop_view':
            if params=={'stage':'ContinuousExposure'}:
                if self.preview_stop_requests:raise ArmStop('preview_stop_already_sent')
                self.preview_stop_requests=1
            elif params=={'stage':None}:
                if self.cancel_requests:raise ArmStop('native_cancel_already_sent')
                self.cancel_requests=1;self.cancel_receipt=dict(requested=True,acknowledged=False)
            else:raise ArmStop('initialization_stop_scope')
        self.sequence+=1;number=self.sequence
        if number>100:raise ArmStop('initialization_request_limit')
        end=min(self.start+self.MAX_SECONDS,self.now()+3)
        self.rows.append(dict(method=method,id=number,code=None))
        frame=dict(id=number,method=method,params=['verify'] if params is None else params)
        self.send(json.dumps(frame,separators=(',',':')).encode()+b'\r\n',end,method=method,request_id=number)
        while True:
            body=self.receive(end)
            try:
                data=self.decode(body,status=method=='get_device_state')
            except _Rejected as exc:
                if method!='get_setting' or exc.issue.value!='duplicate_key':
                    raise ArmStop('native_initialization_parse_'+exc.issue.value) from None
                data, identical=settings_reply(body, protected=(
                    'wide_cam', 'auto_af', 'guest_mode', 'stack_after_goto', 'exp_ms',
                ))
                if 'Event' in data:
                    raise ArmStop('native_initialization_settings_event_rejected')
                self.rows.append(dict(method='get_setting',id=number,identical_setting_duplicates=identical))
            if self.event(data):continue
            if (type(data.get('id')) is not int or data['id']!=number or data.get('method')!=method
                    or type(data.get('code')) is not int or 'error' in data or data.get('jsonrpc','2.0')!='2.0'):
                raise ArmStop('initialization_reply_mismatch')
            next(r for r in reversed(self.rows) if r.get('id')==number)['code']=data['code']
            if data['code']!=0 or type(data.get('result')) is dict and 'error' in data['result']:
                raise ArmStop('initialization_rpc_rejected')
            if method=='iscope_start_view':self.accepted=True
            if method=='iscope_stop_view' and params=={'stage':None}:self.cancel_receipt['acknowledged']=True
            return data.get('result')

    def settings(self,value):
        if (type(value) is not dict or type(value.get('auto_af')) is not bool
                or type(value.get('stack_after_goto')) is not bool or value.get('wide_cam') is not False):
            raise ArmStop('native_settings_or_telephoto_selection_unknown')
        ms=(value.get('exp_ms') or {}).get('continuous') if type(value.get('exp_ms')) is dict else None
        if type(ms) not in (int,float) or not isfinite(ms) or not 0<ms<=1000:
            raise ArmStop('native_preview_exposure_not_qualified')
        return dict(auto_af=value['auto_af'],stack_after_goto=value['stack_after_goto'],preview_ms=ms,wide_cam=False)

    def idle_view(self,value):
        if type(value) is not dict:raise ArmStop('native_view_schema_unknown')
        for key in ('View','SecondView'):
            if key=='SecondView' and self.cancel_requests and key in value and idle_or_sleeping_second_view(value[key]):
                continue
            if key in value and (type(value[key]) is not dict or value[key].get('state') not in ('idle','cancel','complete')):
                raise ArmStop('native_view_already_active_or_unknown')
        if value and not any(k in value for k in ('View','SecondView')):raise ArmStop('native_view_schema_unknown')

    def current_view(self,value,target,*,starting=False):
        view=value.get('View') if type(value) is dict else None
        if isinstance(value,dict) and 'SecondView' in value and not idle_or_sleeping_second_view(value['SecondView']):
            raise ArmStop('native_initialization_unexpected_auxiliary_view')
        if (type(view) is not dict or view.get('mode')!='star' or type(view.get('cam_id')) is not int or view['cam_id']!=0
                or view.get('target_name')!=target['name']):raise ArmStop('native_view_identity_or_camera_mismatch')
        pair=view.get('target_ra_dec')
        if (type(pair) is not list or len(pair)!=2 or any(type(x) not in (int,float) or not isfinite(x) for x in pair)
                or abs((pair[0]-target['ra_hours']+12)%24-12)>1e-4 or abs(pair[1]-target['dec_degrees'])>1e-4):
            raise ArmStop('native_view_target_mismatch')
        if view.get('state') not in ('working','complete'):raise ArmStop('native_view_failed_or_unknown')
        stage=view.get('stage')
        if starting and view.get('state')=='working' and stage in (None,'Initialise'):
            return dict(state='working',stage='starting',camera=0,target_matches=True)
        if (stage not in ('AutoGoto','AutoGotoStep','ScopeGoto','PlateSolve','ContinuousExposure')
                and not (self.recovery_cancel and stage=='Stack')):
            readable=stage if isinstance(stage,str) and re.fullmatch(r'[A-Za-z0-9_]{1,40}',stage) else None
            self.rows.append(dict(observed_stage=readable,stage_present='stage' in view))
            raise ArmStop('native_view_stage_unqualified')
        goto=view.get('AutoGoto')
        if type(goto) is dict:
            if goto.get('state') in ('fail','cancel'):raise ArmStop('native_goto_failed_or_cancelled')
        return dict(state=view.get('state'),stage=view['stage'],camera=0,target_matches=True)

    def cancel_once(self):
        self.notify('cancelling_native_view')
        self.rpc('iscope_stop_view',{'stage':None})
        camera=self.rpc('get_camera_state');native=self.rpc('get_device_state')
        self.idle_view(self.rpc('get_view_state'))
        mount=native.get('mount') if type(native) is dict else None
        self.cancel_receipt['native_idle_reported']=(type(camera) is dict and camera.get('state')=='idle'
                                                    and type(mount) is dict and mount.get('tracking') is False)

    def run_initialization(self,target,*,approved=False):
        target=target_input(target)
        if self.used or approved is not True:raise PermissionError('Explicit native initialization required')
        self.used=True;self.target_task=target;outcome='BLOCKED';error=None;position=None
        try:
            if self.cancel_requested.is_set():raise ArmStop('operator_cancelled_before_initialization')
            data=self.authenticate();self.state(data,closed=False)
            camera=self.rpc('get_camera_state')
            if type(camera) is not dict or camera.get('state')!='idle':raise ArmStop('native_camera_not_idle')
            self.idle_view(self.rpc('get_view_state'))
            wheel=self.rpc('get_wheel_state');position=self.rpc('get_wheel_position')
            if type(wheel) is not dict or wheel.get('state')!='idle' or type(position) is not int or position not in (1,2):
                raise ArmStop('native_filter_not_verified')
            self.settings_before=self.settings(self.rpc('get_setting'))
            self.notify('preparing_native_settings')
            for key in ('auto_af','stack_after_goto'):
                if self.settings_before[key]:
                    self.settings_attempted.append(key);self.rpc('set_setting',{key:False})
            self.settings_after=self.settings(self.rpc('get_setting'))
            if self.settings_after['auto_af'] or self.settings_after['stack_after_goto'] or self.settings_after['preview_ms']!=self.settings_before['preview_ms']:
                raise ArmStop('native_settings_readback_mismatch')
            if self.cancel_requested.is_set():raise ArmStop('operator_cancelled_before_goto')
            if self.buffer:raise ArmStop('native_queued_data_before_goto')
            self.notify('starting_native_goto')
            self.rpc('iscope_start_view',dict(mode='star',target_ra_dec=[target['ra_hours'],target['dec_degrees']],
                                             target_name=target['name'],lp_filter=position==2))
            end=self.start+180
            startup_deadline=self.now()+8
            while self.now()<end:
                if self.cancel_requested.is_set():raise ArmStop('operator_native_cancel_requested')
                self.last_view=self.current_view(self.rpc('get_view_state'),target,starting=self.now()<startup_deadline)
                if self.goto_complete and self.last_view['stage']=='ContinuousExposure':break
                if self.centering_retry_deadline is not None and self.now()>=self.centering_retry_deadline:
                    raise ArmStop('native_centering_step_failed')
                self.notify('solving' if self.last_view['stage']=='PlateSolve' or self.centering_retry_deadline is not None
                            else 'firmware_goto')
                self.cancel_requested.wait(5)
            else:raise ArmStop('native_initialization_deadline')
            self.notify('stopping_internal_preview')
            self.rpc('iscope_stop_view',{'stage':'ContinuousExposure'})
            for _ in range(5):
                camera=self.rpc('get_camera_state')
                if type(camera) is dict and camera.get('state')=='idle':self.camera_idle_after_preview=True;break
                if self.cancel_requested.wait(1):raise ArmStop('operator_native_cancel_requested')
            else:raise ArmStop('native_camera_idle_after_preview_unverified')
            native=self.rpc('get_device_state');mount=native.get('mount') if type(native) is dict else None
            if type(mount) is not dict or mount.get('close') is not False or mount.get('equ_mode') is not self.expected_equ_mode or mount.get('tracking') is not True:
                raise ArmStop('native_final_mount_state_unverified')
            wheel=self.rpc('get_wheel_state');final_position=self.rpc('get_wheel_position')
            if type(wheel) is not dict or wheel.get('state')!='idle' or type(final_position) is not int or final_position!=position:
                raise ArmStop('native_final_filter_state_unverified')
            outcome='READY';self.notify('firmware_target_ready')
        except BaseException as exc:
            error=str(exc) if isinstance(exc,ArmStop) else 'native_initialization_transport_or_local_error'
            outcome='UNKNOWN' if self.dispatched or self.changes_started else 'BLOCKED'
            if self.dispatched and not self.stop.is_set() and not self.cancel_requests:
                try:self.cancel_once()
                except BaseException:self.cancel_receipt=dict(self.cancel_receipt or {},verification='unverified')
        finally:
            self.buffer.clear()
            if self.sock is not None:
                try:self.sock.close()
                except OSError:outcome='UNKNOWN';error='native_initialization_socket_close_failed'
        return dict(outcome=outcome,error=error,start_requests=self.start_requests,api_accepted=self.accepted,
                    settings_requests=self.setting_requests,settings_before=self.settings_before,settings_after=self.settings_after,
                    settings_change_attempts=self.settings_attempted,
                    settings_changed=[k for k in self.settings_attempted if self.settings_after and self.settings_after[k] is False],
                    filter_position_before=position,filter_preservation_verified=outcome=='READY',preview_stop_requests=self.preview_stop_requests,
                    cancel_requests=self.cancel_requests,cancel_receipt=self.cancel_receipt,
                    goto_complete_reported=self.goto_complete,solve_activity_observed=self.solve_seen,last_view=self.last_view,last_solve=self.last_solve,
                    centering_errors_degrees=self.centering_errors,
                    camera_idle_after_preview=self.camera_idle_after_preview,
                    sky_alignment_independently_verified=False,hardware_qualified=False,automatic_retry=False,
                    source='synthetic_fixture' if getattr(self.signer,'fixture_only',False) is True else 'native_initialization_rpc',
                    rows=self.rows[-96:],frames=self.frames,received_bytes=self.received)

    def run_cancel(self,target,*,approved=False):
        """One explicit recovery cancellation; never repeats initialization."""
        target=target_input(target)
        if self.used or approved is not True:raise PermissionError('Explicit native cancellation required')
        self.used=True;self.recovery_cancel=True;error=None
        try:
            data=self.authenticate();device=data.get('result',{}).get('device',{})
            if device.get('firmware_ver_int')!=2975 or device.get('firmware_ver_string')!='9.75':
                raise ArmStop('native_cancel_firmware_unqualified')
            mount=data.get('result',{}).get('mount',{})
            stowed = (mount.get('close') is True and mount.get('tracking') is False
                      and mount.get('move_type')=='none')
            if (mount.get('close') is not False and not stowed) or mount.get('equ_mode') is not self.expected_equ_mode:
                raise ArmStop('native_cancel_mount_state_changed')
            view=self.rpc('get_view_state')
            if stowed:
                current=view.get('View') if isinstance(view,dict) else None
                camera=self.rpc('get_camera_state')
                if (not isinstance(current,dict) or current.get('stage')!='ContinuousExposure'
                        or not isinstance(camera,dict) or camera.get('state')!='idle'):
                    raise ArmStop('native_cancel_stowed_preview_unverified')
            if view=={}:
                camera=self.rpc('get_camera_state')
                if type(camera) is not dict or camera.get('state')!='idle':
                    raise ArmStop('native_cancel_active_camera_without_target')
            else:
                main=view.get('View') or {}
                self.current_view(view,target,starting=main.get('stage')=='Initialise')
                second=view.get('SecondView')
                if second is not None and not idle_or_sleeping_second_view(second):
                    raise ArmStop('native_cancel_other_view_active')
            self.cancel_once()
        except BaseException as exc:
            error=str(exc) if isinstance(exc,ArmStop) else 'native_cancel_transport_or_local_error'
        finally:
            self.buffer.clear()
            if self.sock is not None:
                try:self.sock.close()
                except OSError:error='native_cancel_socket_close_failed'
        return dict(outcome='CANCEL_REPORTED' if not error and (self.cancel_receipt or {}).get('native_idle_reported') else 'UNKNOWN',
                    error=error,cancel_requests=self.cancel_requests,cancel_receipt=self.cancel_receipt,
                    start_requests=0,settings_requests=0,source='synthetic_fixture' if getattr(self.signer,'fixture_only',False) else 'native_initialization_rpc',
                    rows=self.rows[-96:])

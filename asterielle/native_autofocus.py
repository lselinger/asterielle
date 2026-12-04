# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""One firmware AF attempt; optional legacy owned-preview recovery.

Protocol evidence and limits: D-AF. Fixtures test parsing, not optical capability.
"""
import json
from threading import Event
from .pulse_wire import measured_exchange
from .native_arm import NativeArmOperation, ArmStop
from .native_authentication import _StatusPairs
from .seestar_protocol import _check_depth,_integer,_float,_reject_constant,_Rejected

TERMINAL=('complete','fail','cancel')
INACTIVE=('idle','complete','cancel','stopped')


def settings_reply(body, *, protected=('wide_cam', 'auto_af', 'guest_mode')):
    """Identical unused-setting duplicates only; operational selection stays strict.

    Same narrow compatibility principle as authenticated native status. This does
    not make events, the RPC envelope, camera selection or auto_af last-key-wins.
    """
    text=body.decode('utf-8',errors='strict');_check_depth(text,16)
    tree=json.loads(text,parse_int=_integer,parse_float=_float,parse_constant=_reject_constant,object_pairs_hook=_StatusPairs)
    count=0
    def normalize(value,path=()):
        nonlocal count
        if isinstance(value,_StatusPairs):
            out={}
            for key,item in value:
                item=normalize(item,path+(key,))
                if key in out:
                    if (not path or path[0]!='result' or path==('result',) and key in protected
                            or json.dumps(item,sort_keys=True,allow_nan=False)!=json.dumps(out[key],sort_keys=True,allow_nan=False)):
                        raise ArmStop('autofocus_settings_ambiguous_duplicate')
                    count+=1
                out[key]=item
            return out
        if type(value) is list:return [normalize(v,path+('[]',)) for v in value]
        return value
    return normalize(tree),count

class NativeAutofocusOperation(NativeArmOperation):
    MAX_SECONDS=190
    MAX_FRAMES=1024
    MAX_BYTES=1048576
    MAX_FRAME_BYTES=16384

    def __init__(self,*args,cancel_requested=None,progress=lambda value:None,**kwargs):
        kwargs['expected_equ_mode']=False
        super().__init__(*args,**kwargs)
        self.cancel_requested=cancel_requested or Event();self.progress=progress
        self.sequence=4;self.requests=0;self.preview_requests=0;self.stop_requests=0;self.preview_stop_requests=0
        self.af_stop_acknowledged=False;self.preview_stop_acknowledged=False
        self.failed_method=None;self.failure_method=None;self.ignored_setting_duplicates=0
        self.setting_readback=None;self.unexpected_af=False;self.view_summary=None;self.camera_state_readback=None;self.af_state_readback=None;self.focuser_state_readback=None;self.focuser_state_kind=None;self.recovery_idle_verified=False
        self.wheel_readback=None;self.pending_rpc=None;self.secondary_view_seen=False;self.pre_preview_position=None;self.selection_requests=0;self.camera_selection_verified=False;self.mode_selected_wide=False;self.failed_view_readback=None
        self.tracking_faults=[];self.af_readback_path=None
        self.direct=False;self.activity_reads=0;self.direct_idle_verified=False
        self.active_seen=False;self.terminal=None;self.event_code=None;self.rpc_error_code=None;self.preview_owned=False

    def notify(self,phase):
        self.phase=phase;self.progress(dict(phase=phase,api_accepted=self.accepted,af_state=self.terminal,
                                          working_exposures='firmware_managed'))

    def event(self,data):
        if type(data) is not dict or 'Event' not in data:return False
        name=data['Event'];state=data.get('state')
        if name=='AutoFocus':
            if ('route' in data and data['route'] not in ([],['View'])
                    or 'cam_id' in data and (type(data['cam_id']) is not int or data['cam_id']!=0)
                    or 'wide_cam' in data and data['wide_cam'] is not False):
                raise ArmStop('autofocus_event_camera_or_route_mismatch')
            if not self.dispatched and self.preview_owned and not self.stop_requests:
                self.unexpected_af=True;self.active_seen=state in ('start','working')
                if (state not in ('start','working',*TERMINAL) or any(k in data for k in ('id','method','result'))
                        or data.get('jsonrpc','2.0')!='2.0' or 'error' in data
                        or 'code' in data and (type(data['code']) is not int or data['code']!=0)):
                    raise ArmStop('autofocus_unexpected_during_preview')
                self.rows.append(dict(event='AutoFocus',state=state,unexpected_during_preview=True))
                return True  # Finish the pending GET reply before correlated cleanup.
            if (not (self.dispatched or self.unexpected_af and self.stop_requests) or any(k in data for k in ('id','method'))
                    or data.get('jsonrpc','2.0')!='2.0' or state not in ('start','working',*TERMINAL)
                    or 'code' in data and type(data['code']) is not int
                    or 'result' in data and type(data['result']) is not dict):
                raise ArmStop('autofocus_event_unknown')
            code=data.get('code',0)
            self.rows.append(dict(event=name,state=state,code=code,substep='page' in data))
            # Working notifications may contain result.points. This is an event
            # payload, not an RPC reply and never completion evidence. Terminal
            # per-page/unmarked notifications are not the overall AF result.
            if 'page' in data or state in TERMINAL and not ('route' in data or type(data.get('lapse_ms')) in (int,float) and data['lapse_ms']>=0):return True
            if state in ('start','working'):
                if code!=0 or 'error' in data:raise ArmStop('autofocus_working_error')
                self.active_seen=True;self.notify('focusing')
            else:
                if not self.active_seen:raise ArmStop('autofocus_terminal_without_new_activity')
                if self.terminal=='complete' and state=='cancel' and self.preview_stop_requests:
                    self.rows.append(dict(event='AutoFocus',state='cancel',scope='preview_shutdown_after_AF_completion'))
                    return True
                if self.terminal is not None and self.terminal!=state:raise ArmStop('autofocus_conflicting_terminal_events')
                if state=='complete' and (code!=0 or 'error' in data):raise ArmStop('autofocus_complete_with_error')
                self.terminal=state;self.event_code=code
            return True
        if name=='SecondView' and self.preview_owned:
            shutdown=self.preview_stop_requests and state in ('complete','cancel') and data.get('mode')=='none'
            if (not (data.get('mode')=='scenery' or shutdown) or type(data.get('cam_id')) is not int or data['cam_id']!=1
                    or state not in ('start','working','complete','cancel') or 'error' in data
                    or any(k in data for k in ('id','method','result'))
                    or 'code' in data and (type(data['code']) is not int or data['code']!=0)):
                raise ArmStop('autofocus_secondary_view_mismatch')
            self.secondary_view_seen=True
            self.rows.append(dict(event='SecondView',state=state,mode=data['mode'],cam_id=1,scope='owned_scenery_auxiliary_status'));return True
        if name=='RTSP' and self.preview_owned:
            if (state not in ('start','working','complete','cancel') or 'error' in data
                    or any(k in data for k in ('id','method','result'))
                    or 'code' in data and (type(data['code']) is not int or data['code']!=0)):
                raise ArmStop('autofocus_rtsp_status_failed')
            self.rows.append(dict(event='RTSP',state=state,scope='owned_scenery_status_only'));return True
        waiting_for_stop = self.pending_rpc and self.pending_rpc[0] == 'stop_auto_focuse'
        if (name == 'View' and self.direct and self.dispatched
                and data.get('mode') == 'star' and state in ('start', 'working')):
            if (type(data.get('cam_id')) is not int or data['cam_id'] != 0
                    or any(key in data for key in ('id', 'method', 'result', 'error'))
                    or data.get('jsonrpc', '2.0') != '2.0'
                    or ('code' in data and (type(data['code']) is not int or data['code'] != 0))):
                raise ArmStop('autofocus_related_event_failed')
            self.rows.append(dict(event=name, state=state, mode='star', cam_id=0))
            if waiting_for_stop:
                return True
            raise ArmStop('autofocus_unexpected_star_view')
        if name == 'ScopeTrack' and self.direct and self.dispatched:
            valid = (not any(key in data for key in ('id', 'method', 'result', 'error'))
                     and data.get('jsonrpc', '2.0') == '2.0'
                     and ('code' not in data or type(data['code']) is int and data['code'] == 0)
                     and (state, data.get('tracking')) in (('on', True), ('off', False))
                     and type(data.get('tracking')) is bool)
            if not valid:
                raise ArmStop('autofocus_tracking_event_invalid')
            row = dict(event=name, state=state, tracking=data['tracking'], scope='direct_AF')
            self.rows.append(row)
            if state == 'off':
                return True
            self.tracking_faults.append(row)
            # A notification can be interleaved with the Stop reply. Keep
            # reading that reply only, and never treat it as a mount stop.
            if waiting_for_stop:
                return True
            raise ArmStop('autofocus_tracking_not_off')
        if name=='ScopeTrack' and self.preview_owned:
            # A recorded off/false fault is not evidence that tracking started,
            # nor permission to continue AF. Preserve it, abort preparation, and
            # allow only the pending cleanup reply to be received afterwards.
            fault=(state=='off' and data.get('tracking') is False and type(data.get('code')) is int
                   and data['code']==207 and type(data.get('error')) is str and bool(data['error'])
                   and not any(k in data for k in ('id','method','result')) and data.get('jsonrpc','2.0')=='2.0')
            if fault:
                row=dict(event='ScopeTrack',state='off',tracking=False,code=207,scope='scenery_tracking_fault')
                self.tracking_faults.append(row);self.rows.append(row)
                if self.preview_stop_requests:return True  # Cleanup only; never an AF success.
                raise ArmStop('autofocus_tracking_fault')
            if (state!='off' or data.get('tracking',False) is not False or 'error' in data
                    or any(k in data for k in ('id','method','result')) or data.get('jsonrpc','2.0')!='2.0'
                    or 'code' in data and (type(data['code']) is not int or data['code']!=0)):
                raise ArmStop('autofocus_tracking_not_off')
            self.rows.append(dict(event='ScopeTrack',state='off',scope='scenery_status_only'));return True
        if name=='WheelMove' and self.preview_owned:
            if (state not in ('start','working','complete') or 'error' in data
                    or any(k in data for k in ('id','method','result'))
                    or 'code' in data and (type(data['code']) is not int or data['code']!=0)):
                raise ArmStop('autofocus_mode_wheel_event_failed')
            self.rows.append(dict(event='WheelMove',state=state,scope='mode_preparation_notification_only'));return True
        if name in ('AutoGoto','ScopeGoto','ScopeMoveToHorizon','ScopeHome','MountMode','Stack','DarkLibrary','ViewPlan','PlateSolve','WheelMove','3PPA','ObjectTrack','AviRecord','CreateCalibFrame','SecondView'):
            raise ArmStop('unexpected_activity_during_autofocus')
        if name=='Setting' and 'wide_cam' in data:
            if type(data['wide_cam']) is not bool:raise ArmStop('autofocus_camera_selection_unknown')
            if data['wide_cam']:
                self.mode_selected_wide=True
                if self.camera_selection_verified and not self.preview_stop_requests:raise ArmStop('autofocus_camera_selection_changed')
        if name=='View' and self.preview_owned and 'mode' in data and data['mode'] not in (('scenery','none') if self.preview_stop_requests else ('scenery',)):
            raise ArmStop('autofocus_view_mode_changed')
        if name in ('View','ContinuousExposure','Exposure','FocuserMove','SelectCamera','PiStatus','DiskSpace','Client','Setting','Temp','BalanceSensor','AIProcess'):
            if ('error' in data or data.get('jsonrpc','2.0')!='2.0'
                    or 'code' in data and (type(data['code']) is not int or data['code']!=0)
                    or name=='Client' and data.get('is_master') is False
                    or name in ('View','SelectCamera') and 'cam_id' in data and (type(data['cam_id']) is not int or data['cam_id']!=0)):
                raise ArmStop('autofocus_related_event_failed')
            return True
        return super().event(data)

    EXTRA_READS = ()

    def rpc(self,method,params=None):
        reads=('get_device_state','get_setting','get_view_state','iscope_get_app_state','get_camera_state','get_focuser_position','get_wheel_state','get_wheel_position',*self.EXTRA_READS)
        if method not in (*reads,'set_setting','iscope_start_view','start_auto_focuse','stop_auto_focuse','iscope_stop_view'):
            raise ArmStop('autofocus_method_refused')
        if method in reads and params is not None:raise ArmStop('autofocus_read_scope')
        if method=='set_setting':
            if not self.preview_owned or self.selection_requests or params!={'wide_cam':False}:raise ArmStop('autofocus_camera_selection_scope')
            self.selection_requests=1
        if method=='iscope_start_view':
            if self.preview_requests or params!={'mode':'scenery'}:raise ArmStop('autofocus_preview_scope')
            self.preview_requests=1;self.preview_owned=True  # Ambiguous send still needs cleanup.
        elif method=='start_auto_focuse':
            if self.requests or self.unexpected_af or params is not None or self.cancel_requested.is_set():raise ArmStop('autofocus_retry_or_cancelled')
            self.requests=1;self.dispatched=True
        elif method=='stop_auto_focuse':
            if self.stop_requests or not (self.dispatched or self.unexpected_af) or params is not None:raise ArmStop('autofocus_stop_scope')
            self.stop_requests=1
        elif method=='iscope_stop_view':
            if not self.preview_owned or self.preview_stop_requests or params!={'stage':None}:raise ArmStop('autofocus_preview_stop_scope')
            self.preview_stop_requests=1
        interrupted=self.pending_rpc if method in ('stop_auto_focuse','iscope_stop_view') else None
        return self._exchange(method, params, interrupted)

    @measured_exchange('Native RPC')
    def _exchange(self, method, params, interrupted=None, *, timeout=5, interrupt=None):
        self.failed_method=method
        self.sequence+=1;self.now();end=min(self.start+self.MAX_SECONDS,self.now()+timeout)
        frame=dict(id=self.sequence,method=method)
        if params is not None:frame['params']=params
        if method in ('get_wheel_state','get_wheel_position'):frame['params']=['verify']
        self.pending_rpc=(method,self.sequence)
        self.send(json.dumps(frame,separators=(',',':')).encode()+b'\r\n',end,method=method,request_id=self.sequence)
        while True:
            body=self.receive(end) if interrupt is None else self.receive(end,interrupt=interrupt)
            try:
                data=self.decode(body,status=method=='get_device_state')
            except _Rejected as exc:
                if method=='get_setting' and exc.issue.value=='duplicate_key':
                    data,duplicates=settings_reply(body);self.ignored_setting_duplicates+=duplicates
                    if 'Event' in data:raise ArmStop('autofocus_settings_event_rejected')
                else:raise ArmStop('autofocus_parse_'+exc.issue.value) from None
            if self.event(data):continue
            if (interrupted and data.get('method')==interrupted[0] and type(data.get('id')) is int and data['id']==interrupted[1]
                    and type(data.get('code')) is int and data.get('jsonrpc','2.0')=='2.0' and 'error' not in data):
                self.rows.append(dict(late_reply=interrupted[0],id=interrupted[1],code=data['code']));interrupted=None;continue
            if (type(data.get('id')) is not int or data['id']!=self.sequence or data.get('method')!=method
                    or data.get('jsonrpc','2.0')!='2.0' or 'error' in data
                    or type(data.get('code')) is not int):raise ArmStop('autofocus_rpc_failed_or_invalid')
            if data['code']!=0:
                if self.rpc_error_code is None:self.rpc_error_code=data['code']
                raise ArmStop('autofocus_rpc_rejected')
            result=data.get('result')
            if type(result) is dict and ('error' in result or 'code' in result and result['code']!=0):raise ArmStop('autofocus_nested_error')
            self.pending_rpc=None
            if method=='stop_auto_focuse':self.af_stop_acknowledged=True
            if method=='iscope_stop_view':self.preview_stop_acknowledged=True
            return result

    def position(self):
        v=self.rpc('get_focuser_position')
        if type(v) is not int or not 0<=v<=2**31-1:raise ArmStop('autofocus_position_unknown')
        return v

    def view(self,*,active=False,recovery=False):
        from .native_filter import view_readback
        data=self.rpc('get_view_state');self.view_summary=view_readback(data);v=data.get('View') if type(data) is dict else None
        if type(v) is dict:
            stage=v.get('stage')
            self.view_summary['cam_id']=v.get('cam_id') if type(v.get('cam_id')) is int and v['cam_id'] in (0,1) else None
            self.view_summary['cam_id_present']='cam_id' in v
            self.view_summary['stage_token']=stage if type(stage) is str and stage.isascii() and stage.replace('_','').isalnum() and len(stage)<=40 else None
            rtsp=v.get('RTSP')
            self.view_summary['rtsp_state']=rtsp.get('state') if type(rtsp) is dict and rtsp.get('state') in ('idle','start','working',*TERMINAL) else None
            self.view_summary['rtsp_present']='RTSP' in v
        if active:
            if type(v) is dict and v.get('mode')=='scenery' and v.get('state') in ('start','working') and 'cam_id' not in v:return None
            if (type(v) is not dict or v.get('mode')!='scenery' or type(v.get('cam_id')) is not int or v['cam_id']!=0
                    or v.get('state') not in ('working','start')):
                # The previously verified inactive state can remain visible while
                # the accepted mode transition is still starting; never adopt an
                # active foreign camera or mode.
                if data=={} or type(v) is dict and v.get('state') in INACTIVE and v.get('mode') in ('none',None):return None
                raise ArmStop('autofocus_preview_camera_or_mode_unverified')
            if v.get('stage') not in ('RTSP','ContinuousExposure'):
                if 'stage' in v and v['stage'] not in (None,''):raise ArmStop('autofocus_preview_camera_or_mode_unverified')
                # Scenery uses nested View.RTSP; its stage string may lag the
                # actual working sub-state. Notifications alone never prove it.
                if 'RTSP' not in v:return None
            if 'RTSP' in v and v.get('stage')!='ContinuousExposure':
                if (type(rtsp) is not dict or 'error' in rtsp
                        or 'code' in rtsp and (type(rtsp['code']) is not int or rtsp['code']!=0)):
                    raise ArmStop('autofocus_preview_stage_failed')
                if rtsp.get('state') in ('idle','start','cancel'):return None
                if rtsp.get('state')!='working':raise ArmStop('autofocus_preview_stage_failed')
        elif recovery and type(v) is dict and v.get('mode')=='scenery' and type(v.get('cam_id')) is int and v['cam_id']==0 and v.get('state') in ('start','working'):
            return v
        elif not (data=={} or type(v) is dict and v.get('state') in INACTIVE):raise ArmStop('autofocus_view_not_idle')
        return v

    def app(self,*,owned_scenery=False,require_idle_view=False):
        data=self.rpc('iscope_get_app_state')
        if type(data) is not dict:raise ArmStop('autofocus_app_state_unknown')
        second=data.get('SecondView')
        secondary_af=second.get('AutoFocus') if type(second) is dict else None
        if secondary_af is not None and (type(secondary_af) is not dict or secondary_af.get('state') not in ('idle',*TERMINAL)):
            raise ArmStop('autofocus_competing_activity')
        for key in ('ViewPlan','Stack','DarkLibrary','AutoGoto','ScopeGoto','PlateSolve','SecondView'):
            item=data.get(key)
            if (key=='SecondView' and (self.preview_owned or owned_scenery) and type(item) is dict
                    and item.get('mode')=='scenery' and type(item.get('cam_id')) is int and item['cam_id']==1
                    and item.get('state') in ('start','working') and 'error' not in item
                    and ('code' not in item or type(item['code']) is int and item['code']==0)):
                continue  # The current scenery mode's auxiliary view, not independent acquisition authority.
            if key in data and (type(item) is not dict or item.get('state') not in INACTIVE):
                raise ArmStop('autofocus_competing_activity')
        af=data.get('AutoFocus');self.af_readback_path='AutoFocus' if af is not None else None
        view=data.get('View')
        if require_idle_view and 'View' in data:
            if type(view) is not dict or view.get('state') not in INACTIVE:
                raise ArmStop('autofocus_view_not_idle')
        if type(view) is dict and 'AutoFocus' in view:
            if (type(view.get('cam_id')) is not int or view['cam_id']!=0 or view.get('mode') not in ('scenery','none')
                    or self.preview_owned and not self.preview_stop_requests and (view.get('mode')!='scenery' or view.get('state') not in ('start','working'))):
                raise ArmStop('autofocus_readback_camera_or_mode_mismatch')
            nested=view['AutoFocus']
            if af is not None and (type(af) is not dict or type(nested) is not dict
                    or any(af.get(k)!=nested.get(k) for k in ('state','code','error'))):
                raise ArmStop('autofocus_ambiguous_readback')
            af=nested;self.af_readback_path='View.AutoFocus'
        self.af_state_readback=af.get('state') if type(af) is dict and af.get('state') in ('idle','start','working',*TERMINAL) else None
        if af is not None and (type(af) is not dict or af.get('state') not in ('idle','start','working',*TERMINAL)):
            raise ArmStop('autofocus_app_state_unknown')
        if af and af['state'] in ('start','working','complete') and ('error' in af or 'code' in af and (type(af['code']) is not int or af['code']!=0)):
            raise ArmStop('autofocus_app_state_error')
        return af

    def preview_ready(self):
        for _ in range(20):
            if self.cancel_requested.is_set():raise ArmStop('autofocus_cancelled_before_start')
            if self.view(active=True) is not None:return
            self.stop.wait(.25)
        raise ArmStop('autofocus_preview_not_ready')

    def select_camera0(self):
        current=self.rpc('get_setting')
        if type(current) is not dict or type(current.get('wide_cam')) is not bool:raise ArmStop('autofocus_camera_selection_unknown')
        if current['wide_cam']:
            self.mode_selected_wide=True
            self.rpc('set_setting',dict(wide_cam=False))
        for _ in range(2):
            selected=self.rpc('get_setting')
            if type(selected) is not dict or selected.get('wide_cam') is not False:raise ArmStop('autofocus_camera0_selection_unverified')
            self.stop.wait(.25)
        self.setting_readback['wide_cam']=False;self.camera_selection_verified=True
        self.preview_ready()

    def wheel_idle(self,*,for_focus=False):
        stable=0;previous=None
        for _ in range(8):
            state=self.rpc('get_wheel_state')
            if type(state) is not dict or state.get('state') not in ('idle','moving'):raise ArmStop('autofocus_wheel_state_unknown')
            if state['state']=='idle':
                position=self.rpc('get_wheel_position')
                if type(position) is not int or position not in (0,1,2):raise ArmStop('autofocus_wheel_position_unknown')
                stable=stable+1 if position==previous else 1;previous=position
                if stable==2:
                    if for_focus and position==0:raise ArmStop('autofocus_dark_position_not_usable')
                    self.wheel_readback=dict(state='idle',position=position);return
            else:stable=0
            self.stop.wait(.5)
        raise ArmStop('autofocus_mode_wheel_not_stationary')

    def await_focus(self,end,*,sample=lambda position:None):
        next_read=self.now()+4
        while self.terminal is None and self.now()<end:
            if self.cancel_requested.is_set():
                self.notify('stopping_autofocus')
                self.rpc('stop_auto_focuse')
                break
            if self.now()>=next_read:
                sample(self.position())
                self.activity_reads+=1
                next_read=self.now()+4
                continue
            try:
                if not self.event(self.decode(self.receive(min(end,self.now()+1)))):
                    raise ArmStop('autofocus_unexpected_response')
            except TimeoutError:
                continue
        if self.terminal is None and not self.stop_requests:
            raise ArmStop('autofocus_completion_timeout')

    def run_autofocus(self,*,approved=False,check_only=False,stop_preview_only=False,prepare_preview=False):
        if self.used or approved is not True:raise PermissionError('Explicit attended native autofocus required')
        self.used=True;self.direct=not prepare_preview and not (check_only or stop_preview_only)
        before=after=None;error=None;outcome='BLOCKED';idle=False;app_terminal=False;native=None
        try:
            data = self.authenticate()
            mount = data['result'].get('mount')
            stowed = check_only and type(mount) is dict and mount.get('close') is True
            native = self.state(data, closed=stowed)
            f=data['result'].get('focuser',{})
            fs=f.get('state') if type(f) is dict else None
            self.focuser_state_kind=type(fs).__name__
            self.focuser_state_readback=fs if type(fs) is str and fs in ('idle','moving','working') else None
            self.notify('checking')
            # This first slice never changes settings or selects an ambiguous camera.
            if not check_only:
                setting=self.rpc('get_setting')
                if type(setting) is not dict or setting.get('wide_cam') is not False:raise ArmStop('autofocus_camera0_selection_required')
                # Preserve the after-GoTo AF preference.
                self.setting_readback=dict(wide_cam=False,auto_af=setting.get('auto_af') if type(setting.get('auto_af')) is bool else None)
            camera=self.rpc('get_camera_state')
            self.camera_state_readback=camera.get('state') if type(camera) is dict and camera.get('state') in ('idle','working','exposing','reading') else None
            v=self.view(recovery=stop_preview_only)
            recovery_view_active=stop_preview_only and type(v) is dict and v.get('state') in ('start','working')
            if stop_preview_only and not recovery_view_active:check_only=True
            if type(camera) is not dict or camera.get('state') not in (('idle','working') if recovery_view_active else ('idle',)):
                raise ArmStop('autofocus_camera_not_idle')
            af=self.app(owned_scenery=recovery_view_active,require_idle_view=check_only)
            if af and af['state'] not in ('idle',*TERMINAL):
                if stop_preview_only:self.unexpected_af=True;self.active_seen=True
                else:raise ArmStop('autofocus_already_active')
            before=self.position();self.pre_preview_position=before
            if stop_preview_only and not check_only:
                self.preview_owned=True  # Adopt cleanup only after all preflight reads pass.
                outcome='PREVIEW_STOPPED'  # Verified only by the cleanup below.
            elif check_only:
                self.stop.wait(.25)
                after = self.position()
                if before != after:
                    raise ArmStop('autofocus_position_not_stationary')
                final = self.rpc('get_device_state')
                self.state(dict(result=final), closed=stowed)
                final_focuser = final.get('focuser')
                self.view()
                final_camera = self.rpc('get_camera_state')
                final_af = self.app(require_idle_view=True)
                idle = (self.focuser_state_readback == 'idle' and type(final_focuser) is dict
                        and final_focuser.get('state') == 'idle' and type(final_camera) is dict
                        and final_camera.get('state') == 'idle'
                        and (final_af is None or final_af['state'] in ('idle', *TERMINAL)))
                self.recovery_idle_verified = idle
                outcome='OBSERVED'
            else:
                if self.cancel_requested.is_set():raise ArmStop('autofocus_cancelled_before_preview')
                if self.buffer:raise ArmStop('autofocus_queued_activity_before_start')
                if self.direct:
                    if self.focuser_state_readback!='idle':raise ArmStop('autofocus_focuser_not_idle')
                    self.camera_selection_verified=True  # Fresh get_setting above; no selector setter.
                else:
                    self.notify('starting_preview');self.rpc('iscope_start_view',dict(mode='scenery'))
                    self.preview_ready()
                    if self.unexpected_af:raise ArmStop('autofocus_unexpected_during_preview')
                    self.select_camera0()
                self.wheel_idle(for_focus=True)
                af=self.app()
                if af and af['state'] in ('start','working'):
                    self.unexpected_af=True
                    raise ArmStop('autofocus_unexpected_during_preview')
                if self.cancel_requested.is_set():raise ArmStop('autofocus_cancelled_before_start')
                if self.buffer:raise ArmStop('autofocus_queued_activity_before_af')
                before=self.position()  # Mode preparation may restore a saved focus position.
                self.notify('starting_autofocus');self.rpc('start_auto_focuse');self.accepted=True
                end=min(self.start+155,self.now()+145)
                self.await_focus(end)
                af=self.app();app_terminal=bool(af and af.get('state') in TERMINAL and af['state']==self.terminal)
                if not app_terminal:raise ArmStop('autofocus_terminal_readback_mismatch')
                after=self.position();self.stop.wait(.25)
                if after!=self.position():raise ArmStop('autofocus_position_not_stationary')
                if self.state(dict(result=self.rpc('get_device_state')),closed=False)!=native:raise ArmStop('autofocus_mount_state_changed')
                outcome='FOCUS_COMPLETE' if self.terminal=='complete' else 'CANCELLED' if self.terminal=='cancel' else 'FAILED'
        except BaseException as exc:
            self.failure_method=self.failed_method
            self.failed_view_readback=dict(self.view_summary) if self.view_summary else None
            error=str(exc) if isinstance(exc,ArmStop) else 'autofocus_parse_'+exc.issue.value if isinstance(exc,_Rejected) else 'timeout' if isinstance(exc,TimeoutError) else type(exc).__name__
            outcome='UNKNOWN' if self.preview_requests or self.dispatched else 'BLOCKED'
        finally:
            if self.preview_owned or self.dispatched or self.unexpected_af:
                if (self.dispatched or self.unexpected_af) and not app_terminal:
                    try:
                        if not self.stop_requests:self.rpc('stop_auto_focuse')
                        af=self.app()
                        if not self.direct:
                            app_terminal=bool(af and af.get('state') in TERMINAL)
                    except BaseException:
                        if self.failure_method is None:self.failure_method=self.failed_method
                        outcome='UNKNOWN';error=error or 'autofocus_stop_unverified'
            if self.preview_owned:
                # Always attempt our own preview shutdown once, even if AF Stop
                # failed. A scenery RTSP view must be closed as a whole view;
                # ContinuousExposure-only stop does not close this mode.
                try:
                    self.notify('stopping_preview');self.rpc('iscope_stop_view',dict(stage=None))
                    self.view();camera=self.rpc('get_camera_state');self.wheel_idle()
                    idle=type(camera) is dict and camera.get('state')=='idle' and (not (self.dispatched or self.unexpected_af) or app_terminal)
                    if not idle:raise ArmStop('autofocus_cleanup_unverified')
                    if stop_preview_only:
                        after=self.position();self.stop.wait(.25)
                        if after!=self.position():raise ArmStop('autofocus_position_not_stationary')
                        final=self.rpc('get_device_state')
                        if self.state(dict(result=final),closed=False)!=native:raise ArmStop('autofocus_mount_state_changed')
                        f=final.get('focuser',{}) if type(final) is dict else {}
                        if type(f) is not dict or f.get('state')!='idle':raise ArmStop('autofocus_recovery_focuser_not_idle')
                        self.focuser_state_readback='idle';self.recovery_idle_verified=True
                except BaseException:
                    if self.failure_method is None:self.failure_method=self.failed_method
                    idle=False;outcome='UNKNOWN';error=error or 'autofocus_cleanup_unverified'
            elif self.direct and self.dispatched:
                # No preview was started, so never stop/adopt a foreign view.
                # A terminal AF result must still leave measured quiescence.
                try:
                    self.view();camera=self.rpc('get_camera_state');af=self.app()
                    after=self.position();self.stop.wait(.25)
                    stable=after==self.position()
                    final=self.rpc('get_device_state');f=final.get('focuser',{}) if type(final) is dict else {}
                    self.camera_state_readback=camera.get('state') if type(camera) is dict else None
                    fs=f.get('state') if type(f) is dict else None
                    self.focuser_state_kind=type(fs).__name__
                    self.focuser_state_readback=fs if fs in ('idle','moving','working') else None
                    if self.state(dict(result=final),closed=False)!=native:raise ArmStop('autofocus_mount_state_changed')
                    idle=bool(stable and type(camera) is dict and camera.get('state')=='idle'
                              and type(f) is dict and f.get('state')=='idle' and app_terminal
                              and af and af.get('state') in TERMINAL and af['state']==self.terminal)
                    if not idle:raise ArmStop('autofocus_direct_idle_unverified')
                    self.direct_idle_verified=True
                except BaseException:
                    if self.failure_method is None:self.failure_method=self.failed_method
                    idle=False;outcome='UNKNOWN';error=error or 'autofocus_direct_idle_unverified'
            self.buffer.clear()
            if self.sock is not None:
                try:self.sock.close()
                except OSError:idle=False;outcome='UNKNOWN';error='autofocus_socket_close_failed'
        if self.tracking_faults:
            outcome='UNKNOWN';error=error or 'autofocus_tracking_fault'
        return self.result(outcome,error,before,after,idle,native,app_terminal)

    def result(self,outcome,error,before,after,idle,native,app_terminal):
        return dict(outcome=outcome,error=error,camera=0,mode='unchanged' if self.direct else 'scenery',preparation='direct_camera0' if self.direct else 'owned_scenery',direct_idle_verified=self.direct_idle_verified,activity_reads=self.activity_reads,source='synthetic_fixture' if getattr(self.signer,'fixture_only',False) is True else 'native_autofocus_rpc',
            api_accepted=self.accepted,autofocus_requests=self.requests,preview_requests=self.preview_requests,stop_requests=self.stop_requests,
            preview_stop_requests=self.preview_stop_requests,af_stop_acknowledged=self.af_stop_acknowledged,preview_stop_acknowledged=self.preview_stop_acknowledged,
            failed_method=self.failure_method if error else None,ignored_setting_duplicates=self.ignored_setting_duplicates,
            native_settings=self.setting_readback,camera_selection_requests=self.selection_requests,camera_selection_verified=self.camera_selection_verified,mode_selected_wide=self.mode_selected_wide,failed_view_readback=self.failed_view_readback,unexpected_autofocus_during_preview=self.unexpected_af,
            tracking_faults=self.tracking_faults,view_readback=self.view_summary,camera_state_readback=self.camera_state_readback,wheel_readback=self.wheel_readback,
            af_state_readback=self.af_state_readback,af_readback_path=self.af_readback_path,focuser_state_readback=self.focuser_state_readback,focuser_state_kind=self.focuser_state_kind,
            recovery_idle_verified=self.recovery_idle_verified,readback_basis='current_native_idle_not_AF_success' if self.recovery_idle_verified else 'matching_AF_terminal' if app_terminal else 'unverified',
            operator_cancel_requested=self.cancel_requested.is_set(),completion_event=self.terminal,completion_readback=app_terminal,error_code=self.event_code if self.event_code is not None else self.rpc_error_code,
            initial_position=before,focus_position=after,pre_preview_position=self.pre_preview_position,secondary_scenery_view_observed=self.secondary_view_seen,camera_idle_verified=idle,native_state=native,
            internal_exposures='firmware_managed_count_and_duration_unverified',optical_focus_verified=False,
            automatic_retry=False,rows=self.rows)

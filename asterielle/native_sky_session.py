# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""One attended follow-on operation on the already acquired Telephoto Star view."""

from copy import deepcopy
from math import isfinite

from .native_arm import ArmStop
from .native_autofocus import NativeAutofocusOperation, INACTIVE, TERMINAL
from .native_initialization import target_input

STAGES = ('focus', 'single', 'stack', 'observe')
ALT_AZ_EXPOSURES = (10, 20, 30)
EQ_EXPOSURES = (*ALT_AZ_EXPOSURES, 60)


def sky_task(value):
    if type(value) is not dict or not {'target','stage','seconds'} <= set(value) <= {'target','stage','seconds','minutes','configure_retention','mount_mode'}:
        raise ValueError('Select an astronomical stage')
    stage, seconds, minutes = value['stage'], value['seconds'], value.get('minutes')
    mode=value.get('mount_mode','Alt/Az')
    if (mode not in ('Alt/Az','EQ') or stage not in STAGES or type(seconds) is not int
            or seconds not in (EQ_EXPOSURES if mode=='EQ' else ALT_AZ_EXPOSURES)
            or 'configure_retention' in value and (value['configure_retention'] is not True or stage=='focus')
            or stage != 'observe' and (seconds!=10 or 'minutes' in value)
            or stage == 'observe' and minutes is not None
            and (type(minutes) is not int or not 1<=minutes<=1440)):
        raise ValueError('Choose a subexposure supported by this mount mode and a positive duration or Until stopped')
    return dict(value,target=target_input(value['target']))


class NativeSkySession(NativeAutofocusOperation):
    MAX_SECONDS = 245
    MAX_FRAMES = 2048
    MAX_BYTES = 4*1024*1024

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.stage = None
        self.closing = False
        self.stack_sent = False
        self.stack_active = False
        self.initializing = False
        self.initialization_started = None
        self.stats = {}

    def event(self,data):
        if not isinstance(data,dict) or 'Event' not in data:
            return False
        name, state = data['Event'],data.get('state')
        if name=='AutoFocus' and self.stage=='focus':
            return super().event(data)
        if (any(k in data for k in ('id','method')) or data.get('jsonrpc','2.0')!='2.0'
                or type(data.get('code',0)) is not int):
            raise ArmStop('sky_event_identity_unknown')
        code = data.get('code',0)
        if (self.stack_sent and not self.stack_active and not self.expected_equ_mode
                and name in ('Initialise','3PPA') and data.get('route') in (None,[],['View'],['View','Initialise'])
                and not code and 'error' not in data and state in ('start','working','complete','cancel')):
            if state=='cancel' and not self.closing:
                raise ArmStop('sky_initialization_interrupted')
            if state in ('start','working'):
                self.initializing=True
                if self.initialization_started is None:
                    self.initialization_started=self.now()
                self.progress(dict(phase='sky_initializing'))
            return True
        if (self.initializing and name in ('PlateSolve','ScopeGoto','AutoGoto','AutoGotoStep')
                and data.get('route') in (['View','Initialise'],['View','Initialise','3PPA'],
                                          ['View','Initialise','AutoGoto'],['View','AutoGoto'])
                and not code and 'error' not in data
                and state in ('start','working','solving','complete','cancel')):
            return True
        if name=='ScopeTrack' and self.initializing and data.get('route') in (None,[]):
            if (state,data.get('tracking'),code) in (('on',True,0),('off',False,0)) and 'error' not in data:
                return True
        if name=='ScopeTrack':
            if (state,data.get('tracking'),code) != ('on',True,0) or type(data.get('tracking')) is not bool:
                raise ArmStop('sky_tracking_changed')
            return True
        if (self.stack_sent and name in ('Annotate','PlateSolve') and data.get('page')=='stack'
                and data.get('route') in (None,[],['View','Stack']) and not code and 'error' not in data
                and state in ('start','working','solving','complete','cancel')):
            # The stack's per-frame solve is distinct from a competing pointing
            # operation. Frame acceptance still comes from native Stack counts.
            return True
        if name=='Stack':
            if (self.stack_sent and state=='frame_complete' and code==0 and data.get('error')=='no error'
                    and not any(k in data for k in ('id','method','result'))):
                self._counts(data)
                return True
            if not self.stack_sent or state not in ('start','working','complete','cancel'):
                raise ArmStop('sky_unexpected_stack_event')
            if state in ('start','working'):
                self.stack_active=True
            if not self.closing and state in ('complete','cancel'):
                raise ArmStop('sky_stack_ended_early')
            if not code:
                self._counts(data)
        elif self.closing and name in ('Exposure','ContinuousExposure') and code==514:
            return True
        elif (self.closing and self.stack_sent and name=='Exposure' and state=='fail'
              and data.get('page')=='stack' and code==253 and data.get('error')=='aborted'):
            return True
        elif (self.closing and self.stack_sent and name=='SaveImage' and state=='complete'
              and code==0 and 'error' not in data):
            # The firmware can save the completed stack before acknowledging Stop.
            # The event is informational; camera and tracking still need readback.
            return True
        elif name not in ('View','SecondView','ContinuousExposure','Exposure','FocuserMove','PiStatus','DiskSpace',
                           'Client','Setting','Temp','BalanceSensor','AIProcess','Sleep','SelectCamera','WheelMove'):
            raise ArmStop('sky_unexpected_activity')
        if code or 'error' in data or name=='Client' and data.get('is_master') is False:
            raise ArmStop('sky_firmware_activity_failed')
        if name=='View' and data.get('mode','star')!='star':
            raise ArmStop('sky_view_mode_changed')
        if name=='View' and 'cam_id' in data and (type(data['cam_id']) is not int or data['cam_id']!=0):
            raise ArmStop('sky_view_camera_changed')
        return True

    def _counts(self,data):
        for field,label in (('stacked_frame','accepted'),('dropped_frame','rejected')):
            value=data.get(field)
            if type(value) is int and 0<=value<=100000:
                self.stats[label]=value

    def _pose(self,device,*,initializing=False,stopping_initialization=False):
        mount=device.get('mount',{})
        firmware=device.get('device',{})
        if (firmware.get('firmware_ver_int')!=2975 or firmware.get('firmware_ver_string')!='9.75'
                or mount.get('close') is not False or mount.get('equ_mode') is not self.expected_equ_mode):
            raise ArmStop('sky_tracking_pose_unverified')
        tracking, movement = mount.get('tracking'), mount.get('move_type')
        if (type(tracking) is not bool or movement not in (('none','slew') if initializing else ('none',))
                or not tracking and not (initializing or stopping_initialization)):
            raise ArmStop('sky_tracking_pose_unverified')
        return tracking

    def _app(self, target, *, active=None, interrupted=None):
        app=(self._exchange('iscope_get_app_state',None,interrupted,timeout=3) if interrupted
             else self.rpc('iscope_get_app_state'))
        view=app.get('View') if isinstance(app,dict) else None
        if (not isinstance(view,dict) or type(view.get('cam_id')) is not int
                or view['cam_id']!=0 or view.get('target_name')!=target['name']):
            raise ArmStop('sky_matching_star_view_required')
        stopped = (self.closing and view.get('mode')=='none'
                   and view.get('stage') in ('Stack','ContinuousExposure','Initialise')
                   and view.get('state') in ('complete','cancel'))
        if view.get('state') not in ('working','complete') and not stopped:
            raise ArmStop('sky_matching_star_view_required')
        # Stopping our internal acquisition preview leaves the confirmed
        # target on firmware 9.75, but View is complete with mode "none".
        retained_target = (view.get('mode') == 'none' and view.get('state') == 'complete'
                           and view.get('stage') == 'ContinuousExposure')
        if view.get('mode') != 'star' and not (retained_target or stopped):
            raise ArmStop('sky_matching_star_view_required')
        pair=view.get('target_ra_dec')
        if (type(pair) is not list or len(pair)!=2 or any(type(x) not in (int,float) or not isfinite(x) for x in pair)
                or abs((pair[0]-target['ra_hours']+12)%24-12)>1e-4 or abs(pair[1]-target['dec_degrees'])>1e-4):
            raise ArmStop('sky_target_changed')
        wide=app.get('SecondView')
        if wide is not None and (not isinstance(wide,dict) or
                (wide.get('state') not in INACTIVE and (wide.get('mode'),wide.get('cam_id'),wide.get('stage'))
                 != ('star',1,'Sleep'))):
            raise ArmStop('sky_unexpected_wide_angle_activity')
        initial_view = (self.initializing and not self.stack_active and view.get('mode')=='star'
                        and view.get('stage')=='Initialise' and view.get('state')=='working')
        if not initial_view and view.get('stage')=='Stack':
            self.initializing=False
        competing = ('DarkLibrary','ViewPlan','ObjectTrack') if initial_view else (
            'Initialise','3PPA','AutoGoto','ScopeGoto','PlateSolve','DarkLibrary','ViewPlan','ObjectTrack')
        for name in competing:
            task=app.get(name) or view.get(name)
            if task is not None and (type(task) is not dict or task.get('state') not in INACTIVE):
                raise ArmStop('sky_competing_activity')
        for name in ('Stack','AutoFocus'):
            detail, global_state = view.get(name),app.get(name)
            if (isinstance(detail,dict) and isinstance(global_state,dict)
                    and detail.get('state')!=global_state.get('state')):
                raise ArmStop('sky_conflicting_activity_readback')
            task=detail or global_state
            if view.get('stage')==name and task is None:
                raise ArmStop('sky_activity_readback_unknown')
            if task is not None and detail is None:
                view=dict(view,**{name:task})
            if task is not None and (type(task) is not dict or task.get('state') not in (*INACTIVE,*TERMINAL,'start','working')):
                raise ArmStop('sky_activity_readback_unknown')
            if task and task.get('state') in ('start','working'):
                if name!=active:
                    raise ArmStop('sky_competing_activity')
                if name=='Stack' and not initial_view:
                    self.stack_active=True
                    self._counts(task)
        if view.get('stage') in ('AutoGoto','ScopeGoto','PlateSolve','DarkLibrary'):
            raise ArmStop('sky_competing_view_stage')
        return view

    def _camera_idle(self):
        camera=self.rpc('get_camera_state')
        if not isinstance(camera,dict) or camera.get('state')!='idle':
            raise ArmStop('sky_camera_idle_unverified')

    def _focus(self,target):
        self.wheel_idle(for_focus=True)
        before=self.position()
        self.progress(dict(phase='sky_focusing',position=before))
        self.rpc('start_auto_focuse')
        self.await_focus(self.now()+90,sample=lambda position:self.progress(
            dict(phase='sky_focusing',position=position)))
        # A terminal event requires new activity and matching fresh readback.
        view=self._app(target)
        terminal=view.get('AutoFocus')
        after=self.position()
        self.stop.wait(.25)
        if (self.terminal not in TERMINAL or not isinstance(terminal,dict)
                or terminal.get('state')!=self.terminal or after!=self.position()):
            raise ArmStop('sky_focus_completion_unverified')
        self._pose(self.rpc('get_device_state'))
        return dict(before=before,after=after,terminal=self.terminal,firmware_code=self.event_code,
                    outcome={'complete':'COMPLETE','fail':'FAILED','cancel':'CANCELLED'}[self.terminal])

    def _stop_stack(self,target):
        if self.initializing and not self.stack_active:
            self._exchange('iscope_stop_view',{'stage':None},self.pending_rpc,timeout=5)
            return True
        acknowledged = True
        try:
            self._exchange('iscope_stop_view',{'stage':'Stack'},self.pending_rpc,timeout=5)
        except (ArmStop,TimeoutError):
            # A lost or rejected reply can follow the firmware already ending
            # the stack. Require the exact target and an explicit idle readback.
            view=self._app(target,interrupted=self.pending_rpc)
            stack=view.get('Stack') or {}
            if stack.get('state') not in INACTIVE and view.get('stage')!='ContinuousExposure':
                raise ArmStop('sky_stack_stop_unverified')
            acknowledged = False
        try:
            self._exchange('iscope_stop_view',{'stage':'ContinuousExposure'},timeout=5)
        except (ArmStop,TimeoutError):
            self._app(target,interrupted=self.pending_rpc)
            self._camera_idle()
        return acknowledged

    def _wait_for_quiescence(self,target,kind,*,stopping_initialization=False):
        deadline=self.now()+7
        while self.now()<deadline:
            view=self._app(target,active=kind)
            task=view.get(kind) or {}
            device=self.rpc('get_device_state')
            tracking=self._pose(device,stopping_initialization=stopping_initialization)
            camera=self.rpc('get_camera_state')
            if (task.get('state') not in ('start','working') and camera.get('state')=='idle'
                    and (kind!='AutoFocus' or (device.get('focuser') or {}).get('state')=='idle')
                    and (not stopping_initialization or view.get('state') in ('complete','cancel'))):
                return tracking
            self.stop.wait(.3)
        raise ArmStop('sky_activity_stop_readback_unverified')

    @staticmethod
    def _setting(settings, group, field):
        values=settings.get(group) if isinstance(settings,dict) else None
        return values.get(field) if isinstance(values,dict) else None

    def run_stage(self,value):
        if self.used:
            raise PermissionError('One explicit astronomical stage per worker')
        self.used=True
        task=sky_task(value)
        self.expected_equ_mode=task.get('mount_mode')=='EQ'
        target,self.stage,seconds=task['target'],task['stage'],task['seconds']
        minutes=task.get('minutes')
        if self.stage=='observe':
            self.MAX_SECONDS=float('inf')
        integration=None
        elapsed=None
        stop_reason=None
        outcome,error,cleanup='BLOCKED',None,None
        changed=[]
        focus=None
        stop_ack=False
        retention=None
        admitted=False
        tracking_retained=False
        idle_verified=False
        try:
            self._pose(self.authenticate()['result'])
            self._app(target)
            self._camera_idle()
            initial=self.rpc('get_setting')
            if not isinstance(initial,dict) or initial.get('wide_cam') is not False:
                raise ArmStop('sky_telephoto_selection_unverified')
            if self.cancel_requested.is_set():
                raise ArmStop('sky_cancelled_before_dispatch')
            admitted=True
            if self.stage=='focus':
                focus=self._focus(target)
                outcome='CHECKED' if focus['terminal']=='complete' else 'STOPPED_WITH_FAULT'
            else:
                get=lambda group,field:self._setting(initial,group,field)
                retention=get('stack','save_discrete_ok_frame')
                continuous=get('stack','cont_capt')
                configure_retention=task.get('configure_retention') is True
                if (type(retention) is not bool or type(continuous) is not bool
                        or not configure_retention and (not retention or continuous)):
                    raise ArmStop('sky_enable_accepted_frame_retention_and_stacking')
                settings=(('exp_ms','stack_l',seconds*1000),('stack_dither','enable',False),
                          ('preview','image_transfer_mode','Jpg'))
                firmware_duration=get('stack','light_duration_min')
                if self.stage=='observe' and type(firmware_duration) is int and firmware_duration>=-1:
                    # OpenSeestar monitors accepted integration independently of the
                    # firmware's wall-clock limit. Restore the previous block at Stop.
                    settings+=(('stack','light_duration_min',-1),)
                current=[get(group,field) for group,field,_ in settings]
                if (type(current[0]) is not int or not 0<current[0]<=180000
                        or type(current[1]) is not bool or current[2] not in ('Jpg','Raw')):
                    raise ArmStop('sky_exposure_dither_or_preview_setting_unverified')
                if configure_retention:
                    settings+=(('stack','save_discrete_ok_frame',True),('stack','cont_capt',False))
                configured={}
                for group,field,selected in settings:
                    configured.setdefault(group,deepcopy(initial[group]))[field]=selected
                for group,updated in configured.items():
                    original=deepcopy(initial[group])
                    if updated!=original:
                        changed.append((group,original))
                        self._exchange('set_setting',{group:updated})
                actual=self.rpc('get_setting')
                if not isinstance(actual,dict) or any(actual.get(group)!=expected for group,expected in configured.items()):
                    raise ArmStop('sky_capture_settings_readback_mismatch')
                retention=self._setting(actual,'stack','save_discrete_ok_frame')
                self._pose(self.rpc('get_device_state'))
                baseline_view=self._app(target)
                baseline_stack=baseline_view.get('Stack') or {}
                before_count=baseline_stack.get('stacked_frame')
                if before_count is not None and (type(before_count) is not int or not 0<=before_count<=100000):
                    raise ArmStop('sky_baseline_frame_count_unverified')
                self._camera_idle()
                if self.cancel_requested.is_set():
                    raise ArmStop('sky_cancelled_before_dispatch')
                self.stack_sent=True
                self._exchange('iscope_start_stack',{'restart':False},timeout=3)
                started=self.now()
                deadline=started+{'single':65,'stack':180,'observe':float('inf')}[self.stage]
                window=started
                accepted_new=False
                last_count=None
                while not self.cancel_requested.is_set():
                    if self.stage=='single' and self.initialization_started is not None:
                        deadline=max(deadline,started+125)
                    if self.now()>=deadline:
                        break
                    view=self._app(target,active='Stack')
                    self._pose(self.rpc('get_device_state'),initializing=self.initializing and view.get('stage')=='Initialise')
                    now=self.now()
                    if self.stage=='observe' and now-window>=20:
                        # Bound each interval; long sessions keep the same owner
                        # and socket but do not accumulate a lifetime byte budget.
                        verified=self.rpc('get_setting')
                        if not isinstance(verified,dict) or any(verified.get(group)!=expected for group,expected in configured.items()):
                            raise ArmStop('sky_capture_settings_readback_mismatch')
                        self.received,self.frames=len(self.buffer),0
                        del self.rows[:-128]
                        window=now
                    if not self.stack_active and now-started>=(125 if self.initialization_started is not None else 65):
                        raise ArmStop('sky_stack_start_unverified')
                    if self.stack_active:
                        elapsed=round(now-started)
                        count=self.stats.get('accepted')
                        if type(count) is int:
                            if last_count is not None and count<last_count:
                                raise ArmStop('sky_stack_counter_changed')
                            if before_count is None or last_count is None and count<before_count:
                                before_count=count
                            last_count=count
                            accepted_new=count>before_count
                            integration=(count-before_count)*seconds
                        self.progress(dict(phase='sky_stacking',seconds=seconds,stats=dict(self.stats),tracking=True,
                                           elapsed_seconds=elapsed,integration_seconds=integration,
                                           goal_seconds=minutes*60 if minutes is not None else None))
                        if self.stage=='single' and accepted_new:
                            stop_reason='first_sub';break
                        if minutes is not None and integration is None and elapsed>=90:
                            raise ArmStop('sky_integration_counts_unavailable')
                        if minutes is not None and integration is not None and integration>=minutes*60:
                            stop_reason='integration_goal';break
                    self.cancel_requested.wait(1)
                if stop_reason is None:
                    stop_reason='stopped' if self.cancel_requested.is_set() else 'qualification_window'
                outcome='CHECKED' if self.stack_active and accepted_new else 'STOPPED_WITH_FAULT'
        except (ArmStop, KeyError, TypeError, TimeoutError, OSError) as exc:
            error=str(exc) if isinstance(exc,ArmStop) else type(exc).__name__
            outcome='STOPPED_WITH_FAULT' if admitted else 'BLOCKED'
        finally:
            if admitted and (self.stack_sent or self.dispatched or changed):
                try:
                    self.closing=True
                    stopping_initialization = self.initializing and not self.stack_active
                    if self.stack_sent:
                        stop_ack=self._stop_stack(target)
                    if self.dispatched:
                        if not focus and not self.stop_requests:
                            self.rpc('stop_auto_focuse')
                        view=self._app(target,active='AutoFocus')
                        if (view.get('mode'),view.get('state'),view.get('stage'))==('star','working','ContinuousExposure'):
                            self._exchange('iscope_stop_view',{'stage':'ContinuousExposure'},timeout=5)
                    tracking_retained=self._wait_for_quiescence(
                        target,'Stack' if self.stack_sent else 'AutoFocus' if self.dispatched else None,
                        stopping_initialization=stopping_initialization)
                    idle_verified=not tracking_retained
                    for group,original in reversed(changed):
                        self._exchange('set_setting',{group:original})
                    if changed:
                        actual=self.rpc('get_setting')
                        if not isinstance(actual,dict) or any(actual.get(group)!=original for group,original in changed):
                            raise ArmStop('sky_settings_restore_unverified')
                except (ArmStop, KeyError, TypeError, TimeoutError, OSError) as exc:
                    cleanup=str(exc) if isinstance(exc,ArmStop) else type(exc).__name__
                    outcome='UNKNOWN'
            if self.sock is not None:
                self.sock.close()
        return dict(outcome=outcome,error=error,cleanup_error=cleanup,starts=int(self.stack_sent or self.dispatched),
                    stop_acknowledged=stop_ack,tracking_retained=tracking_retained and cleanup is None,
                    idle_verified=idle_verified and cleanup is None,
                    focus=focus,stats=self.stats,subexposure_seconds=seconds if self.stage!='focus' else None,
                    save_accepted_frames=retention,stage=self.stage,stop_reason=stop_reason,
                    integration_seconds=integration,elapsed_seconds=elapsed,
                    goal_seconds=minutes*60 if minutes is not None else None)

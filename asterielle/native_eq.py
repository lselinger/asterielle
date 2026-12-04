# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Signed S30 Pro mount-mode and three-point polar alignment operations."""

from math import isfinite

from .native_arm import ArmStop
from .native_autofocus import INACTIVE, NativeAutofocusOperation

ACTIONS = ('select-eq', 'select-altaz', 'stow-eq', 'measure', 'recheck', 'read')
OPERATIONS = tuple('eq-'+action for action in ACTIONS)
ACTIVE_ALIGNMENT = ('start', 'working')


def measurement(data):
    result = {name:data.get(field) for field,name in
              (('x','azimuth'),('y','altitude'),('total','total'))}
    if (any(type(value) not in (int,float) or not isfinite(value) or abs(value)>180
            for value in result.values()) or result['total']<0):
        return None
    return dict(result,ready=abs(result['azimuth'])<=1 and abs(result['altitude'])<=1,
                source='native')


class NativeEquatorial(NativeAutofocusOperation):
    MAX_SECONDS = 355
    MAX_FRAMES = 2400
    MAX_BYTES = 4*1024*1024

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.operation = None
        self.alignment_active = False
        self.terminal_state = None
        self.pa = None
        self.park_done = False
        self.stop_sent = False

    def event(self, data):
        if type(data) is dict and data.get('Event') in ('EqModePA','3PPA','ScopeHome','MountMode'):
            name,state=data['Event'],data.get('state')
            code=data.get('code',0)
            if (any(key in data for key in ('id','method','result')) or data.get('jsonrpc','2.0')!='2.0'
                    or type(code) is not int):
                raise ArmStop('eq_event_invalid')
            if name in ('EqModePA','3PPA'):
                if self.operation not in ('measure','recheck') or not self.dispatched:
                    if state in INACTIVE or state=='fail':
                        return True
                    raise ArmStop('eq_unexpected_alignment')
                if state in ACTIVE_ALIGNMENT:
                    if code or 'error' in data:
                        raise ArmStop('eq_active_event_failed')
                    self.alignment_active=True
                elif name=='EqModePA' and self.alignment_active and state in ('complete','fail','cancel'):
                    if state=='complete' and not code and 'error' not in data:
                        current=measurement(data)
                        if current is not None:
                            self.pa=current
                            self.terminal_state='complete'
                    elif state in ('fail','cancel'):
                        self.terminal_state=state
                self.rows.append(dict(event=name,state=state,code=code))
                return True
            if not self.dispatched or self.operation not in ('select-eq','select-altaz','stow-eq') or code or 'error' in data:
                raise ArmStop('eq_unexpected_park_event')
            if name=='ScopeHome':
                self.park_done=state=='complete' or self.park_done
            return True
        return super().event(data)

    def pose(self, device):
        if not isinstance(device,dict):
            raise ArmStop('eq_native_state_unavailable')
        mount=device.get('mount') or {}
        self.expected_equ_mode=mount.get('equ_mode')
        if type(self.expected_equ_mode) is not bool or type(mount.get('close')) is not bool:
            raise ArmStop('eq_mount_pose_unknown')
        known=self.state({'result':device},closed=mount['close'])
        if mount.get('move_type')!='none':
            raise ArmStop('eq_mount_not_stationary')
        for name in ('focuser','second_focuser'):
            if (device.get(name) or {}).get('state')!='idle':
                raise ArmStop('eq_focuser_busy')
        return known

    def idle(self, device=None, *, cleanup=False):
        pose=self.pose(self.rpc('get_device_state') if device is None else device)
        app=self.rpc('iscope_get_app_state')
        camera=self.rpc('get_camera_state')
        if not isinstance(app,dict) or not isinstance(camera,dict):
            raise ArmStop('eq_activity_unavailable')
        inactive=(*INACTIVE,'fail')
        for name in ('3PPA','EqModePA','SecondView','ViewPlan','Stack','DarkLibrary','AutoGoto',
                     'ScopeGoto','ObjectTrack','AviRecord','AutoFocus','PlateSolve'):
            if name in app and (not isinstance(app[name],dict) or app[name].get('state') not in inactive):
                raise ArmStop('eq_telescope_busy')
        view=app.get('View')
        if view is not None and (not isinstance(view,dict) or view.get('state') not in inactive):
            if (cleanup and self.alignment_active and isinstance(view,dict)
                    and view.get('state') in ACTIVE_ALIGNMENT and view.get('mode')=='star'
                    and view.get('cam_id')==0):
                self._exchange('iscope_stop_view',None)
                return self.idle()
            raise ArmStop('eq_view_not_idle')
        if camera.get('state')!='idle':
            raise ArmStop('eq_camera_busy')
        return pose

    def park(self, pose):
        eq=self.operation!='select-altaz'
        if self.operation!='stow-eq' and not pose['close']:
            raise ArmStop('eq_stow_before_mode_change')
        if self.operation=='stow-eq' and not pose['equ_mode']:
            raise ArmStop('eq_mode_changed')
        if pose['close'] and pose['equ_mode'] is eq:
            return pose
        self.dispatched=True
        self._exchange('scope_park',{'equ_mode':eq})
        deadline=self.now()+60
        while self.now() < deadline:
            self.rpc('get_device_state')
            if self.park_done:
                break
            self.stop.wait(.65)
        if not self.park_done:
            raise ArmStop('eq_park_completion_unverified')
        final=self.idle()
        if final!=dict(close=True,tracking=False,equ_mode=eq):
            raise ArmStop('eq_park_pose_unverified')
        return final

    def align(self, pose):
        if not pose['equ_mode'] or (self.operation=='recheck' and pose['close']):
            raise ArmStop('eq_alignment_pose_mismatch')
        restart=self.operation=='measure'
        params={'restart':restart}
        if restart:
            params['dec_pos_index']=3
        self.dispatched=True
        self._exchange('start_polar_align',params)
        deadline=self.now()+285
        self.progress(dict(phase='measuring'))
        while not self.terminal_state and not self.cancel_requested.is_set() and self.now()<deadline:
            # The firmware owns the routine on this socket. A correlated GET
            # both drains progress and prevents the short TCP idle timeout.
            self.rpc('iscope_get_app_state')
            self.cancel_requested.wait(.8)

    def run_eq(self, action):
        if self.used or action not in ACTIONS:
            raise PermissionError('One scoped EQ operation per signed session')
        self.used=True
        self.operation=action
        final=None
        outcome='blocked'
        reason=None
        measuring=action in ('measure','recheck')
        try:
            final=self.idle(self.authenticate()['result'])
            if self.cancel_requested.is_set():
                return dict(outcome='cancelled',requests=0,pose=final)
            if action=='read':
                outcome='observed'
            elif measuring:
                self.align(final)
            else:
                final=self.park(final)
                outcome='verified'
        except (ArmStop,OSError,TimeoutError,ValueError,TypeError,KeyError) as error:
            reason=str(error) if isinstance(error,ArmStop) else type(error).__name__
            if self.dispatched:
                final=None
                outcome='uncertain'
        finally:
            if measuring and self.dispatched:
                try:
                    if self.terminal_state is None:
                        self.stop_sent=True
                        self._exchange('stop_polar_align',None)
                    final=self.idle(cleanup=True)
                    if not final['equ_mode']:
                        raise ArmStop('eq_mode_changed')
                    outcome=('verified' if self.pa is not None and self.terminal_state=='complete' and not self.cancel_requested.is_set()
                             else 'cancelled' if self.cancel_requested.is_set() else 'failed')
                    if outcome=='failed' and reason is None:
                        reason='eq_alignment_no_verified_measurement'
                except (ArmStop, OSError, TimeoutError, ValueError, TypeError, KeyError) as error:
                    outcome='uncertain'
                    final=None
                    reason=str(error) if isinstance(error,ArmStop) else type(error).__name__
            if self.sock is not None:
                self.sock.close()
        return dict(outcome=outcome,error=reason,requests=int(self.dispatched),pose=final,
                    alignment=self.pa if outcome=='verified' and measuring else None,
                    stop_requested=self.stop_sent,rows=self.rows)

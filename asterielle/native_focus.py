# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Single ten-step native focus adjustment; absolute request, measured readback.

ALP adjust_focus is a protocol reference only. No runtime controller dependency.
The ten-step bound is a qualification policy, not a claimed mechanical limit.
"""
import json

from .native_arm import NativeArmOperation, ArmStop


class NativeFocusOperation(NativeArmOperation):
    MAX_SECONDS=30

    def event(self,data):
        if type(data) is dict and data.get('Event')=='FocuserMove':
            self.rows.append(dict(event='FocuserMove',state=data.get('state') if data.get('state') in ('start','working','complete','fail') else None,
                                  code=data.get('code') if type(data.get('code')) is int else None))
            if (not self.dispatched or 'state' in data and data['state'] not in ('start','working','complete')
                    or any(k in data for k in ('id','method','result','error','jsonrpc'))
                    or 'code' in data and (type(data['code']) is not int or data['code']!=0)):
                raise ArmStop('focus_event_failed_or_unknown')
            return True  # Notification is evidence, never position/completion authority.
        return super().event(data)

    def rpc(self,method,number,params=None):
        allowed=('get_device_state','get_focuser_position','get_view_state','get_camera_state','move_focuser')
        if method not in allowed:raise ArmStop('focus_method_refused')
        if method=='move_focuser':
            if self.dispatched:raise ArmStop('focus_retry_refused')
            self.dispatched=True  # Even a failed send may have reached the device.
        frame=dict(id=number,method=method)
        if params is not None:frame['params']=params
        end=self.now()+3
        self.send(json.dumps(frame,separators=(',',':')).encode()+b'\r\n',end,method=method,request_id=number)
        while True:
            data=self.decode(self.receive(end),status=method=='get_device_state')
            if self.event(data):continue
            if (type(data.get('id')) is not int or data['id']!=number
                    or data.get('method',method)!=method or data.get('jsonrpc','2.0')!='2.0'
                    or 'error' in data or type(data.get('code')) is not int or data['code']!=0):
                raise ArmStop('focus_rpc_failed_or_invalid')
            result=data.get('result')
            if type(result) is dict and ('error' in result or 'code' in result and result['code']!=0):
                raise ArmStop('focus_nested_error')
            return result

    def position(self,number):
        value=self.rpc('get_focuser_position',number)
        if type(value) is not int or not 0<=value<=2**31-1:raise ArmStop('invalid_focus_position')
        return value

    def run_focus(self,operation,*,approved=False):
        if self.used or operation not in ('focus-minus','focus-plus') or approved is not True:
            raise PermissionError('Explicit bounded focus adjustment required')
        self.used=True;before=after=wanted=None;native=None;error=None;outcome='BLOCKED'
        try:
            data=self.authenticate();mount=data['result'].get('mount',{})
            self.expected_equ_mode=mount.get('equ_mode')
            if type(self.expected_equ_mode) is not bool or type(mount.get('close')) is not bool:
                raise ArmStop('focus_mount_state_unknown')
            native=self.state(data,closed=mount['close'])
            view=self.rpc('get_view_state',5)
            camera=self.rpc('get_camera_state',6)
            if type(camera) is not dict or camera.get('state')!='idle':raise ArmStop('focus_camera_not_idle')
            nested=view.get('View') if type(view) is dict else None
            if not (type(nested) is dict and nested.get('state') in ('idle','cancel','complete')
                    or view=={} and native==dict(close=True,tracking=False,equ_mode=False)):
                raise ArmStop('focus_view_active_or_unknown')
            before=self.position(7);wanted=before+(-10 if operation=='focus-minus' else 10)
            if not 0<=wanted<=2**31-1:raise ArmStop('focus_position_encoding_limit')
            if self.buffer:raise ArmStop('focus_queued_data_before_movement')
            self.phase='focus_ack'
            self.rpc('move_focuser',8,dict(step=wanted,ret_step=True));self.accepted=True
            self.phase='focus_readback';stable=0
            for number in range(9,19):
                if self.stop.wait(.25):raise ArmStop('operator_stop_no_focus_abort')
                after=self.position(number)
                stable=stable+1 if after==wanted else 0
                if stable==2:break
            if stable!=2:raise ArmStop('focus_position_not_verified')
            final=dict(result=self.rpc('get_device_state',19))
            if self.state(final,closed=native['close'])!=native:raise ArmStop('focus_mount_state_changed')
            outcome='FOCUS_VERIFIED';self.phase='focus_verified'
        except BaseException as exc:
            outcome='UNKNOWN' if self.dispatched else 'BLOCKED'
            error=str(exc) if isinstance(exc,ArmStop) else getattr(exc,'reason',type(exc).__name__)
        finally:
            self.buffer.clear()
            if self.sock is not None:
                try:self.sock.close()
                except OSError:outcome='UNKNOWN' if self.dispatched else 'BLOCKED';error='focus_socket_close_failed'
        return dict(outcome=outcome,error=error,arm_requests=0,focus_requests=int(self.dispatched),
                    api_accepted=self.accepted,initial_position=before,requested_position=wanted,
                    focus_position=after,native_state=native,qualified_firmware=native is not None,
                    rows=self.rows,automatic_retry=False,source='native_focus_rpc')

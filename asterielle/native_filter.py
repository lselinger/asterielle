# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded native wheel read/selection, using the existing authenticated transport.

Protocol references and qualification limits: docs/decisions.md D020. No runtime
ALP/SeestarPy import, generic method entry point, implicit selection or retry.
"""
import json

from .native_arm import NativeArmOperation,ArmStop

FILTERS={1:'IR/CUT',2:'LP'}
OPERATIONS={'filter-read':None,'filter-ircut':1,'filter-lp':2,'filter-eq-ircut':1,'filter-eq-lp':2}


def view_readback(result):
    """Record known state vocabulary/shape without target names or arbitrary payloads."""
    view=result.get('View') if type(result) is dict else None
    summary=dict(result_kind=type(result).__name__,wrapper_present=type(result) is dict and 'View' in result,
                 view_kind=type(view).__name__,result_field_count=len(result) if type(result) is dict else None)
    if type(result) is dict:
        for key,allowed in {'state':('idle','start','working','complete','cancel','stopped','none','fail','error'),
                            'mode':('none','star','scenery','moon','sun','planet')}.items():
            summary['root_'+key]=result[key] if type(result.get(key)) is str and result[key] in allowed else None
            summary['root_'+key+'_present']=key in result
    if type(view) is dict:
        vocabulary={'state':('idle','start','working','complete','cancel','stopped','none','fail','error'),
                    'mode':('none','star','scenery','moon','sun','planet'),
                    'stage':('AutoGoto','ScopeGoto','PlateSolve','ContinuousExposure','Stack','AutoFocus','DarkLibrary')}
        for key,allowed in vocabulary.items():
            value=view.get(key)
            summary[key]=value if type(value) is str and value in allowed else None
            summary[key+'_present']=key in view
            summary[key+'_kind']=type(value).__name__
    return summary


class NativeFilterOperation(NativeArmOperation):
    def event(self,data):
        # Firmware 9.75 emitted WheelMove/start without an RPC id or code after
        # the accepted IR/CUT setter. Notifications never satisfy RPCs or prove
        # completion: two correlated idle/position readbacks are still required.
        if type(data) is dict and data.get('Event')=='WheelMove':
            state=data.get('state');code=data.get('code')
            self.rows.append(dict(filter_notification='WheelMove',
                state=state if type(state) is str and state in ('start','working','complete','fail','cancel') else None,
                code=code if type(code) is int and -(2**31)<=code<2**31 else None,
                state_present='state' in data,code_present='code' in data,has_error='error' in data))
            if (state not in ('start','working','complete') or 'error' in data
                    or any(k in data for k in ('id','method','result','jsonrpc'))
                    or 'code' in data and (type(code) is not int or code!=0)):
                raise ArmStop('filter_wheel_event_failed_or_unknown')
            return True
        if type(data) is dict and data.get('Event')=='ScopeMoveToHorizon':
            raise ArmStop('unexpected_arm_activity_during_filter')
        return super().event(data)

    def rpc(self,method,number,params=None):
        if method not in ('get_wheel_position','get_wheel_state','get_view_state','get_camera_state','set_wheel_position'):
            raise ArmStop('filter_method_refused')
        if (type(number) is not int or not 5<=number<=25 or
                method=='set_wheel_position' and (self.dispatched or type(params) is not list or len(params)!=2
                    or type(params[0]) is not int or params[0] not in FILTERS or params[1]!='verify') or
                method!='set_wheel_position' and params is not None):raise ArmStop('filter_request_scope')
        frame=dict(id=number,method=method,params=['verify'] if params is None else params)
        end=min(self.start+30,self.now()+3)
        if method=='set_wheel_position':self.dispatched=True
        self.send(json.dumps(frame,separators=(',',':')).encode()+b'\r\n',end,method=method,request_id=number)
        while True:
            data=self.decode(self.receive(end))
            if self.event(data):continue
            if (type(data.get('id')) is not int or data['id']!=number or data.get('method')!=method
                    or data.get('jsonrpc','2.0')!='2.0' or 'error' in data
                    or type(data.get('code')) is not int):raise ArmStop('filter_reply_invalid')
            next(r for r in reversed(self.rows) if r.get('id')==number)['code']=data['code']
            if data['code']!=0:raise ArmStop('filter_rpc_rejected')
            result=data.get('result')
            if type(result) is dict and ('error' in result or 'code' in result and (type(result['code']) is not int or result['code']!=0)):
                raise ArmStop('filter_nested_error')
            return result

    def wheel(self,number):
        state=self.rpc('get_wheel_state',number)
        if type(state) is not dict or state.get('state') not in ('idle','moving'):
            raise ArmStop('filter_state_schema_unknown')
        if state['state']=='moving':return 'moving',None
        position=self.rpc('get_wheel_position',number+1)
        if type(position) is not int or position not in (0,1,2):raise ArmStop('filter_position_unknown')
        return state['state'],position

    def run_filter(self,operation,*,approved=False):
        if self.used or operation not in OPERATIONS or approved is not True:raise PermissionError('Explicit bounded native filter operation required')
        self.used=True;wanted=OPERATIONS[operation];position=None;idle=False;outcome='BLOCKED';error=None;view_summary=None;camera_idle=None;idle_basis=None
        try:
            data=self.authenticate();result=data['result'];mount=result.get('mount',{});device=result.get('device',{})
            if device.get('firmware_ver_int')!=2975 or device.get('firmware_ver_string')!='9.75':raise ArmStop('filter_firmware_unqualified')
            if any(type(mount.get(k)) is not bool for k in ('close','equ_mode','tracking')) or mount['tracking'] is not False:
                raise ArmStop('filter_native_idle_state_required')
            eq_selection=operation.startswith('filter-eq-')
            if eq_selection and mount['equ_mode'] is not True:
                raise ArmStop('filter_eq_mode_changed')
            self.phase='filter_readback'
            state,position=self.wheel(5);idle=state=='idle'
            view_result=self.rpc('get_view_state',7);view_summary=view_readback(view_result)
            if type(view_result) is dict and not view_result:
                camera=self.rpc('get_camera_state',25)
                camera_idle=type(camera) is dict and camera.get('state')=='idle'
            view=view_result.get('View') if type(view_result) is dict else None
            if type(view) is dict and view.get('state') in ('idle','cancel','complete'):
                idle_basis='native_view_state'
            elif (type(view_result) is dict and not view_result and camera_idle is True
                    and (mount['equ_mode'] is False or eq_selection)):
                # Firmware 9.75 reports an empty View both stowed and open
                # after qualified single captures. Native camera-idle plus the
                # parent's independent two-camera/idle-mount checks are required.
                idle_basis=('native_eq_camera_idle' if mount['equ_mode'] else
                            'native_stowed_altaz_camera_idle' if mount['close'] else 'native_open_altaz_camera_idle')
            if wanted is None:
                outcome='OBSERVED'
            else:
                if not idle or idle_basis is None:
                    raise ArmStop('filter_active_or_unknown_native_view')
                if self.buffer:raise ArmStop('filter_unexpected_queued_data')
                if position==wanted:outcome='OBSERVED'
                else:
                    self.phase='filter_selection_ack'
                    self.rpc('set_wheel_position',8,[wanted,'verify']);self.accepted=True
                    self.phase='filter_selection_readback';stable=0
                    for number in range(9,25,2):
                        state,position=self.wheel(number);idle=state=='idle'
                        stable=stable+1 if idle and position==wanted else 0
                        if stable==2:outcome='VERIFIED';break
                        # The real wheel was still moving at 2.3 s. Keep eight
                        # read attempts, spaced 1 s apart; never resend the setter.
                        if self.stop.wait(1):raise ArmStop('operator_stop_no_filter_abort')
                    if outcome!='VERIFIED':raise ArmStop('filter_readback_did_not_settle')
            self.phase='filter_reported' if outcome=='OBSERVED' else 'filter_verified'
        except BaseException as exc:
            outcome='UNKNOWN' if self.dispatched else 'BLOCKED'
            error=str(exc) if isinstance(exc,ArmStop) else 'timeout' if isinstance(exc,TimeoutError) else type(exc).__name__
        finally:
            self.buffer.clear()
            if self.sock is not None:
                try:self.sock.close()
                except OSError:outcome='UNKNOWN' if self.dispatched else 'BLOCKED';error='filter_socket_close_failed'
        return dict(outcome=outcome,error=error,filter_requests=int(self.dispatched),api_accepted=self.accepted,
                    position=position,wheel_idle=idle,requested_position=wanted,
                    view_readback=view_summary,native_camera_idle=camera_idle,idle_basis=idle_basis,
                    source='synthetic_fixture' if getattr(self.signer,'fixture_only',False) is True else 'native_filter_rpc',hardware_qualified=False,rows=self.rows,
                    automatic_retry=False,automatic_cleanup=False)

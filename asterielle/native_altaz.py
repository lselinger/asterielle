# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Guarded native Alt/Az park, close, and explicitly authorized recovery.

No arbitrary settings, axis commands, reconnect, inverse command or retry. The
supervising harness must hold the existing HardwareLease and establish matching
Alpaca identity/idle state. Upright mounting is an explicit operator prerequisite;
changing equ_mode does not physically reorient or align the base.
"""
import json
from asterielle.handshake import Method
from asterielle.native_authentication import parse_reply
from asterielle.native_arm import NativeArmOperation,ArmStop,TELEMETRY_CONFIRMATION,attitude_readings,autofocus_status_readback
from asterielle.native_autofocus import INACTIVE, settings_reply

AUTHORIZATION='ONE SUPERVISED S30 PRO PARK INTO ALT AZ'
CLOSE_AUTHORIZATION='ONE SUPERVISED S30 PRO NATIVE ALT AZ CLOSE'
CONFIRMATION='ARM STOWED STATIONARY NO WARNING'
ALT_AZ_FRAME=b'{"id":5,"method":"scope_park","params":{"equ_mode":false}}\r\n'


class NativeAltAzDiagnostic(NativeArmOperation):
    authorization=AUTHORIZATION
    initially_closed=True
    initial_equ_mode=True
    def before_park(self, data):
        self.state(data,closed=self.initially_closed)

    def event(self,data):
        name=data.get('Event') if type(data) is dict else None
        if name=='ScopeMoveToHorizon':raise ArmStop('unexpected_arm_open_activity')
        if (name=='ScopeTrack' and self.dispatched and self.accepted
                and (data.get('state'),data.get('tracking'),data.get('code'),data.get('error'),data.get('route'))
                    ==('off',False,270,'below horizon',[])
                and data.get('tracking') is False and data.get('jsonrpc','2.0')=='2.0'
                and not any(k in data for k in ('id','method','result'))):
            self.rows.append(dict(event=name,state='off',code=270,scope='stow_status_only'))
            return True
        if name=='BalanceSensor' and self.dispatched:
            if (data.get('jsonrpc','2.0')!='2.0' or any(k in data for k in ('id','method','result','error'))
                    or not attitude_readings({'balance_sensor':data})):
                raise ArmStop('invalid_stow_balance_observation')
            self.rows.append(dict(event=name,scope='stow_sensor_only'))
            return True
        if name in ('ScopeHome','MountMode','Setting'):
            if not self.dispatched:raise ArmStop('unexpected_precommand_activity')
            if data.get('jsonrpc','2.0')!='2.0' or 'error' in data or ('code' in data and (type(data['code']) is not int or data['code']!=0)):
                raise ArmStop('mode_event_failed')
            if name=='ScopeHome':
                if ('id' in data and (type(data['id']) is not int or data['id']!=5)) or data.get('method','scope_park')!='scope_park':
                    raise ArmStop('park_event_correlation_error')
                state=data.get('state')
                if state not in ('start','working','complete'):raise ArmStop('park_event_failed_or_unknown')
                if state=='complete':self.complete_event=True
            self.rows.append(dict(event=name,state=data.get('state') if name=='ScopeHome' else 'notification',offset=round(self.now()-self.start,3)))
            return True
        return super().event(data)

    def run(self,*,authorization=None,operator_upright_clear=False,
            no_other_controller=False,alpaca_idle_verified=False):
        if (self.used or not callable(self.prompt) or authorization!=self.authorization
                or operator_upright_clear is not True or no_other_controller is not True
                or alpaca_idle_verified is not True):
            raise PermissionError('Explicit current upright, clear, idle supervision required')
        self.used=True;outcome,error,closed='BLOCKED',None,True
        try:
            before=self.authenticate();self.expected_equ_mode=self.initial_equ_mode
            self.phase='preflight'
            self.before_park(before)
            if self.buffer:raise ArmStop('unexpected_queued_data_before_mode_change')
            self.announce('Dispatching ONE native scope_park with equ_mode=false; physical motion remains possible.')
            end=self.now()+3;self.dispatched=True
            self.phase='command_acknowledgement'
            self.send(ALT_AZ_FRAME,end,method='scope_park',request_id=5)
            while True:
                data=self.decode(self.receive(end))
                if self.event(data):continue
                if type(data.get('code')) is int:next(r for r in reversed(self.rows) if r.get('id')==5)['code']=data['code']
                if (type(data.get('id')) is not int or data['id']!=5
                        or data.get('method','scope_park')!='scope_park'
                        or data.get('jsonrpc','2.0')!='2.0' or 'error' in data
                        or type(data.get('code')) is not int or data['code']!=0):
                    raise ArmStop('mode_ack_rejected_or_invalid')
                nested=data.get('result')
                if type(nested) is dict and ('error' in nested or ('code' in nested and (type(nested['code']) is not int or nested['code']!=0))):
                    raise ArmStop('mode_nested_error')
                self.command_reply=data;self.accepted=True;break
            self.phase='completion_event'
            watch_end=self.now()+45
            while not self.complete_event and self.now()<watch_end:
                try:data=self.decode(self.receive(watch_end))
                except TimeoutError:continue
                if not self.event(data):
                    if data==self.command_reply:
                        self.rows.append(dict(duplicate_command_ack=True));continue
                    raise ArmStop('unexpected_response_during_mode_change')
            self.phase='final_state';end=self.now()+3
            self.send(b'{"id":6,"method":"get_device_state","params":["verify"]}\r\n',end,method='get_device_state',request_id=6)
            while True:
                data=self.decode(self.receive(end),status=True)
                if self.event(data):continue
                if type(data.get('id')) is not int or data['id']!=6:raise ArmStop('final_status_correlation_error')
                reply=parse_reply(json.dumps(dict(data,id=4)).encode(),expected_method=Method.STATUS,expected_id=4)
                if not reply.accepted or reply.issue:raise ArmStop(reply.issue or 'final_status_rejected')
                self.expected_equ_mode=False;self.final=self.state(data,closed=True);break
            self.phase='physical_confirmation'
            answer=self.prompt('Confirm physical result: '+CONFIRMATION,min(60,self.remaining(self.start+120)),self.stop)
            self.now()
            if answer==TELEMETRY_CONFIRMATION and self.complete_event and self.accepted and self.final is not None:
                outcome='TELEMETRY_VERIFIED';self.phase='telemetry_verified'
            elif answer==CONFIRMATION:
                self.physical=True;outcome='COMPLETE';self.phase='complete'
            else:raise ArmStop('physical_confirmation_missing')
        except BaseException as exc:
            outcome='UNKNOWN' if self.dispatched else 'BLOCKED'
            error=str(exc) if isinstance(exc,ArmStop) else 'timeout' if isinstance(exc,TimeoutError) else type(exc).__name__
        finally:
            self.buffer.clear()
            if self.sock is not None:
                try:self.sock.close()
                except OSError:
                    closed=False;outcome='UNKNOWN';error='socket_close_failed';self.phase='transport_cleanup';self.transport_end='close_failed'
        return dict(outcome=outcome,error=error,mode_requests=int(self.dispatched),arm_requests=int(self.dispatched),
            api_accepted=self.accepted,completion_event=self.complete_event,final_native_state=self.final,
            physically_confirmed=self.physical,socket_closed=closed,rows=self.rows,
            verification=self.verification(outcome),
            elapsed_seconds=round(self.clock()-self.start,3) if self.start is not None else 0,
            automatic_retry=False,automatic_cleanup=False)


class NativeAltAzCloseDiagnostic(NativeAltAzDiagnostic):
    """One explicit close from an open/idle Alt/Az pose; no mode transition."""
    authorization=CLOSE_AUTHORIZATION
    initially_closed=False
    initial_equ_mode=False


class NativeControlRecovery(NativeAltAzCloseDiagnostic):
    """Claim the native role and stow on that same authenticated socket."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.claim_requested = False
        self.master_verified = False
        self.native_role = None
        self.authority_basis = None

    def event(self, data):
        if data.get('Event') != 'Client':
            return super().event(data)
        master = data.get('is_master')
        if (type(master) is not bool or data.get('jsonrpc','2.0') != '2.0'
                or any(key in data for key in ('id','method','result','error'))
                or 'code' in data and (type(data['code']) is not int or data['code'] != 0)):
            raise ArmStop('native_master_event_invalid')
        self.rows.append(dict(event='Client',is_master=master,claim_requested=self.claim_requested))
        self.native_role = master
        if (self.master_verified or self.authority_basis) and not master:
            raise ArmStop('native_master_role_lost')
        if self.claim_requested and master:
            self.master_verified = True
        return True

    def recovery_rpc(self, request_id, method, params=None):
        end = self.now()+4
        request = {'id':request_id, 'method':method}
        if params is not None:
            request['params'] = params
        self.send(json.dumps(request).encode()+b'\r\n',end,method=method,request_id=request_id)
        while True:
            body = self.receive(end)
            if method=='get_setting':
                data,_ = settings_reply(body)
                if 'Event' in data:
                    data = self.decode(body)
            else:
                data = self.decode(body,status=method=='get_device_state')
            if self.event(data):
                continue
            code = data.get('code')
            if type(code) is int:
                next(row for row in reversed(self.rows) if row.get('id')==request_id)['code'] = code
            result = data.get('result')
            if (type(data.get('id')) is not int or data['id']!=request_id
                    or data.get('method')!=method or data.get('jsonrpc','2.0')!='2.0'
                    or type(code) is not int or code!=0 or 'error' in data
                    or isinstance(result,dict) and ('error' in result or 'code' in result and result['code']!=0)):
                raise ArmStop('native_recovery_'+method+'_rejected_or_invalid')
            return result

    def verify_idle(self, device, camera, app, view):
        self.state({'result':device},closed=False)
        if device['mount'].get('move_type') != 'none':
            raise ArmStop('native_recovery_mount_not_stationary')
        for name in ('focuser','second_focuser'):
            if not isinstance(device.get(name),dict) or device[name].get('state')!='idle':
                raise ArmStop('native_recovery_focuser_not_idle')
        if not isinstance(camera,dict) or camera.get('state')!='idle':
            raise ArmStop('native_recovery_camera_not_idle')
        if not isinstance(app,dict) or not isinstance(view,dict):
            raise ArmStop('native_recovery_activity_unknown')
        from .native_initialization import idle_or_sleeping_second_view
        for source, names in (
            (app, ('View','SecondView','ViewPlan','Stack','DarkLibrary','AutoGoto','ScopeGoto',
                   'PlateSolve','ObjectTrack','AviRecord','Exposure')),
            (view, ('View','SecondView')),
        ):
            for name in names:
                if name=='SecondView' and name in source and idle_or_sleeping_second_view(source[name]):
                    continue
                if name in source and (not isinstance(source[name],dict) or source[name].get('state') not in INACTIVE):
                    raise ArmStop('native_recovery_competing_activity')
        if any(record['state'] in ('start','working') for record in autofocus_status_readback(app)['records']):
            raise ArmStop('native_recovery_autofocus_active')

    def read_idle(self, first_id):
        camera = self.recovery_rpc(first_id,'get_camera_state')
        app = self.recovery_rpc(first_id+1,'iscope_get_app_state')
        view = self.recovery_rpc(first_id+2,'get_view_state')
        device = self.recovery_rpc(first_id+3,'get_device_state',['verify'])
        self.verify_idle(device,camera,app,view)

    def before_park(self, data):
        super().before_park(data)
        self.read_idle(20)
        settings = self.recovery_rpc(29,'get_setting')
        guest_mode = settings.get('guest_mode') if isinstance(settings,dict) else None
        if type(guest_mode) is not bool:
            raise ArmStop('native_guest_mode_unknown')
        if guest_mode is False:
            # Firmware with Guest Mode off uses ordinary signed control and can
            # reject master_cli as unsupported. It grants no exclusive role.
            if self.native_role is False:
                raise ArmStop('native_guest_mode_role_disagrees')
            self.authority_basis = 'authenticated_guest_mode_disabled'
            self.read_idle(25)
            return
        self.claim_requested = True
        self.recovery_rpc(24,'set_setting',{'master_cli':True})
        end = self.now()+4
        while not self.master_verified:
            try:
                event = self.decode(self.receive(end))
            except TimeoutError:
                raise ArmStop('native_master_grant_not_reported') from None
            if not self.event(event):
                raise ArmStop('native_master_grant_uncorrelated')
        self.authority_basis = 'native_master_grant'
        self.read_idle(25)

    def run(self, **kwargs):
        result = super().run(**kwargs)
        return dict(result,master_request=self.claim_requested,master_verified=self.master_verified,
                    authority_basis=self.authority_basis)

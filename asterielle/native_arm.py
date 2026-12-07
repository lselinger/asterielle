# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Single-use supervised native horizon opening; no startup IO or default socket.

Temporary qualification, not a browser command route or generic native dispatcher.
The approved invocation must hold the existing HardwareLease and first establish
matching Alpaca identity/idle state. No credential discovery or key copying here.
"""
from datetime import datetime, timezone
import json
import ipaddress
from math import isfinite
import socket
from threading import Event
import time

from asterielle.handshake import Method
from asterielle.native_authentication import (parse_reply, request, sign_challenge,
                                               _status_object)
from asterielle.native_transport import NativeTarget
from asterielle.seestar_protocol import (_check_depth, _object, _integer, _float,
                                         _reject_constant, power_readings)

AUTHORIZATION = 'ONE SUPERVISED S30 PRO NATIVE HORIZON OPEN'
CONFIRMATION = 'ARM DEPLOYED STATIONARY NO WARNING'
NEGATIVE_CONFIRMATION = 'ARM REMAINS STOWED STATIONARY NO WARNING'
OPEN_FRAME = b'{"id":5,"method":"scope_move_to_horizon","params":["verify"]}\r\n'
TELEMETRY_CONFIRMATION = 'ACCEPT COMPLETION EVENT AND NATIVE POSE WITHOUT PHYSICAL OBSERVATION'
OBSERVATION_AUTHORIZATION = 'ONE S30 PRO AUTHENTICATED ARM STATE READ'


def attitude_readings(result):
    """ALP source-backed numeric paths; no axis/degree/calibration inference."""
    readings={}
    for section,keys in (('balance_sensor',('x','y','angle')),
                         ('compass_sensor',('direction',))):
        source=result.get(section)
        data=source.get('data') if type(source) is dict else None
        if type(data) is not dict:continue
        if 'code' in source and (type(source['code']) is not int or source['code']!=0):continue
        values={key:data[key] for key in keys if type(data.get(key)) in (int,float)
                and isfinite(data[key]) and abs(data[key])<=1e6}
        if values:readings[section]=dict(values=values,units='unqualified',
            calibration='unknown',sensor_state='device_ok' if source.get('code')==0 else 'not_reported',
            source_path=section+'.data')
    return readings


class ArmStop(ValueError):
    pass


def autofocus_status_readback(data):
    """Last firmware AF state only; never correlates another controller's command.

    Keep only known fields. App-state can contain target names and other private
    payloads; neither arbitrary strings nor complete records leave this reader.
    """
    if type(data) is not dict:raise ArmStop('invalid_autofocus_status_reply')
    states=('idle','start','working','complete','fail','cancel')
    records=[];views=[]
    for path,item in (('AutoFocus',data.get('AutoFocus')),
                      ('View.AutoFocus',data.get('View',{}).get('AutoFocus') if type(data.get('View')) is dict else None),
                      ('SecondView.AutoFocus',data.get('SecondView',{}).get('AutoFocus') if type(data.get('SecondView')) is dict else None)):
        if item is None:continue
        if type(item) is not dict:raise ArmStop('invalid_autofocus_status_record')
        records.append(dict(path=path,state=item.get('state') if item.get('state') in states else None,
            code=item['code'] if type(item.get('code')) is int and -2**31<=item['code']<2**31 else None,
            code_present='code' in item,error_present='error' in item,substep='page' in item,
            reported_cam_id=item['cam_id'] if type(item.get('cam_id')) is int and item['cam_id'] in (0,1) else None,
            reported_wide_cam=item['wide_cam'] if type(item.get('wide_cam')) is bool else None))
    for path in ('View','SecondView'):
        item=data.get(path)
        if type(item) is not dict:continue
        stage=item.get('stage');sub=item.get(stage) if type(stage) is str and stage in ('RTSP','ContinuousExposure','AutoFocus') else None
        views.append(dict(path=path,state=item.get('state') if item.get('state') in states else None,
            mode=item.get('mode') if item.get('mode') in ('none','star','scenery','moon','sun','planet') else None,
            reported_cam_id=item['cam_id'] if type(item.get('cam_id')) is int and item['cam_id'] in (0,1) else None,
            stage=stage if stage in ('RTSP','ContinuousExposure','AutoFocus','Stack','AutoGoto','PlateSolve') else None,
            stage_state=sub.get('state') if type(sub) is dict and sub.get('state') in states else None))
    return dict(source='native_app_state_readback',correlation='not_this_controllers_command',
                optical_focus_verified=False,records=records,views=views)

def autofocus_device_readback(data):
    """Report typed fields from the device status, without mapping an AF command."""
    device = data.get('device')
    wide_capability = device.get('can_wide_cam_af') if type(device) is dict else None
    focusers = {}
    for key in ('focuser', 'second_focuser'):
        focuser = data.get(key)
        if type(focuser) is not dict:
            continue
        state = focuser.get('state')
        focusers[key] = dict(state=state if state in ('idle', 'moving', 'working') else None)
        for member in ('step', 'position'):
            value = focuser.get(member)
            if type(value) is int and 0 <= value <= 2**31-1:
                focusers[key][member] = value
    return dict(can_wide_cam_af=wide_capability if type(wide_capability) is bool else None,
                reported_focusers=focusers)


class NativeArmOperation:
    MAX_SECONDS=120
    MAX_FRAMES=64
    MAX_BYTES=65536
    MAX_FRAME_BYTES=8192

    def __init__(self, target, signer, *, socket_factory, clock=time.monotonic,
                 stop=None, prompt=None, announce=lambda message: None,
                 expected_equ_mode=True, event_recorder=None):
        if type(target) is not NativeTarget or ipaddress.ip_address(target.host).version != 4:
            raise ValueError('Explicit native target required')
        if type(expected_equ_mode) is not bool:raise ValueError('Explicit expected mount mode required')
        self.expected_equ_mode=expected_equ_mode
        self.target, self.signer, self.factory = target, signer, socket_factory
        self.clock, self.prompt, self.announce = clock, prompt, announce
        self.event_recorder = event_recorder
        self.stop = Event() if stop is None else stop
        self.read_only_observation=False
        self.arm_recovery_observation=False
        self.used = False
        self.sock = None
        self.buffer = bytearray()
        self.received = self.frames = 0
        self.rows = []
        self.dispatched = self.accepted = self.complete_event = self.physical = False
        self.final = None
        self.start = self.last = None
        self.phase = 'not_started'
        self.transport_end = None
        self.command_reply = None

    def verification(self, outcome):
        """Receipt evidence only; never grants authority or infers physical completion."""
        verified = outcome == 'COMPLETE' and self.accepted and self.final is not None and self.physical
        telemetry_verified=(outcome=='TELEMETRY_VERIFIED' and self.accepted and self.complete_event and self.final is not None and not self.physical)
        return dict(phase=self.phase, command_acknowledged=self.accepted,
                    tracking_faults=[dict(code=r['error_code'],state=r['state']) for r in self.rows
                                     if r.get('scope')=='tracking_after_arm_completion'],
                    completion_event_received=self.complete_event,
                    final_state_verified=self.final is not None, physically_confirmed=self.physical,
                    transport_end=self.transport_end,
                    basis=('event_state_and_physical' if self.complete_event else 'state_and_physical_without_event')
                          if verified else 'completion_event_and_native_state' if telemetry_verified else 'unqualified')

    def now(self):
        value = self.clock()
        if (type(value) not in (int,float) or not 0 <= value <= 2**53 or
                (self.last is not None and value < self.last)):
            raise ArmStop('invalid_clock')
        self.last = value
        if self.start is None:
            self.start = value
        if self.stop.is_set():
            raise ArmStop('operator_stop_no_motor_abort')
        if value - self.start >= self.MAX_SECONDS:
            raise ArmStop('overall_deadline')
        return value

    def remaining(self, end):
        left = min(end, self.start + self.MAX_SECONDS) - self.now()
        if left <= 0:
            raise TimeoutError()
        return left

    def receive(self, end, *, interrupt=None):
        while True:
            self.remaining(end)
            if interrupt is not None and interrupt():
                raise InterruptedError()
            if b'\r\n' in self.buffer:
                body, _, rest = self.buffer.partition(b'\r\n')
                self.buffer = bytearray(rest)
                self.frames += 1
                if len(body) > self.MAX_FRAME_BYTES or self.frames > self.MAX_FRAMES:
                    raise ArmStop('frame_limit')
                return bytes(body)
            if len(self.buffer) > self.MAX_FRAME_BYTES+1 or self.received >= self.MAX_BYTES:
                raise ArmStop('response_limit')
            self.sock.settimeout(min(.025 if interrupt is not None else 5, self.remaining(end)))
            try:
                chunk = self.sock.recv(min(4096,self.MAX_BYTES-self.received))
            except TimeoutError:
                if interrupt is None:
                    raise
                continue
            if type(chunk) is not bytes or not chunk:
                self.transport_end = ('eof_with_partial_frame' if self.buffer else 'eof_between_frames') if type(chunk) is bytes else 'invalid_transport_value'
                raise ArmStop('peer_closed_or_invalid_transport')
            self.received += len(chunk)
            self.buffer.extend(chunk)

    def decode(self, body, *, status=False):
        text = body.decode('utf-8',errors='strict')
        _check_depth(text,16)
        if status:
            data = _status_object(text)[0]
        else:
            data = json.loads(text,parse_int=_integer,parse_float=_float,
                              parse_constant=_reject_constant,object_pairs_hook=_object)
        # Preserve exact notification bytes before any event handler interprets
        # them. RPC/authentication replies and outgoing credentials are excluded.
        if type(data) is dict and 'Event' in data and self.event_recorder is not None:
            self.event_recorder(body, self.clock()-self.start if self.start is not None else None)
        return data

    def event(self, data):
        if type(data) is not dict:
            raise ArmStop('invalid_envelope')
        if 'Event' not in data:
            return False
        name = data['Event']
        if name in ('Warning','Alert'):
            self.rows.append(dict(event=name))
            raise ArmStop('device_warning')
        if self.read_only_observation and name in ('AutoFocus','RTSP','ContinuousExposure','FocuserMove','SelectCamera','WheelMove'):
            # Observe an already-running official-app workflow without adopting
            # it, stopping it or using its events to verify our own commands.
            if (any(k in data for k in ('id','method','result')) or data.get('jsonrpc','2.0')!='2.0'
                    or data.get('state') not in ('idle','start','working','complete','fail','cancel')
                    or 'code' in data and type(data['code']) is not int):raise ArmStop('invalid_native_activity_notification')
            row = dict(event=name,state=data['state'],code=data.get('code'),
                       error_present='error' in data,scope='read_only_external_activity')
            if name in ('AutoFocus','FocuserMove','SelectCamera'):
                camera = data.get('cam_id')
                if type(camera) is int and camera in (0,1):
                    row['reported_cam_id'] = camera
                if type(data.get('wide_cam')) is bool:
                    row['reported_wide_cam'] = data['wide_cam']
                if data.get('route') in ([], ['View'], ['SecondView'], ['View','AutoFocus'], ['SecondView','AutoFocus']):
                    row['reported_route'] = data['route']
                position = data.get('position')
                if name == 'FocuserMove' and type(position) is int and 0 <= position <= 2**31-1:
                    row['reported_position'] = position
            self.rows.append(row)
            return True
        # This terminal notification gives no position evidence. An observer
        # can record a replay and still wait for its own correlated GETs.
        if (name == 'ScopeMoveToHorizon' and data.get('state') == 'fail'
                and type(data.get('code')) is int and data['code'] == 320
                and data.get('error') == 'move failed'
                and not any(k in data for k in ('id','method','result'))
                and data.get('jsonrpc','2.0') == '2.0'):
            self.rows.append(dict(event=name,state='fail',error_code=320))
            if self.read_only_observation:
                return True
            if self.dispatched and self.accepted and self.phase == 'completion_event':
                raise ArmStop('arm_open_move_failed')
        if self.arm_recovery_observation and name in ('ScopeMoveToHorizon','ScopeHome'):
            if (any(k in data for k in ('id','method','result','error')) or data.get('jsonrpc','2.0')!='2.0'
                    or data.get('state') not in ('start','working','complete')
                    or ('code' in data and (type(data['code']) is not int or data['code']!=0))):
                raise ArmStop('arm_recovery_event_failed')
            self.rows.append(dict(event=name,state=data['state'],scope='arm_recovery_observation'))
            return True  # Observations remain independent of any replayed notification.
        # Native ALP dispatches Event notifications independently of RPC replies.
        # Metadata on a notification is not a correlated status response. Never
        # consume its result as telemetry or use it to satisfy a pending reply.
        metadata=[k for k in ('id','method','result','error','jsonrpc') if k in data]
        known_name = name in ('ScopeMoveToHorizon','ScopeTrack','PiStatus','DiskSpace','Client','ScopeHome',
                             'MountMode','Setting','BalanceSensor','CompassSensor','View','SecondView','Exposure')
        if metadata or not known_name:
            self.rows.append(dict(notification_metadata=metadata,
                event=name if known_name else 'unclassified'))
            if not known_name:
                # Unknown strings could contain device/user identifiers. Record
                # shape, never raw names, messages, payloads or authentication data.
                self.rows[-1]['event_name_kind']=type(name).__name__
                if type(name) is str:self.rows[-1]['event_name_length']=len(name)
            if 'error' in data:
                error=data['error'];code=data.get('code',error.get('code') if type(error) is dict else error)
                self.rows[-1].update(error_kind=type(error).__name__,
                    error_code=code if type(code) is int and -2**31<=code<2**31 else None)
                if type(error) is str:self.rows[-1]['error_text_empty']=not error
                if name=='ScopeTrack':
                    if data.get('state') in ('on','off','start','working','complete','fail'):
                        self.rows[-1]['state']=data['state']
                    # Recorded after arm completion, with no correlated tracking
                    # request. Retain the fault and continue only the pending
                    # readback. This grants no tracking or subsequent command.
                    if (self.accepted and self.complete_event and self.phase=='final_state'
                            and data.get('state')=='off' and type(data.get('code')) is int
                            and data['code'] in (207,270) and type(error) is str and error
                            and not any(k in data for k in ('id','method','result'))
                            and data.get('jsonrpc','2.0')=='2.0'):
                        self.rows[-1]['scope']='tracking_after_arm_completion'
                        return True
                    if (self.read_only_observation and data.get('state')=='off'
                            and type(data.get('code')) is int
                            and (data['code'] in (207,270) or (self.arm_recovery_observation and data['code']==203))
                            and data.get('tracking',False) is False and type(error) is str and error
                            and not any(k in data for k in ('id','method','result'))
                            and data.get('jsonrpc','2.0')=='2.0'):
                        self.rows[-1]['scope']='tracking_during_read_only_observation'
                        return True  # Retained fault; only the correlated GET can provide pose.
                    raise ArmStop('native_tracking_event_failed')
        if 'error' in data or data.get('jsonrpc','2.0') != '2.0':
            raise ArmStop('invalid_or_failed_event')
        if name == 'ScopeMoveToHorizon':
            if not self.dispatched:
                raise ArmStop('unexpected_arm_activity')
            if (('id' in data and (type(data['id']) is not int or data['id'] != 5))
                    or data.get('method','scope_move_to_horizon') != 'scope_move_to_horizon'):
                raise ArmStop('arm_event_correlation_error')
            state = data.get('state')
            if ('error' in data or ('code' in data and (type(data['code']) is not int or data['code'] != 0))
                    or state in ('fail','failed','error','cancel','cancelled')):
                raise ArmStop('arm_event_failed')
            if state not in ('start','working','complete'):
                raise ArmStop('unknown_arm_event')
            self.rows.append(dict(event=name,state=state,offset=round(self.now()-self.start,3)))
            if state == 'complete':
                self.complete_event = True
            return True
        if name not in ('PiStatus','DiskSpace','Client'):
            raise ArmStop('unexpected_event')
        if name == 'Client' and data.get('is_master') is False:
            raise ArmStop('native_control_not_master')
        return True

    def send(self, frame, end, *, method, request_id):
        self.sock.settimeout(min(3,self.remaining(end)))
        self.rows.append(dict(method=method,id=request_id,offset=round(self.now()-self.start,3)))
        if method == 'scope_move_to_horizon':
            self.dispatched = True  # A failed send may still have executed.
        self.sock.sendall(frame)
        self.remaining(end)

    def auth_exchange(self, method, request_id, auth_end, **kwargs):
        end = min(auth_end,self.now()+3)
        self.send(request(method,request_id,**kwargs),end,method=method.value,request_id=request_id)
        while True:
            body = self.receive(end)
            # Events use strict JSON. Only pending status gets the qualified
            # identical-duplicate-settings compatibility treatment.
            data = self.decode(body,status=method is Method.STATUS)
            if self.event(data):
                continue
            reply = parse_reply(body,expected_method=method,expected_id=request_id)
            if type(data.get('code')) is int:
                next(r for r in reversed(self.rows) if r.get('id') == request_id)['code'] = data['code']
            if not reply.accepted or reply.issue:
                raise ArmStop(reply.issue or 'native_rejected')
            return reply,data

    def state(self, data, *, closed):
        result = data.get('result')
        if type(result) is not dict:
            raise ArmStop('missing_device_state')
        device,mount = result.get('device'),result.get('mount')
        if type(device) is not dict or type(mount) is not dict:
            raise ArmStop('missing_device_state')
        if device.get('firmware_ver_int') != 2975 or device.get('firmware_ver_string') != '9.75':
            raise ArmStop('firmware_changed')
        if (mount.get('close') is not closed or mount.get('tracking') is not False
                or mount.get('equ_mode') is not self.expected_equ_mode):
            raise ArmStop('native_pose_activity_or_mode_mismatch')
        return dict(close=mount['close'],tracking=mount['tracking'],equ_mode=mount['equ_mode'])

    def authenticate(self):
        self.phase = 'authentication'
        self.now()
        self.sock = self.factory(socket.AF_INET,socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET,socket.SO_KEEPALIVE,0)
        self.sock.settimeout(min(1,self.remaining(self.start+1)))
        self.sock.connect((self.target.host,4700))
        auth_end = self.start+10
        challenge,_ = self.auth_exchange(Method.CHALLENGE,1,auth_end)
        signed = sign_challenge(challenge.challenge,self.signer)
        verified,_ = self.auth_exchange(Method.AUTHENTICATION,2,auth_end,
                                        challenge=challenge.challenge,signature=signed)
        challenge = signed = None
        if not verified.session_envelope:
            checked,_ = self.auth_exchange(Method.VERIFICATION,3,auth_end)
            if checked.verified is not True:
                raise ArmStop('native_unverified')
        _,before = self.auth_exchange(Method.STATUS,4,auth_end)
        return before

    def observe(self, *, authorization=None, include_focus=False, include_autofocus=False, arm_recovery=False, arm_position=False):
        if self.used or authorization != OBSERVATION_AUTHORIZATION:
            raise PermissionError('Explicit native state observation required')
        self.used=True;self.read_only_observation=True;self.arm_recovery_observation=arm_recovery
        report=dict(outcome='BLOCKED',arm_requests=0,source='native_authenticated_status',socket_closed=False)
        try:
            data=self.authenticate();self.phase='observation_validation'
            power_observed_at=datetime.now(timezone.utc).isoformat()
            result=data['result'];mount=result.get('mount',{});device=result.get('device',{})
            values={key:mount[key] for key in ('close','tracking','equ_mode') if type(mount.get(key)) is bool}
            if len(values)!=3:raise ArmStop('invalid_native_mount_state')
            report.update(outcome='OBSERVED',native_state=values,
                          qualified_firmware=device.get('firmware_ver_int')==2975 and device.get('firmware_ver_string')=='9.75',
                          attitude=attitude_readings(result))
            if arm_recovery:
                report['mount_stationary']=mount.get('move_type')=='none' and values['tracking'] is False
            pi_status=result.get('pi_status')
            report['power_observed_at']=power_observed_at
            if type(pi_status) is dict:
                report.update(power_readings(pi_status.get('battery_capacity'), pi_status.get('charge_online'),
                                             pi_status.get('charger_status')))
            if arm_position and values['close'] is False:
                end=self.now()+3
                method='scope_get_horiz_coord'
                self.send(b'{"id":8,"method":"scope_get_horiz_coord"}\r\n',end,method=method,request_id=8)
                while True:
                    reply=self.decode(self.receive(end))
                    if self.event(reply):continue
                    position=reply.get('result')
                    if (type(reply.get('id')) is not int or reply['id']!=8
                            or reply.get('method')!=method or reply.get('jsonrpc','2.0')!='2.0'
                            or type(reply.get('code')) is not int or reply['code']!=0 or 'error' in reply
                            or type(position) is not list or len(position)!=2
                            or any(type(v) not in (int,float) or not isfinite(v) for v in position)
                            or not -90<=position[0]<=90 or not 0<=position[1]<=360):
                        raise ArmStop('arm_recovery_position_unavailable')
                    report['mount_position']=position
                    break
            if include_focus:
                positions=[]
                for number in (5,6):
                    end=self.now()+3
                    self.send(json.dumps(dict(id=number,method='get_focuser_position')).encode()+b'\r\n',end,
                              method='get_focuser_position',request_id=number)
                    while True:
                        reply=self.decode(self.receive(end))
                        if self.event(reply):continue
                        if (type(reply.get('id')) is not int or reply['id']!=number
                                or reply.get('method','get_focuser_position')!='get_focuser_position'
                                or type(reply.get('code')) is not int or reply['code']!=0
                                or 'error' in reply or reply.get('jsonrpc','2.0')!='2.0'
                                or type(reply.get('result')) is not int or not 0<=reply['result']<=2**31-1):
                            raise ArmStop('invalid_focus_position_reply')
                        positions.append(reply['result']);break
                    if number==5 and self.stop.wait(.25):raise ArmStop('operator_stop')
                report['focus_position']=positions[-1]
                report['focus_stable']=positions[0]==positions[1]
            if include_autofocus:
                report['autofocus_device'] = autofocus_device_readback(result)
                end=self.now()+3;number=7
                self.send(json.dumps(dict(id=number,method='iscope_get_app_state')).encode()+b'\r\n',end,
                          method='iscope_get_app_state',request_id=number)
                while True:
                    reply=self.decode(self.receive(end))
                    if self.event(reply):continue
                    if (type(reply.get('id')) is not int or reply['id']!=number
                            or reply.get('method')!='iscope_get_app_state' or type(reply.get('code')) is not int or reply['code']!=0
                            or 'error' in reply or reply.get('jsonrpc','2.0')!='2.0'):
                        raise ArmStop('invalid_autofocus_status_reply')
                    report['autofocus_status']=autofocus_status_readback(reply.get('result'));break
                setting=result.get('setting',{})
                report['wide_cam']=setting.get('wide_cam') if type(setting) is dict and type(setting.get('wide_cam')) is bool else None
            self.phase='observed'
        except BaseException as exc:
            report['outcome']='BLOCKED'
            report['error']=str(exc) if isinstance(exc,ArmStop) else getattr(exc,'reason',type(exc).__name__)
        finally:
            self.buffer.clear()
            if self.sock is not None:
                try:self.sock.close()
                except OSError:
                    report.update(outcome='BLOCKED',error='socket_close_failed');self.phase='transport_cleanup';self.transport_end='close_failed'
                else:report['socket_closed']=True
        report.update(tracking_faults=[dict(code=r['error_code'],state=r['state']) for r in self.rows if r.get('scope')=='tracking_during_read_only_observation'],rows=self.rows,received_bytes=self.received,verification_phase=self.phase,
                      transport_end=self.transport_end,elapsed_seconds=round(self.clock()-self.start,3) if self.start is not None else 0)
        return report

    def run(self, *, authorization=None, operator_stowed_clear=False,
            no_other_controller=False, alpaca_idle_verified=False):
        if (self.used or not callable(self.prompt) or authorization != AUTHORIZATION or operator_stowed_clear is not True
                or no_other_controller is not True or alpaca_idle_verified is not True):
            raise PermissionError('Current supervised, identified idle-device grant required')
        self.used = True
        outcome,error,closed = 'BLOCKED',None,True
        try:
            before=self.authenticate()
            self.phase='preflight'
            self.state(before,closed=True)
            if self.buffer:
                raise ArmStop('unexpected_queued_data_before_motion')
            self.announce('Fresh native closed/idle/matching-mode state verified; dispatching ONE horizon-open command.')
            end = self.now()+3
            self.remaining(end)
            self.phase='command_acknowledgement'
            self.send(OPEN_FRAME,end,method='scope_move_to_horizon',request_id=5)
            while True:
                data = self.decode(self.receive(end))
                if self.event(data):
                    continue
                if type(data.get('code')) is int:
                    next(r for r in reversed(self.rows) if r.get('id') == 5)['code'] = data['code']
                if (type(data.get('id')) is not int or data['id'] != 5
                        or data.get('method','scope_move_to_horizon') != 'scope_move_to_horizon'
                        or data.get('jsonrpc','2.0') != '2.0' or 'error' in data
                        or type(data.get('code')) is not int or data['code'] != 0):
                    raise ArmStop('arm_ack_rejected_or_invalid')
                nested = data.get('result')
                if type(nested) is dict and ('error' in nested or
                        ('code' in nested and (type(nested['code']) is not int or nested['code'] != 0))):
                    raise ArmStop('arm_nested_error')
                self.command_reply=data;self.accepted = True
                break
            self.phase='completion_event'
            watch_end = self.now()+45
            while not self.complete_event and self.now() < watch_end:
                try:
                    data = self.decode(self.receive(watch_end))
                except TimeoutError:
                    continue
                if not self.event(data):
                    if data==self.command_reply:
                        self.rows.append(dict(duplicate_command_ack=True));continue
                    raise ArmStop('unexpected_response_during_motion')
            # A fresh ID6 status is validated before adapting its ID to the
            # existing auth-status decoder's fixed ID4 context.
            self.phase='final_state'
            end = self.now()+3
            frame=b'{"id":6,"method":"get_device_state","params":["verify"]}\r\n'
            self.send(frame,end,method='get_device_state',request_id=6)
            while True:
                data = self.decode(self.receive(end),status=True)
                if self.event(data):
                    continue
                if type(data.get('id')) is not int or data['id'] != 6:
                    raise ArmStop('final_status_correlation_error')
                reply=parse_reply(json.dumps(dict(data,id=4)).encode(),expected_method=Method.STATUS,expected_id=4)
                if not reply.accepted or reply.issue:
                    raise ArmStop(reply.issue or 'final_status_rejected')
                self.final = self.state(data,closed=False)
                break
            self.phase='physical_confirmation'
            answer=self.prompt('Report physical pose: '+CONFIRMATION+' or '+NEGATIVE_CONFIRMATION,
                               min(60,self.remaining(self.start+120)),self.stop)
            self.now()
            if answer == CONFIRMATION:
                self.physical=True;outcome='COMPLETE';self.phase='complete'
            elif answer==TELEMETRY_CONFIRMATION and self.complete_event and self.accepted and self.final is not None:
                outcome='TELEMETRY_VERIFIED';self.phase='telemetry_verified'
            elif answer == NEGATIVE_CONFIRMATION:
                outcome='NO_PHYSICAL_DEPLOYMENT'
            else:
                raise ArmStop('physical_confirmation_missing')
        except BaseException as exc:
            outcome='UNKNOWN' if self.dispatched else 'BLOCKED'
            error=str(exc) if isinstance(exc,ArmStop) else 'operator_stop' if isinstance(exc,KeyboardInterrupt) else 'timeout' if isinstance(exc,TimeoutError) else type(exc).__name__
        finally:
            self.buffer.clear()
            if self.sock is not None:
                try:self.sock.close()
                except OSError:
                    closed=False;outcome='UNKNOWN';error='socket_close_failed';self.phase='transport_cleanup';self.transport_end='close_failed'
        return dict(outcome=outcome,error=error,arm_requests=int(self.dispatched),
                    api_accepted=self.accepted,completion_event=self.complete_event,
                    final_native_state=self.final,physically_confirmed=self.physical,
                    socket_closed=closed,received_bytes=self.received,rows=self.rows,
                    verification=self.verification(outcome),
                    elapsed_seconds=round(self.clock()-self.start,3) if self.start is not None else 0,
                    automatic_retry=False,automatic_cleanup=False)


def recover_missing_arm_receipt(result, observe):
    """One GET-only follow-up after a lost receipt; original outcome stays UNKNOWN."""
    if (result.get('recovery_attempted') or result.get('outcome')!='UNKNOWN' or result.get('arm_requests')!=1
            or result.get('api_accepted') is not True
            or result.get('error') not in ('peer_closed_or_invalid_transport','timeout','TimeoutError','overall_deadline','arm_open_move_failed')):
        return result
    recovered=dict(result,recovery_attempted=True)
    try:recovered['recovery_observation']=observe()
    except Exception as error:recovered['recovery_observation']=dict(outcome='BLOCKED',arm_requests=0,error=type(error).__name__)
    return recovered


def read_stationary_arm_recovery(observe, expected, wait, *, intervals=(.45, .45), retry_transport=False):
    """Read until two native samples confirm a stationary pose within a bounded schedule."""
    consecutive = 0
    prior = None
    observations = []
    for delay in (0, *intervals):
        if delay and wait(delay):
            break
        sample = observe()
        observations.append(sample)
        if sample.get('outcome') != 'OBSERVED':
            if retry_transport and sample.get('error') in ('TimeoutError','peer_closed_or_invalid_transport'):
                consecutive = 0
                prior = None
                continue
            break
        matching = (sample.get('qualified_firmware') is True
                    and sample.get('arm_requests') == 0
                    and sample.get('socket_closed') is True
                    and (expected is None or sample.get('native_state') == expected)
                    and sample.get('mount_stationary') is True)
        pose=sample.get('native_state')
        position=sample.get('mount_position')
        same_pose=prior is not None and prior[0]==pose
        if same_pose and (position is not None or prior[1] is not None):
            before=prior[1]
            same_pose=bool(before and position and abs(before[0]-position[0])<=.03
                           and abs((before[1]-position[1]+180)%360-180)<=.03)
        consecutive=(consecutive+1 if same_pose else 1) if matching else 0
        prior=(pose,position) if matching else None
        if consecutive == 2:
            break
    return {**(observations[-1] if observations else {}),
            'stationary_samples':consecutive,'recovery_attempts':len(observations),
            'tracking_faults':[fault for read in observations for fault in read.get('tracking_faults',())]}


def open_arm_recovery_pose(reading):
    """A stationary but partly open arm cannot qualify as deployed."""
    if (reading.get('outcome')!='OBSERVED' or reading.get('arm_requests')!=0
            or reading.get('qualified_firmware') is not True or reading.get('socket_closed') is not True
            or reading.get('stationary_samples')!=2 or reading.get('mount_stationary') is not True):
        return None
    pose=reading.get('native_state')
    if pose==dict(close=True,tracking=False,equ_mode=False):
        return 'stowed'
    if pose!=dict(close=False,tracking=False,equ_mode=False):
        return None
    position=reading.get('mount_position')
    if (type(position) is not list or len(position)!=2
            or any(type(v) not in (int,float) or not isfinite(v) for v in position)
            or not -90<=position[0]<=90 or not 0<=position[1]<=360):
        return None
    return 'open' if -1<=position[0]<=10 else 'out_of_position'

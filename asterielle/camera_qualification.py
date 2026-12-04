# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Single-use Camera 0 qualification, separate from ordinary GUI authority.

Default dry run. Uses existing HTTP/Connected transports, never Telescope setters.
No resume, takeover, retries, arbitrary commands, credentials or physical controls.
"""
from copy import deepcopy
from datetime import datetime,timezone
from threading import Event,Lock
import time
from urllib.parse import urlencode

from .alpaca import AlpacaEndpoint,AlpacaError,COMMON,PROPERTIES,_devices,_envelope,_property,sanitized_text
from .alpaca_connection import ConnectionTransport,ack

CAMERA='/api/v1/camera/0/'
MOUNT='/api/v1/telescope/0/connected'
MANAGEMENT=('/management/v1/configureddevices','/management/v1/description','/management/apiversions')
MEMBERS=('camerastate','ccdtemperature','sensorname','cameraxsize','cameraysize','heatsinktemperature')
GETS=frozenset((*MANAGEMENT,MOUNT,CAMERA+'interfaceversion',CAMERA+'connected',*(CAMERA+p for p in MEMBERS)))


def utc():return datetime.now(timezone.utc).isoformat()


class QualificationStop(Exception):pass


class Camera0Qualification:
    """One current operator grant, one endpoint, <=23 requests /120 seconds.

    The ordinary GUI's unknown-parent mutation gate is deliberately unchanged.
    A new diagnostic instance is not authority to repeat a completed live session.
    """
    def __init__(self,endpoint,*,transport=None,clock=time.monotonic,stop=None):
        if type(endpoint) is not AlpacaEndpoint:raise ValueError('Explicit numeric endpoint required')
        self.endpoint=endpoint;self.transport=transport;self.clock=clock;self.stop=stop or Event()
        self.lock=Lock();self.used=False;self.owned=False;self.mutation_started=False
        self.connected=None;self.mount=None;self.count=0;self.transaction=0
        self.phase='not_started';self.connect_sent=False;self.disconnect_sent=False
        self.report=dict(outcome='dry_run',requests=[],properties={},transitions=[],
                         connection_verified=False,cleanup_verified=False,final_camera_connected=None,
                         last_observed_camera_connected=None,last_observed_telescope_connected=None,
                         final_telescope_verified=False,telescope_setters_sent=0,source='not_observed')

    def _emit(self,event,**fields):self.recorder(dict(event=event,utc=utc(),**deepcopy(fields)))
    def _transition(self,state):
        self.report['transitions'].append(dict(state=state,utc=utc()))
        self._emit('ownership_transition',state=state)
    def _phase(self,name):
        self.phase=name;self.phase_started=self.clock();self.transaction=0
        self._emit('phase',name=name,requests=self.count,elapsed_seconds=round(self.clock()-self.started,6))
    def _check(self):
        if self.stop.is_set():raise QualificationStop('operator_safety_stop')
        end=min(self.started+(120 if self.phase=='cleanup' else 95),self.phase_started+45)
        if self.clock()>=end:raise QualificationStop('operation_or_session_deadline')
        return end-self.clock()
    def _request(self,path,*,setting=None,property_read=False):
        remaining=self._check()
        if self.count>=23:raise QualificationStop('request_budget')
        put=setting is not None
        if path not in GETS or (put and (path!=CAMERA+'connected' or type(setting) is not bool)):
            raise QualificationStop('command_scope_refused')
        if put:
            if setting:
                if self.phase!='connect' or self.connect_sent or self.connected is not False:
                    raise QualificationStop('connect_authority_missing')
                self.connect_sent=True
            elif self.phase!='cleanup' or not self.owned or self.disconnect_sent:
                raise QualificationStop('cleanup_authority_missing')
            else:self.disconnect_sent=True
            self.mutation_started=True;self.connected=None
            self._transition('connect_pending' if setting else 'disconnect_pending')
        self.count+=1;self.transaction+=1
        tx=0 if path in MANAGEMENT else self.transaction
        row=dict(attempt=self.count,phase=self.phase,method='PUT' if put else 'GET',path=path,
                 setting=setting,started_utc=utc(),timeout_seconds=min(5,remaining),client_transaction_id=tx)
        self._emit('request_started',**row);began=self.clock()
        try:
            raw=(self.transport.set_interface_connected(self.endpoint,'camera',0,setting,tx,row['timeout_seconds']) if put
                 else self.transport.get(self.endpoint,path+('?' +urlencode({'ClientID':4261,'ClientTransactionID':tx}) if path not in MANAGEMENT else ''),row['timeout_seconds']))
            data=ack(raw,tx) if put else _envelope(raw,tx)
            if self.transport.closed is not True:raise QualificationStop('transport_not_closed')
            if self.transport.received>65536:raise QualificationStop('response_limit')
            error=data['ErrorNumber']
            try:message=sanitized_text(data['ErrorMessage'][:256])
            except AlpacaError:message='[withheld: unsafe error message]'
            response={k:data[k] for k in ('ClientTransactionID','ServerTransactionID','ErrorNumber')}
            response['ErrorMessage']=message
            if len(data['ErrorMessage'])>256:response['ErrorMessageTruncated']=True
            value=None
            if not error and not put:
                raw_value=data['Value']
                if path==MANAGEMENT[0]:
                    devices=_devices(raw_value)
                    if not {('camera',0),('telescope',0)}.issubset({(d.device_type,d.number) for d in devices}):
                        raise QualificationStop('required_interfaces_missing')
                    if not any('Seestar S30 Pro' in d.name for d in devices):raise QualificationStop('model_not_verified')
                    value=[dict(DeviceType=d.device_type,DeviceNumber=d.number,DeviceName=d.name,UniqueID='[redacted]') for d in devices]
                elif path==MANAGEMENT[1]:
                    if type(raw_value) is not dict:raise QualificationStop('invalid_description')
                    value={k:sanitized_text(raw_value[k]) for k in ('ServerName','Manufacturer','ManufacturerVersion') if k in raw_value}
                    if 'Location' in raw_value:value['Location']='[redacted]'
                elif path==MANAGEMENT[2]:
                    if (type(raw_value) is not list or 1 not in raw_value or len(raw_value)>32
                            or any(type(v) is not int or not 1<=v<=2**32-1 for v in raw_value)
                            or len(set(raw_value))!=len(raw_value)):
                        raise QualificationStop('unsupported_api')
                    value=raw_value
                else:
                    kind,_,member=path.split('/')[3:]
                    value=_property(raw_value,(COMMON|PROPERTIES.get(kind,{}))[member])
                response['Value']=value
            elif not put:response['Value']='[withheld: unsuccessful property]'
            outcome=('success' if not error else 'unsupported' if error==1024 else
                     'temporarily_unavailable' if error in (1026,1035) else
                     'connection_required' if error==1031 else 'alpaca_error')
            row.update(response=response,outcome=outcome)
            if error:
                if property_read:
                    self.report['properties'][path.rsplit('/',1)[-1]]=dict(outcome=outcome,value=None,error_number=error,
                        error_message=message,received_at=utc(),source=self.report['source'])
                if not (property_read and (error==1024 or (error in (1026,1035) and not path.endswith('/camerastate')))):
                    raise QualificationStop('alpaca_error_'+str(error))
            elif path==MOUNT:
                if self.mount is None:self.mount=value
                self.report['last_observed_telescope_connected']=value
                if value is not self.mount:raise QualificationStop('telescope_connection_changed')
            elif path==CAMERA+'connected':
                self.connected=value;self.report['last_observed_camera_connected']=value
            elif property_read:
                self.report['properties'][path.rsplit('/',1)[-1]]=dict(outcome=outcome,value=value,error_number=0,
                    error_message='',received_at=utc(),source=self.report['source'])
                if path.endswith('/camerastate') and value!=0:raise QualificationStop('camera_not_idle_'+str(value))
            return value
        except Exception as exc:
            row.setdefault('outcome',str(exc) if isinstance(exc,QualificationStop) else type(exc).__name__)
            raise
        finally:
            row.update(finished_utc=utc(),elapsed_seconds=round(self.clock()-began,6),
                       received_http_bytes=self.transport.received,socket_closed=self.transport.closed)
            self.report['requests'].append(row);self._emit('request_finished',**row)

    def _observe(self,seconds):
        until=min(self.clock()+seconds,self.started+94,self.phase_started+44)
        self._emit('operator_observation',seconds=max(0,round(until-self.clock(),3)),requests=self.count)
        while self.clock()<until:
            self._check();self.stop.wait(min(.1,max(0,until-self.clock())))

    def run(self,*,live=False,operator_ready=False,recorder=None,observation_seconds=5):
        if live is not True:
            return dict(outcome='dry_run',maximum_requests=23,overall_seconds=120,cleanup_reserve_seconds=25,
                        camera_members=list(MEMBERS),telescope_setters=False)
        if operator_ready is not True or not callable(recorder):raise PermissionError('Current operator and sanitized recorder required')
        if type(observation_seconds) not in (int,float) or not 0<=observation_seconds<=5:raise ValueError('Bounded observation interval required')
        with self.lock:
            if self.used:raise PermissionError('One-shot qualification already used')
            self.used=True
        self.recorder=recorder;self.started=self.clock();self.transport=self.transport or ConnectionTransport()
        if self.transport.fixture_only is not True and observation_seconds!=5:raise PermissionError('Live observation interval must be five seconds')
        self.report.update(outcome='running',started_at=utc(),source='synthetic_fixture' if self.transport.fixture_only else 'native_http_observation')
        self._emit('session_started',source=self.report['source'],maximum_requests=23,overall_seconds=120,
                   per_request_seconds=5,response_bytes=65536,cleanup_reserve_seconds=25,operator_confirmed=True)
        try:
            self._phase('management')
            for path in MANAGEMENT:self._request(path)
            self._phase('connect');self._request(MOUNT)
            version=self._request(CAMERA+'interfaceversion');self.report['interface_version']=version
            if not 1<=version<=3:raise QualificationStop('incompatible_camera_interface_version')
            if self._request(CAMERA+'connected') is not False:raise QualificationStop('camera_already_connected_owner_unknown')
            if self.started+120-self.clock()<40:raise QualificationStop('insufficient_cleanup_reserve_before_mutation')
            self._request(CAMERA+'connected',setting=True)
            if self._request(CAMERA+'connected') is not True:raise QualificationStop('connect_readback_failed')
            self.owned=True;self.report['connection_verified']=True;self._transition('confirmed_local')
            self._request(MOUNT);self._observe(observation_seconds)
            # Skip optional telemetry instead of consuming the cleanup reserve.
            if self.started+95-self.clock()>=15:
                self._phase('telemetry');self._request(MOUNT)
                if self._request(CAMERA+'connected') is not True:raise QualificationStop('camera_connection_lost')
                for member in MEMBERS:
                    if min(self.started+95,self.phase_started+45)-self.clock()<11:
                        self.report['properties'][member]=dict(outcome='budget_skipped',value=None,error_number=None)
                        continue
                    self._request(CAMERA+member,property_read=True)
                self._request(MOUNT);self._observe(observation_seconds)
            if not self.owned:raise QualificationStop('cleanup_ownership_unknown')
            if self.clock()>self.started+95:raise QualificationStop('cleanup_reserve_exhausted')
            self._phase('cleanup');self._request(MOUNT)
            if self._request(CAMERA+'connected') is True:
                self._request(CAMERA+'connected',setting=False)
                if self._request(CAMERA+'connected') is not False:raise QualificationStop('disconnect_readback_failed')
            self.owned=False;self.report.update(cleanup_verified=True,final_camera_connected=False)
            self._transition('released_verified_false');self._request(MOUNT)
            self.report.update(outcome='complete',final_telescope_verified=True)
        except Exception as exc:
            reason=str(exc) if isinstance(exc,QualificationStop) else 'timeout' if isinstance(exc,TimeoutError) else str(exc) if isinstance(exc,AlpacaError) else 'transport_or_protocol_error'
            self.report.update(outcome='stopped',reason=reason)
            self._transition('uncertain_no_automatic_cleanup' if self.mutation_started else 'no_local_authority')
            self.owned=False
        finally:
            self.report.update(finished_at=utc(),elapsed_seconds=round(self.clock()-self.started,6),request_count=self.count)
            self._emit('session_finished',**{k:v for k,v in self.report.items() if k not in ('requests','properties','transitions')})
        return deepcopy(self.report)

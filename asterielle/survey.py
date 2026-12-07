# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared bounded survey/manual axis coordinator. No automatic startup I/O."""
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
from threading import Event, Thread
import time
from urllib.parse import urlencode
from uuid import uuid4

from .alpaca import AlpacaEndpoint, HTTPTransport, COMMON, PROPERTIES, _envelope, _property, _devices, axis_rates
from .alpaca_connection import ack

RATE = .25

def manual_rate(degrees):
    # Reduce displacement during command/firmware latency; keep the existing tolerance.
    return .1 if abs(degrees)<=.5 else RATE

PULSE_SECONDS = 1.0
HORIZONTAL_SECONDS = 40.0
HORIZONTAL_CONFIRMATION = 'OWNER AUTHORIZED 10 DEGREE HORIZONTAL TEST'

@dataclass(frozen=True)
class HorizontalTrial:
    rate: float
    seconds: float
    expected_travel: tuple[float, float]
    maximum_travel: float
    monitor_interval: float


# Diagnostic presets are selected locally before starting the worker, never by
# a browser request. The production ten-degree and manual modes keep their caps.
HORIZONTAL_TRIALS = {
    'standard': HorizontalTrial(RATE, HORIZONTAL_SECONDS, (9., 11.), 11., 5.),
    'calibrate_half_degree_rate': HorizontalTrial(.5, 6., (2.7, 3.3), 4., 1.),
    'fifteen_degrees': HorizontalTrial(.5, 30., (14., 16.), 17., 4.),
    'calibrate_one_degree_rate': HorizontalTrial(1., 3., (2.7, 3.3), 4., 1.),
    'thirty_degrees': HorizontalTrial(1., 30., (29., 31.), 32., 4.),
}


def stamp():return datetime.now(timezone.utc).isoformat()
def difference(a,b):return (a-b+180)%360-180


class AxisPulse:
    """One fixed positive-rate request and one planned zero-rate stop, never a retry."""
    READ_LIMIT = 80

    def __init__(self, endpoint, *, factory=HTTPTransport, stop=None, clock=time.monotonic, progress=lambda value:None,horizontal_test=False,horizontal_trial='standard',waiter=None,allow_wrap=True,on_sample=lambda sample:None):
        if (type(horizontal_test) is not bool or type(horizontal_trial) is not str
                or horizontal_trial not in HORIZONTAL_TRIALS or horizontal_trial != 'standard' and not horizontal_test):
            raise ValueError('Choose an authorized fixed horizontal trial')
        self.on_sample=on_sample;self.endpoint=endpoint;self.factory=factory;self.raw=factory();self.stop=stop or Event();self.clock=clock;self.progress=progress
        if type(allow_wrap) is not bool:raise ValueError('Explicit wrap policy required')
        self.allow_wrap=allow_wrap and horizontal_trial == 'standard'
        self.horizontal_test=horizontal_test
        self.trial=HORIZONTAL_TRIALS[horizontal_trial]
        self.seconds=self.trial.seconds if horizontal_test else PULSE_SECONDS
        self.wait=waiter or (lambda event,seconds:event.wait(seconds))
        self.tx=0;self.rows=[];self.reads=0;self.deadline=clock()+(90 if horizontal_test else 15)

    def get(self,kind,number,member,axis=None):
        if self.clock()>=self.deadline:raise RuntimeError('Survey read deadline reached')
        if self.reads>=self.READ_LIMIT:raise RuntimeError('Axis read budget exhausted')
        self.reads+=1
        self.tx+=1;path=f'/api/v1/{kind}/{number}/{member}'
        query=dict(ClientID=41021,ClientTransactionID=self.tx)
        if axis is not None:query['Axis']=axis
        data=_envelope(self.raw.get(self.endpoint,path+'?'+urlencode(query),1),self.tx)
        self.rows.append(dict(method='GET',path=path,at=stamp(),error_number=data['ErrorNumber']))
        if self.raw.closed is not True or data['ErrorNumber']:raise RuntimeError('Survey property read failed: '+member)
        return axis_rates(data['Value']) if member=='axisrates' else _property(data['Value'],'bool' if member=='canmoveaxis' else (COMMON|PROPERTIES[kind])[member])

    def pose(self):
        values={k:self.get('telescope',0,k) for k in ('connected','tracking','slewing','alignmentmode','altitude','azimuth')}
        values['measured_at']=stamp()
        if values['connected'] is not True or values['tracking'] is not False or values['slewing'] is not False or values['alignmentmode']!=0:
            raise RuntimeError('Survey requires a connected stationary Alt/Az mount with tracking off')
        return values

    def identity(self):
        for path in ('/management/v1/configureddevices','/management/apiversions','/management/v1/description'):
            if self.clock()>=self.deadline:raise RuntimeError('Axis identity deadline reached')
            self.reads+=1
            data=_envelope(self.raw.get(self.endpoint,path,1),0)
            self.rows.append(dict(method='GET',path=path,at=stamp(),error_number=data['ErrorNumber']))
            if data['ErrorNumber'] or self.raw.closed is not True:raise RuntimeError('Survey identity read failed')
            if path.endswith('configureddevices'):
                devices=_devices(data['Value'])
                if not any(d.device_type=='telescope' and d.number==0 and d.name.startswith('Seestar S30 Pro') for d in devices):raise RuntimeError('Survey device identity changed')
            elif path.endswith('apiversions'):
                if type(data['Value']) is not list or any(type(v) is not int for v in data['Value']) or 1 not in data['Value']:raise RuntimeError('Survey API version changed')
            elif type(data['Value']) is not dict or data['Value'].get('ManufacturerVersion')!='1.3.1-1':raise RuntimeError('Survey driver changed')
        return devices

    def put(self,axis,rate):
        self.tx+=1;path='/api/v1/telescope/0/moveaxis';body=urlencode(dict(ClientID=41021,ClientTransactionID=self.tx,Axis=axis,Rate=rate))
        row=dict(method='PUT',path=path,axis=axis,rate=rate,at=stamp());self.rows.append(row)
        data=ack(self.raw._exchange(self.endpoint,'PUT',path,1,body),self.tx)
        row['error_number']=data['ErrorNumber']
        if self.raw.closed is not True or data['ErrorNumber']:raise RuntimeError('Axis command acknowledgement failed')

    def _horizontal(self,before,report,*,axis=0,degrees=10.,manual=False):
        """Independent timed stop; signed steps share the proven horizontal worker."""
        rate=math.copysign(manual_rate(degrees) if manual else self.trial.rate,degrees)
        tolerance=max(.03,abs(degrees)*.15)
        if not manual and not self.allow_wrap and not 0<=before['azimuth']<360-self.trial.maximum_travel:raise RuntimeError('No-wrap movement envelope is unavailable at current encoder position')
        done=Event();stop_error=[];started=self.clock()
        def zero():
            report.update(stop_attempted=True,stop_dispatched_after_seconds=self.clock()-started)
            path='/api/v1/telescope/0/moveaxis'
            row=dict(method='PUT',path=path,axis=axis,rate=0,at=stamp(),client_id=41022,transaction=1);self.rows.append(row)
            try:
                raw=self.factory()
                data=ack(raw._exchange(self.endpoint,'PUT',path,1,urlencode(dict(ClientID=41022,ClientTransactionID=1,Axis=axis,Rate=0))),1)
                row['error_number']=data['ErrorNumber']
                if raw.closed is not True or data['ErrorNumber']:raise RuntimeError('Stop was not acknowledged')
                report['stop_accepted']=True
            except Exception:stop_error.append('Zero-rate stop acknowledgement is uncertain')
            finally:done.set()
        def deadline_stop():
            self.wait(self.stop,max(0,started+self.seconds-self.clock()));zero()
        report['movement_dispatched']=True
        try:self.put(axis,rate);report['start_accepted']=True
        except Exception:
            zero()  # Planned stop after ambiguous start; never another positive PUT.
            raise RuntimeError('Start acknowledgement uncertain; planned zero-rate stop attempted') from None
        stopper=Thread(target=deadline_stop,daemon=True)
        try:stopper.start()
        except Exception:
            zero();raise RuntimeError('Stop worker unavailable; zero-rate stop attempted') from None
        fault=None;next_read=started+(1 if manual else self.trial.monitor_interval);report['monitor_samples']=[]
        try:
            while not done.is_set():
                self.wait(done,min(.25,max(.001,started+self.seconds-self.clock())))
                if done.is_set():break
                if self.clock()>=self.deadline:raise RuntimeError('Horizontal test deadline reached')
                if self.clock()<next_read:continue
                self.progress('moving')  # Rechecks the coordinator's ownership/conflict guard.
                sample={}
                for kind,number,member,key in (
                    ('telescope',0,'connected','connected'),('telescope',0,'tracking','tracking'),
                    ('telescope',0,'alignmentmode','alignmentmode'),('telescope',0,'altitude','altitude'),
                    ('telescope',0,'azimuth','azimuth'),('camera',0,'connected','camera0_connected'),('camera',1,'connected','camera1_connected')):
                    if done.is_set():break
                    value=self.get(kind,number,member)
                    if done.is_set():break  # A late moving read is not post-stop evidence.
                    sample[key]=value
                if done.is_set():break
                sample['measured_at']=stamp();report['monitor_samples'].append(sample);self.on_sample(dict(sample))
                if (sample['connected'] is not True or sample['tracking'] is not False or sample['alignmentmode']!=0
                        or sample['camera0_connected'] is not False or sample['camera1_connected'] is not False):
                    raise RuntimeError('Connection, camera activity, tracking or mount mode changed')
                da=sample['altitude']-before['altitude'];dz=difference(sample['azimuth'],before['azimuth'])
                primary,cross=(dz,da) if axis==0 else (da,dz)
                if manual:
                    signed=primary*math.copysign(1,degrees)
                    if abs(cross)>.1 or not -.03<=signed<=abs(degrees)+tolerance:
                        raise RuntimeError('Movement left the approved relative encoder envelope')
                elif abs(da)>.1 or not -.03<=dz<=self.trial.maximum_travel:
                    raise RuntimeError('Movement left the approved relative encoder envelope')
                next_read=self.clock()+(1 if manual else self.trial.monitor_interval)
        except Exception as error:fault=error;self.stop.set()
        finally:
            self.wait(done,2)
        if not done.is_set():raise RuntimeError('Zero-rate stop is still uncertain; retain the guard')
        self.progress('stopping_axis')
        if stop_error:raise RuntimeError(stop_error[0])
        if fault:raise RuntimeError(str(fault))
        # A zero-rate acknowledgement precedes physical settling. Allow a short
        # read-only wait, then require the same two stationary position checks.
        report['post_stop_slewing']=[]
        for attempt in range(4):
            if attempt:self.wait(Event(),.25)
            slewing=self.get('telescope',0,'slewing')
            report['post_stop_slewing'].append(slewing)
            if slewing is False:break
        else:raise RuntimeError('Mount continued reporting slewing after the acknowledged Stop')
        after=self.pose();self.wait(Event(),.1);settled=self.pose()
        if abs(after['altitude']-settled['altitude'])>.03 or abs(difference(after['azimuth'],settled['azimuth']))>.03:
            raise RuntimeError('Position was not stationary after the zero-rate stop')
        da=settled['altitude']-before['altitude'];dz=difference(settled['azimuth'],before['azimuth'])
        primary,cross=(dz,da) if axis==0 else (da,dz)
        reached=abs(primary-degrees)<=tolerance if manual else self.trial.expected_travel[0]<=dz<=self.trial.expected_travel[1]
        report.update(after=settled,delta_altitude_degrees=da,delta_azimuth_degrees=dz,stationary_verified=True,target_reached=reached)
        invalid=(abs(cross)>.1 or (not -.03<=primary*math.copysign(1,degrees)<=abs(degrees)+tolerance if self.stop.is_set() else not reached)) if manual else (abs(da)>.1 or not (-.03<=dz<=self.trial.maximum_travel if self.stop.is_set() else reached))
        if invalid:
            raise RuntimeError('Final position differs from the approved horizontal envelope')
        report['outcome']='stopped' if self.stop.is_set() else 'verified'
        return report

    def run_step(self,axis,degrees):
        if (type(axis) is not int or axis not in (0,1) or type(degrees) not in (int,float)
                or not math.isfinite(degrees) or abs(degrees) not in (.1,.25,.5,1.5)):
            raise ValueError('Choose a cardinal axis and supported finite step')
        speed=manual_rate(degrees)
        self.seconds=abs(degrees)/speed;self.deadline=self.clock()+25
        report=dict(outcome='blocked',axis=axis,requested_degrees=degrees,
            rate_degrees_per_second=math.copysign(speed,degrees),pulse_seconds=self.seconds,
            source='synthetic_fixture' if getattr(self.raw,'fixture_only',None) is True else 'native_alpaca' if getattr(self.raw,'fixture_only',None) is False else 'unverified',
            movement_dispatched=False,start_accepted=False,stop_attempted=False,stop_accepted=False,rows=self.rows)
        try:
            if type(getattr(self.raw,'fixture_only',None)) is not bool:raise RuntimeError('Unverified transport provenance')
            self.identity();before=self.pose();report['before']=before
            if self.get('telescope',0,'atpark') is not False:raise RuntimeError('Logical Unpark must be verified separately')
            if [self.get('camera',n,'connected') for n in (0,1)]!=[False,False]:raise RuntimeError('Disconnect both cameras before manual movement')
            if self.get('telescope',0,'canmoveaxis',axis) is not True:raise RuntimeError('Axis movement unsupported')
            rates=self.get('telescope',0,'axisrates',axis)
            if not any(r['Minimum']<=speed<=r['Maximum'] for r in rates):raise RuntimeError('Requested rate is not supported')
            destination=before['azimuth' if axis==0 else 'altitude']+degrees
            if not 0<=before['altitude']<=80 or not (0<=destination<360 if axis==0 else 0<=destination<=80):
                raise RuntimeError('Outside manual qualification envelope: deployed altitude 0–80 degrees, no azimuth wrap')
            if self.stop.is_set():report['outcome']='stopped';return report
            self.progress('moving')
            if self.stop.is_set():report['outcome']='stopped';return report
            return self._horizontal(before,report,axis=axis,degrees=degrees,manual=True)
        except Exception as error:
            report.update(outcome='uncertain' if report['movement_dispatched'] else 'blocked',error=str(error)[:180])
            return report

    def run(self,axis):
        if type(axis) is not int or axis not in (0,1):raise ValueError('Only fixed primary/secondary probes are supported')
        if self.horizontal_test and axis!=0:raise ValueError('The horizontal test only permits axis 0')
        report=dict(outcome='blocked',axis=axis,rate_degrees_per_second=self.trial.rate,pulse_seconds=self.seconds,
                    source='synthetic_fixture' if getattr(self.raw,'fixture_only',None) is True else 'native_alpaca' if getattr(self.raw,'fixture_only',None) is False else 'unverified',
                    movement_dispatched=False,start_accepted=False,stop_attempted=False,stop_accepted=False,rows=self.rows)
        try:
            if self.horizontal_test and type(getattr(self.raw,'fixture_only',None)) is not bool:raise RuntimeError('Unverified transport provenance')
            self.identity()
            before=self.pose();report['before']=before
            if self.get('telescope',0,'atpark') is not False:raise RuntimeError('Logical Unpark must be verified separately before a survey')
            for number in (0,1):
                connected=self.get('camera',number,'connected')
                if connected and (self.horizontal_test or self.get('camera',number,'camerastate')!=0):
                    raise RuntimeError('A camera is active; no survey movement sent')
            if self.get('telescope',0,'canmoveaxis',axis) is not True:raise RuntimeError('Selected axis movement is not supported')
            rates=self.get('telescope',0,'axisrates',axis)
            if not any(r['Minimum']<=self.trial.rate<=r['Maximum'] for r in rates):raise RuntimeError('Probe rate is outside the advertised ranges')
            if self.stop.is_set():report['outcome']='stopped';return report
            self.progress('moving')
            if self.stop.is_set():report['outcome']='stopped';return report
            if self.horizontal_test:return self._horizontal(before,report)
            started=self.clock();start_error=None
            try:
                report['movement_dispatched']=True
                self.put(axis,RATE)
                report['start_accepted']=True
                self.stop.wait(max(0,started+PULSE_SECONDS-self.clock()))
            except Exception as error:start_error=error
            finally:
                # This is the planned stop, including after an ambiguous start.
                # It never repeats a positive movement or issues an inverse slew.
                report['stop_attempted']=True;self.progress('stopping_axis')
                self.put(axis,0);report['stop_accepted']=True
            if start_error:raise RuntimeError('Movement outcome uncertain after start acknowledgement') from None
            after=self.pose();time.sleep(.1);settled=self.pose()
            if abs(settled['altitude']-after['altitude'])>.03 or abs(difference(settled['azimuth'],after['azimuth']))>.03:
                raise RuntimeError('Position was not stationary after the zero-rate stop')
            da=settled['altitude']-before['altitude'];dz=difference(settled['azimuth'],before['azimuth'])
            report.update(after=settled,delta_altitude_degrees=da,delta_azimuth_degrees=dz)
            primary,cross=(dz,da) if axis==0 else (da,dz)
            if not .015<=abs(primary)<=1.5 or abs(cross)>.1:
                raise RuntimeError('Observed movement differs from the expected small selected-axis motion')
            report['outcome']='stopped' if self.stop.is_set() else 'verified'
        except Exception as error:
            report.update(outcome='uncertain' if report['movement_dispatched'] else 'blocked',error=str(error)[:180])
        return report


class Survey:
    def __init__(self,service,enabled=False,*,pulse_factory=AxisPulse,horizontal_test=False,manual_control=False):
        if type(enabled) is not bool:raise ValueError('Explicit survey arming flag required')
        if type(horizontal_test) is not bool:raise ValueError('Explicit horizontal-test mode required')
        self.horizontal_test=horizontal_test
        self.manual_control=manual_control
        self.qualifications={};self.qualification_attempts=0;self.qualification_travel=0.
        self.service=service;self.enabled=enabled;self.pulse_factory=pulse_factory;self.thread=None;self.stop=Event();self.retained=False
        self.marker=service.directory/'survey-active.json'
        self.state=dict(phase='interrupted' if self.marker.exists() or self.marker.is_symlink() else 'idle',
                        id=None,profile_id=None,positions=[],pending_axis=None,error=None,source='not_observed')
        if manual_control:self._load_manual()

    def busy(self):return self.thread is not None and self.thread.is_alive()
    def active(self):return self.state['phase'] not in ('idle','complete','stopped','blocked')
    def view(self):
        record=next((r for r in self.service._store['devices'] if r['id']==self.service._store['selected_id']),None)
        qualified=self.qualifications.get(self._context(record),{}) if record and self.manual_control else {}
        return dict(deepcopy(self.state),qualified_steps=deepcopy(qualified),qualification_profile_id=record['id'] if record else None,manual_control=self.manual_control,qualifications=deepcopy(self.qualifications),qualification_attempts=self.qualification_attempts,qualification_travel=self.qualification_travel,enabled=self.enabled,busy=self.busy(),maximum_positions=0 if self.horizontal_test else 3,
                              mode='manual' if self.manual_control else 'horizontal_test' if self.horizontal_test else 'indoor_survey',rate=RATE,
                              pulse_seconds=HORIZONTAL_SECONDS if self.horizontal_test else PULSE_SECONDS)

    def save(self):
        if not self.state['id']:return
        path=self.service.directory/('survey-'+self.state['id']+'.json');temporary=path.with_suffix('.tmp')
        fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        try:
            with os.fdopen(fd,'w') as stream:json.dump(self.state,stream,allow_nan=False);stream.flush();os.fsync(stream.fileno())
            os.replace(temporary,path)
        finally:
            if temporary.exists():temporary.unlink()

    def clear_marker(self):
        if self.marker.is_symlink():raise RuntimeError('Survey marker changed; no blind reconciliation')
        with self.marker.open() as stream:saved=json.load(stream)
        if saved!={'id':self.state['id'],'profile_id':self.state['profile_id']}:raise RuntimeError('Survey marker changed')
        self.marker.unlink()

    def action(self,value):
        if self.manual_control:return self._manual_action(value)
        action=value.get('action');fields={'survey_start':{'action','id','supervised','no_other_controller'},
            'survey_next':{'action','id'},'survey_confirm':{'action','id','stationary_expected_no_warning'},
            'survey_stop':{'action','id'},'survey_reconcile':{'action','id','stationary_expected_no_warning'}}
        if self.horizontal_test:fields['survey_start']={'action','id','authorized','clearance_confirmed','no_other_controller','confirmation'}
        if action not in fields or set(value)!=fields[action]:raise ValueError('Exact survey action required')
        s=self.service
        with s.lock:
            record=deepcopy(s._record(value['id']))
            if action=='survey_stop':
                if record['id']!=self.state['profile_id']:raise PermissionError('Survey device differs')
                self.stop.set()
                if not self.busy() and self.active() and not self.retained and self.state['phase'] not in ('uncertain','interrupted'):
                    self.state['phase']='stopped';self.clear_marker();self.save()
                return s.snapshot()
            if not self.enabled or record.get('model_key')!='s30-pro' or record['source']!='alpaca':raise PermissionError('The supervised S30 Pro survey is not armed')
            if s._stopped:raise RuntimeError('Telescope service is stopped')
            if action=='survey_start':
                if self.horizontal_test and (value['confirmation']!=HORIZONTAL_CONFIRMATION or self.state['id'] is not None):
                    raise PermissionError('One explicit owner-authorized 10-degree attempt per armed backend is permitted')
                approved=(value['authorized'] is True and value['clearance_confirmed'] is True) if self.horizontal_test else value['supervised'] is True
                if not approved or value['no_other_controller'] is not True:raise PermissionError('Explicit authorization, clearance and no-other-controller confirmation required')
                if self.active() or self.marker.exists() or self.busy():raise PermissionError('Resolve the existing survey first')
                n=s._native_arm.view(record);age=time.time()-s._native_arm.state.get('observed_epoch',0)
                native=n.get('native_state') or {}
                known_pose=(type(native.get('close')) is bool and native.get('tracking') is False and native.get('equ_mode') is False) if self.horizontal_test else native=={'close':False,'tracking':False,'equ_mode':False}
                if (not known_pose or not n.get('qualified_firmware') or not 0<=age<30 or n.get('unsafe')):
                    raise PermissionError('Read a fresh known idle Alt/Az arm state before starting' if self.horizontal_test else 'Read and physically verify the deployed Alt/Az arm before starting')
                if self.horizontal_test:
                    if s._acquisition.enabled and (not s._acquisition.indoor_rehearsal or s._acquisition.attempts):raise PermissionError('Horizontal movement requires disabled acquisition or an unused indoor rehearsal budget')
                    self._owned(record)
                else:
                    if not s._acquisition.enabled or s._acquisition.camera!=1 or s._acquisition.attempt_limit!=3 or s._acquisition.attempts:
                        raise PermissionError('This session requires a fresh explicitly armed three-attempt Camera 1 budget')
                    if s._first_light.owned_target(record,1) is None:raise PermissionError('Current Camera 1 ownership is required')
                if s._hardware_lease is not None or s._session.busy() or s._motion.unsafe():raise PermissionError('Another device operation is pending')
                self.state=dict(phase='checking' if self.horizontal_test else 'capturing',id=uuid4().hex,profile_id=record['id'],positions=[],pending_axis=0 if self.horizontal_test else None,error=None,source='not_observed',started_at=stamp())
                fd=os.open(self.marker,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
                with os.fdopen(fd,'w') as stream:json.dump({'id':self.state['id'],'profile_id':record['id']},stream)
                self.stop=Event();self.deadline=time.monotonic()+900;s._session.automatic=False;s._session.paused=True
                self.save();self._start(record,'move' if self.horizontal_test else 'capture')
            elif action=='survey_reconcile':
                if record['id']!=self.state['profile_id'] or value['stationary_expected_no_warning'] is not True or not self.retained or self.busy():raise PermissionError('A current matching stationary observation and retained local survey are required')
                if self.horizontal_test:self._stationary(record)
                else:
                    pulse=self.pulse_factory(AlpacaEndpoint(record['ip'],record['port']));pulse.pose()
                self.clear_marker();s._end_hardware();self.retained=False;self.state.update(phase='stopped',error=None);self.save()
            else:
                if record['id']!=self.state['profile_id'] or self.busy() or self.stop.is_set():raise PermissionError('Current stationary survey required')
                if time.monotonic()>=self.deadline:raise PermissionError('Survey approval window expired; stop and review')
                if action=='survey_confirm':
                    if self.horizontal_test:raise PermissionError('The horizontal test uses coordinate readbacks, not physical-confirmation input')
                    if self.state['phase']!='awaiting_physical' or value['stationary_expected_no_warning'] is not True:raise PermissionError('Confirm the expected stationary position without warnings')
                    self.state['phase']='capturing';self._start(record,'capture')
                elif self.horizontal_test:raise PermissionError('The horizontal test has no next movement or acquisition')
                elif self.state['phase']=='ready_next' and len(self.state['positions']) in (1,2):
                    self.state['pending_axis']=len(self.state['positions'])-1;self.state['phase']='checking';self._start(record,'move')
                else:raise PermissionError('No next approved position is ready')
            return s.snapshot()

    def _context(self,record):
        import hashlib
        return hashlib.sha256(json.dumps([record['id'],record.get('ip'),record.get('port'),record.get('model_key'),'1.3.1-1','9.75','manual-small-step-rate-v2']).encode()).hexdigest()

    def _load_manual(self):
        from .config_paths import directory_fd
        import stat
        directory=directory_fd(self.service.directory)
        try:
            try:fd=os.open('manual-control.json',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
            except FileNotFoundError:return
            with os.fdopen(fd,'rb') as source:
                info=os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077 or not 0<info.st_size<=262144:raise ValueError('Unsafe manual receipt')
                saved=json.loads(source.read(262145))
            if saved.get('schema_version')!=1 or type(saved.get('qualifications')) is not dict:raise ValueError('Invalid manual receipt')
            for key,entries in saved['qualifications'].items():
                if len(key)!=64 or type(entries) is not dict or len(entries)>16:raise ValueError('Invalid qualification scope')
                for direction,count in entries.items():
                    if direction not in {f'{a}:{d:g}' for a in (0,1) for d in (-1.5,-.5,-.25,-.1,.1,.25,.5,1.5)} or type(count) is not int or not 0<=count<=2:raise ValueError('Invalid qualification count')
            self.qualifications=saved['qualifications']
            previous=saved.get('state')
            if self.marker.exists():
                if type(previous) is not dict or not previous.get('id') or previous.get('phase') in ('idle','complete','blocked','stopped'):raise ValueError('Unmatched interrupted manual receipt')
                self.state=previous;self.state.update(phase='interrupted',error='Backend interrupted. No movement was replayed; verify state and reconcile.')
        except (ValueError,KeyError,TypeError,OSError):
            self.state.update(phase='interrupted',error='Manual receipt needs review; no movement or qualification restored.')
            self.qualifications={}
        finally:os.close(directory)

    def _save_manual(self):
        from .config_paths import directory_fd
        directory=directory_fd(self.service.directory);name='manual-control-'+uuid4().hex+'.tmp'
        try:
            fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=directory)
            with os.fdopen(fd,'w') as out:
                json.dump(dict(schema_version=1,qualifications=self.qualifications,state=self.state),out,allow_nan=False);out.flush();os.fsync(out.fileno())
            os.replace(name,'manual-control.json',src_dir_fd=directory,dst_dir_fd=directory);os.fsync(directory)
        finally:
            try:os.unlink(name,dir_fd=directory)
            except FileNotFoundError:pass
            os.close(directory)

    def _manual_ready(self,record,*,pose=True):
        s=self.service;self._owned(record)
        if s._native_filter.unsafe() or s._native_filter.busy() or s._acquisition.enabled:raise PermissionError('Finish other camera/filter operations before manual movement')
        if pose:
            native=s._native_arm.state
            if (native.get('profile_id')!=record['id'] or not native.get('qualified_firmware')
                    or native.get('native_state')!=dict(close=False,tracking=False,equ_mode=False)
                    or not 0<=time.time()-native.get('observed_epoch',0)<30):
                raise PermissionError('Read fresh native state: arm open, Alt/Az, tracking off (less than 30 seconds old)')

    def _manual_action(self,value):
        action=value.get('action')
        fields={'manual_step':{'action','id','axis','degrees','attended','clearance_confirmed','no_other_controller','qualify'},
            'manual_stop':{'action','id','operation_id'},'manual_reconcile':{'action','id','operation_id','stationary_no_warning'}}
        if action not in fields or set(value)!=fields[action]:raise ValueError('Exact manual control fields required')
        s=self.service
        with s.lock:
            record=deepcopy(s._record(value['id']))
            if not self.enabled or not s.experimental_motion or record.get('model_key')!='s30-pro' or record.get('source')!='alpaca':raise PermissionError('Real manual S30 Pro control is not armed')
            if action!='manual_step':
                if record['id']!=self.state.get('profile_id') or value['operation_id']!=self.state.get('id'):raise PermissionError('Manual operation changed; no action repeated')
                if action=='manual_stop':
                    self.stop.set()
                    if not self.busy() and self.active() and self.state.get('pending_axis') in (0,1):
                        if s._stopped or s._resetting:raise PermissionError('Service unavailable')
                        self.state['phase']='stopping_axis';self._start(record,'manual_stop')
                    return s.snapshot()
                if self.busy() or not self.active() or value['stationary_no_warning'] is not True:raise PermissionError('Confirm the matching stationary telescope without warning before read-only recovery')
                # Recovery observes only. It neither adopts an owner nor clears another process's hardware lock.
                if s._hardware_lease is None and (s.directory/'hardware.lock').exists():raise PermissionError('Interrupted backend hardware guard requires existing local recovery; no lock was removed')
                if s._session.busy() or s._native_arm.busy() or s._native_filter.busy():raise PermissionError('Wait for current device work')
                self._stationary(record)
                self.state.update(phase='stopped',error=None,reconciled_at=stamp(),verification='stationary_readbacks_and_operator_confirmation')
                self.clear_marker();s._end_hardware();self.retained=False;self.save();self._save_manual();self._restore_manual_observer()
                return s.snapshot()
            axis=value['axis'];degrees=value['degrees']
            if type(axis) is not int or axis not in (0,1) or type(degrees) not in (int,float) or not math.isfinite(degrees) or abs(degrees) not in (.1,.25,.5,1.5):raise ValueError('Only signed cardinal steps of 0.1, 0.25, 0.5 or 1.5 degrees are supported')
            if any(value[k] is not True for k in ('attended','clearance_confirmed','no_other_controller')) or type(value['qualify']) is not bool:raise PermissionError('Current attended clearance and exclusive-controller confirmation required')
            if self.busy() or self.active() or self.marker.exists() or self.marker.is_symlink() or s._hardware_lease is not None:raise PermissionError('Finish or reconcile the current movement first')
            self._manual_ready(record)
            context=self._context(record);qualified=self.qualifications.get(context,{}).get(f'{axis}:{degrees:g}',0)>=2
            if not qualified and not value['qualify']:raise PermissionError('This direction/step needs explicit attended hardware qualification first')
            if value['qualify'] and (self.qualification_attempts>=16 or self.qualification_travel+abs(degrees)>3.000001):raise PermissionError('Qualification envelope exhausted: at most 16 attempts / 3 degrees total commanded travel per armed backend')
            s._begin_hardware()
            self.state=dict(phase='checking',id=uuid4().hex,profile_id=record['id'],positions=[],pending_axis=axis,requested_degrees=degrees,
                context=context,qualifying=value['qualify'],error=None,source='not_observed',started_at=stamp())
            try:
                fd=os.open(self.marker,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
                with os.fdopen(fd,'w') as out:json.dump({'id':self.state['id'],'profile_id':record['id']},out);out.flush();os.fsync(out.fileno())
                self.stop=Event();self.manual_policy=(s._session._automatic_revision,s._session.automatic,s._session.paused)
                s._session.paused=True
                if value['qualify']:self.qualification_attempts+=1;self.qualification_travel+=abs(degrees)
                self.save();self._save_manual();self._start(record,'manual')
            except Exception:
                self.state.update(phase='uncertain',error='Manual worker/receipt unavailable; verify state before recovery');self.retained=True
                raise
            return s.snapshot()

    def _restore_manual_observer(self):
        policy=getattr(self,'manual_policy',None);s=self.service
        if policy and s._session._automatic_revision==policy[0] and not s._session.safety and not s._stopped:
            s._session.automatic,s._session.paused=policy[1:]
        self.manual_policy=None

    def _manual_sample(self,sample):
        with self.service.lock:
            self.state['current_position']=sample

    def _run_manual(self,record,operation):
        s=self.service
        pulse=self.pulse_factory(AlpacaEndpoint(record['ip'],record['port']),stop=self.stop,progress=lambda phase:self._phase(phase),on_sample=self._manual_sample)
        if operation=='manual_stop':
            # A new explicit Stop after a lost stop receipt; never replays the step.
            receipt=dict(at=stamp(),axis=self.state['pending_axis'],acknowledged=False)
            try:pulse.put(self.state['pending_axis'],0);receipt['acknowledged']=True
            except Exception:receipt['error']='zero_rate_acknowledgement_uncertain'
            finally:
                with s.lock:self.state.update(phase='uncertain',recovery_stop=receipt,error='Verify stationary state, then reconcile. The original movement receipt is unchanged.')
            return
        report=pulse.run_step(self.state['pending_axis'],self.state['requested_degrees'])
        with s.lock:
            self.state.update(last_movement=report,source=report.get('source','unverified'))
            if report['outcome']=='uncertain':
                self.retained=True;self.state.update(phase='uncertain',error=report.get('error'));return
            if report['movement_dispatched']:self._owned(record)
            if report['outcome']=='verified' and report.get('source')=='native_alpaca':
                context=self.state['context'];key=f"{self.state['pending_axis']}:{self.state['requested_degrees']:g}"
                counts=self.qualifications.setdefault(context,{});counts[key]=min(2,counts.get(key,0)+1)
            self.state.update(phase='complete' if report['outcome']=='verified' else 'stopped' if report['outcome']=='stopped' else 'blocked',error=report.get('error'),verification='reported_mount_coordinates_only',physical_confirmation=False)
            self.save();self._save_manual()  # Commit the result before releasing the operation guard.
            self.clear_marker();s._end_hardware();self.retained=False
            if report.get('stationary_verified'):s._live._renew(record,s._live.links[record['id']])
            self._restore_manual_observer()

    def _start(self,record,operation):
        self.thread=Thread(target=self._run,args=(record,operation),daemon=True);self.thread.start()

    def _run(self,record,operation):
        s=self.service
        try:
            if operation in ('manual','manual_stop'):
                self._run_manual(record,operation);return
            if operation=='move':
                with s.lock:s._begin_hardware()
                pulse=self.pulse_factory(AlpacaEndpoint(record['ip'],record['port']),stop=self.stop,
                    progress=lambda phase:self._phase(phase),**({'horizontal_test':True,**({'allow_wrap':False} if s._acquisition.indoor_rehearsal else {})} if self.horizontal_test else {}))
                report=pulse.run(self.state['pending_axis'])
                with s.lock:
                    self.state['last_movement']=report
                    self.state['source']=report.get('source','not_observed')
                    if report['outcome']=='uncertain':self.retained=True;self.state.update(phase='uncertain',error=report.get('error'));return
                    if self.horizontal_test and report['outcome']=='verified':self._owned(record)
                    s._end_hardware()
                    if report['outcome']!='verified':
                        self.state.update(phase='stopped' if self.stop.is_set() else 'blocked',error=report.get('error'));self.clear_marker();return
                    if self.horizontal_test:
                        self.state.update(phase='complete',verification='reported_mount_coordinates_only',physical_confirmation=False)
                        self.clear_marker();return
                    self.state['phase']='awaiting_physical'
            else:
                from dataclasses import replace
                selection=dict(camera=1,duration_seconds=.05,gain=None,offset=None,readout_mode=None,
                               bin_x=None,bin_y=None,start_x=None,start_y=None,num_x=None,num_y=None)
                with s.lock:
                    if self.stop.is_set():self.state['phase']='stopped';self.clear_marker();return
                    if s._session.busy() or s._hardware_lease is not None or s._session.safety:raise RuntimeError('Another device operation or safety stop prevents capture')
                    target=s._acquisition.prepare(record,selection,True,preserve_existing=True,survey=self)
                    target=replace(target,measure_pointing=True);s._acquisition.target=target
                    s._session._start('session_acquire',record['id'],preview=target)
                s._session.thread.join(245)
                if s._session.thread.is_alive():raise RuntimeError('Capture still pending; no next position will run')
                report=deepcopy(s._acquisition.report)
                if not report or report.get('state')!='complete' or not report.get('original_preserved') or not report.get('final_state_verified'):
                    raise RuntimeError('Capture did not finish with a preserved verified original')
                if any(p['capture_id']==report['capture_id'] for p in self.state['positions']):raise RuntimeError('Duplicate capture response refused')
                from .capture_observations import attach
                from .captures import CaptureStore
                bracket={'before':report['pointing_before'],'after':report['pointing_after']}
                observation=dict(schema_version=1,source_sha256=report['original']['sha256'],label='Indoor survey position '+str(len(self.state['positions'])+1),scene='indoor',
                    note='Supervised stationary Camera 1 observation; no sky clearance classification or calibrated optical footprint.',pointing=None,mount_bracket=bracket)
                attach(CaptureStore(s.directory),report['capture_id'],observation)
                with s.lock:
                    self.state['source']=report['source'];self.state['positions'].append(dict(capture_id=report['capture_id'],bracket=bracket))
                    self.state['phase']='stopped' if self.stop.is_set() else 'complete' if len(self.state['positions'])==3 else 'ready_next'
                    if self.state['phase'] in ('complete','stopped'):self.clear_marker()
        except Exception as error:
            with s.lock:
                self.state.update(phase='uncertain',error=str(error)[:180])
                if s._hardware_lease is not None:self.retained=True
        finally:
            with s.lock:
                self.save()
                if self.manual_control:self._save_manual()

    def _phase(self,phase):
        with self.service.lock:
            if (self.horizontal_test or self.manual_control) and phase=='moving':self._owned(self.service._record(self.state['profile_id']))
            self.state['phase']=phase

    def _owned(self,record):
        s=self.service
        native=s._native_arm.state
        rehearsal_authority=(s._acquisition.indoor_rehearsal and native.get('profile_id')==record['id']
            and native.get('qualified_firmware') is True
            and native.get('native_state')==dict(close=False,tracking=False,equ_mode=False)
            and 0<=time.time()-native.get('observed_epoch',0)<(90 if self.busy() else 30))
        if (not s.experimental_motion or s._stopped or s._resetting or s._session.safety or s._session.busy()
                or not rehearsal_authority and (not s._live.owns(record) or s._live.links[record['id']]['phase']!='connected')
                or s._live.busy() or s._equipment.unsafe() or s._equipment.busy() or s._motion.unsafe() or s._native_arm.unsafe()):
            raise PermissionError('Current local mount ownership, idle interfaces and resolved control state are required')

    def _stationary(self,record,expected=None):
        pulse=self.pulse_factory(AlpacaEndpoint(record['ip'],record['port']),horizontal_test=True)
        pulse.identity();before=pulse.pose();time.sleep(.1);after=pulse.pose()
        if [pulse.get('camera',n,'connected') for n in (0,1)]!=[False,False]:raise RuntimeError('Camera connection changed; no reconciliation')
        reference=expected or before
        for point in (before,after):
            if abs(point['altitude']-reference['altitude'])>.03 or abs(difference(point['azimuth'],reference['azimuth']))>.03:
                raise RuntimeError('Current pose is not stationary or differs from the completed test')
        return after

    def shutdown(self):
        self.stop.set()
        if self.thread:self.thread.join(6)

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""One optional, supervised native arm job inside the existing telescope service.

Native arm operations share TelescopeService authority. Signing material is never returned or copied.
Native status uses the existing visible-view session scheduler; no extra reader.
No helper runs on construction, page load, startup or shutdown.
"""
from copy import deepcopy
from datetime import datetime,timezone
import grp
import json
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys
from threading import Event,Thread,Timer,current_thread
import time
from uuid import uuid4

from .alpaca import AlpacaEndpoint,ReadPermit,confirmation_token,MANAGEMENT
from .native_arm import CONFIRMATION,NEGATIVE_CONFIRMATION,TELEMETRY_CONFIRMATION,open_arm_recovery_pose
from .seestar_protocol import power_readings
from .native_signer import credential_configured


def provider_command(operation,host,*,directory,camera=None,steering_origin=None):
    """Only an explicit OpenSeestar operator reference; never browser paths."""
    from .native_transport import NativeTarget
    from .native_eq import OPERATIONS as EQ_OPERATIONS
    if operation not in ('inspect','arm-recovery-read','mount-readback','focus-read','focus-minus','focus-plus','open','open-altaz','altaz','close-altaz','recover-close','filter-read','filter-ircut','filter-lp','filter-eq-ircut','filter-eq-lp','initialize','initialize-cancel','initialize-eq','initialize-eq-cancel','autofocus','autofocus-check','autofocus-stop','scenery-probe','scenery-readback','scenery-idle-check','scenery-live','scenery-steering-probe','timed-steering','stargazing-check','sky-stage',*EQ_OPERATIONS):raise ValueError('Unsupported native operation')
    NativeTarget(host,4700)
    if camera is not None and (operation not in ('scenery-live','scenery-steering-probe') or type(camera) is not int or camera not in (0,1)):
        raise ValueError('Unsupported native camera route')
    from .native_signer import signing_credential
    from .portable import MANIFEST, ROOT
    path,legacy,owner=signing_credential(directory,portable=(ROOT/MANIFEST).is_file(),host=host)
    prefix=[]
    if owner!=os.geteuid():
        prefix=['sudo','-n','-u',pwd.getpwuid(owner).pw_name,
                '-g',grp.getgrgid(os.getegid()).gr_name]
    return prefix+[sys.executable,'-B','-u','-m','asterielle.native_arm_worker',
                   '--operation',operation,'--host',host,'--key-path',str(path),
                   *(['--camera',str(camera)] if camera is not None else []),
                   *(['--steering-origin', *(str(n) for n in steering_origin)] if steering_origin is not None else []),
                   *(['--allow-legacy-1024'] if legacy else []),'--approved']


class NativeArmControl:
    def __init__(self,service,*,process_factory=subprocess.Popen,command_factory=None):
        self.service=service;self.process_factory=process_factory
        self.command_factory=command_factory or (lambda operation,host:provider_command(operation,host,directory=service.directory))
        self.marker=service.directory/'native-arm-session.json';self.thread=None;self.process=None
        self.stop=Event();self.retained=False;self.last_command=None
        self.status_due={};self.status_failures={};self.status_observations={};self.status_clock=time.monotonic
        self.status_thread=None
        self.recovery_operation=None
        saved={}
        if self.marker.exists() and not self.marker.is_symlink():
            try:
                saved=self._saved_marker()
                self.recovery_operation=saved.get("operation","open") if saved.get("operation","open") in ("open","focus-minus","focus-plus","close-altaz") else None
            except (ValueError,OSError,RuntimeError):pass
        self.state=dict(phase='uncertain' if self.marker.exists() or self.marker.is_symlink() else 'idle',
                        profile_id=saved.get('profile_id'),operation_id=saved.get('operation_id'),
                        operation=self.recovery_operation,error=None,native_state=None,
                        observed_at=None,physically_confirmed=False,result=None)

    def busy(self):return self.process is not None or self.thread is not None and self.thread.is_alive()
    def unsafe(self):return (self.marker.exists() or self.marker.is_symlink() or
                            self.state['phase'] in ('uncertain','preparing','executing','awaiting_physical'))

    def view(self,record):
        matching=self.state['profile_id']==record['id']
        result=deepcopy(self.state) if matching else dict(phase='idle',native_state=None,observed_at=None)
        key=(record['id'],record.get('ip'),record.get('port'),record.get('model_key'))
        result['status_observation']=deepcopy(self.status_observations.get(key))
        result['status_refresh']=dict(interval_seconds=60,next_read_seconds=max(0,round(self.status_due.get(key,0)-self.status_clock(),1)),
                                    failures=self.status_failures.get(key,0),
                                    credential_configured=credential_configured(self.service.directory, host=record.get('ip')))
        result.update(enabled=self.service.experimental_motion and record.get('model_key')=='s30-pro',
                      status_read_enabled=record.get('model_key')=='s30-pro',focus_read_enabled=True,focus_move_enabled=True,focus_recovery=self.recovery_operation in ('focus-minus','focus-plus'),
                      reported_pose_recovery=self.recovery_operation=='close-altaz',
                      busy=self.busy(),source='native_authenticated_status',
                      provider='Configured local signing credential',qualification='Horizon opening verified on S30 Pro firmware 9.75; GoTo remains unqualified',
                      unsafe=self.unsafe(),automatic_retry=False)
        command=self.last_command if self.last_command and self.last_command['profile_id']==record['id'] else None
        result['visual_confirmation_pending']=bool(command and (command.get('result') or {}).get('outcome')=='TELEMETRY_VERIFIED' and not command.get('visual_observation'))
        result['command_receipt']=deepcopy(self.last_command) if self.last_command and self.last_command['profile_id']==record['id'] else None
        if not self.service.experimental_motion:result['disabled_reason']='Supervised hardware controls are disabled in this backend.'
        elif record.get('model_key')!='s30-pro':result['disabled_reason']='Only the qualified S30 Pro arm path is supported.'
        return result

    def audit(self, kind, value):
        """Private append-only receipts. Recovery never overwrites the command record."""
        from .config_paths import directory_fd
        directory=directory_fd(self.service.directory)
        try:
            name='native-arm-'+uuid4().hex+'-'+kind+'.json'
            fd=os.open(name,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600,dir_fd=directory)
            with os.fdopen(fd,'w') as out:
                json.dump(value,out,allow_nan=False);out.flush();os.fsync(out.fileno())
        finally:os.close(directory)

    def telemetry_completion(self):
        # Complete the operation when the command, event and final pose agree.
        # Missing evidence remains UNKNOWN and requires explicit reconciliation.
        return True

    def shutdown(self):
        self.stop.set()
        if self.process and self.process.stdin:
            try:self.process.stdin.write('{"cancel":true}\n');self.process.stdin.flush()
            except (OSError,ValueError):pass
        if self.thread is not None:self.thread.join(6)
        # A completed worker may leave physical outcome unresolved. The persisted
        # operation marker survives shutdown; the process lease is only for serialization.
        s=self.service
        with s.lock:
            if not s._stopped or not self.retained or self.busy():
                return
            try:
                saved=self._saved_marker()
            except (OSError, ValueError, RuntimeError):
                return
            if (saved['profile_id']==self.state['profile_id']
                    and saved['operation_id']==self.state['operation_id']
                    and saved.get('operation', 'open')==(self.recovery_operation or 'open')):
                s._end_hardware()
                self.retained=False

    def observe_after_connection(self,record,*,periodic=False):
        """Shared status sample: explicit reads or at most once/minute while visible."""
        s=self.service
        with s.lock:
            key=(record['id'],record.get('ip'),record.get('port'),record.get('model_key'))
            if periodic and self.status_clock()<self.status_due.get(key,0):return False
            if (record.get('model_key')!='s30-pro' or record.get('source')!='alpaca'
                    or self.busy() or self.unsafe() or s._stopped or s._resetting
                    or s._session.safety or s._session.busy()
                    or not credential_configured(s.directory, host=record.get('ip'))):return False
            self.status_due[key]=self.status_clock()+60
            policy=(s._session._automatic_revision,s._session.automatic,s._session.paused)
            try:
                self.action(dict(action='native_arm_inspect',id=record['id']),connection_sample=True)
            except (ValueError,PermissionError,RuntimeError,OSError):
                # A status enrichment cannot change the independently established link.
                if (s._session._automatic_revision==policy[0] and not self.unsafe()
                        and not s._session.safety and not s._stopped and not s._resetting):
                    s._session.automatic,s._session.paused=policy[1:]
                return False
            return True

    def action(self,value,*,connection_sample=False,coordinated=False,observing=False,reclaim_control=False):
        action=value['action'];s=self.service
        fields={'native_arm_inspect':{'action','id'},
                'native_arm_focus_read':{'action','id'},
                'native_arm_focus_minus':{'action','id','supervised','no_other_controller'},
                'native_arm_focus_plus':{'action','id','supervised','no_other_controller'},
                'native_arm_open':{'action','id','supervised','no_other_controller','confirmation'},
                'native_arm_close':{'action','id','supervised','no_other_controller','confirmation'},
                'native_arm_confirm':{'action','id','operation_id','observation'},
                'native_arm_visual_confirm':{'action','id','operation_id','observation'},
                'native_arm_cancel':{'action','id','operation_id'},
                'native_arm_reconcile':{'action','id','operation_id','observation'}}
        if action not in fields or set(value)!=fields[action]:raise ValueError('Exact native arm action required')
        if reclaim_control and (not observing or action not in ('native_arm_inspect','native_arm_close')):
            raise PermissionError('Native control reclamation requires authorized Observe recovery')
        with s.lock:
            record=deepcopy(s._record(value['id']))
            if (not (s.experimental_motion or observing) and action!='native_arm_inspect') or record.get('model_key')!='s30-pro' or record['source']!='alpaca':
                raise PermissionError('Supervised S30 Pro native arm controls are disabled')
            if reclaim_control:
                marker = s._live.marker_data()
                if (not marker or marker['profile_id']!=record['id']
                        or (marker.get('ip'),marker.get('port'))!=(record['ip'],record['port'])
                        or not s._live.ownership(record)['requires_reconciliation']):
                    raise PermissionError('The previous telescope connection changed. Check its state again.')
            if action=='native_arm_visual_confirm':
                command=self.last_command;result=(command or {}).get('result') or {}
                if (not command or command['profile_id']!=record['id'] or command['operation_id']!=value['operation_id']
                        or result.get('outcome')!='TELEMETRY_VERIFIED' or self.busy() or self.unsafe()):
                    raise PermissionError('Select the matching telemetry-verified arm receipt; unresolved operations cannot be confirmed this way')
                expected='stowed_stationary_no_warning' if result['final_native_state']['close'] else 'deployed_stationary_no_warning'
                if value['observation']!=expected:raise ValueError('The visual observation does not match this command receipt')
                # Historical human annotation only: never clears a guard, changes pose,
                # rewrites the original worker outcome or grants command authority.
                command['visual_observation']=dict(observation=value['observation'],received_at=datetime.now(timezone.utc).isoformat(),source='operator')
                self.audit('visual',dict(operation_id=command['operation_id'],**command['visual_observation']))
                return s.snapshot()
            if action in ('native_arm_confirm','native_arm_cancel','native_arm_reconcile'):
                if (value['id']!=self.state['profile_id'] or value['operation_id']!=self.state['operation_id']):
                    raise PermissionError('Native operation changed; no action repeated')
                if action=='native_arm_cancel':
                    self.stop.set()
                    if self.process and self.process.stdin:
                        try:self.process.stdin.write('{"cancel":true}\n');self.process.stdin.flush()
                        except (OSError,ValueError):pass
                    return s.snapshot()
                observation=value['observation']
                if action=='native_arm_reconcile' and observation=='reported_stowed_stationary':
                    if (self.recovery_operation!='close-altaz'
                            or self.busy() or not self.retained or not self.state.get('qualified_firmware')
                            or not 0<=time.time()-self.state.get('observed_epoch',0)<30
                            or self.state.get('native_state')!=dict(close=True,tracking=False,equ_mode=False)):
                        raise PermissionError('Read a fresh stowed arm state in Alt/Az with tracking off before recovery')
                    # A recovery acknowledgement grants no interface ownership and sends no setters.
                    self._admission(record,allow_owned_idle_cameras=True,allow_disconnected_mount=True,
                                    require_owned_cameras=False,purpose='arm recovery')
                    self.audit('reconciliation',dict(operation_id=self.state['operation_id'],
                               observation=observation,native_state=self.state['native_state'],
                               basis='native_stow_and_independent_idle_readback'))
                    self._clear_marker();s._end_hardware();self.retained=False
                    self.state.update(phase='reconciled_by_telemetry',physically_confirmed=False,error=None,
                                      reconciliation_basis='native_closed_and_alpaca_idle')
                    return s.snapshot()
                focus_recovery=self.recovery_operation in ('focus-minus','focus-plus')
                if action=='native_arm_reconcile' and focus_recovery:
                    result=self.state.get('result') or {}
                    if (observation!='focus_stationary' or self.busy() or not self.retained
                            or not 0<=time.time()-self.state.get('observed_epoch',0)<30
                            or result.get('focus_stable') is not True
                            or result.get('native_state',{}).get('tracking') is not False):
                        raise PermissionError('Read two matching focus positions and idle mount before reconciling focus')
                    self._clear_marker();s._end_hardware();self.retained=False;self.recovery_operation=None
                    self.state.update(phase='reconciled',error=None)
                    return s.snapshot()
                if observation not in ('deployed_stationary_no_warning','stowed_stationary_no_warning'):
                    raise ValueError('Current physical pose, stationary and no warning must be confirmed')
                if action=='native_arm_confirm':
                    if self.state['phase']!='awaiting_physical' or self.process is None:
                        raise PermissionError('No pending physical confirmation')
                    answer=(('ARM STOWED STATIONARY NO WARNING' if observation=='stowed_stationary_no_warning' else '')
                            if self.state.get('operation')=='close-altaz' else
                            CONFIRMATION if observation.startswith('deployed') else NEGATIVE_CONFIRMATION)
                    if not answer:raise ValueError('Closing requires an observed stowed stationary arm')
                    self.process.stdin.write(json.dumps({'confirmation':answer})+'\n')
                    self.process.stdin.flush();self.state['phase']='executing'
                    return s.snapshot()
                if (self.state.get('recovery_pose')=='out_of_position'
                        and observation=='deployed_stationary_no_warning'):
                    raise PermissionError('The arm has not reached its open position. Check clearance and stow it before checking again.')
                age=time.time()-self.state.get('observed_epoch',0)
                if (self.busy() or not self.retained or not 0<=age<30 or
                        (self.state.get('native_state') or {}).get('tracking') is not False or
                        self.state['native_state']['close'] is observation.startswith('deployed')):
                    raise PermissionError('Read current arm state and confirm its matching stationary pose first')
                self.audit('reconciliation',dict(command_operation_id=(self.last_command or {}).get('operation_id'),observation=observation,native_state=self.state['native_state'],at=datetime.now(timezone.utc).isoformat()))
                self._clear_marker();s._end_hardware();self.retained=False
                self.state.update(phase='reconciled',physically_confirmed=True,error=None)
                return s.snapshot()
            motion_read_recovery=(action=='native_arm_inspect' and s._motion.state.get('kind')=='pointing'
                                  and s._motion.state['phase']=='uncertain'
                                  and (s._motion.state.get('job') or {}).get('state')!='running'
                                  and not (s._motion.abort_thread and s._motion.abort_thread.is_alive()))
            own_coordinator=(coordinated and s._session.thread is current_thread() and s._session.job
                             and (s._session.job['action'] in ('session_arm_open','session_arm_close')
                                  or action=='native_arm_inspect' and s._session.job.get('prepare_live_view'))
                             and s._session.job['record_id']==record['id'])
            if coordinated and not own_coordinator:raise PermissionError('Arm preparation requires its active coordinator')
            if (self.busy() or s._stopped or s._resetting or s._session.busy() and not own_coordinator or s._live.busy()
                    or s._equipment.busy() or (s._motion.unsafe() and not motion_read_recovery) or s._session.safety
                    or s._setup.job and s._setup.job['state'] in ('running','cancelling')):
                raise RuntimeError('Finish the active equipment operation first')
            focusing=action in ('native_arm_focus_minus','native_arm_focus_plus')
            if focusing and (value['supervised'] is not True or value['no_other_controller'] is not True or self.unsafe()):
                raise PermissionError('Confirm idle telescope, no other controller and resolve prior uncertainty before focus movement')
            moving=action in ('native_arm_open','native_arm_close') or focusing
            if moving and not focusing:
                closing=action=='native_arm_close'
                if (value['supervised'] is not True or value['no_other_controller'] is not True
                        or value['confirmation']!=('CLOSE ARM' if closing else 'OPEN ARM')):
                    raise PermissionError('Explicit supervised arm confirmation required')
                if self.unsafe() or self.marker.exists() or self.marker.is_symlink():
                    raise PermissionError('Resolve the previous native arm outcome first')
                if not closing and (self.state.get('native_state') or {}).get('close') is False and self.state['profile_id']==record['id']:
                    raise PermissionError('The arm was reported open; read state before any new operation')
                # Bind the child's before/after checks to the observed mode. This
                # never sets mode; explicit Alt/Az qualification uses its own gate.
                prior=self.state.get('native_state') if self.state['profile_id']==record['id'] else None
                if closing and (not self.state.get('qualified_firmware') or not prior
                        or prior!={'close':False,'tracking':False,'equ_mode':False}
                        or not 0<=time.time()-self.state.get('observed_epoch',0)<30):
                    raise PermissionError('Read the current open, idle Alt/Az arm before closing')
                self.state['expected_equ_mode']=(prior or {}).get('equ_mode',True)
            if s._hardware_lease is not None and not self.retained:raise RuntimeError('Another hardware operation is active')
            resume_revision=(s._session._automatic_revision
                if action=='native_arm_inspect' and not self.retained
                and s._session.active and s._session.profile_id==record['id']
                and s._session.automatic and not s._session.paused else None)
            s._session.automatic=False;s._session.paused=True
            if not self.retained:s._begin_hardware()
            if self.marker.exists() and not self.retained:
                try:saved=self._saved_marker()
                except (OSError,ValueError,RuntimeError):
                    s._end_hardware();raise
                if not self.recovery_operation or saved['profile_id']!=record['id']:
                    s._end_hardware();raise PermissionError('Retained native operation belongs to another telescope')
                self.retained=True;self.state['operation_id']=saved['operation_id']
            retained=self.retained
            operation_id=self.state['operation_id'] if retained else uuid4().hex
            self.state.update(phase='preparing',profile_id=record['id'],operation_id=operation_id,
                              recovery_pose=None,operation=('focus-minus' if action=='native_arm_focus_minus' else 'focus-plus') if focusing else ('close-altaz' if action=='native_arm_close' else 'open') if moving else 'focus-read' if action=='native_arm_focus_read' else 'inspect',error=None,physically_confirmed=False)
            if moving or retained:
                self.state.update(native_state=None,observed_at=None,observed_epoch=0,qualified_firmware=False)
            self.stop=Event()
            if moving:
                try:
                    fd=os.open(self.marker,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
                    with os.fdopen(fd,'w') as f:
                        saved=dict(profile_id=record['id'],operation_id=operation_id)
                        saved['operation']=self.state['operation']
                        self.recovery_operation=self.state['operation']
                        json.dump(saved,f);f.flush();os.fsync(f.fileno())
                except Exception:
                    s._end_hardware();self.state['phase']='idle';raise
            self.thread=Thread(target=self._run,args=(record,self.state['operation'],retained,resume_revision,connection_sample,reclaim_control),daemon=True)
            try:self.thread.start()
            except Exception:
                if moving:self._clear_marker()
                if not retained:s._end_hardware()
                self.state['phase']='uncertain' if retained else 'idle';raise
            if connection_sample:self.status_thread=self.thread
            return s.snapshot()

    def _saved_marker(self):
        if self.marker.is_symlink():raise RuntimeError('Native operation marker differs')
        fd=os.open(self.marker,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,'rb') as f:
            info=os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0<info.st_size<=4096:raise RuntimeError('Native operation marker differs')
            saved=json.loads(f.read(4097))
        if (type(saved) is not dict or set(saved) not in ({'profile_id','operation_id'},{'profile_id','operation_id','operation'})
                or any(type(saved.get(k)) is not str for k in ('profile_id','operation_id'))):
            raise RuntimeError('Native operation marker differs')
        return saved

    def _clear_marker(self):
        saved=self._saved_marker()
        expected=dict(profile_id=self.state['profile_id'],operation_id=self.state['operation_id'])
        if 'operation' in saved:expected['operation']=self.recovery_operation
        if saved!=expected:raise RuntimeError('Native operation marker differs')
        self.marker.unlink();self.recovery_operation=None

    def _admission(self,record,*,allow_owned_idle_cameras=False,purpose="filter",require_owned_cameras=True,allow_cancelled=False,allow_disconnected_mount=False,require_owned_mount=False):
        s=self.service;endpoint=AlpacaEndpoint(record['ip'],record['port'])
        core=(('telescope',0,'connected',True),('telescope',0,'tracking',False),('telescope',0,'slewing',False),
              ('camera',0,'connected',None if allow_owned_idle_cameras else False),('camera',1,'connected',None if allow_owned_idle_cameras else False))
        paths=(MANAGEMENT['configureddevices'],MANAGEMENT['apiversions'],MANAGEMENT['description'],
               *(f'/api/v1/{k}/{n}/{m}' for k,n,m,_ in core))
        if allow_owned_idle_cameras:paths+=tuple(f'/api/v1/camera/{n}/camerastate' for n in (0,1))
        with s._setup.client_factory(endpoint,permit=ReadPermit(endpoint,paths,True,confirmation_token(endpoint,paths,len(paths)),len(paths))) as client:
            def take(result):
                if self.stop.is_set() and not allow_cancelled or s._stopped or s._resetting:raise RuntimeError('Operator cancelled before dispatch')
                if result.outcome!='success':raise RuntimeError('Alpaca admission failed: '+result.outcome)
                return result.value
            devices=take(client.discover());versions=take(client.api_versions());description=take(client.description())
            mount=next(d for d in devices if (d.device_type,d.number)==('telescope',0))
            if 1 not in versions or description['ManufacturerVersion']!='1.3.1-1' or not mount.name.startswith('Seestar S30 Pro'):
                raise RuntimeError('The qualified S30 Pro identity/driver changed')
            for kind,n,member,expected in core:
                device=next(d for d in devices if (d.device_type,d.number)==(kind,n))
                result=client.read_property(device,member)
                with s.lock:s._inspector.property_readback(record,kind,n,member,result)
                try:value=take(result)
                except RuntimeError as error:raise RuntimeError(f'{kind.title()} {n} {member} readback unavailable: {error}; no setter was sent') from None
                if kind=='telescope' and member=='connected' and allow_disconnected_mount and type(value) is bool:
                    if value and require_owned_mount and not s._live.owns(record):
                        raise RuntimeError('The mount is connected elsewhere. Close the other controller before starting Live View.')
                    continue  # Recovery still requires fresh tracking and slewing readbacks.
                if expected is None:
                    if type(value) is not bool:raise RuntimeError('Camera connection state unknown')
                    if value:
                        owner=s._equipment.owners.get(('camera',n))
                        if require_owned_cameras and (not owner or not owner.owns(record)):raise RuntimeError(f'Camera {n} is connected without current local ownership. Use explicit idle connection recovery; no {purpose} command sent')
                        state_result=client.read_property(device,'camerastate')
                        with s.lock:s._inspector.property_readback(record,kind,n,'camerastate',state_result)
                        state=take(state_result)
                        if type(state) is not int or state!=0:raise RuntimeError(f'Camera {n} must be Idle before {purpose}; no command sent')
                elif value is not expected:
                    if kind=='camera':
                        detail=f'Camera {n} is connected; idle is not disconnected. Use Equipment → Camera {n} → Disconnect, then read connection state again.'
                    elif member=='connected':detail='Mount Telescope 0 must be connected with verified ownership. Use Device controls to connect/read state.'
                    else:detail=f'Mount Telescope 0 {member} must be off. Stop the active operation through its own controls, then read state again.'
                    raise RuntimeError(detail+' No setter was sent.')

    def _run(self,record,operation,retained,resume_revision=None,connection_sample=False,reclaim_control=False):
        s=self.service;result=None;result_seen=False;spawned=False;watchdog=None
        focusing=operation in ('focus-minus','focus-plus')
        moving=operation in ('open','close-altaz') or focusing
        try:
            if operation not in ('inspect','focus-read','focus-minus','focus-plus'):self._admission(record)
            if self.stop.is_set():raise RuntimeError('Cancelled before native connection')
            expected_equ_mode=self.state.get('expected_equ_mode',True)
            open_inspection=operation=='inspect' and retained and self.recovery_operation=='open'
            worker_operation = ('recover-close' if reclaim_control and operation=='close-altaz' else
                                'arm-recovery-read' if open_inspection else
                                'open-altaz' if operation=='open' and expected_equ_mode is False else operation)
            command=self.command_factory(worker_operation,record['ip'])
            self.process=self.process_factory(command,cwd=Path(__file__).parent.parent,
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
            spawned=True
            def expire():
                self.stop.set()
                if self.process is not None:
                    try:self.process.terminate()
                    except OSError:pass
            watchdog=Timer(135,expire);watchdog.daemon=True;watchdog.start()
            with s.lock:
                self.state['phase']='executing'
                if moving:
                    self.last_command=dict(operation=operation,profile_id=record['id'],operation_id=self.state['operation_id'],
                        received_at=None,worker_exit_code=None,result=None)
            while True:
                line=self.process.stdout.readline(65537)
                if not line:break
                if len(line)>65536:raise RuntimeError('Native worker response limit')
                message=json.loads(line)
                with s.lock:
                    if message.get('type')=='physical_confirmation':
                        if result_seen:raise RuntimeError('Native worker sent late confirmation request')
                        if self.telemetry_completion():
                            self.process.stdin.write(json.dumps({'confirmation':TELEMETRY_CONFIRMATION})+'\n');self.process.stdin.flush()
                        else:self.state['phase']='awaiting_physical'
                    elif message.get('type')=='result':
                        if result_seen:raise RuntimeError('Native worker sent duplicate result')
                        result_seen=True;result=message['result']
                        if type(result) is not dict:raise RuntimeError('Native worker result has invalid shape')
                        self.state['result']=deepcopy(result)
                        if moving:
                            self.last_command=dict(operation=operation,profile_id=record['id'],operation_id=self.state['operation_id'],
                                received_at=datetime.now(timezone.utc).isoformat(),worker_exit_code=None,result=deepcopy(result))
            # Preserve evidence even when the helper subsequently fails. Receipt
            # contents are not authority: exit/admission/state checks still apply.
            exit_code=self.process.wait(timeout=5)
            with s.lock:
                if moving:self.last_command['worker_exit_code']=exit_code
            if exit_code!=0 or type(result) is not dict:
                raise RuntimeError('Native worker ended without a verified result')
            if reclaim_control and result.get('arm_requests'):
                native_master = (result.get('authority_basis')=='native_master_grant'
                                 and result.get('master_request') is True and result.get('master_verified') is True)
                guest_disabled = (result.get('authority_basis')=='authenticated_guest_mode_disabled'
                                  and result.get('master_request') is False and result.get('master_verified') is False)
                if not (native_master or guest_disabled):
                    raise RuntimeError('Native control was not verified before stow')
            if result.get('outcome')=='TELEMETRY_VERIFIED' and (not self.telemetry_completion()
                    or result.get('arm_requests')!=1 or result.get('api_accepted') is not True
                    or result.get('completion_event') is not True or result.get('physically_confirmed') is not False
                    or result.get('final_native_state')!={'close':operation=='close-altaz','tracking':False,'equ_mode':expected_equ_mode}):
                raise RuntimeError('Native telemetry completion evidence is incomplete')
            if result.get('outcome')=='COMPLETE' and (result.get('arm_requests')!=1 or result.get('api_accepted') is not True
                    or result.get('physically_confirmed') is not True or result.get('final_native_state')!={'close':operation=='close-altaz','tracking':False,'equ_mode':expected_equ_mode}):
                raise RuntimeError('Native worker completion evidence is incomplete')
            if focusing and result.get('outcome') not in ('FOCUS_VERIFIED','BLOCKED','UNKNOWN'):
                raise RuntimeError('Unexpected native focus outcome')
            if focusing and result.get('outcome')=='FOCUS_VERIFIED':
                before=result.get('initial_position');after=result.get('focus_position')
                if (type(before) is not int or type(after) is not int
                        or after-before!=(-10 if operation=='focus-minus' else 10)
                        or result.get('requested_position')!=after or result.get('focus_requests')!=1
                        or result.get('api_accepted') is not True or result.get('qualified_firmware') is not True
                        or type(result.get('native_state')) is not dict
                        or any(type(result['native_state'].get(k)) is not bool for k in ('close','tracking','equ_mode'))
                        or result['native_state']['tracking'] is not False):
                    raise RuntimeError('Native focus completion evidence is incomplete')
            if result.get('outcome')=='OBSERVED' and (type(result.get('native_state')) is not dict
                    or any(type(result['native_state'].get(k)) is not bool for k in ('close','tracking','equ_mode'))):
                raise RuntimeError('Native worker observation is incomplete')
            if result.get('outcome') in ('COMPLETE','NO_PHYSICAL_DEPLOYMENT','TELEMETRY_VERIFIED'):
                self._admission(record)  # Independent fresh Alpaca identity/idle preservation.
            recovery=result.get('recovery_observation') or {}
            expected=dict(close=operation=='close-altaz',tracking=False,equ_mode=expected_equ_mode)
            matching_pose=(recovery.get('outcome')=='OBSERVED' and recovery.get('arm_requests')==0
                           and recovery.get('qualified_firmware') is True and recovery.get('native_state')==expected
                           and (operation!='close-altaz' or (recovery.get('stationary_samples')==2
                                and recovery.get('mount_stationary') is True and recovery.get('socket_closed') is True)))
            candidate = result if open_inspection else recovery
            accepted_open = (operation=='open' and expected_equ_mode is False and result.get('outcome')=='UNKNOWN'
                             and result.get('api_accepted') is True and result.get('arm_requests')==1)
            open_recovery = open_arm_recovery_pose(candidate) if open_inspection or accepted_open else None
            if open_recovery in ('stowed','open'):
                self._admission(record,allow_disconnected_mount=open_inspection,
                                require_owned_mount=open_inspection and not reclaim_control)
            elif matching_pose and (operation!='open' or expected_equ_mode is True):
                self._admission(record)
            with s.lock:
                if open_recovery in ('stowed','open'):
                    self.audit('reconciliation',dict(operation_id=self.state['operation_id'],
                               observation='reported_'+open_recovery+'_stationary',native_state=candidate['native_state'],
                               stationary_samples=candidate['stationary_samples'],
                               basis='native_pose_and_independent_idle_readback'))
                    self._clear_marker()
                    self.retained=False
                    self.state.update(phase='reconciled_by_telemetry',error=None,native_state=candidate['native_state'],
                                      recovery_pose=open_recovery,qualified_firmware=True,
                                      observed_at=datetime.now(timezone.utc).isoformat(),observed_epoch=time.time())
                elif result['outcome']=='FOCUS_VERIFIED' and focusing:
                    self.state.update(phase='focus_verified',native_state=result['native_state'],
                        observed_at=datetime.now(timezone.utc).isoformat(),observed_epoch=time.time(),qualified_firmware=True)
                    self._clear_marker()
                elif result['outcome']=='OBSERVED':
                    stamp=result.get('power_observed_at')
                    try:
                        age=(datetime.now(timezone.utc)-datetime.fromisoformat(stamp)).total_seconds()
                    except (TypeError,ValueError):
                        age=-1
                    if 0<=age<120 and result.get('socket_closed') is True:
                        key=(record['id'],record.get('ip'),record.get('port'),record.get('model_key'))
                        readings=power_readings(result.get('battery_percent'),result.get('charge_online'),result.get('charger_status'))
                        self.status_observations[key]=dict(observed_at=stamp,result=dict(outcome='OBSERVED',**readings))
                    self.state.update(phase='uncertain' if retained else 'observed',native_state=result['native_state'],
                        recovery_pose=open_recovery,
                        observed_at=datetime.now(timezone.utc).isoformat(),observed_epoch=time.time(),
                        qualified_firmware=result.get('qualified_firmware') is True)
                elif result['outcome'] in ('COMPLETE','NO_PHYSICAL_DEPLOYMENT','TELEMETRY_VERIFIED'):
                    self.state.update(phase='telemetry_verified' if result['outcome']=='TELEMETRY_VERIFIED' else 'complete' if result['outcome']=='COMPLETE' else 'no_deployment',
                        native_state=result['final_native_state'],observed_at=datetime.now(timezone.utc).isoformat(),
                        observed_epoch=time.time(),physically_confirmed=result['physically_confirmed'])
                    self.state['qualified_firmware']=True
                    self._clear_marker()
                elif result.get('arm_requests',0) or result.get('focus_requests',0):
                    self.state.update(phase='uncertain',error=result.get('error','Native outcome unknown'));self.retained=True
                    if open_recovery=='out_of_position':
                        self.state.update(native_state=candidate['native_state'],qualified_firmware=True,
                                          observed_at=datetime.now(timezone.utc).isoformat(),observed_epoch=time.time(),
                                          recovery_pose=open_recovery)
                    if matching_pose and (operation!='open' or expected_equ_mode is True):
                        self.state.update(native_state=expected,qualified_firmware=True,
                            observed_at=datetime.now(timezone.utc).isoformat(),observed_epoch=time.time(),
                            recovery_basis='fresh_native_pose_and_independent_idle_readback')
                        settled = operation=='close-altaz'
                        if (settled and expected_equ_mode is False
                                and result.get('api_accepted') is True and result.get('arm_requests')==1):
                            self.audit('reconciliation',dict(operation_id=self.state['operation_id'],
                                       observation='reported_stowed_stationary' if expected['close'] else 'reported_open_stationary',
                                       native_state=expected,stationary_samples=recovery.get('stationary_samples',0),
                                       basis='native_pose_and_independent_idle_readback'))
                            self._clear_marker()
                            self.retained=False
                            self.state.update(phase='reconciled_by_telemetry',error=None)
                else:
                    self.state.update(phase='uncertain' if retained else 'blocked',error=result.get('error','Native operation unavailable'))
                    if moving:self._clear_marker()
        except Exception as error:
            with s.lock:
                self.state.update(phase='uncertain' if spawned and moving or retained else 'blocked',
                                  error=str(error) if isinstance(error,RuntimeError) else type(error).__name__)
                if spawned and moving:self.retained=True
                elif moving and self.marker.exists():self._clear_marker()
        finally:
            helper_active=False
            if watchdog is not None:watchdog.cancel()
            if self.process is not None:
                if self.process.stdin:
                    try:self.process.stdin.close()
                    except OSError:pass
                if self.process.stdout:self.process.stdout.close()
                try:self.process.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    self.process.terminate()
                    try:self.process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        self.retained=True;self.state.update(phase='uncertain',error='Native helper still active')
                        helper_active=True
            with s.lock:
                if moving and self.last_command:
                    try:self.audit('receipt',dict(self.last_command,controller_phase=self.state['phase'],controller_error=self.state.get('error')))
                    except (OSError,ValueError):self.state['audit_error']='Private command receipt could not be persisted; in-memory receipt retained.'
                if not helper_active:self.process=None
                if not self.retained:s._end_hardware()
                # A successful state read temporarily pauses the existing reader;
                # it must not silently disable it and let valid ownership expire.
                # Never override a newer explicit pause or adopt an expired owner.
                session=s._session
                if connection_sample:
                    key=(record['id'],record.get('ip'),record.get('port'),record.get('model_key'))
                    failures=0 if self.state['phase']=='observed' else self.status_failures.get(key,0)+1
                    self.status_failures[key]=failures
                    self.status_due[key]=self.status_clock()+min(300,(15 if s._survey.manual_control else 60)*2**min(max(0,failures-1),3))
                if (resume_revision is not None and session._automatic_revision==resume_revision
                        and (self.state['phase']=='observed' or connection_sample and self.state['phase']=='blocked') and not self.retained
                        and not helper_active and not self.stop.is_set()
                        and not s._stopped and not s._resetting and not session.safety
                        and session.active and session.profile_id==record['id']
                        and (s._live.owns(record) or connection_sample and session.observation) and not s._motion.unsafe()):
                    session.automatic=True;session.paused=False

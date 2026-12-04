# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reusable AF job in TelescopeService, sharing native worker/admission/lease."""
from copy import deepcopy
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import subprocess
from threading import Event,Thread,Timer
from uuid import uuid4
from .native_arm_control import NativeArmControl

class NativeAutofocusControl(NativeArmControl):
    # Bare AF implicitly started Star view and tracking on real S30 Pro firmware.
    # Synthetic integration tests exercise the start path independently.
    start_enabled = False

    def __init__(self,service,**options):
        super().__init__(service,**options)
        self.marker=service.directory/'native-autofocus-session.json'
        self.state=dict(phase='uncertain' if self.marker.exists() or self.marker.is_symlink() else 'idle',
            profile_id=None,operation_id=None,operation=None,error=None,result=None,observed_at=None)

    def view(self,record):
        v=deepcopy(self.state) if self.state['profile_id']==record['id'] else dict(phase='idle',result=None,error=None)
        owners=self.service._session.owned(record)
        v.update(enabled=self.service.experimental_motion and record.get('model_key')=='s30-pro',busy=self.busy(),unsafe=self.unsafe(),
            camera=0,mode='unchanged',preparation='direct_camera0',start_enabled=self.start_enabled,owned=all(k in owners for k in (('telescope',0),('camera',0))),
            hardware_qualified=False,internal_exposures='firmware_managed_count_and_duration_unverified',
            command_receipt=deepcopy(self.last_command) if self.last_command and self.last_command['profile_id']==record['id'] else None)
        return v

    def shutdown(self):
        super().shutdown()
        service = self.service
        with service.lock:
            # A completed worker can leave its operation unresolved. The
            # on-disk AF marker carries that uncertainty across restart. The
            # process still owns the separate serialization lock and can close it.
            if (service._stopped and self.retained and not self.busy()
                    and self.marker.is_file() and not self.marker.is_symlink()):
                service._end_hardware()

    def begin_live_focus(self, key, operation_id):
        """Record uncertainty before the existing Live View worker can send AF."""
        if self.busy() or self.unsafe() or self.service._hardware_lease is None:
            raise PermissionError('Check the previous autofocus result first')
        fd=os.open(self.marker,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
        self.state.update(profile_id=key,operation_id=operation_id,
                          operation='scenery-live-focus',phase='executing',error=None)
        try:
            with os.fdopen(fd,'w') as out:
                json.dump(dict(profile_id=key,operation_id=operation_id),out)
                out.flush();os.fsync(out.fileno())
        except OSError:
            self.retained=True
            self.state.update(phase='uncertain',error='Autofocus receipt guard could not be saved')
            raise

    def finish_live_focus(self, operation_id, focus, *, safe):
        if self.state['operation_id'] != operation_id:
            return
        if safe:
            self._clear_marker()
        self.retained=not safe
        self.state.update(phase='observed' if safe else 'uncertain',result=focus,
                          error=None if safe else 'Live View autofocus outcome needs a state check')

    def action(self,value):
        action=value.get('action');start=action=='native_autofocus_start';cancel=action=='native_autofocus_cancel';stop_preview=action=='native_autofocus_stop_preview'
        fields={'action','id','operation_id','supervised','no_other_controller'} if stop_preview else {'action','id','supervised','no_other_controller'} if start else {'action','id','operation_id'} if cancel else {'action','id'}
        if action not in ('native_autofocus_start','native_autofocus_check','native_autofocus_cancel','native_autofocus_stop_preview') or set(value)!=fields:raise ValueError('Exact autofocus action required')
        s=self.service
        with s.lock:
            record=deepcopy(s._record(value['id']))
            if (self.state.get('operation')=='scenery-live-focus'
                    and s._scenery_live.state['phase'] in ('starting','live','stopping')):
                raise PermissionError('Stop Live View before checking autofocus from Equipment')
            if not s.experimental_motion or record.get('source')!='alpaca' or record.get('model_key')!='s30-pro':raise PermissionError('Attended S30 Pro native controls are unavailable')
            if cancel:
                if not self.busy() or value['operation_id']!=self.state['operation_id'] or self.state['profile_id']!=record['id']:raise PermissionError('Select the active autofocus operation')
                self.stop.set()
                if self.process and self.process.stdin:
                    try:self.process.stdin.write('{"cancel":true}\n');self.process.stdin.flush()
                    except (OSError,ValueError):pass
                return s.snapshot()
            if (self.busy() or s._stopped or s._resetting or s._session.busy() or s._live.busy() or s._equipment.busy()
                    or s._motion.unsafe() or s._native_arm.unsafe() or s._native_arm.busy() or s._native_filter.unsafe() or s._native_filter.busy()
                    or s._survey.active() or s._session.safety or s._setup.job and s._setup.job['state'] in ('running','cancelling')):
                raise RuntimeError('Finish or reconcile the active device operation before autofocus')
            if stop_preview:
                prior=(self.last_command or {}).get('result') or {}
                if (not self.marker.exists() or not self.last_command or self.last_command['profile_id']!=record['id']
                        or value['operation_id']!=self.state['operation_id'] or prior.get('preview_requests')!=1):
                    raise PermissionError('Recovery Stop requires this controller’s retained matching preview receipt')
            if (start or stop_preview) and (value['supervised'] is not True or value['no_other_controller'] is not True):raise PermissionError('Attend the telescope; no competing controller or imaging operation')
            if start and self.unsafe():raise PermissionError('Check and resolve the previous autofocus outcome first; no retry')
            if start and not self.start_enabled:raise PermissionError('Autofocus start is disabled because bare AF enabled tracking. Check state remains available.')
            if (start or stop_preview) and (not s._live.owns(record) or not s._equipment.owner('camera',0).owns(record)):raise PermissionError('Connect mount and Camera 0 here first; observation does not grant ownership')
            retained=self.retained
            if self.marker.exists() or self.marker.is_symlink():
                saved=self._saved_marker()
                if saved['profile_id']!=record['id']:raise PermissionError('Resolve autofocus on its original device')
                self.state.update(profile_id=record['id'],operation_id=saved['operation_id']);retained=self.retained=True
            if s._hardware_lease is not None and not retained:raise RuntimeError('Another hardware operation is active')
            if s._hardware_lease is None:s._begin_hardware(autofocus_recovery=retained and not start)
            s._session.automatic=False;s._session.paused=True
            self.state.update(profile_id=record['id'],operation_id=self.state['operation_id'] if retained else uuid4().hex,
                              operation='autofocus' if start else 'autofocus-stop' if stop_preview else 'autofocus-check',phase='preparing',error=None)
            if start:
                try:
                    fd=os.open(self.marker,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
                    with os.fdopen(fd,'w') as out:json.dump(dict(profile_id=record['id'],operation_id=self.state['operation_id']),out);out.flush();os.fsync(out.fileno())
                except Exception:s._end_hardware();self.state['phase']='blocked';raise
            self.stop=Event();self.thread=Thread(target=self._run,args=(record,start,retained,stop_preview),daemon=True)
            try:self.thread.start()
            except Exception:
                if start:self._clear_marker()
                if not retained:s._end_hardware()
                self.state['phase']='uncertain' if retained else 'blocked';raise
            return s.snapshot()

    def _run(self,record,start,retained,stop_preview=False):
        s=self.service;spawned=False;result=None;watchdog=None;operation_id=self.state['operation_id']
        try:
            read_only = not start and not stop_preview
            self._admission(record,allow_owned_idle_cameras=True,purpose='autofocus',require_owned_cameras=not read_only,
                            allow_disconnected_mount=read_only)
            if (start or stop_preview) and (not s._live.owns(record) or not s._equipment.owner('camera',0).owns(record)):raise RuntimeError('Autofocus ownership changed')
            if self.stop.is_set():raise RuntimeError('Autofocus cancelled before worker dispatch')
            command=self.command_factory('autofocus' if start else 'autofocus-stop' if stop_preview else 'autofocus-check',record['ip'])
            self.process=self.process_factory(command,cwd=Path(__file__).parent.parent,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
            spawned=True
            def expire():
                self.stop.set()
                if self.process:
                    try:self.process.terminate()
                    except OSError:pass
            watchdog=Timer(205,expire);watchdog.daemon=True;watchdog.start()
            with s.lock:self.state['phase']='executing'
            for _ in range(256):
                line=self.process.stdout.readline(65537)
                if not line:break
                if len(line)>65536:raise RuntimeError('Autofocus worker response limit')
                message=json.loads(line)
                if not isinstance(message,dict):raise RuntimeError('Invalid autofocus worker message')
                if message.get('type')=='progress' and result is None:
                    phase=message.get('value',{}).get('phase')
                    if phase not in ('checking','starting_preview','starting_autofocus','focusing','stopping_autofocus','stopping_preview'):raise RuntimeError('Unknown autofocus progress')
                    with s.lock:self.state['progress']=phase
                elif message.get('type')=='result' and result is None and isinstance(message.get('result'),dict):result=message['result']
                else:raise RuntimeError('Duplicate or invalid autofocus result')
            else:raise RuntimeError('Autofocus worker message limit')
            if self.process.wait(timeout=5)!=0 or result is None:raise RuntimeError('Autofocus worker failed; no retry')
            outcome=result.get('outcome');idle=result.get('camera_idle_verified') is True
            if (result.get('source') not in ('native_autofocus_rpc','synthetic_fixture') or type(result.get('camera')) is not int or result.get('camera')!=0 or result.get('mode') not in ('scenery','unchanged')
                    or type(result.get('autofocus_requests')) is not int or result['autofocus_requests'] not in (0,1)):
                raise RuntimeError('Invalid autofocus receipt')
            if start and result.get('mode')=='unchanged' and (result.get('preparation')!='direct_camera0'
                    or result.get('preview_requests')!=0 or result.get('preview_stop_requests')!=0 or result.get('camera_selection_requests')!=0):
                raise RuntimeError('Direct autofocus receipt includes unexpected preparation')
            if outcome=='FOCUS_COMPLETE' and (not start or result['autofocus_requests']!=1 or result.get('api_accepted') is not True
                    or result.get('completion_event')!='complete' or result.get('completion_readback') is not True
                    or result.get('mode')!='unchanged' or result.get('preparation')!='direct_camera0'
                    or result.get('preview_requests')!=0 or result.get('preview_stop_requests')!=0 or result.get('camera_selection_requests')!=0
                    or result.get('direct_idle_verified') is not True
                    or type(result.get('initial_position')) is not int or type(result.get('focus_position')) is not int or not idle):
                raise RuntimeError('Autofocus completion evidence incomplete')
            if outcome not in ('FOCUS_COMPLETE','OBSERVED','FAILED','CANCELLED','UNKNOWN','BLOCKED','PREVIEW_STOPPED'):raise RuntimeError('Unknown autofocus outcome')
            if outcome=='PREVIEW_STOPPED' and (not stop_preview or result['autofocus_requests']!=0 or result.get('preview_requests')!=0
                    or result.get('preview_stop_requests')!=1 or result.get('preview_stop_acknowledged') is not True
                    or result.get('recovery_idle_verified') is not True or not idle):raise RuntimeError('Preview recovery Stop evidence incomplete')
            safe=(outcome in ('FOCUS_COMPLETE','FAILED','CANCELLED','OBSERVED','PREVIEW_STOPPED') and idle
                  or outcome=='BLOCKED' and result.get('preview_requests')==0 and result['autofocus_requests']==0)
            if not start and outcome=='OBSERVED' and (result['autofocus_requests']!=0 or result.get('preview_requests')!=0):raise RuntimeError('Autofocus check sent a setter')
            if retained and not start:
                safe = safe and outcome in ('OBSERVED','PREVIEW_STOPPED') and result.get('recovery_idle_verified') is True
            if safe and outcome in ('FAILED','CANCELLED') and (result.get('completion_event') not in ('fail','cancel') or result.get('completion_readback') is not True):safe=False
            if start and result.get('mode')=='unchanged' and outcome in ('FOCUS_COMPLETE','FAILED','CANCELLED') and result.get('direct_idle_verified') is not True:safe=False
            if safe and outcome!='BLOCKED':
                self._admission(record,allow_owned_idle_cameras=True,purpose='autofocus verification',require_owned_cameras=not read_only,
                                allow_cancelled=True,allow_disconnected_mount=read_only)
                if (start or stop_preview) and (not s._live.owns(record) or not s._equipment.owner('camera',0).owns(record)):raise RuntimeError('Autofocus ownership lost before verification')
            receipt=dict(profile_id=record['id'],operation_id=operation_id,result=deepcopy(result))
            self.audit('autofocus-result' if start else 'autofocus-observation',receipt)
            with s.lock:
                if start:self.last_command=receipt
                self.state.update(result=deepcopy(result),phase={'FOCUS_COMPLETE':'complete','FAILED':'failed','CANCELLED':'cancelled','OBSERVED':'observed','PREVIEW_STOPPED':'observed','BLOCKED':'blocked'}.get(outcome,'uncertain') if safe else 'uncertain',error=result.get('error'),observed_at=datetime.now(timezone.utc).isoformat())
                if safe:
                    if start or retained:self._clear_marker()
                    if retained and not start:s._scenery_live.reconcile_focus(operation_id)
                    self.retained=False
                else:self.retained=True
        except Exception as error:
            if start and spawned:
                receipt=dict(profile_id=record['id'],operation_id=operation_id,result=deepcopy(result),error=str(error) if isinstance(error,RuntimeError) else type(error).__name__)
                with s.lock:self.last_command=receipt
                try:self.audit('autofocus-uncertain',receipt)
                except OSError:pass  # Marker and retained lease still prevent further commands.
            with s.lock:
                self.retained=retained or start and spawned
                if start and not spawned and self.marker.exists():self._clear_marker()
                self.state.update(phase='uncertain' if self.retained else 'blocked',error=str(error) if isinstance(error,RuntimeError) else type(error).__name__)
        finally:
            if watchdog:watchdog.cancel()
            if self.process:
                for stream in (self.process.stdin,self.process.stdout):
                    if stream:
                        try:stream.close()
                        except (OSError,ValueError):pass
                active=False
                try:self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.process.terminate();self.retained=True;self.state.update(phase='uncertain',error='Autofocus worker did not stop')
                    try:self.process.wait(timeout=2)
                    except subprocess.TimeoutExpired:active=True
                if not active:self.process=None
            with s.lock:
                if not self.retained:s._end_hardware()

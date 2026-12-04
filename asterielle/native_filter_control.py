# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit production filter jobs; shared native helper, admission and hardware guard."""
from copy import deepcopy
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import subprocess
from threading import Event,Thread,Timer
import time
from uuid import uuid4

from .native_arm_control import NativeArmControl
from .native_filter import FILTERS, OPERATIONS


class NativeFilterControl(NativeArmControl):
    def __init__(self,service,**options):
        super().__init__(service,**options)
        self.marker=service.directory/'native-filter-session.json'
        self.state=dict(phase='uncertain' if self.marker.exists() or self.marker.is_symlink() else 'idle',
                        profile_id=None,operation_id=None,operation=None,error=None,position=None,
                        observed_at=None,observed_epoch=0,wheel_idle=False,result=None)

    def view(self,record):
        matching=self.state['profile_id']==record['id']
        state=deepcopy(self.state) if matching else dict(phase='idle',position=None,observed_at=None,wheel_idle=False)
        age=max(0,time.time()-state.get('observed_epoch',0)) if state.get('observed_at') else None
        state.update(enabled=self.service.experimental_motion and record.get('model_key')=='s30-pro',
            busy=self.busy(),unsafe=self.unsafe(),source=(state.get('result') or {}).get('source','native_filter_rpc'),age_seconds=age,
            fresh=age is not None and age<30 and state['phase'] in ('observed','complete'),choices=[dict(position=k,label=v) for k,v in FILTERS.items()],
            qualification='Position selection/readback verified on S30 Pro firmware 9.75; optical filter response remains unqualified.',
            command_receipt=deepcopy(self.last_command) if self.last_command and self.last_command['profile_id']==record['id'] else None)
        return state

    def action(self,value,*,observing=False,equatorial=False):
        action=value.get('action');select=action=='native_filter_select'
        fields={'action','id','position','supervised','no_other_controller','confirmation'} if select else {'action','id'}
        if action not in ('native_filter_read','native_filter_select') or set(value)!=fields:raise ValueError('Exact native filter action required')
        if equatorial and (not observing or not select):raise PermissionError('EQ filter selection requires Observe')
        s=self.service
        with s.lock:
            record=deepcopy(s._record(value['id']))
            if not (s.experimental_motion or observing) or record['source']!='alpaca' or record.get('model_key')!='s30-pro':raise PermissionError('Supervised S30 Pro controls are disabled or unavailable')
            if (self.busy() or s._stopped or s._resetting or s._survey.active() or s._session.busy() or s._live.busy() or s._equipment.busy()
                    or s._motion.unsafe() or s._native_arm.unsafe() or s._native_arm.busy() or s._session.safety
                    or s._setup.job and s._setup.job['state'] in ('running','cancelling')):
                raise RuntimeError('Finish or reconcile the active device operation first')
            if select:
                position=value['position']
                if type(position) is not int or position not in FILTERS:raise ValueError('Choose IR/CUT or LP; dark position is not exposed')
                if value['supervised'] is not True or value['no_other_controller'] is not True or value['confirmation']!='SET FILTER '+FILTERS[position]:
                    raise PermissionError('Explicit attended filter selection required')
                if self.unsafe() or self.marker.exists() or self.marker.is_symlink():raise PermissionError('Read and resolve the previous filter result first')
                view=self.view(record)
                if not view['fresh'] or not view['wheel_idle'] or view['position'] not in (0,1,2):raise PermissionError('Read the current idle native filter first')
            if s._hardware_lease is not None and not self.retained:raise RuntimeError('Another hardware operation is active')
            retained=self.retained
            if retained and self.state['profile_id']!=record['id']:raise PermissionError('Resolve the original telescope filter first')
            if not retained:s._begin_hardware()
            s._session.automatic=False;s._session.paused=True
            operation='filter-read' if not select else 'filter-ircut' if value['position']==1 else 'filter-lp'
            if equatorial:operation=operation.replace('filter-','filter-eq-',1)
            if self.state['profile_id']!=record['id']:
                self.state.update(position=None,observed_at=None,observed_epoch=0,wheel_idle=False,result=None)
            self.state.update(profile_id=record['id'],operation_id=self.state['operation_id'] if retained else uuid4().hex,
                              phase='preparing',operation=operation,error=None)
            if select:
                try:
                    fd=os.open(self.marker,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
                    with os.fdopen(fd,'w') as f:json.dump(dict(profile_id=record['id'],operation_id=self.state['operation_id']),f);f.flush();os.fsync(f.fileno())
                except Exception:
                    s._end_hardware();self.state['phase']='blocked';raise
                self.last_command=dict(profile_id=record['id'],operation_id=self.state['operation_id'],requested_position=value['position'],result=None)
            self.stop=Event();self.thread=Thread(target=self._run,args=(record,operation,retained),daemon=True)
            try:self.thread.start()
            except Exception:
                if select:self._clear_marker()
                if not retained:s._end_hardware()
                self.state['phase']='uncertain' if retained else 'blocked';raise
            return s.snapshot()

    def _run(self,record,operation,retained):
        s=self.service;select=operation!='filter-read';spawned=False;watchdog=None;result=None
        try:
            self._admission(record,allow_owned_idle_cameras=True)
            if self.stop.is_set():raise RuntimeError('Cancelled before filter dispatch')
            command=self.command_factory(operation,record['ip'])
            self.process=self.process_factory(command,cwd=Path(__file__).parent.parent,
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
            spawned=True
            def expire():
                self.stop.set()
                if self.process is not None:
                    try:self.process.terminate()
                    except OSError:pass
            watchdog=Timer(45,expire);watchdog.daemon=True;watchdog.start()
            with s.lock:self.state['phase']='executing'
            while True:
                line=self.process.stdout.readline(65537)
                if not line:break
                if len(line)>65536:raise RuntimeError('Native filter worker response limit')
                message=json.loads(line)
                if type(message) is not dict or message.get('type')!='result' or result is not None:raise RuntimeError('Invalid or duplicate filter result')
                result=message['result']
                if type(result) is not dict:raise RuntimeError('Invalid filter result shape')
                with s.lock:
                    if select:self.last_command=dict(profile_id=record['id'],operation_id=self.state['operation_id'],result=deepcopy(result))
            if self.process.wait(timeout=5)!=0 or result is None:raise RuntimeError('Native filter worker failed; no retry')
            wanted=OPERATIONS[operation]
            if (select and result.get('outcome')=='BLOCKED' and type(result.get('filter_requests')) is int
                    and result['filter_requests']==0 and result.get('api_accepted') is False
                    and result.get('requested_position')==wanted
                    and result.get('source') in ('native_filter_rpc','synthetic_fixture')):
                # A completed helper explicitly attesting no dispatch is a known
                # validation refusal, not a lost movement response. Keep its receipt.
                with s.lock:
                    self._clear_marker();self.retained=False
                    self.state.update(phase='blocked',error=result.get('error') or 'Filter preflight refused; no command sent',result=deepcopy(result))
                return
            if (result.get('outcome') not in ('OBSERVED','VERIFIED') or type(result.get('position')) is not int
                    or result['position'] not in (0,1,2) or type(result.get('wheel_idle')) is not bool
                    or type(result.get('filter_requests')) is not int or result['filter_requests'] not in (0,1)
                    or not select and (result['filter_requests']!=0 or result['outcome']!='OBSERVED')
                    or retained and result['wheel_idle'] is not True
                    or select and (result.get('requested_position')!=wanted or result['position']!=wanted or result['wheel_idle'] is not True)
                    or result['filter_requests']==1 and (result['outcome']!='VERIFIED' or result.get('api_accepted') is not True)):
                raise RuntimeError('Filter result not verified; inspect current state before continuing')
            self._admission(record,allow_owned_idle_cameras=True)
            with s.lock:
                if select or retained:self._clear_marker()
                self.retained=False
                self.state.update(phase='observed' if not select else 'complete',position=result['position'],wheel_idle=result['wheel_idle'],
                    observed_at=datetime.now(timezone.utc).isoformat(),observed_epoch=time.time(),result=deepcopy(result),error=None)
        except Exception as error:
            with s.lock:
                self.retained=retained or select and spawned
                self.state.update(phase='uncertain' if self.retained else 'blocked',error=str(error) if isinstance(error,RuntimeError) else type(error).__name__)
                if select and not spawned and (self.marker.exists() or self.marker.is_symlink()):self._clear_marker()
        finally:
            if watchdog is not None:watchdog.cancel()
            active=False
            if self.process is not None:
                for stream in (self.process.stdin,self.process.stdout):
                    if stream:
                        try:stream.close()
                        except (OSError,ValueError):pass
                try:self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.process.terminate()
                    try:self.process.wait(timeout=2)
                    except subprocess.TimeoutExpired:active=True;self.retained=True;self.state.update(phase='uncertain',error='Native filter helper still active')
            with s.lock:
                if not active:self.process=None
                if not self.retained:s._end_hardware()

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit idle connection release, followed by normal mount-only ownership.

Reuses the qualified false/ACK/true owner path after explicitly authorized release
of residual Camera 1, Camera 0 and Telescope 0 links. Never creates a lease itself.
No motion, acquisition, authentication, discovery scan or retry is implemented.
"""
from copy import deepcopy
from threading import Event,current_thread
import time
from urllib.parse import urlencode
from asterielle.alpaca import AlpacaEndpoint, _envelope, _property
from asterielle.alpaca_connection import ack, utc
from asterielle.alpaca_setup import identity

AUTHORIZATION = 'RECOVER IDLE S30 PRO MOUNT OWNERSHIP'


class RecoveryStop(ValueError): pass


class ConnectionRecovery:
    def __init__(self, service, profile_id, *, stop=None, clock=time.monotonic, coordinated=False):
        self.service, self.key = service, profile_id
        self.coordinated = coordinated
        self.stop = Event() if stop is None else stop
        self.release_only = False
        self.clock = clock
        self.used = False
        self.rows = []
        self.requests = self.setters = 0
        self.connect_attempted = False

    def run(self, *, authorization=None, no_other_controller=False):
        if self.used or authorization != AUTHORIZATION or no_other_controller is not True:
            raise PermissionError('Explicit single-use connection recovery and no competing controller required')
        self.used = True
        s = self.service
        self.start = self.clock()
        self.epoch = s._epoch
        self.record = deepcopy(s._record(self.key))
        if self.record['source'] != 'alpaca' or self.record['model_key'] != 's30-pro':
            raise PermissionError('Verified S30 Pro profile required')
        self.endpoint = AlpacaEndpoint(self.record['ip'], self.record['port'])
        self.owners = [('camera',1,s._equipment.owner('camera',1)), ('camera',0,s._equipment.owner('camera',0)), ('telescope',0,s._live)]
        with s.lock:
            coordinator = (self.coordinated and s._session.thread is current_thread() and s._session.job
                           and s._session.job['action']=='session_recover_idle' and s._session.job['record_id']==self.key)
            if self.coordinated and not coordinator:raise PermissionError('Recovery requires its active coordinator')
            observing = coordinator and s._session.job.get('observing') is True
            self.release_only = observing and s._session.job.get('independent_recovery') is True
            if (not (s.experimental_motion or observing) or s._session.busy() and not coordinator or s._live.busy() or s._equipment.busy()
                    or s._hardware_lease is not None or s._motion.unsafe()
                    or any(owner.owns(self.record) for _,_,owner in self.owners)):
                raise PermissionError('Idle unowned maintenance backend required')
            if coordinator:
                s._session.automatic=False;s._session.paused=True;s._session.active=False;s._session.observation=False
            else:
                s._session.action(dict(action='session_stop',id=self.key))
                if s._session.active:
                    s._session.action(dict(action='session_end_observation',id=self.key))
        locked = False
        outcome, error = 'blocked', None
        try:
            self.remaining()
            s._setup.action(dict(action='reverify_alpaca',id=self.key))
            s._setup.thread.join(min(24,self.remaining()))
            if s._setup.thread.is_alive():
                s._setup.cancel.set()
                raise RecoveryStop('management_deadline')
            self.requests += s._setup.job['requests']
            current = s._setup.current_for(self.endpoint.host,self.endpoint.port)
            if s._setup.job.get('error') or not current or not current['management_verified']:
                raise RecoveryStop('management_not_verified')
            self.record = deepcopy(s._record(self.key))
            interfaces = self.record['alpaca']['interfaces']
            if identity(interfaces) != 'Seestar S30 Pro' or not {('telescope',0),('camera',0),('camera',1)} <= {(d['device_type'],d['number']) for d in interfaces}:
                raise RecoveryStop('identity_mismatch')
            with s.lock:
                self.remaining()
                s._begin_hardware();locked = True
            self.transport = s._live.factory()
            connected = {}
            for kind,number,_ in self.owners:
                connected[(kind,number)] = self.get(kind,number,'connected','bool')
                if self.get(kind,number,'interfaceversion','positive') != 3 or self.get(kind,number,'driverversion','text') != '1.3.1-1':
                    raise RecoveryStop('interface_or_driver_unqualified')
                if kind == 'camera' and connected[(kind,number)] and self.get(kind,number,'camerastate','nonnegative_int') != 0:
                    raise RecoveryStop('camera_not_idle')
            if self.release_only:
                self.mount_idle_stowed()
            elif connected[('telescope',0)]:
                if self.independent_encoder_recovery() and (not s._live.marker.exists()
                        or any(connected[('camera', n)] for n in (0, 1))):
                    raise RecoveryStop('encoder_recovery_requires_our_mount_record_and_closed_cameras')
                self.mount_idle_stowed()
            elif any(connected[(kind,n)] for kind,n,_ in self.owners if kind=='camera'):
                raise RecoveryStop('disconnected_mount_with_open_camera')
            for _,_,owner in self.owners:
                if owner.marker.exists() or owner.marker.is_symlink():
                    marker=owner.marker_data()
                    if marker['profile_id']!=self.key or (marker.get('ip'),marker.get('port'))!=(self.endpoint.host,self.endpoint.port):
                        raise RecoveryStop('marker_identity_mismatch')
            if self.release_only:
                # A local residual record is necessary for each connection we
                # release. A matching device or an idle response alone grants none.
                for kind,number,owner in self.owners:
                    if connected[(kind,number)] and not owner.marker_data():
                        raise RecoveryStop('open_connection_without_matching_local_record')
            for kind,number,owner in self.owners:
                if not connected[(kind,number)]:continue
                # Recheck actual idle state and all connections immediately before
                # each intentional release; no stale preflight grants a setter.
                for check_kind,check_number,_ in self.owners:
                    if self.get(check_kind,check_number,'connected','bool') is not connected[(check_kind,check_number)]:
                        raise RecoveryStop('connection_changed_before_release')
                    if check_kind=='camera' and connected[(check_kind,check_number)] and self.get(check_kind,check_number,'camerastate','nonnegative_int')!=0:
                        raise RecoveryStop('camera_not_idle')
                self.mount_idle_stowed()
                with s.lock:
                    self.remaining()
                    if owner.marker.exists() or owner.marker.is_symlink():
                        marker = owner.marker_data()
                        if marker['profile_id'] != self.key or (marker.get('ip',self.endpoint.host),marker.get('port',self.endpoint.port)) != (self.endpoint.host,self.endpoint.port):
                            raise RecoveryStop('marker_identity_mismatch')
                    else:owner._mark(self.key)
                    owner.links.setdefault(self.key,owner.empty()).update(phase='unknown',intent='uncertain',connected=None,error='connection_recovery_pending')
                self.release(kind,number)
                connected[(kind,number)] = False
                for check_kind,check_number,_ in self.owners:
                    if self.get(check_kind,check_number,'connected','bool') is not connected[(check_kind,check_number)]:
                        raise RecoveryStop('unexpected_connection_change')
            with s.lock:s._end_hardware();locked = False
            # Only a fresh false read clears the existing unknown marker. No adoption.
            for _,_,owner in self.owners:self.owner_action(owner,'live_reconcile')
            if not self.release_only:
                if self.remaining() < 55:raise RecoveryStop('insufficient_connect_budget')
                if self.coordinated and not self.independent_encoder_recovery():self.native_stowed_proof()
                self.connect_attempted = True
                self.owner_action(s._live,'live_connect')
                if not s._live.owns(self.record):raise RecoveryStop('mount_lease_not_established')
                with s.lock:s._begin_hardware();locked=True
                for kind,number,_ in self.owners:
                    if self.get(kind,number,'connected','bool') is not (kind=='telescope'):
                        raise RecoveryStop('final_connection_mismatch')
                self.mount_idle_stowed()
            outcome='complete'
        except KeyboardInterrupt:
            self.stop.set();outcome='uncertain' if self.setters or self.connect_attempted else 'blocked';error='operator_stop'
        except Exception as exc:
            outcome='uncertain' if self.setters or self.connect_attempted else 'blocked'
            error=str(exc) if isinstance(exc,RecoveryStop) else type(exc).__name__
        finally:
            if locked:
                with s.lock:s._end_hardware()
        return dict(outcome=outcome,error=error,requests=self.requests,release_setters=self.setters,
                    elapsed_seconds=round(self.clock()-self.start,3),request_limit=90,overall_seconds=180,
                    mount_owned=s._live.owns(self.record),mount_pose_basis=getattr(self,'mount_pose_basis',None),rows=self.rows,
                    automatic_cleanup=False,no_motion_or_acquisition=True)

    def independent_encoder_recovery(self):
        return self.coordinated and (self.release_only or getattr(self.service,'indoor_pointing_proof',False))

    def mount_idle_stowed(self):
        # Connected/AtPark/AtHome are driver bookkeeping, not native arm pose.
        for member in ('tracking','slewing'):
            if self.get('telescope',0,member,'bool') is not False:
                raise RecoveryStop('mount_'+member+'_active')
        parked=self.get('telescope',0,'atpark','bool')
        home=self.get('telescope',0,'athome','bool')
        if not self.coordinated:
            if parked is not True or home is not True:raise RecoveryStop('mount_not_idle_parked')
            self.mount_pose_basis='legacy_driver_park_home'
            return
        if self.independent_encoder_recovery():
            if self.get('telescope',0,'alignmentmode','nonnegative_int') != 0 or not (home or self.release_only and not parked):
                raise RecoveryStop('encoder_recovery_requires_qualified_altaz_pose')
            minimum, maximum = (-90, -89) if home else (0, 80)
            samples = []
            for _ in range(2):
                altitude = self.get('telescope',0,'altitude','alt')
                azimuth = None if home else self.get('telescope',0,'azimuth','az')
                if not minimum <= altitude <= maximum or self.stop.wait(.35):
                    raise RecoveryStop('encoder_recovery_stationary_pose_unverified')
                for name, expected in (('athome',home),('tracking',False),('slewing',False)):
                    if self.get('telescope',0,name,'bool') is not expected:
                        raise RecoveryStop('encoder_recovery_stationary_pose_changed')
                samples.append((altitude,azimuth))
            if (abs(samples[0][0]-samples[1][0])>.1 or
                    not home and abs((samples[0][1]-samples[1][1]+180)%360-180)>.1):
                raise RecoveryStop('encoder_recovery_stationary_pose_changed')
            pose = 'home' if home else 'deployed'
            basis = f'two_stationary_altaz_{pose}_encoder_reads'
            if getattr(self,'mount_pose_basis',None) not in (None,basis):
                raise RecoveryStop('encoder_recovery_stationary_pose_changed')
            self.mount_pose_basis=basis
        else:
            self.native_stowed_proof()

    def native_stowed_proof(self):
        from datetime import datetime,timezone
        with self.service.lock:
            observed=self.service._native_arm.view(self.service._record(self.key))
        try:age=(datetime.now(timezone.utc)-datetime.fromisoformat(observed['observed_at'])).total_seconds()
        except (TypeError,ValueError,KeyError):age=float('inf')
        if not 0<=age<30:raise RecoveryStop('native_pose_stale')
        pose=observed.get('native_state') or {}
        if (observed.get('unsafe') or observed.get('busy') or observed.get('qualified_firmware') is not True
                or pose.get('close') is not True or pose.get('tracking') is not False or pose.get('equ_mode') is not False):
            raise RecoveryStop('native_stow_unverified')
        self.mount_pose_basis='fresh_qualified_native_stowed_altaz'

    def remaining(self):
        s=self.service
        if self.stop.is_set() or s._stopped or s._resetting or s._epoch!=self.epoch:
            raise RecoveryStop('operator_stop_or_backend_changed')
        record=s._record(self.key)
        if (record['ip'],record['port'],record['model_key'])!=(self.endpoint.host,self.endpoint.port,'s30-pro'):
            raise RecoveryStop('endpoint_changed')
        if not self.connect_attempted and any(owner.owns(record) for _,_,owner in self.owners):
            raise RecoveryStop('ownership_changed')
        left=180-(self.clock()-self.start)
        if left<=0 or self.requests>=90:raise RecoveryStop('recovery_budget_exhausted')
        return left

    def get(self,kind,number,member,value_type):
        remaining=self.remaining();self.requests+=1;transaction=100+self.requests
        path=f'/api/v1/{kind}/{number}/{member}'
        self.rows.append(dict(method='GET',path=path,at=utc()))
        body=self.transport.get(self.endpoint,path+'?'+urlencode({'ClientID':4261,'ClientTransactionID':transaction}),min(5,remaining))
        data=_envelope(body,transaction)
        self.rows[-1]['error_number']=data['ErrorNumber']
        if data['ErrorNumber']:raise RecoveryStop('get_rejected')
        value=_property(data['Value'],value_type);self.rows[-1]['value']=value;return value

    def release(self,kind,number):
        remaining=self.remaining();self.requests+=1;self.setters+=1
        self.rows.append(dict(method='PUT',path=f'/api/v1/{kind}/{number}/connected',requested=False,at=utc()))
        transaction=self.setters
        if kind=='telescope':body=self.transport.set_connected(self.endpoint,False,transaction,min(5,remaining))
        else:body=self.transport.set_interface_connected(self.endpoint,kind,number,False,transaction,min(5,remaining))
        response=ack(body,transaction);self.rows[-1]['error_number']=response['ErrorNumber']
        if response['ErrorNumber']:raise RecoveryStop('release_rejected')

    def owner_action(self,owner,action):
        # Reconciliation only reads Connected, with two mount sentinels for a
        # camera. A fresh Connect needs the full command and cleanup allowance.
        if action == 'live_reconcile':
            replies = 3 if owner.equipment else 1
            seconds = 5 * replies + 1
        else:
            replies, seconds = 12, 55
        if self.remaining() < seconds or self.requests + replies > 90:
            raise RecoveryStop('insufficient_owner_budget')
        # Camera steps here are GET-only reconciliation, not independent Camera 1
        # connection/adoption. Use its ordinary advertised-interface reader.
        owner.action(dict(action=action,id=self.key))
        owner.thread.join(min(46,self.remaining()))
        if owner.thread.is_alive():
            owner.cancel.set();raise RecoveryStop('owner_worker_deadline')
        self.requests+=owner.job['requests']
        self.rows.extend(dict(method=row['method'],path=('/api/v1/telescope/0/'+row['member'].split('.',1)[1] if row['member'].startswith('telescope0.') else owner.base+row['member']),at=row['at']) for row in owner.links[self.key]['history'][-owner.job['requests']:])
        if owner.links[self.key].get('error'):raise RecoveryStop('owner_action_failed')


    def save_receipt(self,result):
        """Private immutable outcome, including uncertain releases; no retry authority."""
        import os,json
        from uuid import uuid4
        from asterielle.config_paths import directory_fd
        directory=directory_fd(self.service.directory)
        try:
            name='idle-connection-recovery-'+uuid4().hex+'.json'
            fd=os.open(name,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600,dir_fd=directory)
            with os.fdopen(fd,'w') as out:
                json.dump(dict(profile_id=self.key,result=result),out,allow_nan=False);out.flush();os.fsync(out.fileno())
        finally:os.close(directory)

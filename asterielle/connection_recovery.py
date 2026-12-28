# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit idle connection release, followed by normal mount-only ownership.

Reuses the qualified false/ACK/true owner path after explicitly authorized release
of residual Camera 1, Camera 0 and Telescope 0 links. Never creates a lease itself.
No motion, shutter command, authentication, discovery scan or retry is implemented.
"""
from contextlib import contextmanager
from copy import deepcopy
from threading import Event,current_thread
import time
from urllib.parse import urlencode
from uuid import uuid4
from asterielle.alpaca import HTTPTransport, AlpacaEndpoint, AlpacaError, S30_ALPACA_DRIVERS, _envelope, _property
from asterielle.alpaca_connection import ack, observe_interface, read_interface_envelope, utc
from asterielle.alpaca_setup import identity
from .mount_recovery import S30_AUX_INTERFACES, stationary_span

AUTHORIZATION = 'RECOVER IDLE S30 PRO MOUNT OWNERSHIP'
REQUEST_LIMIT = 180  # Three guarded releases plus the full normal reconnect path.
CORE = (('camera', 1), ('camera', 0), ('telescope', 0))
INTERFACES = (*CORE, *(device for device in S30_AUX_INTERFACES if device not in CORE))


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
            self.pointing_marker = s._motion.released_marker(
                self.record, pointing=True, with_identity=True) if self.release_only else None
            if (not (s.experimental_motion or observing) or s._session.busy() and not coordinator or s._live.busy() or s._equipment.busy()
                    or s._hardware_lease is not None or (s._motion.unsafe() and self.pointing_marker is None)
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
            if self.pointing_marker is None:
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
            self.interfaces = tuple(device for device in INTERFACES
                                    if any(device == (d['device_type'], d['number']) for d in interfaces))
            if identity(interfaces) != 'Seestar S30 Pro' or not set(CORE) <= set(self.interfaces):
                raise RecoveryStop('identity_mismatch')
            with s.lock:
                self.remaining()
                s._begin_hardware();locked = True
            self.transport = s._live.factory()
            if self.pointing_marker is not None:
                # The ordinary setup workflow is blocked during uncertain
                # motion. Use the same bounded read-only identity check as
                # folded motion reconciliation before releasing any interface.
                from .alpaca import AlpacaDevice
                from .mount_recovery import verify_manual_driver
                from .survey import AxisPulse
                probe = AxisPulse(self.endpoint, factory=s._live.factory, connection_context=(s, self.record))
                verified = probe.identity(driver=verify_manual_driver(probe))
                self.rows.extend(probe.rows)
                self.requests += len(probe.rows)
                if set(verified) != {AlpacaDevice(row['device_type'], row['number'], row['name']) for row in interfaces}:
                    raise RecoveryStop('identity_mismatch')
            records = self.records = {owner: self.read_record(owner) for _, _, owner in self.owners}
            connected = {device: self.get(*device, 'connected', 'bool') for device in self.interfaces}
            self.check_idle_connections(connected, initial=True)
            drivers = S30_ALPACA_DRIVERS if self.coordinated else ('1.3.1-1',)
            for kind,number,_ in self.owners:
                if (self.get(kind,number,'interfaceversion','positive') != 3
                        or self.get(kind,number,'driverversion','text') not in drivers):
                    raise RecoveryStop('interface_or_driver_unqualified')
            for kind, number, owner in self.owners:
                if connected[kind, number] and not owner.confirmed_record(records[owner]):
                    raise RecoveryStop('open_connection_without_confirmed_local_record')
            if self.release_only:
                if self.pointing_marker is not None and any(connected['camera', n] for n in (0, 1)):
                    raise RecoveryStop('folded_pointing_recovery_requires_closed_cameras')
                self.mount_idle_stowed()
            elif connected[('telescope',0)]:
                indoor = self.coordinated and getattr(s, 'indoor_pointing_proof', False)
                if indoor and (records[s._live][0] is None
                        or any(connected[('camera', n)] for n in (0, 1))):
                    raise RecoveryStop('encoder_recovery_requires_our_mount_record_and_closed_cameras')
                self.mount_idle_stowed()
            elif any(connected[(kind,n)] for kind,n,_ in self.owners if kind=='camera'):
                raise RecoveryStop('disconnected_mount_with_open_camera')
            # A reconnect can erase the only completed image. Preserve readable
            # obligations on confirmed cameras before releasing any interface.
            for kind, number, owner in self.owners:
                if kind == 'camera' and connected[kind, number]:
                    self.preserve_unread_buffer(number, owner, records)
            for kind,number,owner in self.owners:
                if not connected[(kind,number)]:continue
                # Recheck actual idle state and all connections immediately before
                # each intentional release; no stale preflight grants a setter.
                self.mount_idle_stowed()
                self.check_idle_connections(connected)
                with s.lock:
                    self.remaining()
                    self.check_records(records)
                    owner.links.setdefault(self.key,owner.empty()).update(phase='unknown',intent='uncertain',connected=None,error='connection_recovery_pending')
                self.release(kind, number, records)
                connected[(kind,number)] = False
                self.check_idle_connections(connected)
            self.check_records(records)
            with s.lock:s._end_hardware();locked = False
            if self.pointing_marker is not None:
                s._motion.reconcile_released(self.record, cancelled=self.stop.is_set, pointing=True,
                                             expected=self.pointing_marker)
                self.pointing_marker = None
            # Only a fresh false read clears the existing unknown marker. No adoption.
            for _,_,owner in self.owners:
                self.check_records(records)
                self.owner_action(owner,'live_reconcile',recovery_record=records[owner])
                records[owner] = (None, None)
            self.check_records(records)
            if not self.release_only:
                if self.remaining() < 55:raise RecoveryStop('insufficient_connect_budget')
                with s.lock:
                    s._begin_hardware();locked=True
                self.check_idle_connections(connected)
                self.check_records(records)
                with s.lock:s._end_hardware();locked=False
                self.connect_attempted = True
                self.owner_action(s._live,'live_connect')
                with s.lock:
                    if not s._live.owns(self.record):
                        raise RecoveryStop('mount_lease_not_established')
                    lease = s._live._leases[self.key]
                    s._begin_hardware()
                    locked = True
                    records[s._live] = self.read_record(s._live)
                    if records[s._live][1] != lease['marker']:
                        raise RecoveryStop('mount_lease_changed')
                for kind,number in self.interfaces:
                    if self.get(kind,number,'connected','bool') is not ((kind, number) == ('telescope', 0)):
                        raise RecoveryStop('final_connection_mismatch')
                self.mount_idle_stowed()
                self.check_records(records)
                with s.lock:
                    if not s._live.keeps_lease(self.record, lease):
                        raise RecoveryStop('mount_lease_changed')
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
                    elapsed_seconds=round(self.clock()-self.start,3),request_limit=REQUEST_LIMIT,overall_seconds=180,
                    mount_owned=s._live.owns(self.record),mount_pose_basis=getattr(self,'mount_pose_basis',None),rows=self.rows,
                    automatic_cleanup=False,no_motion_or_acquisition=True)

    def read_record(self, owner):
        try:
            snapshot = owner.marker_data(with_identity=True)
        except (OSError, ValueError) as error:
            raise RecoveryStop('connection_record_unreadable') from error
        marker = snapshot[0]
        if (marker is not None and (marker['profile_id'] != self.key or
                (marker.get('ip'), marker.get('port')) != (self.endpoint.host, self.endpoint.port))):
            raise RecoveryStop('marker_identity_mismatch')
        return snapshot

    def check_records(self, records):
        if any(self.read_record(owner) != snapshot for owner, snapshot in records.items()):
            raise RecoveryStop('connection_record_changed_during_recovery')
        if self.pointing_marker is not None and self.service._motion.released_marker(
                self.record, pointing=True, with_identity=True) != self.pointing_marker:
            raise RecoveryStop('motion_record_changed_during_recovery')

    def check_idle_connections(self, connected, *, initial=False):
        for (kind, number), expected in connected.items():
            if (kind, number) not in CORE and expected:
                raise RecoveryStop('unexpected_open_auxiliary_connection')
            if not initial and self.get(kind, number, 'connected', 'bool') is not expected:
                for role, index, owner in self.owners:
                    if (role, index) == (kind, number):
                        owner._record_uncertainty(self.key)
                raise RecoveryStop('connection_changed_during_recovery')
            if kind == 'camera' and expected and self.get(kind, number, 'camerastate', 'nonnegative_int') != 0:
                raise RecoveryStop('camera_not_idle')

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
        if self.pointing_marker is not None and not home:
            raise RecoveryStop('Pointing recovery requires the folded mount.')
        if self.get('telescope',0,'alignmentmode','nonnegative_int') != 0 or not (home or self.release_only and not parked):
            raise RecoveryStop('encoder_recovery_requires_qualified_altaz_pose')
        minimum, maximum = (-90, -89) if home else (0, 80)
        samples = []
        for _ in range(2):
            sample = {member:self.get('telescope',0,member,typ) for member,typ in
                      (('altitude','alt'),('azimuth','az'),('alignmentmode','nonnegative_int'),
                       ('athome','bool'),('atpark','bool'),('tracking','bool'),('slewing','bool'))}
            if not minimum <= sample['altitude'] <= maximum:
                raise RecoveryStop('encoder_recovery_stationary_pose_unverified')
            for name, expected in (('athome',home),('atpark',parked),('tracking',False),('slewing',False),('alignmentmode',0)):
                if sample[name] != expected:
                    raise RecoveryStop('encoder_recovery_stationary_pose_changed')
            samples.append(sample)
            if len(samples) == 1 and self.stop.wait(.35):
                raise RecoveryStop('operator_stop_or_backend_changed')
        previous = getattr(self, 'mount_samples', ())
        if not stationary_span(*previous, *samples):
            raise RecoveryStop('encoder_recovery_stationary_pose_changed')
        self.mount_samples = (*previous, *samples)
        pose = 'home' if home else 'deployed'
        basis = f'two_stationary_altaz_{pose}_encoder_reads'
        if getattr(self,'mount_pose_basis',None) not in (None,basis):
            raise RecoveryStop('encoder_recovery_stationary_pose_changed')
        self.mount_pose_basis=basis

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
        if left<=0 or self.requests>=REQUEST_LIMIT:raise RecoveryStop('recovery_budget_exhausted')
        return left

    def get(self,kind,number,member,value_type):
        remaining=self.remaining();self.requests+=1;transaction=100+self.requests
        path=f'/api/v1/{kind}/{number}/{member}'
        self.rows.append(dict(method='GET',path=path,at=utc()))
        row = self.rows[-1]

        def read():
            body = self.transport.get(self.endpoint, path+'?'+urlencode(
                {'ClientID':4261, 'ClientTransactionID':transaction}), min(5,remaining))
            return _envelope(body, transaction)

        owner = next((o for role, index, o in self.owners if (role, index) == (kind, number)), None)
        data = read_interface_envelope((self.service, self.record), kind, number, member, self.transport, read,
                                       snapshot=self.records.get(owner),
                                       observations=self.records if owner is not None else None)
        row['error_number'] = data['ErrorNumber']
        if self.transport.closed is not True:
            raise RecoveryStop('get_socket_closure_unverified')
        if data['ErrorNumber']:
            raise RecoveryStop('get_rejected')
        row['value'] = _property(data['Value'], value_type)
        return row['value']

    def preserve_unread_buffer(self, number, owner, records):
        from .acquisition import preserve, require_space
        from .camera_buffer import BufferState, CameraBuffer
        from .first_light import FIELD_IMAGE_TRANSFER_SECONDS

        service = self.service
        ledger = CameraBuffer(service.directory, self.record, number)
        if not ledger.needs_preservation():
            return
        pending = ledger.read()
        require_space(service.directory, 1)
        # Critical evidence ages from the first read. Expiration blocks only
        # the dispatch. An already completed, valid response can be retained.
        expires = time.monotonic() + 2
        device = ('camera', number)
        camera_record = records[owner]
        if (self.get(*device, 'connected', 'bool') is not True
                or self.get(*device, 'camerastate', 'nonnegative_int') != 0
                or self.get(*device, 'imageready', 'bool') is not True):
            raise RecoveryStop('The previous camera image could not be verified for retrieval. The camera was left connected.')

        def check_context():
            left = self.remaining()
            self.check_records(records)
            if records[owner] != camera_record:
                raise RecoveryStop('connection_record_changed_during_recovery')
            if ledger.read() != pending:
                raise RecoveryStop('camera_buffer_record_changed_during_recovery')
            return left

        def dispatch_deadline():
            left = check_context()
            if time.monotonic() >= expires:
                raise RecoveryStop('Previous camera image verification expired before retrieval.')
            return min(expires, time.monotonic() + left)

        @contextmanager
        def admit():
            with service.lock:
                dispatch_deadline()
                yield dispatch_deadline

        # The normal observation fence is installed for the GET itself.
        # Check durable confirmation with that fence absent, before and after.
        if not owner.confirmed_record(camera_record):
            raise RecoveryStop('open_connection_without_confirmed_local_record')
        timeout = min(FIELD_IMAGE_TRANSFER_SECONDS, check_context())
        self.requests += 1
        transaction = 100 + self.requests
        path = f'/api/v1/camera/{number}/imagearray'
        row = dict(method='GET', path=path, at=utc(), purpose='preserve_unread_buffer')
        self.rows.append(row)
        image = service._acquisition.image_factory(self.endpoint, number, cancel=self.stop)
        def download(seconds):
            return image.get_image(self.endpoint, path, seconds, client_id=4261,
                                   transaction=transaction, write_guard=admit)

        budget = service._session.budget if self.coordinated else None
        try:
            pixels = observe_interface((service, self.record), *device,
                lambda: budget.call(image, 'GET', self.endpoint, path, timeout, download)
                if budget is not None else download(timeout), snapshot=camera_record,
                observations=records)
        except RecoveryStop:
            raise
        except (OSError, ValueError) as error:
            raise RecoveryStop('The previous camera image could not be downloaded. The camera was left connected.') from error
        row['transfer_completed'] = True
        identifier = uuid4().hex
        # Driver identity and reliable ownership are not exposure attribution.
        # Keep the raster even if the connection changes during or after receipt.
        metadata = dict(source='synthetic_fixture' if image.fixture_only else 'native_alpaca',
                        model=self.record['alpaca']['model'], received_at=utc(),
                        captured_at=None, requested_exposure_seconds=None,
                        actual_exposure_seconds=None, attribution='unverified')
        try:
            original = preserve(service.directory, pixels, identifier, camera=number,
                                capture_metadata=metadata)
        except (OSError, ValueError) as error:
            raise RecoveryStop('The previous camera image could not be saved. The camera was left connected.') from error
        row['capture_id'] = identifier
        row['raster_sha256'] = original['sha256']
        if image.closed is not True:
            raise RecoveryStop('The previous image was saved. The retrieval socket could not be verified closed.')
        def confirm_storage_context():
            check_context()
            if not owner.confirmed_record(camera_record):
                raise RecoveryStop('connection_record_changed_during_recovery')

        confirm_storage_context()
        ledger.remember(original['sha256'])
        ledger.write(BufferState(False, identifier, original['sha256']), expected=pending, validate=confirm_storage_context)

    def release(self,kind,number,records):
        remaining=self.remaining();self.requests+=1
        self.rows.append(dict(method='PUT',path=f'/api/v1/{kind}/{number}/connected',requested=False,at=utc()))
        transaction=self.setters+1
        row = self.rows[-1]
        owner = next(owner for role, index, owner in self.owners if (role, index) == (kind, number))

        @contextmanager
        def admit():
            with self.service.lock:
                self.remaining()
                self.check_records(records)
                if not owner.confirmed_record(records[owner]):
                    raise RecoveryStop('open_connection_without_confirmed_local_record')
                owner.require_release_custody(self.record)
                records[owner] = owner.retire_record(records[owner])

                def validate():
                    self.check_records(records)
                    owner.require_release_custody(self.record)
                    return time.monotonic() + self.remaining()

                validate()
                yield validate

        def dispatch_release(wire_budget):
            wire_budget()
            self.setters += 1

        setter = self.transport.set_connected if kind == 'telescope' else self.transport.set_interface_connected
        args = (self.endpoint,) if kind == 'telescope' else (self.endpoint, kind, number)
        try:
            body = HTTPTransport.dispatch(self.transport, setter, (*args, False, transaction, min(5, remaining)), admit, self.stop, before_send=dispatch_release)
            response=ack(body,transaction)
        except (TimeoutError, ConnectionError, AlpacaError) as error:
            missing = isinstance(error, (TimeoutError, ConnectionError)) or str(error) in ('invalid_ack', 'truncated_response')
            if (not self.transport.fixture_only and not self.transport.progress.write_started
                    or self.transport.closed is not True or not missing or self.get(kind, number, 'connected', 'bool') is not False):
                raise
            row['outcome'] = 'disconnected_after_missing_reply'
            return
        if self.transport.closed is not True:raise RecoveryStop('release_socket_closure_unverified')
        row['error_number']=response['ErrorNumber']
        if response['ErrorNumber']:raise RecoveryStop('release_rejected')

    def owner_action(self,owner,action,*,recovery_record=None):
        # Reconciliation only reads Connected, with two mount sentinels for a
        # camera. A fresh Connect needs the full command and cleanup allowance.
        if action == 'live_reconcile':
            replies = 3 if owner.equipment else 1
            seconds = 5 * replies + 1
        else:
            replies, seconds = 12, 55
        if self.remaining() < seconds or self.requests + replies > REQUEST_LIMIT:
            raise RecoveryStop('insufficient_owner_budget')
        # Camera steps here are GET-only reconciliation, not independent Camera 1
        # connection/adoption. Use its ordinary advertised-interface reader.
        owner.action(dict(action=action,id=self.key), recovery_record=recovery_record)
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

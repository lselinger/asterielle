# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Experimental, explicitly supervised single-command Stage B workflow.

No motion on construction, preparation, flag selection, page load or shutdown.
API acknowledgement, logical readback and physical observation remain separate.
"""
from copy import deepcopy
import json
import os
import stat
from threading import Event, Lock, Thread
import time
from contextlib import contextmanager
from urllib.parse import urlencode

from .alpaca import AlpacaDevice, AlpacaEndpoint, AlpacaError, HTTPTransport, COMMON, PROPERTIES, _devices, _envelope, _property
from .alpaca_connection import BASE, command_ack, read_interface_envelope, utc
from .config_paths import directory_fd
from .mount_recovery import S30_AUX_INTERFACES, STATIONARY_FLAGS, DispatchPose, s30_alpaca_v3, same_stationary_pose, stationary_span

FIELD_PARK_TRANSACTION = 18


class MotionTransport(HTTPTransport):
    def pointing_command(self,endpoint,command,parameters,transaction,timeout,*,before_send=None,cancel=None,before_connect=None,write_guard=None):
        from .pointing_parameters import validate_coordinates
        if type(endpoint) is not AlpacaEndpoint or type(transaction) is not int or not 1<=transaction<=200:
            raise ValueError('Bounded pointing transaction required')
        if command=='tracking':
            if set(parameters)!={'Tracking'} or type(parameters['Tracking']) is not bool:raise ValueError('Explicit tracking Boolean required')
            parameters={'Tracking':str(parameters['Tracking']).lower()}
        elif command in ('slewtocoordinatesasync', 'synctocoordinates'):
            if set(parameters)!={'RightAscension','Declination'}:raise ValueError('Exact equatorial coordinates required')
            validate_coordinates(dict(ra_hours=parameters['RightAscension'],dec_degrees=parameters['Declination'],frame=1))
        elif command == 'pulseguide':
            if (set(parameters) != {'Direction','Duration'} or type(parameters['Direction']) is not int
                    or parameters['Direction'] not in range(4) or type(parameters['Duration']) is not int
                    or not 1 <= parameters['Duration'] <= 1000):
                raise ValueError('A single bounded guide pulse is required')
        elif command not in ('abortslew', 'unpark') or parameters:raise ValueError('Unsupported pointing command')
        return self._exchange(endpoint,'PUT',BASE+command,timeout,
                              urlencode(dict(ClientID=4262,ClientTransactionID=transaction,**parameters)),
                              before_send=before_send,cancel=cancel,before_connect=before_connect,write_guard=write_guard)

    def _read_reslew_pose(self, endpoint, device, member, transaction, timeout, cancel):
        # The guarded slew already holds the device queue slot. Complete these
        # read-only exchanges within that slot before opening the command socket.
        mount_read = device == ('telescope', 0) and member in (
            'altitude', 'azimuth', *STATIONARY_FLAGS, 'connected', 'equatorialsystem')
        if not (mount_read or device in S30_AUX_INTERFACES and member == 'connected'):
            raise ValueError('Unsupported read in reslew dispatch')
        path = f'/api/v1/{device[0]}/{device[1]}/{member}?'+urlencode(
            dict(ClientID=4262, ClientTransactionID=transaction))
        return self.guarded_get(endpoint, path, timeout, cancel)

    def stage_b_command(self, endpoint, command, transaction, timeout, *, before_send=None, cancel=None, before_connect=None, write_guard=None):
        # Field Park adds the auxiliary connections and the final encoder guard.
        allowed_transactions = (6, FIELD_PARK_TRANSACTION) if command == 'park' else (6,)
        if (type(endpoint) is not AlpacaEndpoint or command not in ('park','unpark')
                or type(transaction) is not int or transaction not in allowed_transactions):
            raise ValueError('One Stage B command after the required safety readbacks')
        body = urlencode({'ClientID':4261,'ClientTransactionID':transaction})
        return self._exchange(endpoint, 'PUT', BASE+command, timeout, body, before_send=before_send,
                              cancel=cancel, before_connect=before_connect, write_guard=write_guard)


class Motion:
    def __init__(self, service, *, transport_factory=MotionTransport):
        self.service, self.factory = service, transport_factory
        self.marker = service.directory/'motion-session.json'
        self.state = dict(phase='idle', profile_id=None, command=None, error=None,
                          api_accepted=False, logical_complete=False, physically_confirmed=False,
                          history=[], source='not_observed', job=None)
        self.thread = None
        self.cancel = Event()
        self.prepared_at = None
        self.stopped = False
        self.pointing_preparation=None;self.pointing_used=False;self.tracking_used=set()
        self.abort_thread=None;self.abort_receipt=None
        self.pointing_dispatch = Lock()
        self.pointing_receipts=[]
        if self._marker_may_exist():
            self.state.update(phase='uncertain',error='previous_motion_unreconciled')

    def unsafe(self):
        return self.state['phase'] not in ('idle','complete','preflight_failed','reconciled','pointing_prepared')

    def view(self):
        state = deepcopy(self.state)
        return dict(enabled=self.service.experimental_motion,pointing_enabled=getattr(self.service,'supervised_pointing',False),
                    independent_pointing_proof=getattr(self.service,'independent_pointing_proof',False),
                    indoor_pointing_proof=getattr(self.service,'indoor_pointing_proof',False),
                    pointing_preparation=deepcopy(self.pointing_preparation),pointing_used=self.pointing_used,
                    tracking_used=sorted(self.tracking_used),abort_receipt=deepcopy(self.abort_receipt),
                    pointing_receipts=deepcopy(self.pointing_receipts), **state)

    def _marker_may_exist(self):
        # A lookup failure cannot establish that there is no outstanding motion.
        try:
            self.marker.lstat()
        except FileNotFoundError:
            return False
        except OSError:
            return True
        return True

    def _mark(self, key, command):
        fd = directory_fd(self.service.directory)
        try:
            raw = os.open('motion-session.json',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
            with os.fdopen(raw,'w') as out:
                json.dump(dict(schema_version=1,profile_id=key,command=command),out)
                out.flush();os.fsync(out.fileno())
            os.fsync(fd)
        finally:os.close(fd)

    @staticmethod
    def _read_marker(fd):
        raw = os.open('motion-session.json', os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(raw, 'rb') as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= 4096:
                raise ValueError('Invalid motion marker')
            return json.loads(source.read(4097)), info

    @staticmethod
    def marker_identity(info):
        return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns)

    def _clear(self, *, expected=None):
        fd = directory_fd(self.service.directory)
        try:
            saved, info = self._read_marker(fd)
            if saved != dict(schema_version=1, profile_id=self.state['profile_id'], command=self.state['command']):
                raise ValueError('Motion marker differs; recovery required')
            if expected is not None and (saved, self.marker_identity(info)) != expected:
                raise ValueError('Motion marker changed during recovery')
            current = os.stat('motion-session.json', dir_fd=fd, follow_symlinks=False)
            if self.marker_identity(info) != self.marker_identity(current):
                raise ValueError('Motion marker changed during recovery')
            os.unlink('motion-session.json', dir_fd=fd)
            os.fsync(fd)
        finally:
            os.close(fd)

    def released_marker(self, record, *, pointing=False, with_identity=False):
        if self.state['phase'] != 'uncertain' or record['model_key'] != 's30-pro':
            return None
        fd = directory_fd(self.service.directory)
        try:
            saved, info = self._read_marker(fd)
        except (OSError, ValueError):
            return None
        finally:
            os.close(fd)
        if (type(saved) is dict and type(saved.get('schema_version')) is int
                and saved.get('command') in (('target_goto', 'tracking_off') if pointing else ('manual_axis', 'open_arm'))
                and saved == dict(schema_version=1, profile_id=record['id'], command=saved['command'])):
            return (saved, self.marker_identity(info)) if with_identity else saved
        return None

    def reconcile_released(self, record, *, cancelled, pointing=False, expected=None):
        """Reconcile recorded motion after two independently verified folded, released samples."""
        from .mount_recovery import stationary_pose, verify_manual_driver
        from .survey import AxisPulse

        service, key = self.service, record['id']
        endpoint = AlpacaEndpoint(record['ip'], record['port'])
        owners = [service._live, *service._equipment.owners.values()]
        members = {('telescope', 0), *S30_AUX_INTERFACES}
        inventory = {AlpacaDevice(item['device_type'], item['number'], item['name'])
                     for item in record['alpaca']['interfaces']}
        with service.lock:
            marker = self.released_marker(record, pointing=pointing, with_identity=True)
            if (marker is None or service._session.safety or service._stopped or cancelled()
                    or expected is not None and marker != expected
                    or any(owner.busy() for owner in owners)
                    or {(item.device_type, item.number) for item in inventory} != members):
                raise PermissionError('Previous movement has not been verified. Check the telescope before reconnecting.')
            service._begin_hardware()
        probe = None
        try:
            probe = AxisPulse(endpoint, factory=self.factory, connection_context=(service, record))
            driver = verify_manual_driver(probe)
            observed = probe.identity(driver=driver)
            if set(observed) != inventory:
                raise PermissionError('Telescope identity changed. The previous movement is still unresolved.')

            def released_pose():
                if cancelled() or service._stopped:
                    raise PermissionError('Telescope check cancelled.')
                if any(probe.get(kind, number, 'connected') is not False for kind, number in sorted(members)):
                    raise PermissionError('An equipment connection is still open. Release its controller before reconnecting.')
                pose = {name: probe.get('telescope', 0, name) for name in
                        ('athome', 'altitude', 'azimuth', 'alignmentmode', 'slewing', 'tracking')}
                if (not pose['athome'] or not -90 <= pose['altitude'] <= -89
                        or pose['alignmentmode'] != 0 or pose['tracking'] or pose['slewing']):
                    raise PermissionError('The telescope has not reported its stationary folded position. Keep clear and check the telescope.')
                return pose

            pose = stationary_pose(released_pose, deadline=time.monotonic()+8,
                                   error='The telescope did not confirm a stop. Keep clear and check power and the connection.')
            with service.lock:
                if cancelled() or service._stopped:
                    raise PermissionError('Telescope check changed or was cancelled.')
                # Existing connection recovery clears its own markers after readback.
                # This operation only clears the motion interlock.
                self.state.update(profile_id=key, command=marker[0]['command'])
                self._clear(expected=marker)
                self.state.update(phase='reconciled', error=None, after=pose,
                                  verification='two_released_folded_encoder_readbacks')
            return pose
        finally:
            with service.lock:
                if probe is not None:
                    self.state['history'] = probe.rows
                service._end_hardware()

    def deploy_arm(self, adapter):
        from threading import current_thread
        from .arm_deployment import ArmDeployment
        service = self.service
        observing = getattr(service,'immediate_observing',None)
        record = adapter.record
        with service.lock:
            if (not observing or observing.adapter is not adapter or observing.worker is not current_thread()
                    or observing.state.get('phase') not in ('deploying','stopping_arm')
                    or record['model_key'] != 's30-pro' or self.unsafe() or service._session.safety
                    or service._session.owned(record) != [('telescope',0)]):
                raise PermissionError('Arm preparation requires the owning idle Observe worker.')
            service._begin_hardware()
            self.state.update(phase='executing',kind='stage_b',profile_id=adapter.key,command='open_arm',
                              verification=None,physically_confirmed=False,logical_complete=False,error=None,history=[])
        marked = False
        def mark():
            nonlocal marked
            if not marked:
                self._mark(adapter.key,'open_arm')
                marked = True
        worker = None
        try:
            worker = ArmDeployment(AlpacaEndpoint(record['ip'],record['port']),stop=observing.stop,
                                   connection_context=(service, record), owned=lambda: not service._stopped and service._live.owns(record),
                                   progress=lambda status: observing.publish(status=status))
            result, pose = worker.open(mark)
            if marked:
                self._clear()
            with service.lock:
                self.state.update(phase='complete',after=pose,
                                  verification='arm_preparation_encoder_and_zero_rate' if result=='open' else 'arm_stopped_encoder_readback')
            return result, pose
        except Exception as error:
            with service.lock:
                self.state.update(phase='uncertain' if marked else 'preflight_failed',error=str(error))
            raise
        finally:
            with service.lock:
                if worker:
                    self.state['history']=worker.rows
                service._end_hardware()

    def can_stow_after_pointing_hold(self, adapter):
        with self.service.lock:
            return (self.state['phase'] == 'uncertain' and self.state.get('kind') == 'pointing'
                    and self.state.get('profile_id') == adapter.key
                    and self.service._live.owns(adapter.record)
                    and self.service._session.owned(adapter.record) in
                        ([('telescope', 0)], [('telescope', 0), ('camera', 0)])
                    and not (self.abort_thread and self.abort_thread.is_alive()))

    def can_check_stop(self, adapter):
        return (self.state['phase'] == 'uncertain' and self.state['profile_id'] == adapter.key
                and self.state['command'] in ('open_arm', 'manual_axis')
                and self.service._session.owned(adapter.record) == [('telescope', 0)]
                and self.service._live.owns(adapter.record))

    def check_stop(self, adapter):
        from threading import current_thread
        from .survey import AxisPulse

        service = self.service
        observing = service.immediate_observing
        with service.lock:
            if (observing.adapter is not adapter or observing.worker is not current_thread()
                    or not self.can_check_stop(adapter)):
                raise PermissionError('Only the controlling observatory can check this movement.')
            service._begin_hardware()
        endpoint = AlpacaEndpoint(adapter.record['ip'], adapter.record['port'])
        owned = lambda: self.can_check_stop(adapter) and not service._stopped
        try:
            # A local lease can outlive a telescope reboot. Never use it as
            # evidence that either the mount or its controller is still open.
            link = AxisPulse(endpoint, factory=self.factory, connection_context=(service, adapter.record))
            detached = link.get('telescope', 0, 'connected') is False
            if not detached:
                return self._check_owned_stop(observing, endpoint, owned)
        except (OSError, RuntimeError, ValueError) as error:
            raise
        finally:
            with service.lock:
                service._end_hardware()
        pose = self.reconcile_released(adapter.record, cancelled=observing.stop.is_set)
        adapter._action('session_reconcile')
        return pose

    def _check_owned_stop(self, observing, endpoint, owned):
        from .arm_deployment import ArmDeployment
        from .axis_steering import AxisSteering, SteeringIntent
        from .mount_recovery import verify_manual_driver

        arm = self.state['command'] == 'open_arm'
        if arm:
            worker = ArmDeployment(endpoint, stop=observing.stop, owned=owned, progress=lambda _: None,
                                   connection_context=(self.service, observing.adapter.record))
            verify_manual_driver(worker, verify_identity=True)
            pose = worker.settled(None)
        else:
            record = observing.adapter.record
            worker = AxisSteering(endpoint, stop=observing.stop, intent=SteeringIntent(''),
                                  connection_context=(self.service, record), owned=owned, position=lambda _: None,
                                  keep_idle_camera=self.service._equipment.owner('camera',0).owns(record))
            verify_manual_driver(worker, verify_identity=True)
            pose = worker.settle()
        with self.service.lock:
            if not owned():
                raise PermissionError('Telescope control changed hands during the check.')
            self._clear()
            self.state.update(phase='reconciled', error=None, after=pose,
                              verification='two_stationary_encoder_readbacks')
        return pose

    def steer(self, adapter, intent, *, keep_idle_camera=False, keep_idle_wide=False):
        from threading import current_thread
        from .axis_steering import AxisSteering

        service = self.service
        observing = service.immediate_observing
        record = adapter.record
        expected = [('telescope', 0), ('camera', 0)] if keep_idle_camera else [('telescope', 0)]
        if keep_idle_wide:
            expected.append(('camera',1))
        with service.lock:
            if (observing.adapter is not adapter or observing.worker is not current_thread()
                    or observing.state['phase'] != 'nudging' or self.unsafe() or service._session.safety
                    or record['model_key'] != 's30-pro'
                    or service._session.owned(record) != expected):
                raise PermissionError('Steering requires the owning idle Observe worker.')
            service._begin_hardware()
            self.state.update(phase='executing', kind='stage_b', profile_id=adapter.key,
                              command='manual_axis', error=None, history=[],
                              after=None, verification=None, api_accepted=False, logical_complete=False,
                              physically_confirmed=False)
        marked = False

        def mark():
            nonlocal marked
            if not service._live.owns(record):
                raise PermissionError('Telescope control changed hands.')
            if any(not service._equipment.owner('camera',number).owns(record)
                   for kind,number in expected if kind == 'camera'):
                raise PermissionError('Camera control changed hands before steering.')
            self._mark(adapter.key, 'manual_axis')
            marked = True

        def owned():
            return not service._stopped and service._live.owns(record)

        def position(pose):
            if callback := getattr(intent, 'position', None):
                callback(pose)
            observing.publish(steering_position={key: pose[key] for key in ('altitude', 'azimuth')},
                              status='Steering mount')

        def readback(kind, number, member, value, stamp, fixture):
            if type(fixture) is not bool or not service.lock.acquire(blocking=False):
                return
            try:
                service._inspector.record_readback(record,kind,number,member,value,stamp,
                    'synthetic_fixture' if fixture else 'native_http_observation')
            finally:
                service.lock.release()

        worker = AxisSteering(AlpacaEndpoint(record['ip'], record['port']), stop=observing.stop,
                              connection_context=(service, record), intent=intent, owned=owned, position=position,
                              keep_idle_camera=keep_idle_camera, keep_idle_wide=keep_idle_wide, readback=readback)
        try:
            pose = None
            pose = worker.run(mark)
            if marked:
                self._clear()
            evidence = 'two_stationary_encoder_readbacks' if marked else None
            with service.lock:
                self.state.update(phase='complete', after=pose, verification=evidence)
        except Exception as error:
            with service.lock:
                self.state.update(phase='uncertain' if marked else 'preflight_failed', error=str(error))
            raise
        finally:
            with service.lock:
                self.state['history'] = worker.rows
                service._end_hardware()
        return pose

    def nudge(self, adapter, axis, degrees):
        from threading import current_thread
        from .survey import AxisPulse
        service = self.service
        observing = service.immediate_observing
        record = adapter.record
        with service.lock:
            if (observing.adapter is not adapter or observing.worker is not current_thread()
                    or observing.state['phase'] != 'nudging' or self.unsafe() or service._session.safety
                    or service._session.owned(record) != [('telescope', 0)]):
                raise PermissionError('Directional movement requires the owning idle Observe worker.')
            service._begin_hardware()
            self.state.update(phase='executing', kind='stage_b', profile_id=adapter.key,
                              command='manual_axis', error=None, history=[])
        marked = False
        def progress(phase):
            nonlocal marked
            if phase == 'moving':
                if not service._live.owns(record):
                    raise PermissionError('Mount ownership changed.')
                if not marked:
                    self._mark(adapter.key, 'manual_axis')
                    marked = True
                    observing.publish(status='Moving mount')
            else:
                observing.publish(status='Stopping · verifying mount position')
        try:
            pulse = AxisPulse(AlpacaEndpoint(record['ip'], record['port']), factory=MotionTransport,
                              stop=observing.stop, progress=progress, connection_context=(service, record))
            result = pulse.run_step(axis, degrees)
            uncertain = result['outcome'] == 'uncertain'
            if marked and not uncertain:
                self._clear()
            with service.lock:
                self.state.update(phase='uncertain' if uncertain else 'complete',
                                  error=result.get('error'), after=result.get('after'), history=pulse.rows)
            return result
        except Exception as error:
            with service.lock:
                self.state.update(phase='uncertain' if marked else 'preflight_failed', error=str(error))
            raise
        finally:
            with service.lock:
                service._end_hardware()

    def action(self, value, *, field_stow=None, field_recovery=None):
        action = value.get('action')
        if action.startswith('motion_pointing_'):return self._pointing_action(value)
        fields = {'motion_prepare':{'action','id','command'},'motion_execute':{'action','id','confirmation'},
                  'motion_confirm':{'action','id','observation'},'motion_cancel':{'action','id'},
                  'motion_reconcile':{'action','id','observation','confirmed'}}
        if action not in fields or set(value)!=fields[action]:raise ValueError('Exact experimental motion action required')
        with self.service.lock:
            s = self.state
            if field_stow is not None:
                from threading import current_thread
                observing = getattr(self.service,'immediate_observing',None)
                if (not observing or observing.adapter is not field_stow or current_thread() is not observing.worker
                        or observing.state.get('phase') != 'stowing' or observing.state.get('source') != 'alpaca'
                        or value['id'] != field_stow.key or self.service._record(value['id'])['model_key'] != 's30-pro'
                        or action not in ('motion_prepare','motion_execute')
                        or value.get('command',s.get('command')) != 'park'):
                    raise PermissionError('Independent stow requires its owning Observe worker and a Park operation.')
            if field_recovery is not None:
                from threading import current_thread
                observing = getattr(self.service, 'immediate_observing', None)
                if (not observing or observing.adapter is not field_recovery or current_thread() is not observing.worker
                        or not (observing.stop.is_set() or observing.state.get('phase') in
                                ('preparing', 'focusing', 'imaging', 'stowing', 'stopping', 'finalizing'))
                        or not self.service._live.owns(self.service._record(value['id']))
                        or self.service._session.safety
                        or value['id'] != field_recovery.key or action != 'motion_reconcile'
                        or s.get('kind') != 'pointing' or value.get('observation') != 'encoder_stationary'):
                    raise PermissionError('Independent Stop recovery requires its owning Observe worker.')
            if field_stow is None and not self.service.experimental_motion and action != 'motion_reconcile':raise PermissionError('Experimental motion is disabled')
            if self.stopped or self.service._stopped or self.service._resetting:raise RuntimeError('Service unavailable')
            if self.abort_thread and self.abort_thread.is_alive():raise RuntimeError('Wait for the pending abort receipt before another motion action')
            record = deepcopy(self.service._record(value['id']))
            if record['source']!='alpaca':raise PermissionError('Native Alpaca profile required')
            if action == 'motion_reconcile':
                encoder_only = ((field_recovery is not None or getattr(self.service, 'indoor_pointing_proof', False))
                                and value.get('observation') == 'encoder_stationary')
                if (value['confirmed'] is not True or (not encoder_only and value['observation'] not in ('arm_stowed_stationary','arm_deployed_stationary'))
                        or record.get('model_key')!='s30-pro' or s['phase'] not in ('uncertain','awaiting_observer')
                        or self.service._session.busy() or self.service._live.busy() or self.service._equipment.busy()
                        or s.get('job') and s['job']['state']=='running'):
                    raise PermissionError('A current stationary-arm observation and unresolved S30 Pro motion record are required')
                fd=directory_fd(self.service.directory)
                try:
                    saved, info = self._read_marker(fd)
                finally:os.close(fd)
                if (type(saved) is not dict or saved!={'schema_version':1,'profile_id':record['id'],'command':saved.get('command')}
                        or type(saved['schema_version']) is not int or saved['command'] not in ('park','unpark','open_arm','manual_axis','target_goto','tracking_on','tracking_off')):
                    raise PermissionError('Motion record differs; no reconciliation requests sent')
                owners = self.service._session.owned(record) if field_recovery is not None else []
                if field_recovery is not None and owners not in (
                        [('telescope', 0)], [('telescope', 0), ('camera', 0)]):
                    raise PermissionError('Stationary recovery requires the original mount and any idle camera owner.')
                leases = [(owner, owner._leases[record['id']]) for owner in
                          (self.service._live, self.service._equipment.owner('camera', 0))
                          if (owner.kind, owner.number) in owners]
                self.service._begin_hardware()
                s.update(phase='reconciling',profile_id=record['id'],command=saved['command'],error=None,
                         kind='pointing' if saved['command'] in ('target_goto','tracking_on','tracking_off') else 'stage_b',
                         api_accepted=False,logical_complete=False,physically_confirmed=False,
                         reconciliation_observation=value.get('observation'),encoder_recovery=encoder_only,history=[],
                         before=None,after=None,verification=None,
                         job=dict(state='running',action=action,requests=0,started_at=utc()))
                self.prepared_at=None;self.cancel=Event()
                self.thread=Thread(target=self._run,args=(record,action),kwargs=dict(
                    recovery_leases=leases, motion_record=(saved, self.marker_identity(info))),daemon=True)
                try:self.thread.start()
                except Exception:
                    self.service._end_hardware();s.update(phase='uncertain',error='worker_unavailable');s['job']['state']='complete'
                    raise RuntimeError('Could not start reconciliation; marker preserved') from None
                return self.service.snapshot()
            if action=='motion_cancel':
                if s['profile_id']!=value['id']:raise PermissionError('Motion profile differs')
                if s['phase']=='prepared':s.update(phase='idle',error=None);self.prepared_at=None
                else:self.cancel.set();s.update(phase='uncertain',error='operator_stop_no_motor_abort_sent')
                return self.service.snapshot()
            if action=='motion_confirm':
                if (s['profile_id']!=value['id'] or s['phase']!='awaiting_observer' or not s['logical_complete']
                        or value['observation']!=('arm_stowed' if s['command']=='park' else 'arm_deployed')):
                    raise PermissionError('Matching completed readback and physical observation required')
                self._clear();s.update(phase='complete',physically_confirmed=True,observed_at=utc())
                return self.service.snapshot()
            if self.service._live.busy() or self.service._equipment.unsafe() or (s.get('job') and s['job']['state']=='running'):
                raise PermissionError('Finish other hardware operations and disconnect equipment first')
            link = self.service._live.links.get(record['id'],{})
            if not self.service._live.owns(record) or link.get('phase')!='connected':
                raise PermissionError('A verified locally owned Telescope 0 connection is required')
            if not self.service._live.view(record['id'])['telemetry']['verified_profile']:
                raise PermissionError('Explicitly reverify management first')
            if action=='motion_prepare':
                if value['command'] not in ('park','unpark') or self.unsafe():
                    raise PermissionError('Resolve existing motion state; only Park/Unpark preparation supported')
                s.update(phase='preparing',profile_id=record['id'],command=value['command'],error=None,
                         kind='stage_b', field_stow=field_stow is not None,
                         api_accepted=False,logical_complete=False,physically_confirmed=False,history=[])
            elif (s['phase']!='prepared' or s['profile_id']!=record['id'] or self.prepared_at is None
                    or time.monotonic()-self.prepared_at>60
                    or value['confirmation']!='ARM '+s['command'].upper()):
                raise PermissionError('Fresh preparation and exact supervised ARM confirmation required')
            try:self.service._begin_hardware()
            except Exception:
                s.update(phase='preflight_failed',error='hardware_operation_busy')
                raise
            s.update(job=dict(state='running',action=action,requests=0,started_at=utc()),phase='preparing' if action=='motion_prepare' else 'executing',
                     before=None,after=None,verification=None)
            self.cancel=Event()
            self.thread=Thread(target=self._run,args=(record,action),kwargs=dict(
                park_pose=field_stow.park_pose if field_stow is not None else None,
                mount_lease=self.service._live._leases.get(record['id'])),daemon=True)
            try:self.thread.start()
            except Exception:
                self.service._end_hardware();s.update(phase='preflight_failed',error='worker_unavailable')
                s['job']['state']='complete'
                raise RuntimeError('Could not start motion worker; no command sent') from None
        return self.service.snapshot()

    def _run(self, record, action, *, recovery_leases=(), motion_record=None, park_pose=None, mount_lease=None):
        with self.service.lock:s=deepcopy(self.state)
        extended_park=action=='motion_execute' and s['command']=='park'
        # A real S30 Pro fold takes about 22 s. Keep the established 45 s
        # post-ACK observation schedule; four one-second reads cannot qualify it.
        deadline=time.monotonic()+(75 if extended_park else 45)
        transport=None;count=0;mutated=False
        park_sample = None
        endpoint=AlpacaEndpoint(record['ip'],record['port'])
        def query(member, *, command=False, device=('telescope', 0), reader=None, wire_budget=None):
            nonlocal count,mutated
            if self.cancel.is_set():raise AlpacaError('operator_stop_no_motor_abort_sent')
            if count>=((36 if s.get('encoder_recovery') else 22) if action=='motion_reconcile' else 61 if extended_park else 15) or time.monotonic()>=deadline:raise AlpacaError('operation_deadline')
            count+=1;number=None;transaction=count
            active_transport = transport if reader is None else reader
            try:
                timeout=min(5,deadline-time.monotonic())
                if command:
                    args = (endpoint, member, transaction, timeout)
                    def send():
                        if transport.fixture_only:
                            park_admission(lambda: None)
                            return transport.stage_b_command(*args)
                        return transport.stage_b_command(*args, before_send=park_admission, cancel=self.cancel,
                            write_guard=motion_authority, before_connect=park_dispatch if park_pose is not None else None)

                    data = command_ack((self.service, record), *device, send, transaction)
                else:
                    base = f'/api/v1/{device[0]}/{device[1]}/'
                    path = base+member+'?'+urlencode({'ClientID':4261,'ClientTransactionID':transaction})
                    def read():
                        body = (active_transport.get(endpoint, path, timeout) if wire_budget is None else
                                active_transport.guarded_get(endpoint,path,min(timeout,wire_budget()),self.cancel))
                        return _envelope(body,transaction)
                    data = read_interface_envelope((self.service, record), *device, member, active_transport, read)
                if active_transport.closed is not True:raise AlpacaError('cleanup_failed')
                number=data['ErrorNumber']
                if number:raise AlpacaError('alpaca_error')
                kind = device[0]
                result=None if command else _property(data['Value'],(COMMON|PROPERTIES[kind])[member])
                s['source']='synthetic_fixture' if transport.fixture_only else 'native_http_observation'
                return result
            finally:
                s['history'].append(dict(method='PUT' if command else 'GET',member=member,
                                         camera=device[1] if device[0]=='camera' else None, device=device,
                                         at=utc(),error_number=number))
                s['job']['requests']=count

        def read_pose():
            return {member:query(member) for member in ('altitude', 'azimuth', *STATIONARY_FLAGS)}

        def park_dispatch(wire_budget):
            nonlocal park_sample
            reader = self.factory()

            def fresh(member, device=('telescope', 0)):
                return query(member, device=device, reader=reader, wire_budget=wire_budget)

            if fresh('connected') is not True or any(fresh('connected', d) for d in S30_AUX_INTERFACES):
                raise AlpacaError('park_requires_owned_mount_and_auxiliary_interfaces_released')
            park_sample = DispatchPose.read(fresh)
            if not stationary_span(*park_pose, park_sample.values):
                raise AlpacaError('stationary_pose_changed_before_park')

        def motion_deadline():
            if self.cancel.is_set() or self.service._session.safety:
                raise AlpacaError('operator_stop_no_motor_abort_sent')
            if not self.service._live.keeps_lease(record, mount_lease):
                raise AlpacaError('owner_lease_expired_or_context_lost')
            if park_sample is not None:
                if time.monotonic() >= park_sample.expires_at:
                    raise AlpacaError('stationary_pose_expired_before_park')
                return min(deadline, mount_lease['expires_at'], park_sample.expires_at)
            return min(deadline, mount_lease['expires_at'])

        @contextmanager
        def motion_authority():
            with self.service.lock:
                motion_deadline()
                yield motion_deadline

        def park_admission(wire_budget):
            nonlocal mutated
            motion_deadline()
            self._mark(record['id'], s['command'])
            try:
                motion_deadline()
                wire_budget()
            except (TimeoutError, AlpacaError):
                self._clear()
                raise
            mutated = True

        def check_recovery_connections():
            expected = {(owner.kind, owner.number) for owner, _ in recovery_leases}
            for device in S30_AUX_INTERFACES:
                connected = device in expected
                if query('connected', device=device) is not connected:
                    raise AlpacaError('stationary_recovery_connection_changed')
                if connected and query('camerastate', device=device) != 0:
                    raise AlpacaError('stationary_recovery_camera_not_idle')
        try:
            transport=self.factory()
            if action=='motion_reconcile':
                interface = query('interfaceversion')
                if not s30_alpaca_v3(query('driverversion'), interface):raise AlpacaError('unqualified_reconciliation_driver')
                if query('connected') is not True:raise AlpacaError('connection_lost')
                if query('tracking') is not False or query('slewing') is not False:raise AlpacaError('activity_during_reconciliation')
                home=query('athome');parked=query('atpark')
                encoder_only = s.get('encoder_recovery') is True
                if encoder_only:
                    check_recovery_connections()
                    first = read_pose()
                    valid = (-90 <= first['altitude'] <= -89) if home else (0 <= first['altitude'] <= 80 and not parked)
                    if s['command']=='park' and (not home or not parked):
                        raise AlpacaError('closed_arm_after_park_not_verified')
                    if (not valid or first['alignmentmode'] != 0 or first['tracking'] or first['slewing']
                            or first['athome'] is not home or first['atpark'] is not parked or self.cancel.wait(.7)):
                        raise AlpacaError('stationary_encoder_evidence_unverified')
                    check_recovery_connections()
                    settled = read_pose()
                    if not same_stationary_pose(first, settled) or query('connected') is not True:
                        raise AlpacaError('stationary_encoder_evidence_unverified')
                elif s['command'] in ('target_goto','tracking_on','tracking_off','guide_pulse'):
                    if query('alignmentmode') != 0:
                        raise AlpacaError('stationary_recovery_requires_altaz')
                    first = read_pose()
                    stowed = s['reconciliation_observation'] == 'arm_stowed_stationary'
                    if (home is not stowed or first['athome'] is not home or first['atpark'] is not parked
                            or first['tracking'] or first['slewing'] or first['alignmentmode'] != 0
                            or not ((-90 <= first['altitude'] <= -89) if stowed else (0 <= first['altitude'] <= 80))):
                        raise AlpacaError('physical_observation_and_home_readback_differ')
                    if self.cancel.wait(.35) or not same_stationary_pose(first, read_pose()):
                        raise AlpacaError('stationary_encoder_evidence_unverified')
                elif home is not (s['reconciliation_observation']=='arm_stowed_stationary'):
                    raise AlpacaError('physical_observation_and_home_readback_differ')
                if self.cancel.is_set():raise AlpacaError('operator_stop_no_motor_abort_sent')
                with self.service.lock:
                    if recovery_leases and (self.service._session.safety or
                            any(not owner.owns(record) or owner._leases.get(record['id']) is not lease
                                for owner, lease in recovery_leases)):
                        raise AlpacaError('owner_lease_expired_or_context_lost')
                    self._clear(expected=motion_record)
                s.update(phase='reconciled',error=None,reconciled_at=utc(),reconciliation=dict(
                    observation=s['reconciliation_observation'],source='two_stationary_encoder_reads' if encoder_only else 'operator_and_fresh_gets',at_home=home,at_park=parked,
                    prior_command_physically_qualified=False,ownership_adopted=False))
                if encoder_only:
                    s['after'] = settled
                    s['stationary_samples'] = (first, settled)
            elif action=='motion_prepare':
                version=query('interfaceversion')
                if version!=3:raise AlpacaError('only_qualified_interface_version_3')
                if query('connected') is not True:raise AlpacaError('connection_lost')
                caps={member:query(member) for member in ('canpark','canunpark')}
                atpark=query('atpark');slewing=query('slewing');tracking=query('tracking')
                if not caps['can'+s['command']]:raise AlpacaError('capability_not_supported')
                if slewing or tracking:raise AlpacaError('unexpected_motion_or_tracking')
                if park_pose is not None and park_pose[-1]['atpark'] is not atpark:
                    raise AlpacaError('park_readback_changed_during_preparation')
                s.update(phase='prepared',baseline_atpark=atpark,capabilities=caps,prepared_at=utc())
                self.prepared_at=time.monotonic()
            else:
                # Five fresh GETs precede the one permitted command. AtPark is diagnostic only.
                if query('connected') is not True:raise AlpacaError('connection_lost')
                if query('can'+s['command']) is not True:raise AlpacaError('capability_not_supported')
                if query('slewing') is not False:raise AlpacaError('unexpected_motion')
                if query('tracking') is not False:raise AlpacaError('unexpected_tracking')
                s['command_baseline_atpark']=query('atpark')
                if s.get('field_stow'):
                    if any(query('connected', device=device) for device in S30_AUX_INTERFACES):
                        raise AlpacaError('park_requires_auxiliary_interfaces_released')
                    final_pose = {member:query(member) for member in
                                  ('altitude', 'azimuth', 'athome', 'alignmentmode', 'slewing', 'tracking')}
                    final_pose['atpark'] = s['command_baseline_atpark']
                    if park_pose is None or not stationary_span(*park_pose, final_pose):
                        raise AlpacaError('stationary_pose_changed_before_park')
                    park_pose.append(final_pose)
                if not self.service._live.owns(record):raise AlpacaError('owner_lease_expired_or_context_lost')
                if deadline-time.monotonic()<(50 if extended_park else 20):raise AlpacaError('insufficient_observation_budget')
                try:
                    query(s['command'], command=True)
                except (TimeoutError, ConnectionError, AlpacaError) as error:
                    missing_reply = (isinstance(error, (TimeoutError, ConnectionError))
                                     or str(error) in ('invalid_ack', 'truncated_response'))
                    transmitted = mutated and (transport.fixture_only or transport.progress.transmitted)
                    if not (extended_park and transmitted and transport.closed is True and missing_reply):
                        raise
                    # Reconcile a possible effect using the same readbacks as an
                    # acknowledged Park. Never send a second Park to get a reply.
                    s['acknowledgement_missing'] = True
                else:
                    s['api_accepted'] = True
                expected=s['command']=='park'
                acknowledged=time.monotonic()
                offsets=(2,6,10,14,18,22,26,30,34,38,42,44) if extended_park else (1,2,3,4)
                if extended_park:deadline=min(deadline,acknowledged+45)
                for offset in offsets:
                    delay=max(0,acknowledged+offset-time.monotonic()) if extended_park else 1
                    if self.cancel.wait(delay):raise AlpacaError('operator_stop_no_motor_abort_sent')
                    slewing=query('slewing');parked=query('atpark')
                    if not slewing and parked is expected:
                        s['logical_complete']=True;break
                # Unpark can change tracking in some drivers. Observe; never silently compensate.
                if query('tracking') is not False:raise AlpacaError('unexpected_tracking')
                if not s['logical_complete']:raise AlpacaError('motion_completion_unverified')
                s.update(phase='awaiting_observer',error=None,after=dict(tracking=False,slewing=slewing,atpark=parked))
        except Exception as error:
            reason=str(error) if isinstance(error,AlpacaError) else 'timeout' if isinstance(error,TimeoutError) else 'transport_error'
            s.update(phase='uncertain' if mutated or self._marker_may_exist() else 'preflight_failed',error=reason)
        finally:
            with self.service.lock:
                if self.cancel.is_set():s.update(phase='uncertain',error='operator_stop_no_motor_abort_sent')
                self.service._end_hardware()
                s['job'].update(state='complete',finished_at=utc(),requests=count)
                self.state=s

    def _pointing_action(self,value,*,observing=False,equatorial=False,independent_observe=False,correction=None,owner=None,recovery=None,intended=None):
        from uuid import uuid4
        action=value['action'];service=self.service
        common={'action','id','supervised','no_other_controller','clearance_confirmed','outdoor_setup_confirmed'}
        independent = True
        indoor = not observing and independent and getattr(service,'indoor_pointing_proof',False)
        setup = 'indoor_setup_confirmed' if indoor else 'outdoor_setup_confirmed'
        common.remove('outdoor_setup_confirmed')
        common.add(setup)
        fields={'motion_pointing_prepare':common|{'target_id'},
                'motion_pointing_tracking':common|{'enabled','confirmation'},
                'motion_pointing_execute':common|{'target_id','review_id','confirmation'},
                'motion_pointing_dither':common|{'target_id','direction'},
                'motion_pointing_stop':{'action','id'},
                'motion_pointing_confirm':{'action','id','operation_id','observation'}}
        if action not in fields or set(value)!=fields[action]:raise ValueError('Exact attended pointing fields required')
        if correction is not None and recovery is None:
            raise PermissionError('Sky correction requires a bound pointing exposure.')
        if recovery is not None:
            from threading import current_thread
            observe = getattr(service, 'immediate_observing', None)
            if (not independent_observe or not observing or equatorial or owner is None
                    or action not in ('motion_pointing_prepare', 'motion_pointing_execute')
                    or observe is None or observe.adapter is not owner or current_thread() is not observe.worker
                    or owner.optical_recovery is not recovery or value['id'] != owner.key
                    or value['target_id'] != recovery['target']['id']):
                raise PermissionError('Optical recovery requires the owning Observe attempt.')
        with service.lock:
            if equatorial and not observing:raise PermissionError('EQ pointing requires the verified Observe alignment workflow')
            if not observing and (not getattr(service,'supervised_pointing',False) or not service.experimental_motion):
                raise PermissionError('Attended pointing qualification is disabled')
            record=deepcopy(service._record(value['id']))
            if record['source']!='alpaca' or record.get('model_key')!='s30-pro':raise PermissionError('Verified S30 Pro profile required')
            if service._stopped or service._resetting or self.stopped:raise RuntimeError('Service unavailable')
            if action=='motion_pointing_confirm':
                if (self.state['profile_id']!=record['id'] or self.state.get('operation_id')!=value['operation_id']
                        or self.state['phase']!='awaiting_pointing_confirmation' or (self.state.get('job') or {}).get('state')=='running'
                        or value['observation']!='stationary_expected_position_no_warning'):
                    raise PermissionError('Matching reported completion and current Human observation required')
                self._clear();self.state.update(phase='complete',physically_confirmed=True,observed_at=utc())
                for receipt in self.pointing_receipts:
                    if receipt.get('operation_id')==value['operation_id'] and receipt.get('action') == 'motion_pointing_execute':
                        receipt.update(physically_confirmed=True,observed_at=self.state['observed_at'])
                return service.snapshot()
            if action=='motion_pointing_stop':
                phases=('executing','observing_target','awaiting_pointing_confirmation','uncertain')
                if (self.state.get('profile_id')!=record['id'] or self.state.get('command') != 'target_goto'
                        or self.state['phase'] not in phases or self.abort_receipt is not None):
                    raise PermissionError('One abort for this pending or uncertain GoTo only')
                if not service._live.owns(record):raise PermissionError('Mount ownership is unresolved; no abort sent')
                self.abort_receipt=dict(state='requested',at=utc(),acknowledged=False,operation_id=self.state.get('operation_id'))
                self.state.update(phase='uncertain',error='operator_abort_completion_unverified')
                self.cancel.set()
                self.abort_thread=Thread(target=self._pointing_abort,args=(record,),daemon=True)
                try:self.abort_thread.start()
                except Exception:
                    self.abort_receipt.update(state='uncertain',error='abort_worker_unavailable');raise RuntimeError('Abort could not start; use the attended recovery procedure') from None
                return service.snapshot()
            if any(value[k] is not True for k in ('supervised','no_other_controller','clearance_confirmed',setup)):
                raise PermissionError('Current verified setup, clearance and no-other-controller confirmation required')
            stop_tracking = independent and action == 'motion_pointing_tracking' and value['enabled'] is False
            # An uncertain camera capture must not prevent this owner from
            # stopping tracking once the worker confirms both cameras are idle.
            camera_safety_blocks = service._session.safety and not stop_tracking
            if (service._session.busy() or service._live.busy() or service._equipment.busy() or service._equipment.conflict(record['id']) or
                    service.retired_operation_pending() or camera_safety_blocks or
                    service._hardware_lease is not None or (self.state.get('job') or {}).get('state')=='running'):
                raise PermissionError('Finish or reconcile the active equipment operation first')
            if not service._live.owns(record):raise PermissionError('A current backend-owned mount connection is required')
            recovering_off=(action=='motion_pointing_tracking' and value.get('enabled') is False and self.state.get('profile_id')==record['id'] and self.state.get('kind')=='pointing' and (self.state['phase']=='uncertain' or independent and self.state['phase']=='awaiting_pointing_confirmation') and not (self.abort_thread and self.abort_thread.is_alive()))
            if self.unsafe() and not recovering_off:raise PermissionError('Resolve previous motion before another pointing command')
            if action=='motion_pointing_tracking':
                enabled=value['enabled']
                if type(enabled) is not bool or value['confirmation']!=('TRACKING ON' if enabled else 'TRACKING OFF'):
                    raise PermissionError('Exact tracking confirmation required')
                key='on' if enabled else 'off'
                if key in self.tracking_used and not observing:raise PermissionError('This tracking allowance is consumed; no retry')
                if enabled and (not self.pointing_preparation or self.pointing_preparation['profile_id']!=record['id'] or time.monotonic()-self.pointing_preparation['created_mono']>=60):raise PermissionError('Review this outdoor catalogue target first')
                command='tracking_'+key
            elif action=='motion_pointing_prepare':
                if self.pointing_used and not observing:raise PermissionError('This backend GoTo allowance is consumed')
                command='target_goto';self.pointing_preparation=None
            elif action == 'motion_pointing_dither':
                if (not independent_observe or not observing or equatorial
                        or type(value['direction']) is not int or value['direction'] not in range(4)):
                    raise PermissionError('Dither requires a verified independent Alt/Az observation.')
                command = 'guide_pulse'
            else:
                prepared=self.pointing_preparation
                expected_confirmation = 'ONE SUPERVISED GOTO'
                if indoor and action=='motion_pointing_execute' and value['confirmation']=='ONE DIRECT INDOOR GOTO':
                    expected_confirmation = 'ONE DIRECT INDOOR GOTO'
                if (self.pointing_used and not observing or not prepared or prepared['profile_id']!=record['id'] or
                        prepared.get('equatorial',False) is not equatorial or prepared.get('correction') != correction or prepared.get('recovery_id') != (recovery or {}).get('id') or
                        value['target_id']!=prepared['target_id'] or value['review_id']!=prepared['id'] or
                        time.monotonic()-prepared['created_mono']>=60 or value['confirmation']!=expected_confirmation):
                    raise PermissionError('Fresh matching target review and exact one-GoTo confirmation required')
                command='target_goto'
            service._begin_hardware();service._session.paused=True;service._session.automatic=False
            self.cancel=Event();self.abort_receipt=None
            previous=deepcopy(self.state.get('previous_pointing_receipt') or self.state) if recovering_off else None
            stop_pending = recovering_off and self.state.get('tracking_stop_dispatched', False)
            self.state.update(phase='preparing',profile_id=record['id'],command=command,kind='pointing',previous_pointing_receipt=previous,
                operation_id=uuid4().hex,error=None,api_accepted=False,logical_complete=False,physically_confirmed=False,
                equatorial=equatorial,history=[],retained_pointing_marker=recovering_off,before=None,after=None,
                verification=None,optical_sync=None,command_coordinates=None,reported_separation_degrees=None,
                tracking_stop_dispatched=stop_pending,job=dict(state='running',action=action,requests=0,started_at=utc()))
            self.thread=Thread(target=self._run_pointing,args=(record,deepcopy(value)),kwargs={'observing':observing,'independent_observe':independent_observe,'correction':correction,'owner':owner,'recovery':recovery,'intended':deepcopy(intended)},daemon=True)
            try:self.thread.start()
            except Exception:
                service._end_hardware();self.state.update(phase='preflight_failed',error='worker_unavailable');self.state['job']['state']='complete'
                raise RuntimeError('No pointing worker started') from None
        return service.snapshot()

    def _invalidate_pointing(self,record,members):
        # Keep the previous sample as history, never as current evidence after
        # a dispatched command may have changed it.
        with self.service.lock:
            groups=self.service._inspector.snapshots.get(record['id'],{}).get('groups',[])
            mount=next((g for g in groups if (g['device_type'],g['number'])==('telescope',0)),None)
            if mount:
                for member in members:
                    if member in mount['properties']:mount['properties'][member]['outcome']='command_outcome_unverified'

    def _pointing_abort(self,record):
        raw=None
        try:
            raw=self.factory()
            if type(getattr(raw,'fixture_only',None)) is not bool:raise AlpacaError('abort_source_unverified')
            self._invalidate_pointing(record,('slewing','tracking','rightascension','declination','altitude','azimuth'))
            with self.pointing_dispatch:
                data = command_ack((self.service, record), 'telescope', 0, lambda:
                    raw.pointing_command(AlpacaEndpoint(record['ip'],record['port']),'abortslew',{},200,3), 200)
            if raw.closed is not True or data['ErrorNumber']:raise AlpacaError('abort_acknowledgement_failed')
            with self.service.lock:self.abort_receipt.update(state='acknowledged',acknowledged=True,received_at=utc())
        except Exception:
            with self.service.lock:self.abort_receipt.update(state='uncertain',error='abort_outcome_unverified')
        finally:
            with self.service.lock:
                self.pointing_receipts=(self.pointing_receipts+[dict(action='motion_pointing_stop',command='abortslew',**deepcopy(self.abort_receipt))])[-8:]
        # An acknowledgement does not prove stopped motion; the original guard
        # remains until explicit stationary readback / Human reconciliation.

    def _run_pointing(self,record,value,*,observing=False,independent_observe=False,correction=None,owner=None,recovery=None,intended=None):
        from datetime import datetime,timezone
        from .settings import SettingsStore
        from .evidence_revision import EvidenceRevision
        from .pointing_parameters import outdoor_geometry, safe_catalogue_geometry
        from .optical_recovery import observe_tracking, target_direction
        action=value['action'];service=self.service;raw=None;mutated=False;count=0;rows=[]
        marked_here = False
        independent = True
        indoor = not observing and independent and getattr(service,'indoor_pointing_proof',False)
        direct = action=='motion_pointing_execute' and (independent_observe or indoor and value['confirmation']=='ONE DIRECT INDOOR GOTO')
        dithering = action == 'motion_pointing_dither'
        # The exposure owns this history, including observations made by the
        # separate prepare worker. A local copy would drop those constraints.
        trajectory = recovery.get('tracking_samples') if recovery else None
        stationary_reslew = recovery is not None and recovery.get('stationary_sync') is True
        sync_recovery = recovery is not None and correction is None and not stationary_reslew
        stopping_tracking = action == 'motion_pointing_tracking' and value['enabled'] is False
        deadline=time.monotonic()+(260 if action=='motion_pointing_initialize' else 150 if action=='motion_pointing_execute' else 45)
        endpoint=AlpacaEndpoint(record['ip'],record['port'])
        def publish(**changes):
            with service.lock:self.state.update(changes)
        def check_limits():
            if owner is not None and not stopping_tracking and owner.observing.stop.is_set():
                raise AlpacaError('operator_stop_completion_unverified')
            if self.cancel.is_set():raise AlpacaError('operator_stop_completion_unverified')
            if service._stopped or time.monotonic()>=deadline or count>=150:raise AlpacaError('pointing_deadline_or_request_limit')

        def check():
            check_limits()
            if not service._live.owns(record):raise AlpacaError('mount_ownership_lost')
            check_limits()

        window_closed = 'The physical visit is no longer authorized in its observing window.'

        def check_window():
            if owner is not None and not owner.check_pointing_window():
                raise AlpacaError(window_closed)

        def check_stationary_sync_pose(pose):
            if not stationary_span(*recovery['poses'], pose):
                raise AlpacaError('The settled encoder position changed after the post-Sync exposure. Reacquire the field.')
            recovery['poses'].append(pose)

        def dispatch(member, parameters, row, timeout, transaction):
            nonlocal mutated
            forward = member != 'tracking' or parameters['Tracking']
            visit = owner.pointing_visit if owner is not None and forward else None

            dispatch_sample = None
            mount = service._live
            lease = mount._leases.get(record['id'])
            admission = None
            site_revision = None

            def dispatch_pose(wire_time_left):
                nonlocal dispatch_sample
                from .optical_recovery import sync_reference_matches

                read_transport = self.factory()

                def fresh(name, kind='telescope', number=0):
                    return request(name, kind=kind, number=number, transport=read_transport,
                                   wire_timeout=wire_time_left())

                if (any(fresh('connected', *device) for device in S30_AUX_INTERFACES)
                        or fresh('connected') is not True or fresh('equatorialsystem') != 1):
                    raise AlpacaError('The equipment changed before optical movement. Reacquire the field.')
                dispatch_sample = DispatchPose.read(fresh)
                pose = dispatch_sample.values
                row['optical_dispatch_pose'] = pose
                if stationary_reslew:
                    check_stationary_sync_pose(pose)
                    if not sync_reference_matches(pose, sync['measured_geometry']):
                        raise AlpacaError('The stationary mount no longer matches the post-Sync optical field.')
                else:
                    observe_tracking(trajectory, dispatch_sample)

            def validate():
                check_limits()
                if not mount.keeps_lease(record, lease) or (forward and service._session.safety):
                    raise AlpacaError('mount_ownership_lost')
                expires = min(deadline, lease['expires_at'])
                if forward and owner is not None and owner.pointing_visit is not visit:
                    raise AlpacaError(window_closed)
                if site_revision is not None and not EvidenceRevision.admit(site_revision, lambda: True):
                    raise AlpacaError('The observing site changed before pointing dispatch.')
                if verify_pose:
                    if dispatch_sample is None or time.monotonic() >= dispatch_sample.expires_at:
                        raise AlpacaError('The dispatch pose expired. Reacquire the field.')
                    expires = min(expires, dispatch_sample.expires_at)
                if recovery is not None:
                    binding = (lease['epoch'], lease['marker'], lease['issued_at'])
                    owner.check_optical_recovery(recovery, targets[0], site, context=(site, binding))
                if admission is not None and not admission(lambda: None):
                    raise AlpacaError(window_closed)
                return expires

            @contextmanager
            def pointing_authority():
                nonlocal admission, site_revision
                check_limits()
                # Review durable programme inputs before locking equipment.
                if visit is not None:
                    admission = visit.prepare_pointing(5) if visit.prepare_pointing else None
                    if admission is None:
                        raise AlpacaError(window_closed)
                if forward:
                    settings = SettingsStore(service.directory)
                    site_revision = EvidenceRevision.snapshot([settings.evidence_revision])
                    if site_revision is None:
                        raise AlpacaError('The observing site is being updated.')
                    config, _ = settings.read()
                    current_site = next((item for item in config['sites'] if item['id'] == config['active_site_id']), None)
                    if current_site != site:
                        raise AlpacaError('The observing site changed before pointing dispatch.')
                with service.lock:
                    validate()
                    yield validate

            def before_send(wire_budget):
                def commit():
                    nonlocal mutated
                    wire_budget()
                    mutated = row['dispatched'] = True
                    if stopping_tracking:
                        self.state['tracking_stop_dispatched'] = True

                self._invalidate_pointing(record, ('tracking', 'slewing') if member == 'tracking' else
                                          ('tracking', 'slewing', 'rightascension', 'declination', 'altitude', 'azimuth'))
                commit()

            with self.pointing_dispatch:
                check()
                timeout = min(timeout, deadline - time.monotonic())
                verify_pose = recovery is not None and member in ('synctocoordinates', 'slewtocoordinatesasync')
                def send():
                    if raw.fixture_only:
                        if verify_pose:
                            dispatch_pose(lambda: timeout)
                        with pointing_authority():
                            before_send(lambda: None)
                            return raw.pointing_command(endpoint, member, parameters, transaction, timeout)
                    return raw.pointing_command(endpoint, member, parameters, transaction, timeout,
                                                before_send=before_send, cancel=self.cancel,
                                                before_connect=dispatch_pose if verify_pose else None,
                                                write_guard=pointing_authority)

                return command_ack((service, record), 'telescope', 0, send, transaction)

        def request(member,*,kind='telescope',number=0,parameters=None,management=False,transport=None,wire_timeout=None):
            nonlocal count,mutated
            if parameters is None:
                check()
            count+=1
            transaction = count
            read_transport = raw if transport is None else transport
            path=member if management else f'/api/v1/{kind}/{number}/'+member
            row=dict(method='GET' if parameters is None else 'PUT',path=path,at=utc(),error_number=None)
            if parameters is not None:
                row['parameters'] = parameters.copy()
                row['dispatched'] = False
            rows.append(row)
            with service.lock:self.state['history']=deepcopy(rows);self.state['job']['requests']=count
            timeout=min(3,deadline-time.monotonic())
            if parameters is None:
                def read():
                    if wire_timeout is not None and not read_transport.fixture_only:
                        body = read_transport._read_reslew_pose(endpoint, (kind, number), member, transaction,
                                                                min(timeout, wire_timeout), self.cancel)
                    else:
                        body = read_transport.get(endpoint,path+('' if management else '?'+urlencode(
                            dict(ClientID=4262,ClientTransactionID=transaction))),timeout)
                    return _envelope(body, 0 if management else transaction)
                data = read() if management else read_interface_envelope(
                    (service, record), kind, number, member, read_transport, read)
            else:
                data = dispatch(member, parameters, row, timeout, transaction)
            row['error_number']=data['ErrorNumber']
            if read_transport.closed is not True:raise AlpacaError('pointing_transport_closure_unverified')
            if data['ErrorNumber']:
                # This optional ASCOM getter is absent on the qualified native
                # driver. Keep the explicit error; never fabricate a readback.
                if (parameters is None and not management and kind=='telescope' and number==0
                        and member=='siteelevation' and data['ErrorNumber']==1024):
                    check();return None
                raise AlpacaError('pointing_alpaca_error')
            check()
            if parameters is not None:return None
            if management:return data.get('Value')
            result=_property(data['Value'],(COMMON|PROPERTIES[kind])[member])
            if member in ('connected','tracking','slewing','athome','atpark','altitude','azimuth','rightascension','declination','alignmentmode','equatorialsystem','cansync'):
                row['value'] = result
            if kind=='telescope' and member not in ('sitelatitude','sitelongitude','siteelevation','doesrefraction','utcdate'):
                from .alpaca import AlpacaResult
                with service.lock:
                    if member == 'connected':
                        link = service._live.links[record['id']]
                        if result is True:
                            service._live._renew(record, link)
                        else:
                            raise AlpacaError('goto_connection_lost' if mutated else 'pointing_mount_not_stationary_connected')
                    service._inspector.property_readback(record,kind,number,member,AlpacaResult('success',
                        'synthetic_fixture' if raw.fixture_only else 'native_http_observation',path,value=result,
                        error_number=0,client_transaction_id=transaction,server_transaction_id=data.get('ServerTransactionID'),
                        network_attempted=True,received_utc=utc(),socket_closed=True))
            return result
        try:
            raw=self.factory()
            if type(getattr(raw,'fixture_only',None)) is not bool:raise AlpacaError('pointing_source_unverified')
            publish(source='synthetic_fixture' if raw.fixture_only else 'native_alpaca')
            devices=_devices(request('/management/v1/configureddevices',management=True))
            advertised=next((d for d in devices if d.device_type=='telescope' and d.number==0),None)
            expected=next(d['name'] for d in record['alpaca']['interfaces'] if (d['device_type'],d['number'])==('telescope',0))
            if not advertised or advertised.name!=expected or not advertised.name.startswith('Seestar S30 Pro'):raise AlpacaError('pointing_identity_changed')
            versions=request('/management/apiversions',management=True)
            if type(versions) is not list or any(type(v) is not int for v in versions) or 1 not in versions:raise AlpacaError('pointing_api_changed')
            interface = request('interfaceversion')
            driver = request('driverversion')
            if (not s30_alpaca_v3(driver, interface)
                    or driver != '1.3.1-1' and (not (independent_observe or indoor) or self.state.get('equatorial'))):
                raise AlpacaError('pointing_driver_changed')
            members=('connected','slewing','tracking','cansettracking') if stopping_tracking else ('connected','slewing','tracking','atpark','alignmentmode','equatorialsystem','cansettracking','canslewasync')
            baseline={m:request(m) for m in members}
            if stopping_tracking and independent_observe and baseline['slewing'] is True:
                # Sync or an abort can briefly report slewing. No setter has
                # been sent. Wait for two consistent settled, owned readings.
                stable = None
                for _ in range(18):
                    if self.cancel.wait(.35):
                        raise AlpacaError('operator_stop_completion_unverified')
                    moving, tracking = request('slewing'), request('tracking')
                    if moving is False and stable is tracking:
                        baseline.update(slewing=moving, tracking=tracking)
                        break
                    stable = tracking if moving is False else None
            if baseline['connected'] is not True or baseline['slewing'] is not False:raise AlpacaError('pointing_mount_not_stationary_connected')
            equatorial=self.state.get('equatorial') is True
            modes=(1,2) if equatorial else (0,)
            if not stopping_tracking and (baseline['alignmentmode'] not in modes or baseline['equatorialsystem']!=1):
                raise AlpacaError('pointing_driver_eq_mode_unverified' if equatorial else 'pointing_test_requires_altaz_and_frame_1')
            if independent_observe and not stopping_tracking:
                if not baseline['cansettracking'] or not request('canpark'):
                    raise AlpacaError('independent_pointing_requires_tracking_stop_and_park')
                if (action in ('motion_pointing_prepare', 'motion_pointing_execute')
                        and correction is None and recovery is None and baseline['tracking']):
                    raise AlpacaError('Tracking is already active. Stop the controlling session and verify equipment before GoTo.')
            can_clear_park = direct or independent and action in ('motion_pointing_prepare','motion_pointing_tracking')
            if not stopping_tracking and baseline['atpark'] is not False and not can_clear_park:
                raise AlpacaError('pointing_requires_logically_unparked_mount')
            for n in (0,1):
                camera_connected=request('connected',kind='camera',number=n)
                if camera_connected and request('camerastate',kind='camera',number=n)!=0:raise AlpacaError('pointing_camera_active')
                if camera_connected and not (stopping_tracking or dithering and n == 0):raise AlpacaError('disconnect_cameras_before_pointing_test')
            publish(before=baseline)
            if stopping_tracking:
                # Stopping already-established tracking needs no new sky solution.
                geometry=None
            else:
                if independent:
                    if recovery is not None and not stationary_reslew:
                        sample = DispatchPose.read(request)
                        observe_tracking(trajectory, sample)
                        home, altitude = (sample.values[member] for member in ('athome', 'altitude'))
                    else:
                        home, altitude = request('athome'), request('altitude')
                    if home is True and -90 <= altitude <= -89:
                        arm_position = 'home'
                    elif home is False and 0 <= altitude <= 80:
                        arm_position = 'away'
                    else:
                        raise AlpacaError('pointing_arm_encoder_unverified')
                    if can_clear_park:
                        cold = arm_position == 'home' and not baseline['tracking']
                        warm = independent_observe and arm_position == 'away' and not baseline['atpark']
                        if not (cold or warm):
                            raise AlpacaError('unverified_arm_and_tracking_state')
                        if baseline['atpark'] and request('canunpark') is not True:
                            raise AlpacaError('unpark_capability_unavailable')
                    baseline.update(arm_position=arm_position, altitude=altitude)
                    publish(before=baseline)
                config,_=SettingsStore(service.directory).read()
                site=next((s for s in config['sites'] if s['id']==config['active_site_id']),None)
                if not site:raise AlpacaError('pointing_saved_site_required')
                target_id=value.get('target_id') or self.pointing_preparation['target_id']
                from .personal_targets import LocalLibrary
                targets=LocalLibrary(service.directory).lookup([target_id])
                if len(targets)!=1:raise AlpacaError('pointing_exact_catalogue_target_required')
                device_utc=datetime.fromisoformat(request('utcdate').replace('Z','+00:00'))
                if abs((datetime.now(timezone.utc)-device_utc).total_seconds())>5:raise AlpacaError('pointing_clock_mismatch')
                lat=request('sitelatitude');lon=request('sitelongitude');elevation=request('siteelevation')
                if not -180<=lon<=180 or elevation is not None and not -500<=elevation<=9000:raise AlpacaError('pointing_invalid_device_site')
                if (abs(lat-site['latitude'])>.01 or abs((lon-site['longitude']+180)%360-180)>.01
                        or elevation is not None and abs(elevation-site['elevation_m'])>100):
                    raise AlpacaError('pointing_device_and_observatory_site_differ')
                if request('doesrefraction') is not False:raise AlpacaError('pointing_refraction_semantics_unqualified')
                height_context=dict(device_metres=elevation,calculation_metres=site['elevation_m'],
                    calculation_source='saved_observatory_site',device_status='not_implemented' if elevation is None else 'matched',
                    getter_error_number=1024 if elevation is None else 0,scope='fixed_catalogue_direction_no_refraction')
                if intended is not None and target_direction(intended) != target_direction(targets[0]):
                    raise AlpacaError('The intended coordinates changed. Review the selected field again.')
                if action == 'motion_pointing_execute' and self.pointing_preparation['target_direction'] != target_direction(targets[0]):
                    raise AlpacaError('The intended target changed after pointing review.')
                now=datetime.now(timezone.utc)
                direction = targets[0]
                if correction is not None:
                    from astropy.coordinates import SkyCoord
                    from astropy import units as u
                    from .pointing_parameters import validate_coordinates
                    if (type(correction) is not dict or set(correction) != {'ra_degrees','dec_degrees','offset_arcmin'}
                            or any(type(correction[key]) not in (float, int) for key in correction)):
                        raise AlpacaError('Invalid optical correction coordinates.')
                    try:
                        validate_coordinates(dict(frame=1, ra_hours=correction['ra_degrees'] / 15,
                                                  dec_degrees=correction['dec_degrees']))
                    except ValueError as error:
                        raise AlpacaError('Invalid optical correction coordinates.') from error
                    reference = SkyCoord(direction['ra_hours']*u.hourangle, direction['dec_degrees']*u.deg,
                                         frame='icrs' if direction['frame']=='ICRS' else 'fk5').icrs
                    corrected = SkyCoord(correction['ra_degrees']*u.deg, correction['dec_degrees']*u.deg)
                    if reference.separation(corrected).arcminute > 20.01:
                        raise AlpacaError('optical_correction_outside_pointing_budget')
                    direction = dict(direction, frame='ICRS', ra_hours=float(corrected.ra.hour), dec_degrees=float(corrected.dec.deg))
                    if baseline['arm_position'] != 'away' or baseline['tracking'] is not True:
                        raise AlpacaError('optical_correction_requires_deployed_tracking_mount')
                geometry=outdoor_geometry(direction,{k:site[k] for k in ('latitude','longitude','elevation_m','timezone')},now)
                if recovery is not None:
                    owner.check_optical_recovery(recovery, targets[0], site)
                if sync_recovery:
                    from .optical_recovery import review_sync
                    if (driver != '1.3.4' or baseline['arm_position'] != 'away' or baseline['atpark']
                            or baseline['tracking'] is not True or request('cansync') is not True):
                        raise AlpacaError('Optical Sync requires a supported, stationary tracking S30 Pro in Alt/Az.')
                    sync = review_sync(recovery['solution'], targets[0], site, now, baseline['altitude'])
                    publish(optical_sync=dict(state='reviewed', **sync))
                elif stationary_reslew:
                    from .optical_recovery import review_sync, sync_reference_matches
                    if (driver != '1.3.4' or owner.pointing_visit is not None or baseline['arm_position'] != 'away'
                            or baseline['atpark'] or baseline['tracking'] is not False):
                        raise AlpacaError('Post-Sync optical recovery requires the same idle, deployed Alt/Az mount.')
                    sync = review_sync(recovery['solution'], targets[0], site, now, baseline['altitude'])
                    pose = dict(baseline, athome=False, azimuth=request('azimuth'))
                    check_stationary_sync_pose(pose)
                    if not sync_reference_matches(pose, sync['measured_geometry']):
                        raise AlpacaError('The stationary mount no longer matches the post-Sync optical field.')
                    geometry = sync['target_geometry']
                    publish(optical_sync=dict(state='stationary_field_confirmed', **sync))
                if indoor:
                    azimuth = request('azimuth')
                    delta = (geometry['azimuth_degrees']-azimuth+180)%360-180
                    if (not 20 <= geometry['altitude_degrees'] <= 35 or abs(delta) > 25
                            or geometry['sun_separation_degrees'] < 30):
                        raise AlpacaError('outside_indoor_encoder_proof_envelope')
                elif not safe_catalogue_geometry(geometry):
                    raise AlpacaError('outside_first_outdoor_qualification_envelope')
                publish(target_id=target_id,target_name=targets[0]['name'],site_name=site['name'],geometry=geometry,height_context=height_context)
            if dithering:
                if (baseline['tracking'] is not True or baseline['arm_position'] != 'away'
                        or request('canpulseguide') is not True or request('ispulseguiding') is not False):
                    raise AlpacaError('idle_tracking_required_before_dither')
                direction = value['direction']
                rate = request('guideratedeclination' if direction < 2 else 'guideraterightascension')
                # Target about ten arcseconds at the reported guide rate.
                duration = round(1000 * (10/3600) / rate) if rate > 0 else 0
                if not 1 <= duration <= 1000:
                    raise AlpacaError('reported_guide_rate_unsuitable_for_bounded_dither')
                self._mark(record['id'], 'guide_pulse')
                marked_here = True
                publish(phase='executing', pulse=dict(direction=direction, duration_ms=duration))
                request('pulseguide', parameters=dict(Direction=direction, Duration=duration))
                publish(api_accepted=True)
                if self.cancel.wait(duration / 1000):
                    raise AlpacaError('operator_stop_completion_unverified')
                for _ in range(5):
                    pose = {member: request(member) for member in ('connected','tracking','slewing','ispulseguiding')}
                    if pose == dict(connected=True, tracking=True, slewing=False, ispulseguiding=False):
                        if self.cancel.wait(.35):
                            raise AlpacaError('operator_stop_completion_unverified')
                        if {member: request(member) for member in pose} == pose:
                            self._clear()
                            publish(phase='complete', after=pose, logical_complete=True,
                                    verification='guide_pulse_finished_tracking_readback')
                            break
                    elif not pose['connected'] or not pose['tracking'] or pose['slewing']:
                        raise AlpacaError('mount_state_changed_during_dither')
                    if self.cancel.wait(.35):
                        raise AlpacaError('operator_stop_completion_unverified')
                else:
                    raise AlpacaError('guide_pulse_completion_unverified')
            elif action=='motion_pointing_prepare':
                from uuid import uuid4
                with service.lock:self.pointing_preparation=dict(id=uuid4().hex,profile_id=record['id'],target_id=target_id,site_id=site['id'],site=deepcopy(site),target_direction=target_direction(targets[0]),created_mono=time.monotonic(),created_at=utc(),geometry=geometry,height_context=height_context,equatorial=equatorial,correction=correction,recovery_id=(recovery or {}).get('id'))
                publish(phase='pointing_prepared',error=None)
            else:
                if action=='motion_pointing_execute':
                    prepared=self.pointing_preparation
                    if site!=prepared['site'] or time.monotonic()-prepared['created_mono']>=60:raise AlpacaError('pointing_review_expired_or_site_changed')
                    if not baseline['canslewasync'] or baseline['tracking'] is not True and not direct:raise AlpacaError('pointing_requires_tracking_and_slew_capability')
                    self.pointing_used=True;command='target_goto'
                else:
                    if not baseline['cansettracking']:raise AlpacaError('tracking_capability_unavailable')
                    if baseline['tracking'] is value['enabled']:
                        if self.state.get('retained_pointing_marker'):
                            self.tracking_used.add('off');publish(phase='uncertain',error='tracking_off_verified_prior_pointing_unreconciled');return
                        if observing and stopping_tracking:
                            publish(phase='complete',logical_complete=True,verification='tracking_already_off_readback',
                                    after=dict(tracking=False,slewing=False))
                            return
                        raise AlpacaError('tracking_already_in_requested_state_no_setter')
                    command='tracking_on' if value['enabled'] else 'tracking_off';self.tracking_used.add('on' if value['enabled'] else 'off')
                # Refresh activity and connection at the dispatch boundary. A confirmed
                # disconnection revokes the lease even if it was valid at preparation.
                def ready(tracking, parked):
                    if (request('slewing') is not False or request('tracking') is not tracking
                            or request('atpark') is not parked
                            or any(request('connected', kind='camera', number=n) for n in (0, 1))
                            or request('connected') is not True):
                        raise AlpacaError('Mount activity, Park or ownership changed before pointing dispatch.')

                if action == 'motion_pointing_execute':
                    check_window()
                    ready(baseline['tracking'], baseline['atpark'])
                if sync_recovery:
                    from .optical_recovery import distinguishable_sync, SYNC_READBACK_TOLERANCE_DEGREES

                    self.pointing_preparation = None

                    def sync_readback():
                        return {member: request(member) for member in
                                ('rightascension','declination','altitude','azimuth','alignmentmode','equatorialsystem','athome')}
                    started = time.monotonic()
                    before = sync_readback()
                    sample = DispatchPose(dict(before, tracking=request('tracking'), slewing=request('slewing'),
                                               atpark=request('atpark')), started, time.monotonic())
                    observe_tracking(trajectory, sample)
                    if before['alignmentmode'] != 0 or before['equatorialsystem'] != 1 or before['athome']:
                        raise AlpacaError('Mount mode or pose changed before optical Sync.')
                    owner.check_optical_recovery(recovery, targets[0], site)
                    check_window()
                    ready(True, False)
                    # Use the latest encoder altitude for the geometry review.
                    sync = review_sync(recovery['solution'], targets[0], site,
                                       datetime.now(timezone.utc), before['altitude'])
                    sync_coords = sync['coordinates']
                    before_error, distinguishable = distinguishable_sync(before, sync_coords)
                    if not distinguishable:
                        publish(optical_sync=dict(state='declined', before=before, before_error_degrees=before_error, **sync))
                        raise AlpacaError('Reported mount coordinates are too close to the measured field to verify a Sync. '
                                          'No Sync or reslew was sent. Recheck equipment and the optical field.')
                retained=self.state.get('retained_pointing_marker')
                if not retained:
                    self._mark(record['id'],command)
                    marked_here = True
                publish(phase='executing')
                if independent and (direct or value.get('enabled') is True) and baseline['atpark']:
                    request('unpark',parameters={})
                    if (request('atpark') is not False or request('slewing') is not False
                            or request('tracking') is not False or request('athome') is not True
                            or not -90 <= request('altitude') <= -89):
                        raise AlpacaError('unpark_did_not_preserve_verified_stowed_state')
                if action=='motion_pointing_tracking':
                    if stopping_tracking:
                        if self.state.get('tracking_stop_dispatched'):
                            raise AlpacaError('An earlier tracking-off command is unverified. No retry was sent.')
                        # The mount may have resumed moving while the cameras
                        # were being checked. Keep that case a preflight refusal.
                        if request('slewing') is not False or request('connected') is not True:
                            raise AlpacaError('The mount is moving or disconnected. Tracking-off was not sent.')
                    request('tracking',parameters={'Tracking':value['enabled']});publish(api_accepted=True)
                    after = {member:request(member) for member in ('tracking','slewing')}
                    if after != {'tracking':value['enabled'],'slewing':False}:
                        raise AlpacaError('tracking_readback_unverified')
                    check()
                    if not retained:self._clear()
                    publish(phase='uncertain' if retained else 'complete',error='tracking_off_verified_prior_pointing_unreconciled' if retained else None,
                            after=after,logical_complete=True,verification='tracking_readback_only')
                else:
                    if sync_recovery:
                        publish(phase='synchronizing')
                        # A paired, durable record precedes the state change. The motion
                        # marker remains until the entire authorized reslew is reconciled.
                        owner.record_optical_sync(recovery, dict(state='pending', before=before, before_error_degrees=before_error, **sync))
                        request('synctocoordinates', parameters=dict(RightAscension=sync_coords['ra_hours'],
                                                                    Declination=sync_coords['dec_degrees']))
                        sync_read_started = time.monotonic()
                        after = sync_readback()
                        from .pointing_parameters import reported_separation_degrees
                        sync_state = dict(state='unverified', evidence_id=recovery['id'], before=before,
                                          after=after, before_error_degrees=before_error, **sync)
                        if (after['alignmentmode'] != 0 or after['equatorialsystem'] != 1 or after['athome']
                                or reported_separation_degrees(after, sync_coords) > SYNC_READBACK_TOLERANCE_DEGREES):
                            publish(optical_sync=sync_state)
                            raise AlpacaError('Optical Sync did not verify the measured position. No reslew was sent.')
                        azimuth_step = (after['azimuth'] - before['azimuth'] + 180) % 360 - 180
                        if abs(after['altitude'] - before['altitude']) > .25 or abs(azimuth_step) > .25:
                            from .optical_recovery import sync_reference_matches
                            if (owner.pointing_visit is None and
                                    sync_reference_matches(after, sync['measured_geometry'])):
                                sync_state['state'] = 'awaiting_stationary_optical_check'
                            publish(optical_sync=sync_state)
                            raise AlpacaError('Optical Sync changed the reported horizontal coordinates. No reslew was sent.')
                        ready(True, False)
                        # Sync may relabel the reported coordinate reference.
                        # Start a new trajectory only after readback confirms it.
                        trajectory[:] = [DispatchPose(dict(after, tracking=True, slewing=False, atpark=False),
                                                      sync_read_started, time.monotonic())]
                        owner.check_optical_recovery(recovery, targets[0], site)
                        now = datetime.now(timezone.utc)
                        sync = review_sync(recovery['solution'], targets[0], site, now, after['altitude'])
                        geometry = sync['target_geometry']
                        sync_state['state'] = 'verified'
                        publish(optical_sync=sync_state, phase='executing', geometry=geometry)
                        owner.record_optical_sync(recovery, sync_state)
                    if sync_recovery or stationary_reslew or baseline['atpark']:
                        check_window()
                        ready(baseline['tracking'], False)
                    coords=geometry['conversion']['selection']
                    publish(command_coordinates=coords)
                    request('slewtocoordinatesasync',parameters=dict(RightAscension=coords['ra_hours'],Declination=coords['dec_degrees']));publish(api_accepted=True,phase='observing_target')
                    consecutive=0
                    for _ in range(16 if independent else 28):
                        if self.cancel.wait(2):raise AlpacaError('operator_stop_completion_unverified')
                        pose={m:request(m) for m in ('connected','slewing','tracking','rightascension','declination')}
                        if independent:
                            pose.update(athome=request('athome'), altitude=request('altitude'))
                        from .pointing_parameters import reported_separation_degrees
                        separation=reported_separation_degrees(pose,coords)
                        publish(after=pose,reported_separation_degrees=separation)
                        if pose['connected'] is not True:raise AlpacaError('goto_connection_lost')
                        if pose['slewing'] is False and pose['tracking'] is not True and not indoor:
                            consecutive=0;continue
                        away = not independent or (pose['athome'] is False and 0 <= pose['altitude'] <= 80
                                                   and abs(pose['altitude']-geometry['altitude_degrees']) <= 2)
                        consecutive=consecutive+1 if pose['slewing'] is False and away and separation<=.25 else 0
                        if consecutive>=2:
                            with service.lock:
                                check()
                                if independent_observe:
                                    self._clear()
                                publish(phase='complete' if independent_observe else 'awaiting_pointing_confirmation',
                                        logical_complete=True, operator_path=observing,
                                        verification='indoor_encoder_only' if indoor else 'mount_encoder_and_reported_equatorial_coordinates' if independent else 'reported_equatorial_coordinates_only')
                            break
                    else:raise AlpacaError('goto_completion_unverified')
        except Exception as error:
            if isinstance(error, AlpacaError):
                reason = str(error)
            elif sync_recovery and self.state['phase'] == 'synchronizing':
                reason = 'Optical Sync outcome could not be verified. Check Equipment before another slew.'
            else:
                reason = 'pointing_transport_or_local_error'
            with service.lock:
                if marked_here and not mutated and self.abort_receipt is None:
                    try:
                        self._clear()
                    except (OSError, ValueError):
                        reason = 'No pointing write was sent. The motion marker could not be reconciled. Check Equipment.'
                publish(phase='uncertain' if mutated or self._marker_may_exist() else 'preflight_failed', error=reason)
        finally:
            with service.lock:
                self.state['history']=deepcopy(rows)
                if self.cancel.is_set() and mutated:self.state.update(phase='uncertain',error='operator_stop_completion_unverified')
                self.state['job'].update(state='complete',requests=count,finished_at=utc())
                receipt={k:deepcopy(self.state.get(k)) for k in ('operation_id','profile_id','command','source','phase','error','api_accepted','logical_complete','physically_confirmed','verification','command_coordinates','reported_separation_degrees','before','after','history','job','optical_sync')}
                receipt['action']=action;self.pointing_receipts=(self.pointing_receipts+[receipt])[-8:]
                service._end_hardware()

    def shutdown(self):
        self.stopped=True
        self.cancel.set()
        if self.abort_thread and self.abort_thread.is_alive():self.abort_thread.join(4)
        # No remote cleanup or inverse movement command, even on application exit.

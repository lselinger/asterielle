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
from urllib.parse import urlencode

from .alpaca import AlpacaDevice, AlpacaEndpoint, AlpacaError, HTTPTransport, COMMON, PROPERTIES, _devices, _envelope, _property
from .alpaca_connection import BASE, ack, utc
from .config_paths import directory_fd


class MotionTransport(HTTPTransport):
    def pointing_command(self,endpoint,command,parameters,transaction,timeout):
        from .pointing_parameters import validate_coordinates
        if type(endpoint) is not AlpacaEndpoint or type(transaction) is not int or not 1<=transaction<=200:
            raise ValueError('Bounded pointing transaction required')
        if command=='tracking':
            if set(parameters)!={'Tracking'} or type(parameters['Tracking']) is not bool:raise ValueError('Explicit tracking Boolean required')
            parameters={'Tracking':str(parameters['Tracking']).lower()}
        elif command=='slewtocoordinatesasync':
            if set(parameters)!={'RightAscension','Declination'}:raise ValueError('Exact equatorial coordinates required')
            validate_coordinates(dict(ra_hours=parameters['RightAscension'],dec_degrees=parameters['Declination'],frame=1))
        elif command not in ('abortslew', 'unpark') or parameters:raise ValueError('Unsupported pointing command')
        return self._exchange(endpoint,'PUT',BASE+command,timeout,urlencode(dict(ClientID=4262,ClientTransactionID=transaction,**parameters)))

    def stage_b_command(self, endpoint, command, transaction, timeout):
        # Independent Park also verifies both camera interfaces are closed.
        allowed_transactions = (6, 8) if command == 'park' else (6,)
        if (type(endpoint) is not AlpacaEndpoint or command not in ('park','unpark')
                or type(transaction) is not int or transaction not in allowed_transactions):
            raise ValueError('One Stage B command after the required safety readbacks')
        body = urlencode({'ClientID':4261,'ClientTransactionID':transaction})
        return self._exchange(endpoint,'PUT',BASE+command,timeout,body)


class Motion:
    def __init__(self, service, *, transport_factory=MotionTransport,native_process_factory=None,native_command_factory=None):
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
        self.native_process_factory=native_process_factory;self.native_command_factory=native_command_factory
        self.native_process=None;self.native_cancel_requested=Event()
        self.native_cancel_delivered=False
        if self.marker.exists() or self.marker.is_symlink():
            self.state.update(phase='uncertain',error='previous_motion_unreconciled')

    def unsafe(self):
        return self.state['phase'] not in ('idle','complete','preflight_failed','reconciled','pointing_prepared')

    def view(self):
        state = deepcopy(self.state)
        if state['phase'] != 'uncertain' or state['command'] not in ('manual_axis', 'open_arm'):
            state.pop('native_mount_witness', None)
        return dict(enabled=self.service.experimental_motion,pointing_enabled=getattr(self.service,'supervised_pointing',False),
                    native_initialization_enabled=getattr(self.service,'supervised_pointing',False) and self.service.experimental_motion
                    and not getattr(self.service,'independent_pointing_proof',False),
                    independent_pointing_proof=getattr(self.service,'independent_pointing_proof',False),
                    indoor_pointing_proof=getattr(self.service,'indoor_pointing_proof',False),
                    pointing_preparation=deepcopy(self.pointing_preparation),pointing_used=self.pointing_used,
                    tracking_used=sorted(self.tracking_used),abort_receipt=deepcopy(self.abort_receipt),
                    pointing_receipts=deepcopy(self.pointing_receipts), **state)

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

    def _clear(self):
        fd = directory_fd(self.service.directory)
        try:
            saved, info = self._read_marker(fd)
            if saved != dict(schema_version=1, profile_id=self.state['profile_id'], command=self.state['command']):
                raise ValueError('Motion marker differs; recovery required')
            current = os.stat('motion-session.json', dir_fd=fd, follow_symlinks=False)
            if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
                raise ValueError('Motion marker changed during recovery')
            os.unlink('motion-session.json', dir_fd=fd)
            os.fsync(fd)
        finally:
            os.close(fd)

    def released_marker(self, record):
        if self.state['phase'] != 'uncertain' or record['model_key'] != 's30-pro':
            return None
        fd = directory_fd(self.service.directory)
        try:
            saved, _ = self._read_marker(fd)
        except (OSError, ValueError):
            return None
        finally:
            os.close(fd)
        if (type(saved) is dict and type(saved.get('schema_version')) is int
                and saved.get('command') in ('manual_axis', 'open_arm')
                and saved == dict(schema_version=1, profile_id=record['id'], command=saved['command'])):
            return saved
        return None

    def reconcile_released(self, record, *, cancelled):
        """Reconcile a previous local arm/joystick motion after a verified folded reboot."""
        from .mount_recovery import stationary_pose
        from .survey import AxisPulse

        service, key = self.service, record['id']
        endpoint = AlpacaEndpoint(record['ip'], record['port'])
        owners = [service._live, *service._equipment.owners.values()]
        members = {('telescope', 0), ('camera', 0), ('camera', 1), ('focuser', 0),
                   ('focuser', 1), ('filterwheel', 0), ('switch', 0)}
        inventory = {AlpacaDevice(item['device_type'], item['number'], item['name'])
                     for item in record['alpaca']['interfaces']}
        with service.lock:
            marker = self.released_marker(record)
            if (marker is None or service._session.safety or service._stopped or cancelled()
                    or any(owner.busy() for owner in owners)
                    or {(item.device_type, item.number) for item in inventory} != members):
                raise PermissionError('Previous movement has not been verified. Check the telescope before reconnecting.')
            service._begin_hardware()
        probe = None
        try:
            probe = AxisPulse(endpoint, factory=self.factory)
            observed = probe.identity()
            if set(observed) != inventory or probe.get('telescope', 0, 'driverversion') != '1.3.1-1':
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
                if cancelled() or service._stopped or self.released_marker(record) != marker:
                    raise PermissionError('Telescope check changed or was cancelled.')
                # Existing connection recovery clears its own markers after readback.
                # This operation only clears the motion interlock.
                self.state.update(profile_id=key, command=marker['command'])
                self._clear()
                self.state.update(phase='reconciled', error=None, after=pose,
                                  verification='two_released_folded_encoder_readbacks')
            return pose
        finally:
            with service.lock:
                if probe is not None:
                    self.state['history'] = probe.rows
                service._end_hardware()

    def _read_uncertain_mount(self, record, error):
        from .mount_recovery import MountStopUnverified
        from .native_mount_witness import native_mount_witness

        missing = (isinstance(error, MountStopUnverified) and error.missing_readback
                   or isinstance(error, OSError) and not isinstance(error, PermissionError))
        if not missing or self.service._stopped:
            return
        # This witness neither adopts the other transport nor clears its guard.
        witness = native_mount_witness(record, self.service.directory)
        with self.service.lock:
            if (self.state['phase'] == 'uncertain' and self.state['profile_id'] == record['id']
                    and self.state['command'] in ('manual_axis', 'open_arm')):
                self.state['native_mount_witness'] = witness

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
                              verification=None,physically_confirmed=False,logical_complete=False,error=None,history=[],
                              native_mount_witness=None)
        marked = False
        def mark():
            nonlocal marked
            if not marked:
                self._mark(adapter.key,'open_arm')
                marked = True
        worker = None
        try:
            worker = ArmDeployment(AlpacaEndpoint(record['ip'],record['port']),stop=observing.stop,
                                   owned=lambda: not service._stopped and service._live.owns(record),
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
            if marked:
                self._read_uncertain_mount(record, error)
            raise
        finally:
            with service.lock:
                if worker:
                    self.state['history']=worker.rows
                service._end_hardware()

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
            link = AxisPulse(endpoint, factory=self.factory)
            detached = link.get('telescope', 0, 'connected') is False
            if not detached:
                return self._check_owned_stop(observing, endpoint, owned)
        except (OSError, RuntimeError, ValueError) as error:
            self._read_uncertain_mount(adapter.record, error)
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

        arm = self.state['command'] == 'open_arm'
        if arm:
            worker = ArmDeployment(endpoint, stop=observing.stop, owned=owned, progress=lambda _: None)
            worker.identity()
            pose = worker.settled(None)
        else:
            worker = AxisSteering(endpoint, stop=observing.stop, intent=SteeringIntent(''),
                                  owned=owned, position=lambda _: None)
            worker.identity()
            pose = worker.settle()
        with self.service.lock:
            if not owned():
                raise PermissionError('Telescope control changed hands during the check.')
            self._clear()
            self.state.update(phase='reconciled', error=None, after=pose,
                              verification='two_stationary_encoder_readbacks')
        return pose

    def steer(self, adapter, intent):
        from threading import current_thread
        from .axis_steering import AxisSteering
        from .native_joystick_control import NativeJoystickControl
        from .native_signer import credential_configured

        service = self.service
        observing = service.immediate_observing
        record = adapter.record
        with service.lock:
            if (observing.adapter is not adapter or observing.worker is not current_thread()
                    or observing.state['phase'] != 'nudging' or self.unsafe() or service._session.safety
                    or record['model_key'] != 's30-pro'
                    or service._session.owned(record) != [('telescope', 0)]):
                raise PermissionError('Steering requires the owning idle Observe worker.')
            service._begin_hardware()
            self.state.update(phase='executing', kind='stage_b', profile_id=adapter.key,
                              command='manual_axis', error=None, history=[], native_mount_witness=None,
                              after=None, verification=None, api_accepted=False, logical_complete=False,
                              physically_confirmed=False)
        marked = False

        def mark():
            nonlocal marked
            if not service._live.owns(record):
                raise PermissionError('Telescope control changed hands.')
            self._mark(adapter.key, 'manual_axis')
            marked = True

        def owned():
            return not service._stopped and service._live.owns(record)

        def position(pose):
            observing.publish(steering_position={key: pose[key] for key in ('altitude', 'azimuth')},
                              status='Steering mount')

        worker = AxisSteering(AlpacaEndpoint(record['ip'], record['port']), stop=observing.stop,
                              intent=intent, owned=owned, position=position)
        history = []
        try:
            pose = None
            if credential_configured(service.directory, host=record['ip']) and intent.read() is not None:
                try:
                    command = service._native_arm.command_factory('timed-steering', record['ip'])
                except (OSError, ValueError, RuntimeError):
                    command = None
                if command is not None:
                    if worker.get('telescope', 0, 'driverversion') != '1.3.1-1':
                        raise PermissionError('Steering rates are unqualified for this telescope driver.')
                    start = worker.pose_checked()
                    if start['slewing']:
                        raise PermissionError('Wait for the mount to stop before steering.')
                    native = NativeJoystickControl(command, start=start, intent=intent, owned=owned,
                                                   stop=observing.stop, position=position)
                    history = native.rows
                    pose = native.run(mark)
            if pose is None:
                pose = worker.run(mark)
            if marked:
                self._clear()
            native_stop = next((entry for entry in reversed(history) if entry.get('phase') == 'stop'), {})
            evidence = None
            if native_stop.get('stationary_verified'):
                evidence = 'fresh_native_stationary_encoder_readbacks'
            elif marked and not native_stop:
                evidence = 'two_stationary_encoder_readbacks'
            with service.lock:
                self.state.update(phase='complete', after=pose, verification=evidence)
        except Exception as error:
            with service.lock:
                self.state.update(phase='uncertain' if marked else 'preflight_failed', error=str(error))
            if marked:
                self._read_uncertain_mount(record, error)
            raise
        finally:
            with service.lock:
                self.state['history'] = worker.rows + history
                service._end_hardware()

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
                              stop=observing.stop, progress=progress)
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
                  'motion_reconcile':{'action','id','observation','confirmed'},
                  'motion_reconcile_native':{'action','id'}}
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
                        or not observing.stop.is_set() or not self.service._live.owns(self.service._record(value['id']))
                        or value['id'] != field_recovery.key or action != 'motion_reconcile'
                        or s.get('kind') != 'pointing' or value.get('observation') != 'encoder_stationary'):
                    raise PermissionError('Independent Stop recovery requires its owning Observe worker.')
            if field_stow is None and not self.service.experimental_motion and action not in ('motion_reconcile','motion_reconcile_native'):raise PermissionError('Experimental motion is disabled')
            if self.stopped or self.service._stopped or self.service._resetting:raise RuntimeError('Service unavailable')
            if self.abort_thread and self.abort_thread.is_alive():raise RuntimeError('Wait for the pending abort receipt before another motion action')
            record = deepcopy(self.service._record(value['id']))
            if record['source']!='alpaca':raise PermissionError('Native Alpaca profile required')
            if action in ('motion_reconcile','motion_reconcile_native'):
                native_recovery = action=='motion_reconcile_native'
                encoder_only = ((field_recovery is not None or getattr(self.service, 'indoor_pointing_proof', False))
                                and value.get('observation') == 'encoder_stationary')
                if ((not native_recovery and (value['confirmed'] is not True or (not encoder_only and value['observation'] not in ('arm_stowed_stationary','arm_deployed_stationary'))))
                        or record.get('model_key')!='s30-pro' or s['phase'] not in ('uncertain','awaiting_observer')
                        or self.service._session.busy() or self.service._live.busy() or self.service._equipment.busy()
                        or s.get('job') and s['job']['state']=='running'
                        or native_recovery and (self.service._hardware_lease is not None
                                                or self.service._scenery_live.state['phase']!='idle')):
                    raise PermissionError('A current stationary-arm observation and unresolved S30 Pro motion record are required')
                fd=directory_fd(self.service.directory)
                try:
                    raw=os.open('motion-session.json',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
                    with os.fdopen(raw,'rb') as source:
                        info=os.fstat(source.fileno())
                        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or not 0<info.st_size<=4096:raise ValueError('Invalid motion marker')
                        saved=json.loads(source.read(4097))
                finally:os.close(fd)
                if (type(saved) is not dict or saved!={'schema_version':1,'profile_id':record['id'],'command':saved.get('command')}
                        or type(saved['schema_version']) is not int or saved['command'] not in (('native_initialization',) if native_recovery else ('park','unpark','open_arm','manual_axis','target_goto','tracking_on','tracking_off'))):
                    raise PermissionError('Motion record differs; no reconciliation requests sent')
                self.service._begin_hardware()
                s.update(phase='reconciling',profile_id=record['id'],command=saved['command'],error=None,
                         kind='pointing' if saved['command'] in ('target_goto','tracking_on','tracking_off','native_initialization') else 'stage_b',
                         api_accepted=False,logical_complete=False,physically_confirmed=False,
                         reconciliation_observation=value.get('observation'),encoder_recovery=encoder_only,history=[],
                         before=None,after=None,verification=None,
                         job=dict(state='running',action=action,requests=0,started_at=utc()))
                self.prepared_at=None;self.cancel=Event()
                self.thread=Thread(target=self._run,args=(record,action),daemon=True)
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
            self.thread=Thread(target=self._run,args=(record,action),daemon=True)
            try:self.thread.start()
            except Exception:
                self.service._end_hardware();s.update(phase='preflight_failed',error='worker_unavailable')
                s['job']['state']='complete'
                raise RuntimeError('Could not start motion worker; no command sent') from None
        return self.service.snapshot()

    def _run(self, record, action):
        with self.service.lock:s=deepcopy(self.state)
        extended_park=action=='motion_execute' and s['command']=='park'
        # A real S30 Pro fold takes about 22 s. Keep the established 45 s
        # post-ACK observation schedule; four one-second reads cannot qualify it.
        deadline=time.monotonic()+(75 if extended_park else 45)
        transport=None;count=0;mutated=False
        endpoint=AlpacaEndpoint(record['ip'],record['port'])
        def query(member, *, command=False, camera=None):
            nonlocal count,mutated
            if self.cancel.is_set():raise AlpacaError('operator_stop_no_motor_abort_sent')
            if count>=((17 if s.get('encoder_recovery') else 8 if getattr(self.service,'independent_pointing_proof',False) else 7) if action=='motion_reconcile' else 33 if extended_park else 15) or time.monotonic()>=deadline:raise AlpacaError('operation_deadline')
            count+=1;number=None
            try:
                timeout=min(5,deadline-time.monotonic())
                if command:
                    mutated=True
                    data=ack(transport.stage_b_command(endpoint,member,count,timeout),count)
                else:
                    base = BASE if camera is None else f'/api/v1/camera/{camera}/'
                    data=_envelope(transport.get(endpoint,base+member+'?'+urlencode({'ClientID':4261,'ClientTransactionID':count}),timeout),count)
                if transport.closed is not True:raise AlpacaError('cleanup_failed')
                number=data['ErrorNumber']
                if number:raise AlpacaError('alpaca_error')
                kind = 'telescope' if camera is None else 'camera'
                result=None if command else _property(data['Value'],(COMMON|PROPERTIES[kind])[member])
                s['source']='synthetic_fixture' if transport.fixture_only else 'native_http_observation'
                return result
            finally:
                s['history'].append(dict(method='PUT' if command else 'GET',member=member,camera=camera,at=utc(),error_number=number))
                s['job']['requests']=count
        try:
            transport=self.factory()
            if action=='motion_reconcile_native':
                if query('interfaceversion')!=3 or query('driverversion')!='1.3.1-1':
                    raise AlpacaError('unqualified_reconciliation_driver')
                if query('slewing') is not False or query('tracking') is not False:
                    raise AlpacaError('activity_during_reconciliation')
                checked = self._native_idle_recovery(record)
                if query('slewing') is not False or query('tracking') is not False or self.cancel.is_set():
                    raise AlpacaError('activity_during_reconciliation')
                self._clear()
                s.update(phase='reconciled',error=None,reconciled_at=utc(),
                         reconciliation=dict(source='native_and_alpaca_readback',**checked))
            elif action=='motion_reconcile':
                if query('interfaceversion')!=3 or query('driverversion')!='1.3.1-1':raise AlpacaError('unqualified_reconciliation_driver')
                if query('connected') is not True:raise AlpacaError('connection_lost')
                if query('tracking') is not False or query('slewing') is not False:raise AlpacaError('activity_during_reconciliation')
                home=query('athome');parked=query('atpark')
                encoder_only = s.get('encoder_recovery') is True
                if encoder_only:
                    if query('alignmentmode') != 0 or any(query('connected', camera=n) for n in (0, 1)):
                        raise AlpacaError('stationary_recovery_requires_altaz_and_closed_cameras')
                    altitude = query('altitude')
                    valid = (-90 <= altitude <= -89) if home else (0 <= altitude <= 80)
                    if s['command']=='park' and (not home or not parked):
                        raise AlpacaError('closed_arm_after_park_not_verified')
                    if (not valid or self.cancel.wait(.7) or query('slewing') is not False
                            or query('tracking') is not False or query('athome') is not home
                            or abs(query('altitude')-altitude)>.1):
                        raise AlpacaError('stationary_encoder_evidence_unverified')
                elif s['command'] in ('target_goto','tracking_on','tracking_off') and getattr(self.service,'independent_pointing_proof',False):
                    altitude = query('altitude')
                    stowed = s['reconciliation_observation'] == 'arm_stowed_stationary'
                    if home is not stowed or not ((-90 <= altitude <= -89) if stowed else (0 <= altitude <= 80)):
                        raise AlpacaError('physical_observation_and_home_readback_differ')
                elif s['command'] in ('target_goto','tracking_on','tracking_off'):
                    native=self.service._native_arm.state
                    if (native.get('profile_id')!=record['id'] or not 0<=time.time()-native.get('observed_epoch',0)<30
                            or (native.get('native_state') or {}).get('tracking') is not False
                            or native['native_state'].get('close') is not (s['reconciliation_observation']=='arm_stowed_stationary')):
                        raise AlpacaError('fresh_native_pose_and_matching_observation_required')
                elif home is not (s['reconciliation_observation']=='arm_stowed_stationary'):
                    raise AlpacaError('physical_observation_and_home_readback_differ')
                if self.cancel.is_set():raise AlpacaError('operator_stop_no_motor_abort_sent')
                self._clear()
                s.update(phase='reconciled',error=None,reconciled_at=utc(),reconciliation=dict(
                    observation=s['reconciliation_observation'],source='two_stationary_encoder_reads' if encoder_only else 'operator_and_fresh_gets',at_home=home,at_park=parked,
                    prior_command_physically_qualified=False,ownership_adopted=False))
            elif action=='motion_prepare':
                version=query('interfaceversion')
                if version!=3:raise AlpacaError('only_qualified_interface_version_3')
                if query('connected') is not True:raise AlpacaError('connection_lost')
                caps={member:query(member) for member in ('canpark','canunpark')}
                atpark=query('atpark');slewing=query('slewing');tracking=query('tracking')
                if not caps['can'+s['command']]:raise AlpacaError('capability_not_supported')
                if slewing or tracking:raise AlpacaError('unexpected_motion_or_tracking')
                s.update(phase='prepared',baseline_atpark=atpark,capabilities=caps,prepared_at=utc())
                self.prepared_at=time.monotonic()
            else:
                # Five fresh GETs precede the one permitted command. AtPark is diagnostic only.
                if query('connected') is not True:raise AlpacaError('connection_lost')
                if query('can'+s['command']) is not True:raise AlpacaError('capability_not_supported')
                if query('slewing') is not False:raise AlpacaError('unexpected_motion')
                if query('tracking') is not False:raise AlpacaError('unexpected_tracking')
                s['command_baseline_atpark']=query('atpark')
                if s.get('field_stow') and any(query('connected', camera=n) for n in (0, 1)):
                    raise AlpacaError('park_requires_both_cameras_released')
                if not self.service._live.owns(record):raise AlpacaError('owner_lease_expired_or_context_lost')
                if deadline-time.monotonic()<(50 if extended_park else 20):raise AlpacaError('insufficient_observation_budget')
                self._mark(record['id'],s['command'])
                query(s['command'],command=True);s['api_accepted']=True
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
            s.update(phase='uncertain' if mutated or self.marker.exists() else 'preflight_failed',error=reason)
        finally:
            with self.service.lock:
                if self.cancel.is_set():s.update(phase='uncertain',error='operator_stop_no_motor_abort_sent')
                self.service._end_hardware()
                s['job'].update(state='complete',finished_at=utc(),requests=count)
                self.state=s

    def _native_idle_recovery(self, record, *, tracking_target=None):
        """Verify native idle state or a stationary canceled view before stopping tracking."""
        from pathlib import Path
        from subprocess import DEVNULL, PIPE, run
        from .native_arm_control import provider_command
        command=provider_command('scenery-readback',record['ip'],directory=self.service.directory)
        worker=run(command,cwd=Path(__file__).resolve().parent.parent,stdin=DEVNULL,stdout=PIPE,
                   stderr=DEVNULL,text=True,timeout=28,check=True)
        result=next((row.get('result',{}) for line in worker.stdout.splitlines()
                     if (row:=json.loads(line)).get('type')=='result'),{})
        if result.get('outcome')!='OBSERVED' or result.get('qualified_firmware') is not True:
            raise AlpacaError('native_idle_readback_unverified')
        raw=result.get('readings',{})
        def read(key):
            item=raw.get(key,{}).get('result')
            if type(item) is not dict:
                raise AlpacaError('native_idle_readback_unverified')
            return item
        first,last=[read(key).get('mount') for key in ('device_before','device_after')]
        if (not all(isinstance(m,dict) and type(m.get('tracking')) is bool and m.get('move_type')=='none'
                    and type(m.get('close')) is bool and type(m.get('equ_mode')) is bool for m in (first,last))
                or any(first[key]!=last[key] for key in ('close','equ_mode','tracking'))
                or last['tracking'] and tracking_target is None):
            raise AlpacaError('native_mount_idle_unverified')
        views=read('view')
        if set(views)-{'View','SecondView'} or any(
                not isinstance(view,dict) or view.get('state') not in ('idle','cancel','complete')
                for view in views.values()) or read('camera').get('state')!='idle':
            raise AlpacaError('native_view_or_camera_not_idle')
        if last['tracking']:
            view=views.get('View',{})
            if view.get('state')!='cancel' or view.get('mode')!='none' or view.get('target_name')!=tracking_target:
                raise AlpacaError('native_canceled_target_unverified')
        return dict(arm_stowed=last['close'],tracking=last['tracking'],equatorial=last['equ_mode'],camera_idle=True)

    def _pointing_action(self,value,*,observing=False,equatorial=False,independent_observe=False,correction=None):
        from uuid import uuid4
        action=value['action'];service=self.service
        common={'action','id','supervised','no_other_controller','clearance_confirmed','outdoor_setup_confirmed'}
        independent = independent_observe or not observing and getattr(service,'independent_pointing_proof',False)
        indoor = not observing and independent and getattr(service,'indoor_pointing_proof',False)
        setup = 'indoor_setup_confirmed' if indoor else 'outdoor_setup_confirmed'
        common.remove('outdoor_setup_confirmed')
        common.add(setup)
        fields={'motion_pointing_prepare':common|{'target_id'},
                'motion_pointing_tracking':common|{'enabled','confirmation'},
                'motion_pointing_execute':common|{'target_id','review_id','confirmation'},
                'motion_pointing_initialize':common|{'target_id','review_id','confirmation','native_effects_confirmed'},
                'motion_pointing_stop':{'action','id'},
                'motion_pointing_confirm':{'action','id','operation_id','observation'}}
        if action not in fields or set(value)!=fields[action]:raise ValueError('Exact attended pointing fields required')
        if correction is not None and (not independent_observe or action not in ('motion_pointing_prepare','motion_pointing_execute')):
            raise PermissionError('Sky correction requires the owning independent pointing worker.')
        if independent and action == 'motion_pointing_initialize':
            raise PermissionError('This profile qualifies onboard Alpaca only.')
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
                if self.state.get('command')=='native_initialization' and service._live.owns(record):
                    # Explicit Human confirmation resumes the existing visible-view
                    # GET observer; no hidden polling or renewed authority is invented.
                    service._session.automatic=True;service._session.paused=False
                for receipt in self.pointing_receipts:
                    if receipt.get('operation_id')==value['operation_id'] and receipt.get('action') in ('motion_pointing_execute','motion_pointing_initialize'):
                        receipt.update(physically_confirmed=True,observed_at=self.state['observed_at'])
                return service.snapshot()
            if action=='motion_pointing_stop':
                native_stop=self.state.get('command')=='native_initialization'
                phases=('preparing','executing','observing_target','awaiting_pointing_confirmation','uncertain') if native_stop else ('executing','observing_target','awaiting_pointing_confirmation','uncertain')
                if (self.state.get('profile_id')!=record['id'] or self.state.get('command') not in ('target_goto','native_initialization')
                        or self.state['phase'] not in phases or self.abort_receipt is not None):
                    raise PermissionError('One abort for this pending or uncertain GoTo only')
                if not service._live.owns(record):raise PermissionError('Mount ownership is unresolved; no abort sent')
                self.abort_receipt=dict(state='requested',at=utc(),acknowledged=False,operation_id=self.state.get('operation_id'))
                self.state.update(phase='uncertain',error='operator_abort_completion_unverified')
                if native_stop:
                    if (self.state.get('native_result') or {}).get('cancel_requests'):
                        self.abort_receipt=None;raise PermissionError('The native cancellation allowance was already used')
                    self.native_cancel_requested.set()
                    if self.native_process is not None and self.native_process.stdin:
                        try:
                            self.native_process.stdin.write('{"cancel":true}\n');self.native_process.stdin.flush();self.native_cancel_delivered=True
                        except (OSError,ValueError):self.abort_receipt['error']='native_cancel_delivery_unverified'
                    elif (self.state.get('job') or {}).get('state')!='running':
                        if service._hardware_lease is not None:raise PermissionError('Another hardware operation is active')
                        service._begin_hardware()
                        self.abort_thread=Thread(target=self._native_pointing_abort,args=(record,),daemon=True)
                        try:self.abort_thread.start()
                        except Exception:
                            service._end_hardware();self.abort_receipt['state']='uncertain';raise RuntimeError('Native cancellation worker unavailable') from None
                    return service.snapshot()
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
                    service._native_arm.unsafe() or service._native_arm.busy() or camera_safety_blocks or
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
            else:
                prepared=self.pointing_preparation
                initialization=action=='motion_pointing_initialize'
                expected_confirmation = 'ONE NATIVE INITIALIZATION' if initialization else 'ONE SUPERVISED GOTO'
                if indoor and action=='motion_pointing_execute' and value['confirmation']=='ONE DIRECT INDOOR GOTO':
                    expected_confirmation = 'ONE DIRECT INDOOR GOTO'
                if (self.pointing_used and not observing or not prepared or prepared['profile_id']!=record['id'] or
                        prepared.get('equatorial',False) is not equatorial or prepared.get('correction') != correction or
                        value['target_id']!=prepared['target_id'] or value['review_id']!=prepared['id'] or
                        time.monotonic()-prepared['created_mono']>=60 or value['confirmation']!=expected_confirmation):
                    raise PermissionError('Fresh matching target review and exact one-GoTo confirmation required')
                if initialization and value['native_effects_confirmed'] is not True:
                    raise PermissionError('Explicit native movement/internal imaging/settings/cancel consent required')
                command='native_initialization' if initialization else 'target_goto'
            service._begin_hardware();service._session.paused=True;service._session.automatic=False
            self.cancel=Event();self.abort_receipt=None
            self.native_cancel_requested=Event()
            self.native_cancel_delivered=False
            previous=deepcopy(self.state.get('previous_pointing_receipt') or self.state) if recovering_off else None
            self.state.update(phase='preparing',profile_id=record['id'],command=command,kind='pointing',previous_pointing_receipt=previous,
                operation_id=uuid4().hex,error=None,api_accepted=False,logical_complete=False,physically_confirmed=False,
                equatorial=equatorial,history=[],retained_pointing_marker=recovering_off,before=None,after=None,
                verification=None,command_coordinates=None,reported_separation_degrees=None,job=dict(state='running',action=action,requests=0,started_at=utc()))
            self.state.update(native_result=None,native_progress=None)
            self.thread=Thread(target=self._run_pointing,args=(record,deepcopy(value)),kwargs={'observing':observing,'independent_observe':independent_observe,'correction':correction},daemon=True)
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
                data=ack(raw.pointing_command(AlpacaEndpoint(record['ip'],record['port']),'abortslew',{},200,3),200)
            if raw.closed is not True or data['ErrorNumber']:raise AlpacaError('abort_acknowledgement_failed')
            with self.service.lock:self.abort_receipt.update(state='acknowledged',acknowledged=True,received_at=utc())
        except Exception:
            with self.service.lock:self.abort_receipt.update(state='uncertain',error='abort_outcome_unverified')
        finally:
            with self.service.lock:
                self.pointing_receipts=(self.pointing_receipts+[dict(action='motion_pointing_stop',command='abortslew',**deepcopy(self.abort_receipt))])[-8:]
        # An acknowledgement does not prove stopped motion; the original guard
        # remains until explicit stationary readback / Human reconciliation.

    def _native_pointing_abort(self,record):
        from .native_initialization_control import helper
        try:
            if not self.service._live.owns(record):raise AlpacaError('mount_ownership_lost')
            result=helper(self,record,self.state['native_task'],cancel=True)
            if (type(result.get('cancel_requests')) is not int or result['cancel_requests']!=1
                    or result.get('start_requests')!=0 or result.get('settings_requests')!=0):
                raise AlpacaError('native_cancel_receipt_unverified')
            with self.service.lock:
                receipt=result.get('cancel_receipt') or {}
                self.abort_receipt.update(state='acknowledged' if receipt.get('acknowledged') is True else 'uncertain',
                                          acknowledged=receipt.get('acknowledged') is True,result=result,received_at=utc())
        except Exception:
            with self.service.lock:self.abort_receipt.update(state='uncertain',error='native_cancel_outcome_unverified')
        finally:
            with self.service.lock:
                self.pointing_receipts=(self.pointing_receipts+[dict(action='motion_pointing_stop',command='native_view_cancel',**deepcopy(self.abort_receipt))])[-8:]
                self.service._end_hardware()

    def _run_pointing(self,record,value,*,observing=False,independent_observe=False,correction=None):
        from datetime import datetime,timezone
        from .settings import SettingsStore
        from .pointing_parameters import outdoor_geometry
        action=value['action'];service=self.service;raw=None;mutated=False;count=0;rows=[]
        independent = independent_observe or not observing and getattr(service,'independent_pointing_proof',False)
        indoor = not observing and independent and getattr(service,'indoor_pointing_proof',False)
        direct = action=='motion_pointing_execute' and (independent_observe or indoor and value['confirmation']=='ONE DIRECT INDOOR GOTO')
        deadline=time.monotonic()+(260 if action=='motion_pointing_initialize' else 150 if action=='motion_pointing_execute' else 45)
        endpoint=AlpacaEndpoint(record['ip'],record['port'])
        def publish(**changes):
            with service.lock:self.state.update(changes)
        def check():
            if self.cancel.is_set():raise AlpacaError('operator_stop_completion_unverified')
            if service._stopped or time.monotonic()>=deadline or count>=150:raise AlpacaError('pointing_deadline_or_request_limit')
            if not service._live.owns(record):raise AlpacaError('mount_ownership_lost')
        def request(member,*,kind='telescope',number=0,parameters=None,management=False):
            nonlocal count,mutated
            check();count+=1
            path=member if management else f'/api/v1/{kind}/{number}/'+member
            row=dict(method='GET' if parameters is None else 'PUT',path=path,at=utc(),error_number=None);rows.append(row)
            with service.lock:self.state['history']=deepcopy(rows);self.state['job']['requests']=count
            timeout=min(3,deadline-time.monotonic())
            if parameters is None:
                data=_envelope(raw.get(endpoint,path+('' if management else '?'+urlencode(dict(ClientID=4262,ClientTransactionID=count))),timeout),0 if management else count)
            else:
                with self.pointing_dispatch:
                    check()
                    mutated=True
                    self._invalidate_pointing(record,('tracking','slewing') if member=='tracking' else ('tracking','slewing','rightascension','declination','altitude','azimuth'))
                    data=ack(raw.pointing_command(endpoint,member,parameters,count,timeout),count)
            row['error_number']=data['ErrorNumber']
            if raw.closed is not True:raise AlpacaError('pointing_transport_closure_unverified')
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
            if kind=='telescope' and member not in ('sitelatitude','sitelongitude','siteelevation','doesrefraction','utcdate'):
                from .alpaca import AlpacaResult
                with service.lock:
                    if member=='connected' and result is True:service._live._renew(record,service._live.links[record['id']])
                    service._inspector.property_readback(record,kind,number,member,AlpacaResult('success',
                        'synthetic_fixture' if raw.fixture_only else 'native_http_observation',path,value=result,
                        error_number=0,client_transaction_id=count,server_transaction_id=data.get('ServerTransactionID'),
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
            if request('interfaceversion')!=3 or request('driverversion')!='1.3.1-1':raise AlpacaError('pointing_driver_changed')
            stopping_tracking=action=='motion_pointing_tracking' and value['enabled'] is False
            members=('connected','slewing','tracking','cansettracking') if stopping_tracking else ('connected','slewing','tracking','atpark','alignmentmode','equatorialsystem','cansettracking','canslewasync')
            baseline={m:request(m) for m in members}
            if baseline['connected'] is not True or baseline['slewing'] is not False:raise AlpacaError('pointing_mount_not_stationary_connected')
            equatorial=self.state.get('equatorial') is True
            modes=(1,2) if equatorial else (0,)
            if not stopping_tracking and (baseline['alignmentmode'] not in modes or baseline['equatorialsystem']!=1):
                raise AlpacaError('pointing_driver_eq_mode_unverified' if equatorial else 'pointing_test_requires_altaz_and_frame_1')
            if independent_observe and not stopping_tracking:
                if not baseline['cansettracking'] or not request('canpark'):
                    raise AlpacaError('independent_pointing_requires_tracking_stop_and_park')
            can_clear_park = direct or independent and action in ('motion_pointing_prepare','motion_pointing_tracking')
            if not stopping_tracking and baseline['atpark'] is not False and not can_clear_park:
                raise AlpacaError('pointing_requires_logically_unparked_mount')
            for n in (0,1):
                camera_connected=request('connected',kind='camera',number=n)
                if camera_connected and request('camerastate',kind='camera',number=n)!=0:raise AlpacaError('pointing_camera_active')
                if camera_connected and not (action=='motion_pointing_tracking' and value['enabled'] is False):raise AlpacaError('disconnect_cameras_before_pointing_test')
            publish(before=baseline)
            if stopping_tracking:
                # Stopping already-established tracking needs no new sky solution.
                geometry=None
                if observing and not independent and self.state.get('retained_pointing_marker'):
                    prior=self.state.get('previous_pointing_receipt') or {}
                    target=(prior.get('native_task') or {}).get('name')
                    if prior.get('command')!='native_initialization' or not target:
                        raise AlpacaError('native_canceled_target_unverified')
                    basis=self._native_idle_recovery(record,tracking_target=target)
                    if basis['tracking'] is not baseline['tracking'] or request('slewing') is not False:
                        raise AlpacaError('activity_during_reconciliation')
            else:
                if independent:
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
                else:
                    native=service._native_arm.state
                    if (native.get('profile_id')!=record['id'] or not native.get('qualified_firmware') or
                            not 0<=time.time()-native.get('observed_epoch',0)<120 or
                            (native.get('native_state') or {}).get('close') is not False or
                            native['native_state'].get('equ_mode') is not equatorial):
                        raise AlpacaError('pointing_requires_recent_native_open_readback')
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
                now=datetime.now(timezone.utc)
                direction = targets[0]
                if correction is not None:
                    from astropy.coordinates import SkyCoord
                    from astropy import units as u
                    reference = SkyCoord(direction['ra_hours']*u.hourangle, direction['dec_degrees']*u.deg,
                                         frame='icrs' if direction['frame']=='ICRS' else 'fk5').icrs
                    corrected = SkyCoord(correction['ra_degrees']*u.deg, correction['dec_degrees']*u.deg)
                    if reference.separation(corrected).arcminute > 20.01:
                        raise AlpacaError('optical_correction_outside_pointing_budget')
                    direction = dict(direction, frame='ICRS', ra_hours=corrected.ra.hour, dec_degrees=corrected.dec.deg)
                    if baseline['arm_position'] != 'away' or baseline['tracking'] is not True:
                        raise AlpacaError('optical_correction_requires_deployed_tracking_mount')
                geometry=outdoor_geometry(direction,{k:site[k] for k in ('latitude','longitude','elevation_m','timezone')},now)
                if not (20<=geometry['altitude_degrees']<=80 and geometry['sun_altitude_degrees']<=-6 and geometry['sun_separation_degrees']>=30):
                    raise AlpacaError('outside_first_outdoor_qualification_envelope')
                if indoor:
                    azimuth = request('azimuth')
                    delta = (geometry['azimuth_degrees']-azimuth+180)%360-180
                    if geometry['altitude_degrees'] > 35 or abs(delta) > 25:
                        raise AlpacaError('outside_indoor_encoder_proof_envelope')
                publish(target_id=target_id,target_name=targets[0]['name'],site_name=site['name'],geometry=geometry,height_context=height_context)
            if action=='motion_pointing_prepare':
                from uuid import uuid4
                with service.lock:self.pointing_preparation=dict(id=uuid4().hex,profile_id=record['id'],target_id=target_id,site_id=site['id'],site=deepcopy(site),created_mono=time.monotonic(),created_at=utc(),geometry=geometry,height_context=height_context,equatorial=equatorial,correction=correction)
                publish(phase='pointing_prepared',error=None)
            elif action=='motion_pointing_initialize':
                if site!=self.pointing_preparation['site'] or time.monotonic()-self.pointing_preparation['created_mono']>=60:
                    raise AlpacaError('pointing_review_expired_or_site_changed')
                if baseline['tracking'] is not False:raise AlpacaError('native_initialization_requires_tracking_off')
                from .pointing_parameters import native_catalogue_coordinates
                from .native_initialization_control import helper
                conversion=native_catalogue_coordinates(targets[0],{k:site[k] for k in ('latitude','longitude','elevation_m','timezone')},now)
                coords=conversion['selection'];task=dict(name=targets[0]['id'],**coords)
                self.pointing_used=True;self._mark(record['id'],'native_initialization')
                self._invalidate_pointing(record,('tracking','slewing','rightascension','declination','altitude','azimuth'))
                with service.lock:
                    service._native_arm.state.update(observed_epoch=0,observed_at=None)
                publish(phase='executing',native_task=task,command_coordinates=conversion)
                result=helper(self,record,task,publish=publish);publish(native_result=result)
                counters=('start_requests','settings_requests','cancel_requests','preview_stop_requests')
                if any(type(result.get(k)) is not int or not 0<=result[k]<=(2 if k=='settings_requests' else 1) for k in counters):
                    raise AlpacaError('native_initialization_receipt_invalid')
                mutated=bool(result['start_requests'] or result['settings_requests'])
                if result.get('cancel_requests'):
                    receipt=result.get('cancel_receipt') or {}
                    self.abort_receipt=dict(state='acknowledged' if receipt.get('acknowledged') is True else 'uncertain',
                                           acknowledged=receipt.get('acknowledged') is True,result=deepcopy(receipt))
                if self.native_cancel_requested.is_set() and not result['cancel_requests'] and result['start_requests']:
                    stopped=helper(self,record,task,cancel=True)
                    self.abort_receipt=dict(state='acknowledged' if (stopped.get('cancel_receipt') or {}).get('acknowledged') else 'uncertain',result=stopped)
                    raise AlpacaError('operator_native_cancel_requested')
                if result.get('outcome')=='BLOCKED' and not mutated:
                    self._clear();self.pointing_used=False
                    publish(phase='preflight_failed',error=result.get('error') or 'native_initialization_refused');return
                if (result.get('outcome')!='READY' or result['start_requests']!=1 or result.get('api_accepted') is not True
                        or result.get('goto_complete_reported') is not True or result.get('camera_idle_after_preview') is not True
                        or result['preview_stop_requests']!=1 or result['cancel_requests']):
                    raise AlpacaError(result.get('error') or 'native_initialization_completion_unverified')
                for _ in range(2):
                    pose={m:request(m) for m in ('connected','slewing','tracking')}
                    if pose!={'connected':True,'slewing':False,'tracking':True}:raise AlpacaError('native_initialization_alpaca_handoff_unverified')
                    pose.update({m:request(m) for m in ('rightascension','declination','altitude','azimuth')})
                    # Compare Alpaca frame 1 with the apparent target, not the
                    # distinct FK5-of-date coordinates sent on the native wire.
                    from .pointing_parameters import reported_separation_degrees
                    separation = reported_separation_degrees(pose, geometry['conversion']['selection'])
                    publish(after=pose,reported_separation_degrees=separation)
                    if separation > .25:
                        raise AlpacaError('native_initialization_reported_position_off_target')
                with service.lock:
                    # This path already checked terminal firmware evidence and two
                    # independent stationary, tracking, on-target driver reads.
                    # Do not record a Human observation when none was made.
                    verified=observing and not self.native_cancel_requested.is_set() and not self.cancel.is_set()
                    if verified:
                        self._clear()
                        service._session.automatic=True
                        service._session.paused=False
                    publish(phase='complete' if verified else 'awaiting_pointing_confirmation',
                            api_accepted=True,logical_complete=True,operator_path=observing,
                            verification='firmware_autogoto_and_current_view_camera_idle; independent sky alignment unverified',after=pose)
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
                retained=self.state.get('retained_pointing_marker')
                if not retained:self._mark(record['id'],command)
                publish(phase='executing')
                if independent and (direct or value.get('enabled') is True) and baseline['atpark']:
                    request('unpark',parameters={})
                    if (request('atpark') is not False or request('slewing') is not False
                            or request('tracking') is not False or request('athome') is not True
                            or not -90 <= request('altitude') <= -89):
                        raise AlpacaError('unpark_did_not_preserve_verified_stowed_state')
                if action=='motion_pointing_tracking':
                    request('tracking',parameters={'Tracking':value['enabled']});publish(api_accepted=True)
                    after = {member:request(member) for member in ('tracking','slewing')}
                    if after != {'tracking':value['enabled'],'slewing':False}:
                        raise AlpacaError('tracking_readback_unverified')
                    check()
                    if not retained:self._clear()
                    publish(phase='uncertain' if retained else 'complete',error='tracking_off_verified_prior_pointing_unreconciled' if retained else None,
                            after=after,logical_complete=True,verification='tracking_readback_only')
                else:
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
            publish(phase='uncertain' if mutated or self.marker.exists() else 'preflight_failed',error=str(error) if isinstance(error,AlpacaError) else 'pointing_transport_or_local_error')
        finally:
            with service.lock:
                self.state['history']=deepcopy(rows)
                if self.cancel.is_set() and mutated:self.state.update(phase='uncertain',error='operator_stop_completion_unverified')
                self.state['job'].update(state='complete',requests=count,finished_at=utc())
                receipt={k:deepcopy(self.state.get(k)) for k in ('operation_id','profile_id','command','source','phase','error','api_accepted','logical_complete','physically_confirmed','verification','command_coordinates','reported_separation_degrees','before','after','history','job','native_result','native_progress')}
                receipt['action']=action;self.pointing_receipts=(self.pointing_receipts+[receipt])[-8:]
                service._end_hardware()

    def shutdown(self):
        self.stopped=True
        self.cancel.set()
        if self.native_process is not None:
            try:self.native_process.terminate()
            except OSError:pass
        if self.abort_thread and self.abort_thread.is_alive():self.abort_thread.join(4)
        # No remote cleanup or inverse movement command, even on application exit.

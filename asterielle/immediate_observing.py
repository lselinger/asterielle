# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Backend-owned immediate observing, with explicitly separated sky sources."""

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from shutil import disk_usage
import struct
from threading import Event, RLock, Thread
from time import monotonic
from uuid import uuid4

from .imaging import ACTIVE
from .native_signer import credential_configured
from .native_sky_session import ALT_AZ_EXPOSURES, EQ_EXPOSURES, sky_task
from .personal_targets import LocalLibrary
from .settings import SettingsStore


class ObservingCancelled(Exception):
    pass


class ImmediateObserving:
    def __init__(self, telescope, imaging, *, indoor=False, eq_qualification=False, recorded_datasets=None, pulse=None, preservation=None):
        self.telescope = telescope
        self.imaging = imaging
        self.preservation = preservation
        self.pulse = pulse
        self.pulse_timings = {}
        self.pulse_storage_at = None
        self.indoor = indoor
        self.eq_qualification = eq_qualification
        self.lock = RLock()
        self.worker = None
        self.stop = Event()
        self.closed = False
        self.hardware_reserved = Event()
        self.adapter = None
        self.steering_intent = None
        self.synthetic_preview = None
        self.field_reference = None
        self.recorded_datasets = recorded_datasets or {}
        from .storage import Paths
        legacy_recordings = Path(telescope.directory) / 'recorded-sky'
        self.recorded_root = (legacy_recordings if legacy_recordings.exists() else
                              Paths.read(telescope.directory).data / 'recorded-sky')
        self.recorded_source = None
        self.recorded_previews = {}
        self.recorded_history = None
        self.state = dict(source=None, phase='disconnected', target=None, error=None)

    def snapshot(self, *, all_recordings=False):
        with self.lock:
            state = deepcopy(self.state)
            state['busy'] = bool(self.worker and self.worker.is_alive())
            state['indoor_available'] = self.indoor
            state['can_verify_field'] = bool(self.field_reference and self.field_reference[0] == state.get('id')
                                             and state['phase'] == 'stopped' and state['source'] in ('alpaca','recorded'))
            record = getattr(self.adapter, 'record', None)
            host = record.get('ip') if isinstance(record, dict) else None
            state['native_signer_configured'] = credential_configured(self.telescope.directory, host=host)
            state['eq_qualification'] = self.eq_qualification
            state['recovery_profile'] = None if state['source'] in ('simulator','recorded') else self.residual_mount()
            if state.get('source') == 'alpaca' and self.adapter:
                state['camera_link'] = self.adapter.link_state()
                state['mount_link'] = self.adapter.link_state(mount=True)
                state['independent_pointing_available'] = self.adapter.catalogue_pointing
                state['motion_stop_check'] = (state['phase'] == 'action_required'
                                              and self.telescope._motion.can_check_stop(self.adapter))
            if state.get('source') == 'telescope':
                state['telescope_link'] = 'Checking connection'
                if self.telescope.lock.acquire(blocking=False):
                    try:
                        state['telescope_link'] = self.telescope.hud_snapshot()['connection']
                    finally:
                        self.telescope.lock.release()
            if self.recorded_datasets:
                state['recorded_datasets'] = [{'id':key,'name':value[0]} for key,value in self.recorded_datasets.items()]
            if self.preservation:
                rows = self.preservation.collections()
                if rows:
                    available = self.preservation.mounted()
                    for row in rows:
                        _, products = self.preservation.paths(row)
                        state.setdefault('recorded_datasets', []).append(dict(
                            id=row['id'], name=row['name'], preserved_native=True, available=available,
                            original_count=row['originals'], expected=row['expected'], acquired_at=row['date'],
                            replayable=bool(row['originals'] and row['expected']==row['originals']),
                            native_products=list(products), native_metadata=row.get('metadata',{})))
            if self.recorded_history is None:
                from .recorded_sky import history
                self.recorded_history = history(self.recorded_root)
            if self.recorded_history:
                state['recorded_history'] = deepcopy(self.recorded_history if all_recordings else self.recorded_history[:12])
            if self.recorded_source is not None and (state['source']=='recorded' or state.get('independent_stack')):
                state['stats'] = dict(state.get('stats') or {}, **self.recorded_source.snapshot())
                state['stats']['elapsed_seconds'] = round(monotonic() - self.recorded_started, 1)

            return state

    def residual_mount(self):
        """A matching old record identifies a link to inspect, never its firmware owner."""
        service = self.telescope
        with service.lock:
            for owner in (service._live, service._equipment.owner('camera', 0)):
                try:
                    marker = owner.marker_data()
                    if marker is None:
                        continue
                    record = service._record(marker['profile_id'])
                except (OSError, ValueError, RuntimeError, KeyError):
                    continue
                if (record['id'] == service._store['selected_id'] and record['model_key'] == 's30-pro'
                        and (record['ip'],record['port']) == (marker.get('ip'),marker.get('port'))
                        and owner.ownership(record)['requires_reconciliation']):
                    return record['id']
            return None

    def publish(self, **changes):
        with self.lock:
            previous = self.state['phase']
            self.state.update(changes)
            if 'storage_free_mib' in changes:
                self.pulse_storage_at = monotonic()
            if self.pulse and self.state.get('source') != 'recorded' and self.state['phase'] != previous:
                self.pulse.event(self.state['phase'], source=self.state.get('source'))

    def pulse_snapshot(self):
        if not self.lock.acquire(blocking=False):
            return {}
        try:
            source = self.state.get('source')
            busy = bool(self.worker and self.worker.is_alive())
            result = {'phase':self.state['phase'], 'worker_active':busy}
            if source and self.state['phase'] != 'disconnected':
                result['source'] = source
            stats = self.state.get('stats') or {}
            from .pulse import scalars
            independent = source == 'recorded' or self.state.get('independent_stack')
            if independent and isinstance(stats.get('final_integration'), str):
                result['final_integration'] = stats['final_integration']
                result.update(scalars(stats, ('rejected_pixel_samples','rejection_fraction',
                                              'integration_processing_seconds','trail_rejected','cloud_rejected')))
            if not busy and self.state['phase'] not in ('ready', 'tracking', 'acquired'):
                if independent and self.state.get('recorded_outcome'):
                    result['outcome'] = self.state['recorded_outcome']
                return result
            target = self.state.get('observing_target') or self.state.get('target') or {}
            if isinstance(target.get('name'), str):
                result['target'] = target['name'][:120]
            settings = self.state.get('settings') or {}
            observed = self.state.get('recorded_frame') or {}
            result.update(scalars(stats, ('accepted','rejected','processed','delivered','discovered',
                                           'integration_seconds','queue_depth','queue_limit','queue_peak',
                                           'backpressure_seconds','cadence_seconds','processing_mean_seconds')))
            result.update(scalars(settings, ('seconds',)))
            if self.state.get('mount_mode') in ('EQ','Alt/Az'):
                result['mount_mode'] = self.state['mount_mode']
            free = self.state.get('storage_free_mib')
            if (source == 'telescope' and self.pulse_storage_at is not None
                    and monotonic()-self.pulse_storage_at < 60 and type(free) in (int,float)):
                result['storage_free_mib'] = free
                total = self.state.get('storage_total_mib')
                if type(total) in (int,float):
                    result['storage_total_mib'] = total
            if independent:
                if self.recorded_source:
                    result.update(scalars(self.recorded_source.snapshot(),
                        ('delivered','discovered','queue_depth','queue_limit','queue_peak',
                         'backpressure_seconds','cadence_seconds','arrival_interval_ms')))
                result.update(self.pulse_timings)
                result.update(scalars(observed, ('exposure_seconds','registration_rms_px','matched_stars')))
                if source == 'recorded':
                    result['speed'] = self.state['replay_speed']
            return result
        finally:
            self.lock.release()

    def pulse_recorded_timing(self, **values):
        if self.pulse:
            with self.lock:
                self.pulse_timings.update(values)

    def stop_current(self, session):
        with self.lock:
            if (type(session) is not str or self.state.get('id')!=session
                    or self.state['phase'] not in ('preparing','acquiring','focusing','imaging','aligning','stopping')):
                raise PermissionError('That observing session is no longer active')
            self.action({'action':'stop'})

    def equipment_auto(self, profile_id, enabled):
        from .alpaca_observing import AlpacaCamera

        with self.lock:
            if (self.closed or not self.hardware_reserved.is_set() or not isinstance(self.adapter, AlpacaCamera)
                    or self.adapter.key != profile_id or self.state['phase'] not in ('ready','stopped','failed')
                    or self.worker and self.worker.is_alive()):
                raise PermissionError('Finish the active Observe operation before changing automatic readings.')
            return self.telescope._session.action(
                dict(action='session_auto', id=profile_id, enabled=enabled), observing=True)

    def action(self, value, *, equipment_profile=None):
        action = value.get('action')
        fields = {
            'connect': {'source', 'profile_id'},
            'recover': {'profile_id', 'setup_confirmed'},
            'disconnect': set(),
            'level': set(),
            'target': {'target_id'},
            'goto': {'setup_confirmed', 'settings'},
            'image': {'setup_confirmed', 'settings'},
            'verify_stack': {'verified'},
            'mount_mode': {'mode','setup_confirmed'},
            'polar_align': {'recheck','setup_confirmed'},
            'stop': set(),
            'recorded_start': {'dataset','speed'},
            'field_capture': {'seconds','count'},
            'field_goto': {'setup_confirmed'},
            'field_image': {'setup_confirmed','seconds','count','autofocus'},
            'verify_field': {'session_id', 'expected_target'},
            'field_abort': set(),
            'field_check': set(),
            'field_location': {'timezone'},
            'field_stow': {'attended'},
            'field_close_arm': {'attended'},
            'field_open_arm': {'attended'},
            'field_stop_arm': set(),
            'field_check_stop': set(),
            'field_nudge': {'axis', 'degrees'},
            'field_stop_nudge': set(),
            'field_steering_start': {'gesture'},
            'field_steering_update': {'gesture','sequence','x','y'},
            'field_steering_stop': {'gesture'},
            'field_accessory': {'kind','selection'},
        }
        optional = {'reject_trails','reject_clouds'} if action == 'recorded_start' else {'source'} if action == 'recover' else set()
        if action not in fields or set(value)-optional != fields[action] | {'action'}:
            raise ValueError('Choose a supported observing action.')
        with self.lock:
            if self.closed:
                raise RuntimeError('The observing service is shutting down.')
            busy = self.worker and self.worker.is_alive()
            if action in ('field_steering_update', 'field_steering_stop'):
                intent = self.steering_intent
                if (not busy or not intent or self.state['phase'] != 'nudging'
                        or self.state['source'] != 'alpaca' or intent.gesture != value['gesture']
                        or equipment_profile != self.adapter.key):
                    return {'active': False}
                if action == 'field_steering_stop':
                    intent.ended.set()
                    self.stop.set()
                    self.publish(status='Stopping · verifying mount position')
                    return {'active': False}
                return {'active': intent.update(value['sequence'], value['x'], value['y']),
                        'position': self.state.get('steering_position')}
            if action == 'field_stop_arm':
                if (not busy or self.state['source']!='alpaca' or self.state['phase'] not in ('deploying','stopping_arm')
                        or equipment_profile is not None and self.adapter.key != equipment_profile):
                    raise PermissionError('There is no matching arm preparation to stop.')
                self.stop.set()
                self.publish(phase='stopping_arm',status='Stopping arm and verifying encoder position')
                return self.snapshot()
            if action == 'field_stop_nudge':
                if (not busy or self.state['source'] != 'alpaca' or self.state['phase'] != 'nudging'
                        or equipment_profile is not None and self.adapter.key != equipment_profile):
                    raise PermissionError('There is no matching directional movement to stop.')
                self.stop.set()
                self.publish(status='Stopping · verifying mount position')
                return self.snapshot()
            if action == 'field_abort':
                if (not busy or self.state.get('source') != 'alpaca' or not self.state.get('independent_stack')
                        or self.state['phase'] not in ('preparing','imaging','stopping')):
                    raise PermissionError('There is no active independent camera exposure.')
                self.adapter.abort.set()
                self.stop.set()
                self.publish(phase='stopping',status='Verifying camera completion')
                return self.snapshot()
            if action == 'stop':
                if busy and self.state['phase'] in ('preparing', 'acquiring', 'focusing', 'imaging', 'aligning', 'stopping'):
                    self.stop.set()
                    self.publish(phase='stopping', status=None)
                return self.snapshot()
            if busy:
                raise RuntimeError('Wait for the current operation or press Stop.')
            if action == 'verify_field':
                session = self.state.get('id')
                if (session != value['session_id'] or self.state['source'] not in ('alpaca','recorded')
                        or self.state['phase'] != 'stopped' or not self.field_reference or self.field_reference[0] != session):
                    raise PermissionError('Choose a completed camera or Recorded Sky session with an accepted exposure.')
                expected = value['expected_target']
                if type(expected) is not str or len(expected) > 100:
                    raise ValueError('Choose a fixed catalogue target or leave the native FITS pointing selected.')
                target = self.target(expected.strip()) if expected.strip() else self.state.get('target')
                self.publish(field_solution={'state':'checking'})
                self.start(self.verify_field, self.field_reference[1], self.field_reference[2], target)
                return self.snapshot()
            if action == 'recorded_start':
                return self.start_recorded(value['dataset'], value['speed'],
                                           value.get('reject_trails', True), value.get('reject_clouds', False))
            if self.state['source'] == 'recorded':
                if action == 'disconnect':
                    self.state = dict(source=None, phase='disconnected', target=None, error=None)
                    self.recorded_previews = {}
                    return self.snapshot()
                raise PermissionError('Leave Recorded Sky before using telescope or target controls.')
            if action == 'field_check_stop':
                from .alpaca_observing import AlpacaCamera

                adapter = self.adapter
                if (not isinstance(adapter, AlpacaCamera) or equipment_profile not in (None, adapter.key)
                        or self.state['phase'] != 'action_required'
                        or not self.telescope._motion.can_check_stop(adapter)):
                    raise PermissionError('There is no matching movement to check on this observatory.')

                def check_stop():
                    pose = self.telescope._motion.check_stop(adapter)
                    if -89 < pose['altitude'] < 0:
                        adapter.stopped_arm_altitude = pose['altitude']
                    self.hardware_reserved.set()
                    adapter.connect()
                    self.publish(phase='ready', status='Mount stationary', tracking=False,
                                 arm_evidence='Arm stopped · position verified. Use Close Arm if partially open.')

                self.publish(status='Checking the mount position', error=None)
                self.start(check_stop)
                return self.snapshot()
            if action == 'field_steering_start':
                from .alpaca_observing import AlpacaCamera
                from .axis_steering import SteeringIntent

                gesture = value['gesture']
                if (not isinstance(self.adapter, AlpacaCamera) or self.state['phase'] not in ('ready', 'stopped')
                        or equipment_profile != self.adapter.key
                        or type(gesture) is not str or len(gesture) != 32
                        or any(char not in '0123456789abcdef' for char in gesture)):
                    raise PermissionError('Connect an idle Alt/Az telescope before steering.')
                intent = SteeringIntent(gesture)
                self.steering_intent = intent

                def steer():
                    try:
                        self.adapter.steer(intent)
                        self.publish(phase='ready', status='Mount stationary')
                    finally:
                        intent.ended.set()

                self.publish(phase='nudging', status='Checking before moving', error=None,
                             hardware_prepared=False, acquired_target=None, steering_position=None)
                self.start(steer)
                return {'active': True}
            if action == 'field_nudge':
                from .alpaca_observing import AlpacaCamera
                axis, degrees = value['axis'], value['degrees']
                if (not isinstance(self.adapter, AlpacaCamera) or self.state['phase'] not in ('ready', 'stopped')
                        or equipment_profile is not None and self.adapter.key != equipment_profile
                        or type(axis) is not int or axis not in (0, 1)
                        or type(degrees) not in (int, float) or degrees not in (-.5, .5)):
                    raise PermissionError('Connect an idle Alt/Az telescope and choose a half-degree direction.')
                def nudge():
                    self.adapter.nudge(axis, degrees)
                    self.publish(phase='ready', status='Mount stationary')
                self.publish(phase='nudging', status='Checking before moving', error=None,
                             hardware_prepared=False, acquired_target=None)
                self.start(nudge)
                return self.snapshot()
            if action == 'field_open_arm':
                from .alpaca_observing import AlpacaCamera
                if (not isinstance(self.adapter,AlpacaCamera) or value['attended'] is not True
                        or self.state['phase'] not in ('ready','stopped','failed')
                        or equipment_profile is not None and self.adapter.key != equipment_profile):
                    raise PermissionError('Connect the telescope and confirm the arm path is clear.')
                def open_field_arm():
                    result = self.adapter.open_arm()
                    evidence = {
                        'open': 'Arm open · stationary encoder verified',
                        'stopped': 'Arm stopped · position verified',
                        'interrupted': 'Arm stopped after a connection interruption · position verified. Use Close Arm to fold.',
                    }
                    self.publish(phase='ready',status=None,arm='open' if result == 'open' else None,
                                 tracking=False,arm_evidence=evidence[result])
                self.publish(phase='deploying',status='Checking the folded arm',error=None,arm_evidence=None,stow_evidence=None)
                self.start(open_field_arm)
                return self.snapshot()
            if action in ('field_stow', 'field_close_arm'):
                from .alpaca_observing import AlpacaCamera
                keep_connected = action == 'field_close_arm'
                if (not isinstance(self.adapter, AlpacaCamera) or type(value['attended']) is not bool
                        or self.state['phase'] not in ('ready','stopped','failed')
                        or equipment_profile is not None and self.adapter.key != equipment_profile
                        or keep_connected and value['attended'] is not True):
                    raise PermissionError('Finish the capture and confirm clearance before stowing.')
                def stow_field():
                    self.adapter.stow(clearance_confirmed=value['attended'], keep_connected=keep_connected)
                    if keep_connected:
                        self.publish(phase='ready', status=None, tracking=False, arm='stowed', arm_evidence=None, hardware_prepared=False,
                                     acquired_target=None,
                                     stow_evidence='Stationary home verified')
                        return
                    self.adapter = None
                    self.hardware_reserved.clear()
                    self.publish(phase='disconnected',source=None,status=None,tracking=None,
                                 arm=None,arm_evidence=None,stow_evidence='Stationary home verified · interfaces released')
                self.publish(phase='stowing',status='Checking mount before stow',error=None)
                self.start(stow_field)
                return self.snapshot()
            if action == 'field_check':
                from .alpaca_observing import AlpacaCamera
                if not isinstance(self.adapter, AlpacaCamera):
                    raise PermissionError('Connect the independent camera first.')
                if equipment_profile is not None and (
                        self.adapter.key != equipment_profile or not self.hardware_reserved.is_set()
                        or self.state['phase'] not in ('ready', 'stopped', 'failed', 'action_required')):
                    raise PermissionError('Read the idle telescope from its controlling Observe session.')
                self.publish(error=None)
                self.start(self.adapter.check_link)
                return self.snapshot()
            if action == 'field_location':
                from .alpaca_observing import AlpacaCamera
                from .settings import timezone_name
                if (not isinstance(self.adapter, AlpacaCamera) or not self.adapter.catalogue_pointing
                        or self.state['phase'] not in ('ready','stopped') or self.adapter.unsafe()):
                    raise PermissionError('Connect your telescope and finish any active observation first.')
                zone = timezone_name(value['timezone'])
                self.publish(error=None)
                def save_site():
                    try:
                        self.save_telescope_site(zone)
                    except (OSError, ValueError, PermissionError, RuntimeError) as error:
                        self.publish(error=str(error))
                self.start(save_site)
                return self.snapshot()
            if action == 'field_accessory':
                from .alpaca_observing import AlpacaCamera
                from .onboard_accessories import Accessory
                if (not isinstance(self.adapter, AlpacaCamera) or self.state['phase'] not in ('ready','stopped')
                        or equipment_profile is not None and self.adapter.key != equipment_profile):
                    raise PermissionError('Connect the independent camera and finish acquisition first.')
                kind=value['kind']
                accessory=Accessory(self.adapter,kind)
                previous=self.state['phase']
                def run_accessory():
                    try:
                        data=accessory.run(value['selection'])
                    except (OSError,ValueError,RuntimeError) as error:
                        if self.adapter.unsafe():
                            raise
                        self.publish(phase=previous,error=str(error),status=None,**{kind:None})
                    else:
                        self.publish(phase=previous, status=None, **{kind:data})
                self.publish(phase='configuring',status='Checking '+kind,error=None)
                self.start(run_accessory)
                return self.snapshot()
            if action in ('field_goto','field_image'):
                from .alpaca_observing import AlpacaCamera
                if (not isinstance(self.adapter, AlpacaCamera) or self.state['phase'] not in ('ready','stopped')
                        or not self.adapter.catalogue_pointing):
                    raise PermissionError('Connect the independent camera and verify a supported Alt/Az mount with Check equipment.')
                target = self.state.get('target')
                if not target or value['setup_confirmed'] is not True:
                    raise PermissionError('Select a catalogue target and confirm outdoor setup and clearance.')
                config, _ = SettingsStore(self.telescope.directory).read()
                if not any(site['id'] == config['active_site_id'] for site in config['sites']):
                    raise PermissionError('Save and select your observing site in Settings before using GoTo.')
                if action == 'field_image':
                    if type(value['autofocus']) is not bool:
                        raise ValueError('Choose automatic or manual focus.')
                    return self.start_field(value['seconds'], value['count'], target=target, autofocus=value['autofocus'])

                def point_field():
                    checks = self.recorded_root / 'pointing' / uuid4().hex
                    checks.mkdir(mode=0o700, parents=True)
                    verified = self.prepare_field(target, checks)
                    self.publish(phase='ready' if verified else 'stopped', status=None)

                self.publish(phase='preparing', status='Checking site and mount', error=None, commanded_target=None,
                             verified_field_target=None, field_solution=None)
                self.start(point_field)
                return self.snapshot()
            if action == 'field_capture':
                return self.start_field(value['seconds'], value['count'])
            if self.state['source']=='alpaca' and action not in ('connect','disconnect','target'):
                raise PermissionError('The independent camera images its current field. Guided pointing needs a qualified mount connection.')
            if action in ('mount_mode','polar_align'):
                if not self.adapter or self.state['phase'] not in ('ready','stopped'):
                    raise PermissionError('Connect and stop the current observation before changing the mount setup.')
                real=self.state['source']=='telescope'
                if real and not self.eq_qualification:
                    raise PermissionError('Native EQ adjustment is available only in the isolated qualification profile.')
                if real and value['setup_confirmed'] is not True:
                    raise PermissionError('Confirm the physical mount setup, night sky and clear alignment path.')
                if action=='mount_mode':
                    if value['mode'] not in ('Alt/Az','EQ'):
                        raise ValueError('Choose Alt/Az or EQ.')
                    self.publish(phase='preparing',alignment=None,error=None,status='Changing mount mode')
                    self.start(self.change_mount_mode,value['mode'])
                else:
                    if type(value['recheck']) is not bool or self.state.get('mount_mode')!='EQ':
                        raise PermissionError('Select EQ mode before measuring polar alignment.')
                    if value['recheck'] and not self.state.get('alignment'):
                        raise PermissionError('Take a three-point measurement before rechecking.')
                    self.publish(phase='aligning',alignment=None,error=None,status='Measuring polar alignment')
                    self.start(self.measure_alignment,value['recheck'])
                return self.snapshot()
            if action == 'verify_stack':
                if (self.state.get('source')!='telescope' or self.state['phase']!='stopped'
                        or self.state.get('stack_ready') is not True or value['verified'] is not True):
                    raise PermissionError('Inspect the first native stack and a saved telescope FITS before confirming.')
                self.adapter.verify_stack()
                self.publish(stack_ready=False,imaging_unlocked=True,error=None)
                return self.snapshot()
            if action == 'target':
                target = self.target(value['target_id'])
                self.publish(target=target, error=None, **self.visibility(target))
                return self.snapshot()
            if action == 'recover':
                key = self.residual_mount()
                if (not key or value['profile_id']!=key or value['setup_confirmed'] is not True
                        or self.state['source']=='simulator'):
                    raise PermissionError('Confirm other controllers are closed before recovering a recorded connection.')
                source = value.get('source', 'telescope')
                if source not in ('telescope','alpaca'):
                    raise ValueError('Choose independent or native telescope recovery.')
                if source == 'alpaca':
                    from .alpaca_observing import AlpacaCamera
                    self.adapter = AlpacaCamera(self, key)
                else:
                    self.adapter = HardwareSky(self, key, emulate_sky=self.indoor)
                self.hardware_reserved.set()
                self.publish(source='alpaca' if source == 'alpaca' else 'indoor' if self.indoor else 'telescope', phase='recovering',
                             error=None, status=None, tracking=None, hardware_prepared=False, acquired_target=None)
                self.start(self.recover)
                return self.snapshot()
            if action == 'connect':
                if self.adapter:
                    if (self.state['source'] == value['source'] == 'alpaca'
                            and self.adapter.key == value['profile_id']
                            and self.state['phase'] in ('failed', 'action_required')):
                        self.hardware_reserved.set()
                        self.publish(phase='connecting', error=None, status=None)
                        self.start(self.connect)
                        return self.snapshot()
                    raise RuntimeError('Disconnect the current telescope before changing source.')
                source = value['source']
                if source not in ('simulator', 'telescope', 'indoor', 'alpaca') or source == 'indoor' and not self.indoor:
                    raise ValueError('This observing source is unavailable.')
                if self.indoor and source == 'telescope':
                    raise PermissionError('This isolated profile is for indoor rehearsal only.')
                if source == 'simulator':
                    if value['profile_id'] is not None:
                        raise ValueError('Simulator does not use a physical telescope profile.')
                    self.adapter = SimulatedSky(self)
                else:
                    key = value['profile_id']
                    with self.telescope.lock:
                        record = self.telescope._record(key)
                        if record['source']!='alpaca' or record['model_key']!='s30-pro':
                            raise PermissionError('Choose a verified S30 Pro.')
                        if self.telescope._store['selected_id']!=key:
                            self.telescope.action(dict(action='select', id=key))
                        self.telescope._preview_target(key, 0)
                        if source=='alpaca':
                            from .alpaca_observing import AlpacaCamera
                            self.adapter = AlpacaCamera(self, key)
                        else:
                            self.adapter = HardwareSky(self, key, emulate_sky=source == 'indoor')
                        self.hardware_reserved.set()
                self.publish(source=source, phase='connecting', error=None, status=None, tracking=None,
                             id=None, observing_target=None, commanded_target=None, pointing_evidence=None, field_simulated=False, stats=None, captures=[], preview_id=None, independent_stack=False, image_source=None, stow_evidence=None, arm_evidence=None, recorded_outcome=None,
                             native_session=None, stack_revision=None, storage_free_mib=None, storage_total_mib=None,
                             stack_ready=False,imaging_unlocked=False,filterwheel=None,focuser=None,encoder_report=None,
                             mount_mode=None,native_mount_mode=None,alignment=None,level=None,
                             hardware_prepared=False, acquisition_evidence=None, capture_evidence=None, verified_filter=None)
                self.start(self.connect)
            elif action == 'disconnect':
                if self.adapter:
                    self.publish(phase='disconnecting', error=None)
                    self.start(self.disconnect)
            elif action == 'level':
                if not isinstance(self.adapter, HardwareSky):
                    raise PermissionError('Connect a physical telescope to read its level.')
                self.start(self.adapter.level)
            else:
                target = self.state['target']
                if not self.adapter or self.state['phase'] in ('disconnected', 'action_required'):
                    raise PermissionError('Connect a ready telescope before observing.')
                if self.state['source']=='telescope' and self.state.get('mount_mode') not in ('Alt/Az','EQ'):
                    raise PermissionError('Check level to verify the mount mode before observing.')
                if not target:
                    raise ValueError('Choose a catalogue target first.')
                if value['setup_confirmed'] is not True and self.state['source'] != 'simulator':
                    raise PermissionError('Confirm the physical setup and clear movement path before observing.')
                settings = validate_settings(value['settings'], self.state.get('mount_mode'))
                self.publish(id=uuid4().hex, phase='preparing', error=None, observing_target=target,
                             settings=settings, stats=None, captures=[], preview_id=None,
                             preview_kind=None, native_session=None, status=None, capture_evidence=None,
                             archive_note=None, stack_revision=None, focus_evidence=None)
                self.synthetic_preview = None
                self.start(self.run, action == 'image', target, settings)
            return self.snapshot()

    def save_telescope_site(self, zone):
        store = SettingsStore(self.telescope.directory)
        config, _ = store.read()
        if config['active_site_id']:
            raise PermissionError('A location is already selected. To change it, open Settings.')
        observed = self.adapter.observe_mount(include_site=True)
        if (not self.adapter.catalogue_pointing
                or type(observed.get('sitelatitude')) not in (int, float)
                or type(observed.get('sitelongitude')) not in (int, float)
                or not -180 <= observed['sitelongitude'] <= 180):
            raise ValueError('The telescope could not share its location. Set your observing location in Settings.')
        site = dict(id=str(uuid4()), name='Telescope location', latitude=observed['sitelatitude'],
                    longitude=observed['sitelongitude'], elevation_m=observed.get('siteelevation',0), timezone=zone)
        config['sites'].append(site)
        config['active_site_id'] = site['id']
        store.save(config)
        self.publish(field_site_selected=site['name'], **self.visibility(self.state.get('target')))

    def prepare_field(self, target, checks):
        adapter = self.adapter
        if adapter.tracked:
            previous = self.state.get('verified_field_target')
            if not previous or previous['id'] != target['id']:
                raise PermissionError('Stow and reconnect before slewing to a different independent target.')
            return True
        verified = False
        try:
            if not adapter.point(target):
                return False
            self.publish(commanded_target=target)
            if not adapter.centre(target, checks):
                return False
            self.publish(verified_field_target=target)
            verified = True
            return True
        finally:
            if not verified and not adapter.unsafe():
                adapter.stop_tracking()

    def start_field(self, seconds, count, *, target=None, autofocus=False):
        from .alpaca_observing import AlpacaCamera, CameraSource
        from .acquisition import FIELD_SECONDS
        from .recorded_sky import integrate, supported
        if not isinstance(self.adapter, AlpacaCamera) or self.state['phase'] not in ('ready','stopped','failed'):
            raise PermissionError('Connect the independent camera before acquiring.')
        if self.adapter.unsafe():
            raise PermissionError('Resolve the camera safety stop before starting another exposure.')
        if type(count) is not int or not 1 <= count <= 12 or type(seconds) not in (int,float) or seconds not in FIELD_SECONDS:
            raise ValueError('Choose 1–12 exposures at a supported duration.')
        if not supported():
            raise RuntimeError('Install the portable Photon Engine before starting acquisition.')
        measured_target = self.state.get('verified_field_target') if self.adapter.tracked else None
        if target and self.adapter.tracked and (not measured_target or measured_target['id'] != target['id']):
            raise PermissionError('Stow and reconnect before imaging a different independent target.')
        identifier = uuid4().hex
        folder = self.recorded_root / identifier
        folder.mkdir(mode=0o700, parents=True)
        originals = folder / 'exposures'
        originals.mkdir(mode=0o700)
        self.recorded_previews = {}
        self.pulse_timings = {}
        self.recorded_started = monotonic()
        name = measured_target['name'] if measured_target else 'Camera 0 · current field'
        self.publish(id=identifier, phase='preparing', observing_target=measured_target or {'name':name},
                     stats=None, error=None, captures=[], preview_id=None, stack_revision=None, focus_evidence=None, focus_samples=None,
                     recorded_outcome=None, recorded_products=[], field_solution=None, independent_stack=True, image_source='alpaca', settings={'seconds':seconds,'count':count},
                     status='Checking telephoto camera', preview_kind='Alpaca camera · independent integration')
        adapter = self.adapter
        adapter.abort.clear()
        if self.pulse:
            self.pulse.event('field-start',source='alpaca')
        def run():
            label = name
            try:
                if target:
                    checks = self.recorded_root / 'pointing' / identifier
                    checks.mkdir(mode=0o700, parents=True)
                    if not self.prepare_field(target, checks):
                        raise ObservingCancelled()
                    if autofocus:
                        self.publish(phase='focusing', status='Measuring stellar focus')
                        if not adapter.autofocus(target, checks):
                            raise ObservingCancelled()
                    label = target['name']
                    self.publish(phase='preparing', status='Checking telephoto camera', observing_target=target)
                source = CameraSource(lambda: adapter.frame(seconds, originals), count, self.stop)
                integrate(self, 'camera0-'+adapter.key, label, source, folder, provenance='alpaca')
            finally:
                if (target or self.stop.is_set()) and not adapter.unsafe():
                    adapter.stop_tracking()
        self.start(run)
        return self.snapshot()

    def start_recorded(self, key, speed, reject_trails=True, reject_clouds=False):
        if self.adapter:
            raise PermissionError('Disconnect the Observe telescope or Simulator before replaying recorded data.')
        if type(key) is not str:
            raise ValueError('Choose a configured Recorded Sky dataset.')
        from .recorded_acquisition import SPEEDS
        from .recorded_sky import replay
        if type(speed) is not int or speed not in SPEEDS:
            raise ValueError('Choose an available recorded replay speed.')
        if type(reject_trails) is not bool or type(reject_clouds) is not bool:
            raise ValueError('Exposure checks require on/off values.')
        if key in self.recorded_datasets:
            name, folder = self.recorded_datasets[key]
        elif self.preservation:
            row = next((item for item in self.preservation.collections() if item['id']==key),None)
            if (not row or not row['originals'] or row['originals']!=row['expected'] or not self.preservation.mounted()):
                raise ValueError('This native session is incomplete or its capture destination is unavailable.')
            name, folder = row['name'], self.preservation.paths(row)[0]
        else:
            raise ValueError('Choose a configured recorded dataset.')
        session = uuid4().hex
        self.recorded_root.mkdir(mode=0o700, exist_ok=True)
        destination = self.recorded_root / session
        destination.mkdir(mode=0o700)
        self.recorded_started = monotonic()
        self.recorded_previews = {}
        self.pulse_timings = {}
        if self.pulse:
            self.pulse.event('recorded-start', {'speed':speed}, source='recorded')
        self.state = dict(source='recorded', phase='preparing', target=None, id=session,
                          observing_target={'name':name}, dataset=key, replay_speed=speed,
                          exposure_checks={'reject_trails':reject_trails,'reject_clouds':reject_clouds},
                          status='Reading FITS headers', error=None, stats=None,
                          stack_revision=None, preview_kind='Stretched display of the recorded stack')
        self.start(replay, self, key, name, folder, speed, destination, reject_trails, reject_clouds)
        return self.snapshot()

    def keep_field_reference(self, path, identity):
        with self.lock:
            self.field_reference = self.state['id'], path, identity

    def verify_field(self, path, identity, target):
        from .field_astrometry import verify
        try:
            result = verify(path, target, identity=identity)
        except (ValueError, OSError, ArithmeticError) as error:
            result = {'state':'unverified','reason':str(error)}
        self.publish(field_solution=result)

    def recorded_progress(self, label):
        with self.lock:
            self.publish(status=label)

    def recorded_frame(self, preview, count, stats, frame):
        with self.lock:
            if preview and count and str(count) not in self.recorded_previews:
                self.recorded_previews[str(count)] = preview
                while len(self.recorded_previews) > 3:
                    del self.recorded_previews[next(iter(self.recorded_previews))]
            self.publish(phase='stopping' if self.stop.is_set() else 'imaging', stats=stats,
                         stack_revision=count or None, recorded_frame=frame)

    def recorded_finished(self, outcome, error, products, summary_stats):
        with self.lock:
            self.recorded_source = None
            self.recorded_history = None
            self.publish(phase='failed' if error else 'stopped', status=None, error=error,
                         recorded_outcome=outcome, recorded_products=products, stats=summary_stats)
            if self.pulse:
                prefix='field-' if self.state['source']=='alpaca' else 'recorded-'
                self.pulse.event(prefix+outcome, summary_stats, source=self.state['source'])

    def start(self, task, *args):
        self.stop = Event()
        self.worker = Thread(target=self.execute, args=(task, args), daemon=True, name='immediate-observing')
        self.worker.start()

    def execute(self, task, args):
        try:
            if self.state.get('source') == 'alpaca':
                # The Alpaca poll may hand its lease to the optional native
                # sampler. Let any already admitted read finish before use.
                deadline = monotonic() + 12
                with self.telescope.lock:
                    session = self.telescope._session
                    reading = session.thread if session.busy() and session.job['action'] in (
                        'session_poll','session_observe_poll') else None
                if reading:
                    reading.join(max(0, deadline-monotonic()))
                    if reading.is_alive():
                        raise RuntimeError('The current equipment reading is still finishing. Try again shortly.')
                with self.telescope.lock:
                    native = self.telescope._native_arm.status_thread
                if native and native.is_alive():
                    native.join(max(0, deadline-monotonic()))
                    if native.is_alive():
                        raise RuntimeError('The current equipment reading is still finishing. Try again shortly.')
                    self.check_stop()
            task(*args)
        except ObservingCancelled:
            self.publish(phase='stopped', status=None)
        except (OSError, ValueError, RuntimeError, PermissionError, TimeoutError) as error:
            unsafe = self.adapter and self.adapter.unsafe()
            if task == self.connect and not unsafe and not (self.state.get('source')=='alpaca' and self.telescope._session.owned(self.adapter.record)):
                self.adapter = None
                self.hardware_reserved.clear()
                self.publish(source=None, phase='disconnected', error=str(error))
            else:
                if unsafe:
                    self.hardware_reserved.clear()
                self.publish(phase='action_required' if unsafe else 'failed', error=str(error), status=None,
                             **({'tracking':None} if unsafe else {}))

    def connect(self):
        from .alpaca_observing import AlpacaCamera

        self.adapter.connect()
        waiting=self.state.get('source')=='telescope' and not self.state.get('mount_mode')
        self.publish(phase='setup_required' if waiting else 'ready')
        if isinstance(self.adapter, AlpacaCamera):
            self.adapter.sample_power()

    def change_mount_mode(self, mode):
        self.adapter.set_mount_mode(mode)
        self.publish(phase='ready',status=None,acquired_target=None)

    def measure_alignment(self, recheck):
        self.adapter.align(recheck)
        self.publish(phase='ready',status=None,acquired_target=None)

    def recover(self):
        self.adapter.recover()
        self.publish(phase='ready',status=None)

    def disconnect(self):
        self.adapter.disconnect()
        self.adapter = None
        self.hardware_reserved.clear()
        self.publish(source=None, phase='disconnected', status=None, tracking=None, arm=None, arm_evidence=None, acquired_target=None,
                     stack_ready=False,imaging_unlocked=False,mount_mode=None,native_mount_mode=None,alignment=None,level=None)

    def run(self, image, target, settings):
        if self.state.get('mount_mode')=='EQ':
            alignment=self.state.get('alignment') or {}
            mode_source=self.state.get('source')
            if not alignment.get('ready') or alignment.get('source')!=('native' if mode_source=='telescope' else 'emulated'):
                raise PermissionError('Measure and verify EQ polar alignment before acquiring a target.')
        self.adapter.admit('image' if image else 'goto', settings)
        self.check_stop()
        self.adapter.acquire(target, settings)
        self.check_stop()
        if not image:
            self.publish(phase='acquired')
            return
        self.adapter.image(target, settings)
        if not self.state.get('independent_stack'):
            self.publish(phase='stopped', status=None)

    def check_stop(self):
        if self.stop.is_set():
            raise ObservingCancelled()

    def target(self, identifier):
        if type(identifier) is not str or not 0 < len(identifier) <= 100:
            raise ValueError('Choose one fixed catalogue target.')
        rows = LocalLibrary(self.telescope.directory).lookup([identifier])
        if len(rows) != 1 or rows[0].get('frame') != 'J2000':
            raise ValueError('This target does not have a supported fixed sky position.')
        return {key: rows[0][key] for key in ('id', 'name', 'frame', 'ra_hours', 'dec_degrees')}

    def visibility(self, target):
        from .pointing_parameters import outdoor_geometry

        config, _ = SettingsStore(self.telescope.directory).read()
        site = next((site for site in config['sites'] if site['id'] == config['active_site_id']), None)
        if not site or not target:
            return dict(visibility=None)
        site_fields = {key: site[key] for key in ('latitude', 'longitude', 'elevation_m', 'timezone')}
        geometry = outdoor_geometry(target, site_fields, datetime.now(timezone.utc))
        return dict(visibility={key: geometry[key] for key in
                                ('altitude_degrees', 'azimuth_degrees', 'sun_altitude_degrees')})

    def preview(self, session, mode="artistic", revision=None):
        with self.lock:
            if session != self.state.get('id'):
                return None
            if self.state['source']=='recorded' or self.state.get('independent_stack'):
                rendered = self.recorded_previews.get(revision or str(self.state.get('stack_revision')))
                return (rendered[mode], 'image/jpeg') if rendered else None
            if self.state['source']=='simulator' and self.synthetic_preview:
                return self.synthetic_preview, 'image/png'
            native_session = self.state.get('native_session')
        if not native_session:
            return None
        try:
            data = self.telescope._scenery_live._sky_frame(native_session)[1]
            return (data, 'image/jpeg') if data else None
        except PermissionError:
            return None

    def shutdown(self):
        with self.lock:
            self.closed = True
            self.stop.set()
            worker = self.worker
        if worker:
            worker.join(8)


def validate_settings(settings, mode=None):
    if type(settings) is not dict or set(settings) != {'seconds', 'minutes', 'filter', 'focus', 'save_subs'}:
        raise ValueError('Choose exposure, filter and integration settings.')
    seconds, minutes = settings['seconds'], settings['minutes']
    if (type(seconds) is not int or seconds not in (EQ_EXPOSURES if mode=='EQ' else ALT_AZ_EXPOSURES) or
            minutes is not None and (type(minutes) is not int or not 1 <= minutes <= 1440) or
            settings['filter'] not in ('ircut', 'lp') or
            any(type(settings[key]) is not bool for key in ('focus', 'save_subs'))):
        raise ValueError('Choose a supported exposure, filter and integration goal.')
    return deepcopy(settings)


class SimulatedSky:
    def __init__(self, observation):
        self.observation = observation
        self.target = None

    def admit(self, action, settings):
        snapshot = self.observation.imaging.snapshot()
        if (snapshot.get('session') or {}).get('state') in ACTIVE:
            raise RuntimeError('Stop the other Simulator capture first.')

    def connect(self):
        self.observation.publish(evidence='Simulator · synthetic sky and camera',mount_mode='Alt/Az')

    def set_mount_mode(self, mode):
        self.target=None
        self.observation.publish(mount_mode=mode,tracking=False)

    def align(self, recheck):
        rehearse_alignment(self.observation,recheck)

    def disconnect(self):
        self.target = None

    def unsafe(self):
        return False

    def acquire(self, target, settings):
        o = self.observation
        if self.target == target['id']:
            return
        o.publish(phase='acquiring', tracking=False, acquired_target=None)
        o.stop.wait(.65)
        o.check_stop()
        self.target = target['id']
        o.publish(acquired_target=self.target, tracking=True, acquisition_evidence='Simulated centring and tracking')

    def image(self, target, settings):
        o = self.observation
        if settings['focus']:
            o.publish(phase='focusing')
            o.stop.wait(.35)
            o.check_stop()
        o.publish(phase='imaging', preview_kind='Simulated stack · synthetic samples')
        captures = []
        stack = SyntheticStack(o)
        seconds = settings['seconds']
        required = (settings['minutes'] * 60 + seconds - 1) // seconds if settings['minutes'] else None
        while not o.stop.is_set() and (required is None or len(captures) < required):
            plan = dict(mode='deep_sky', target_id=target['id'], camera=0, duration_seconds=seconds,
                        gain=None, count=min(12, required-len(captures)) if required else 12)
            # Reuse the normal simulator's validation and original FITS export path.
            session = o.imaging.action(dict(action='start_simulation', plan=plan, request_id=str(uuid4()),
                                            confirmed_simulation=True), observing_rehearsal=True)['session']
            while session['state'] in ACTIVE:
                if o.stop.wait(.2) and session['state'] != 'stopping':
                    o.imaging.action(dict(action='stop', session_id=session['id']))
                session = o.imaging.snapshot()['session']
                saved = captures + session['captures']
                if saved:
                    stack.update(saved, seconds)
            captures.extend(session['captures'])
            if session['state'] not in ('complete', 'stopped'):
                raise RuntimeError(session['error'] or 'Simulator capture did not finish.')


class SyntheticStack:
    """A fixture-only mean preview. The source rasters remain separate originals."""

    def __init__(self, observation):
        from .captures import CaptureStore

        self.observation = observation
        self.store = CaptureStore(observation.telescope.directory)
        self.samples = [0]*(128*96)
        self.count = 0

    def update(self, saved, seconds):
        if len(saved)==self.count:
            return
        from .preview import Pixels, display_png

        with self.store.root() as directory:
            for capture in saved[self.count:]:
                image, metadata = self.store.image(directory, capture['id'])
                if ((image.width, image.height, image.channels, image.element.format)!=(128,96,1,'<H')
                        or metadata.get('source')!='synthetic_fixture'):
                    raise RuntimeError('Simulator attempted to use a non-synthetic image.')
                for index, (value,) in enumerate(struct.iter_unpack('<H', image.data)):
                    self.samples[index] += value
        self.count = len(saved)
        values = struct.pack('<12288H', *(value//self.count for value in self.samples))
        png = display_png(Pixels(128,96,memoryview(values),struct.Struct('<H')), lambda:None)
        o = self.observation
        with o.lock:
            o.synthetic_preview = png
            o.publish(captures=saved[-24:], stack_revision=self.count,
                      stats=dict(accepted=self.count, rejected=0, integration_seconds=self.count*seconds))


def rehearse_alignment(observation, recheck):
    if observation.stop.wait(.85):
        raise ObservingCancelled()
    azimuth,altitude=(.3,-.2) if recheck else (1.45,-1.2)
    observation.publish(alignment=dict(azimuth=azimuth,altitude=altitude,
                                       ready=recheck,source='emulated'))


class HardwareSky:
    """Prepared equipment is shared; the rehearsal never calls an outdoor worker."""

    def __init__(self, observation, profile_id, *, emulate_sky):
        self.observation = observation
        self.service = observation.telescope
        self.key = profile_id
        self.emulated = emulate_sky
        self.target = None
        self.short_capture = None
        self.focus_target = None
        self.eq_site = None

    @property
    def record(self):
        return self.service._record(self.key)

    def admit(self, action, settings):
        self.pause_observer()
        if self.unsafe():
            raise PermissionError('Resolve the previous telescope operation before continuing.')
        if not self.service._live.owns(self.record):
            raise PermissionError('The telescope connection was lost. Disconnect and reconnect before observing.')
        if action == 'image':
            if not settings['save_subs']:
                raise PermissionError('Keep accepted subframes enabled during qualification.')
            filter_matches = self.observation.state.get('verified_filter')==('LP' if settings['filter']=='lp' else 'IR/CUT')
            if (not self.emulated and (not self.imaging_unlocked() or not filter_matches
                                      or self.observation.state['target']['id']!=self.target)
                    and (settings['seconds'] != 10 or (settings['minutes'] or 0) > 3)):
                raise PermissionError('Choose 10-second exposures and up to three minutes for the first outdoor stack.')
            from .storage import Paths
            destination = Paths.read(self.service.directory).images
            while not destination.exists():
                destination = destination.parent
            if disk_usage(destination).free < 80*1024*1024:
                raise RuntimeError('At least 80 MiB of local space is required to preserve the short exposure and camera buffer.')

    def unsafe(self):
        service = self.service
        return (service._session.safety or service._equipment.unsafe() or service._motion.unsafe()
                or service._native_arm.unsafe() or service._native_filter.unsafe()
                or service._native_autofocus.unsafe() or service._scenery_live.state['phase'] == 'uncertain'
                or service._live.ownership(self.record)['requires_reconciliation'])

    def wait(self, thread, *, on_stop=None, update=None):
        cancelled = False
        while thread and thread.is_alive():
            if update and not cancelled:
                update()
            if on_stop and not cancelled and self.observation.stop.is_set():
                on_stop()
                cancelled = True
            thread.join(.1)

    def session_action(self, action, *, cancel=False, **fields):
        session = self.service._session
        if action != 'session_connect':
            self.pause_observer()
        session.action(dict(action=action, id=self.key, **fields), observing=True)
        self.wait(session.thread, on_stop=session.cancel.set if cancel else None)
        if session.error:
            raise RuntimeError(session.error)

    def pause_observer(self):
        session = self.service._session
        allowed = ('session_poll','session_refresh','session_read_state','session_observe_poll')
        with self.service.lock:
            session.automatic=False
            session.paused=True
            thread = session.thread if session.busy() and (session.job or {}).get('action') in allowed else None
        if thread:
            thread.join(12)
            if thread.is_alive():
                raise RuntimeError('The automatic telescope check is still running. Try again shortly.')
        arm = self.service._native_arm
        with self.service.lock:
            # Connect can launch a signed read after its Alpaca job completes.
            # Never wait on or reinterpret an arm command or a recovery guard.
            reading = arm.thread if (arm.busy() and arm.state.get('operation')=='inspect'
                                     and not arm.retained and not arm.marker.exists()) else None
        if reading:
            reading.join(25)
            if reading.is_alive():
                raise RuntimeError('The automatic arm check is still running. Try again when it finishes.')

    def connect(self):
        live = self.service._live
        stream = self.service._scenery_live
        session = self.service._session
        if (stream.thread and stream.thread.is_alive()
                or session.busy() and (session.job or {}).get('action') in ('session_acquire','session_workbench_photo')):
            raise RuntimeError('Stop the active Live View or capture before starting Observe.')
        if self.observation.residual_mount()==self.key:
            # The normal connection can clear our stale record if firmware
            # independently confirms that the interface is already closed.
            self.pause_observer()
            live.action(dict(action='live_reconcile',id=self.key))
            self.wait(live.thread)
            if live.ownership(self.record)['requires_reconciliation']:
                raise PermissionError('Close other controllers and choose Recover Control to reclaim the previous connection.')
        with self.service.lock:
            newly_owned = not live.owns(self.record)
            revision = session._automatic_revision
        if newly_owned:
            self.session_action('session_connect', mount_only=True)
        if not live.owns(self.record):
            raise PermissionError('The mount is connected elsewhere or did not respond. Release the other controller, then reconnect.')
        self.observation.publish(evidence=('Indoor rehearsal · physical equipment, emulated sky'
                                           if self.emulated else 'Telescope · outdoor acquisition'),
                                 **({'mount_mode':'Alt/Az'} if self.emulated and not self.observation.state.get('mount_mode') else {}))
        if credential_configured(self.service.directory, host=self.record['ip']):
            try:
                self.level(reuse_connection_read=True)
            except RuntimeError:
                if self.emulated or self.unsafe() or not live.owns(self.record):
                    raise
                self.observation.publish(error='The mount is connected. Use Check level to verify its setup before observing.')
            finally:
                with self.service.lock:
                    if (newly_owned and session._automatic_revision == revision and session.active
                            and session.profile_id == self.key and not self.unsafe() and live.owns(self.record)):
                        session.automatic, session.paused = True, False

    def set_mount_mode(self, mode):
        if self.emulated:
            self.target=None
            self.observation.publish(mount_mode=mode,tracking=None)
            return
        self.eq_native('select-eq' if mode=='EQ' else 'select-altaz')
        self.target=self.short_capture=self.focus_target=None
        self.eq_site=None

    def align(self, recheck):
        if self.emulated:
            rehearse_alignment(self.observation,recheck)
            return
        from .pointing_parameters import outdoor_geometry

        self.pause_observer()
        config,_=SettingsStore(self.service.directory).read()
        site=next((row for row in config['sites'] if row['id']==config['active_site_id']),None)
        if not site:
            raise PermissionError('Set the observing site before measuring polar alignment.')
        geometry=outdoor_geometry(dict(ra_hours=0.,dec_degrees=80.,frame='J2000'),site,datetime.now(timezone.utc))
        if geometry['sun_altitude_degrees']>-6:
            raise PermissionError('Wait until the Sun is below civil twilight before starting polar alignment.')
        readings=self.service._scenery_live._sky_readiness(self.key)
        if (readings['mount_mode']!='EQ' or not readings['mount_stationary'] or not readings['tracking_off']
                or not readings['camera_idle'] or readings['site']!='Matches the selected site'
                or readings['clock_offset_s'] is None or abs(readings['clock_offset_s'])>5):
            raise PermissionError('Verify idle EQ mode, camera, telescope clock and observing site before alignment.')
        self.eq_native('recheck' if recheck else 'measure')
        self.eq_site=site

    def eq_native(self, action):
        from .eq_observing import native_eq_action

        self.pause_observer()
        report=native_eq_action(self.service,self.record,action,self.observation.stop)
        pose=report.get('pose') or {}
        if pose:
            mode='EQ' if pose['equ_mode'] else 'Alt/Az'
            self.observation.publish(mount_mode=mode,native_mount_mode=mode,tracking=False,
                                     arm='stowed' if pose['close'] else 'open',hardware_prepared=not pose['close'])
        if report['outcome']=='cancelled':
            raise ObservingCancelled()
        if report['outcome'] not in ('verified','observed'):
            raise RuntimeError('EQ operation could not be verified. Check Technical diagnostics and the telescope.')
        if report.get('alignment') is not None:
            self.observation.publish(alignment=report['alignment'])

    def recover(self):
        service = self.service
        if any(control.unsafe() for control in (service._native_autofocus, service._native_filter)):
            raise PermissionError('A previous focus or filter operation needs reconciliation in Equipment.')
        if service._motion.unsafe():
            self.observation.publish(status='Checking the previous astronomical operation')
            service._motion.action(dict(action='motion_reconcile_native',id=self.key))
            self.wait(service._motion.thread)
            if service._motion.unsafe():
                raise PermissionError('The previous astronomical operation could not be verified idle. Check telescope status before recovering.')
        self.level(reclaim_control=True)
        arm = service._native_arm
        pose = arm.view(self.record)
        native = pose.get('native_state') or {}
        if (pose.get('reported_pose_recovery') and pose.get('phase')=='uncertain'
                and native==dict(close=True,tracking=False,equ_mode=False)):
            arm.action(dict(action='native_arm_reconcile',id=self.key,operation_id=pose['operation_id'],
                            observation='reported_stowed_stationary'),observing=True)
            pose = arm.view(self.record)
        if (arm.unsafe() or pose.get('qualified_firmware') is not True
                or pose.get('phase') not in ('observed','reconciled_by_telemetry')
                or native.get('equ_mode') is not False
                or native.get('tracking') is not False):
            raise PermissionError('A fresh idle Alt/Az arm reading is required. Check Equipment recovery.')
        if native.get('close') is False:
            self.observation.publish(status='Recovering control and stowing the telescope')
            arm.action(dict(action='native_arm_close',id=self.key,supervised=True,
                            no_other_controller=True,confirmation='CLOSE ARM'),
                       observing=True,reclaim_control=True)
            self.wait(arm.thread)
            if (arm.unsafe() or (arm.state.get('native_state') or {}).get('close') is not True):
                error = arm.state.get('error')
                if error in ('native_master_grant_not_reported','native_master_role_lost',
                             'native_guest_mode_role_disagrees','native_recovery_set_setting_rejected_or_invalid'):
                    raise RuntimeError('The telescope did not give Asterielle control. Release control in the other app, then try again.')
                if error in ('native_recovery_mount_not_stationary','native_recovery_camera_not_idle',
                             'native_recovery_focuser_not_idle','native_recovery_competing_activity',
                             'native_recovery_autofocus_active'):
                    raise RuntimeError('The telescope reports active equipment. Wait for it to finish before recovering control.')
                raise RuntimeError('Stow could not be verified. Check the telescope before trying again.')
        elif native.get('close') is not True:
            raise PermissionError('The arm position is unavailable. Check Equipment recovery.')
        else:
            self.observation.publish(status='Verifying idle connections')
        self.session_action('session_recover_idle', supervised=True, no_other_controller=True)
        self.connect()

    def level(self, *, reclaim_control=False, reuse_connection_read=False):
        control = self.service._native_arm
        session = self.service._session
        with self.service.lock:
            revision, automatic, paused = session._automatic_revision, session.automatic, session.paused
        try:
            self.pause_observer()
            recent = (reuse_connection_read and control.state.get('profile_id') == self.key
                      and control.state.get('phase') == 'observed'
                      and 0 <= datetime.now(timezone.utc).timestamp() - control.state.get('observed_epoch', 0) < 5)
            if not recent:
                for attempt in range(1 if reclaim_control else 2):
                    control.action(dict(action='native_arm_inspect', id=self.key), observing=True,
                                   reclaim_control=reclaim_control)
                    self.wait(control.thread)
                    if (attempt or control.unsafe()
                            or not self.service._live.owns(self.record)
                            or control.state.get('error') not in ('TimeoutError','peer_closed_or_invalid_transport')):
                        break
            result = control.state.get('result') or {}
            native = control.state.get('native_state') or {}
            sensor = (result.get('attitude') or {}).get('balance_sensor') or {}
            values = sensor.get('values') or {}
            mode='EQ' if native.get('equ_mode') is True else 'Alt/Az' if native.get('equ_mode') is False else None
            if (result.get('outcome')!='OBSERVED' or not mode or not control.state.get('observed_at')
                    or control.state.get('phase')!='observed' and not reclaim_control):
                raise RuntimeError(control.state.get('error') or 'The telescope did not verify its mount mode. Check level again.')
            changes = dict(
                level=dict(x=values['x'], y=values['y'], observed_at=control.state['observed_at'])
                if (sensor.get('source_path')=='balance_sensor.data'
                    and all(type(values.get(k)) in (int,float) for k in ('x','y'))) else None,
                native_mount_mode=mode,
                **({'mount_mode':mode, 'tracking':native.get('tracking'), 'arm':'stowed' if native.get('close') else 'open',
                    'hardware_prepared':native.get('close') is False} if not self.emulated else {}))
            if self.observation.state.get('phase') in ('setup_required','failed') and not reclaim_control:
                changes.update(phase='ready',error=None)
            self.observation.publish(**changes)
        except (RuntimeError, OSError, ValueError, PermissionError):
            self.observation.publish(level=None, native_mount_mode=None,
                                     **({'mount_mode':None} if not self.emulated else {}))
            raise
        finally:
            with self.service.lock:
                if (not reclaim_control and session._automatic_revision==revision and session.active
                        and session.profile_id==self.key and not session.safety and not control.unsafe()
                        and not self.service._motion.unsafe() and self.service._live.owns(self.record)):
                    session.automatic, session.paused = automatic, paused

    def disconnect(self):
        o = self.observation
        self.pause_observer()
        if not self.service._live.owns(self.record):
            if self.unsafe() or o.state.get('hardware_prepared'):
                raise PermissionError('Telescope ownership or pose is unresolved. Check Equipment recovery.')
            return
        if self.unsafe():
            raise PermissionError('Check the telescope and reconcile its state before stowing or disconnecting.')
        if not self.emulated and o.state.get('tracking') is True:
            self.pointing('tracking', enabled=False, confirmation='TRACKING OFF')
            o.publish(tracking=False)
        # Reuse the native arm coordinator. An already-stowed arm is read-only here.
        if not self.emulated and o.state.get('mount_mode')=='EQ' and o.eq_qualification:
            self.eq_native('stow-eq')
        elif o.state.get('hardware_prepared'):
            self.session_action('session_arm_close', supervised=True, no_other_controller=True)
        self.session_action('session_disconnect')
        if self.service._live.owns(self.record):
            raise RuntimeError('Disconnect could not be verified.')

    def pointing(self, action, **fields):
        control = self.service._motion
        consent = {} if action == 'stop' else dict(supervised=True, no_other_controller=True,
                                                   clearance_confirmed=True, outdoor_setup_confirmed=True)
        control._pointing_action(dict(action='motion_pointing_'+action, id=self.key,
                                      **consent, **fields), observing=True,
                                 equatorial=self.observation.state.get('mount_mode')=='EQ')
        if action != 'stop':
            def cancel():
                if control.state['phase'] in ('preparing', 'executing', 'observing_target', 'awaiting_pointing_confirmation'):
                    self.pointing('stop')

            def progress():
                phase = (control.state.get('native_progress') or {}).get('phase')
                message = {'firmware_goto':'Slewing toward the target', 'solving':'Plate solving and centring',
                           'stopping_internal_preview':'Verifying the centred target and tracking'}.get(phase)
                if message:
                    self.observation.publish(status=message)

            self.wait(control.thread, on_stop=cancel if action=='initialize' else None,
                      update=progress if action=='initialize' else None)
        if action != 'stop' and control.state.get('error'):
            raise RuntimeError(pointing_error(control.state['error']))
        return control.state

    def filter(self, choice):
        control = self.service._native_filter
        control.action(dict(action='native_filter_read', id=self.key), observing=True)
        self.wait(control.thread)
        observed = control.view(self.record)
        if not observed['fresh'] or not observed['wheel_idle']:
            raise RuntimeError('Cannot verify the current filter. Check that the telescope is idle.')
        position, label = (1, 'IR/CUT') if choice == 'ircut' else (2, 'LP')
        if observed['position'] != position:
            self.observation.check_stop()
            control.action(dict(action='native_filter_select', id=self.key, position=position,
                                supervised=True, no_other_controller=True,
                                confirmation='SET FILTER '+label), observing=True,
                           equatorial=not self.emulated and self.observation.state.get('mount_mode')=='EQ')
            self.wait(control.thread)
            actual = control.view(self.record)
            if not actual['fresh'] or not actual['wheel_idle'] or actual['position'] != position:
                raise RuntimeError('The filter change could not be verified. Inspect the telescope before retrying.')
        self.observation.publish(verified_filter=label)

    def acquire(self, target, settings):
        o = self.observation
        equatorial=not self.emulated and o.state.get('mount_mode')=='EQ'
        if equatorial:
            config,_=SettingsStore(self.service.directory).read()
            site=next((row for row in config['sites'] if row['id']==config['active_site_id']),None)
            if not o.eq_qualification or not self.eq_site or self.eq_site!=site:
                raise PermissionError('Measure polar alignment at the current observing site in the EQ qualification profile.')
        if not self.emulated and o.visibility(target)['visibility'] is None:
            raise PermissionError('Save and select your observing site in Settings before GoTo or Image Now.')
        if (not self.emulated and self.target == target['id']
                and o.state.get('verified_filter')==('LP' if settings['filter']=='lp' else 'IR/CUT')):
            # The capture coordinator verifies this held target and fresh
            # device state before every new camera operation.
            return
        if self.target and not self.emulated:
            o.publish(status='Ending tracking on the previous target')
            self.pointing('tracking', enabled=False, confirmation='TRACKING OFF')
            self.target = self.short_capture = self.focus_target = None
            o.publish(tracking=False,acquired_target=None,stack_ready=False,imaging_unlocked=False)
        o.check_stop()
        o.publish(phase='preparing', status='Checking mount, arm and camera readiness')
        if equatorial:
            self.level()
            pose=self.service._native_arm.state.get('native_state') or {}
            if pose!=dict(close=False,tracking=False,equ_mode=True):
                raise PermissionError('Polar alignment must leave the EQ mount deployed and tracking off.')
        else:
            self.session_action('session_arm_open', supervised=True, no_other_controller=True, cancel=True)
        o.publish(hardware_prepared=True, arm='open')
        o.check_stop()
        self.filter(settings['filter'])
        o.check_stop()
        o.publish(phase='acquiring', status='Rehearsing target acquisition' if self.emulated else
                  'Checking pointing conditions')
        if self.emulated:
            # No synthetic RA/Dec, alignment, clock or tracking setter is sent
            # to the telescope. The checked physical arm pose is kept separate.
            if self.target != target['id']:
                self.indoor_move()
            else:
                o.stop.wait(.65)
            o.check_stop()
            self.target = target['id']
            o.publish(acquired_target=self.target, acquisition_evidence='Emulated target acquisition and plate solving',
                      tracking=None, status=None)
            return
        prepared = self.pointing('prepare', target_id=target['id'])
        o.check_stop()
        preparation = self.service._motion.pointing_preparation
        if prepared['phase'] != 'pointing_prepared' or not preparation:
            raise RuntimeError('Pointing conditions could not be verified.')
        o.publish(status='Slewing, solving and centring', tracking=None)
        try:
            result = self.pointing('initialize', target_id=target['id'], review_id=preparation['id'],
                                   confirmation='ONE NATIVE INITIALIZATION', native_effects_confirmed=True)
        except RuntimeError:
            self.reconcile_failed_acquisition()
            o.check_stop()
            raise
        if result['phase'] != 'complete' or result['after'].get('tracking') is not True:
            raise RuntimeError('The telescope did not verify target acquisition.')
        self.target = target['id']
        o.publish(acquired_target=self.target, acquisition_evidence='Firmware target and tracking verified',
                  tracking=True, status=None)

    def reconcile_failed_acquisition(self):
        motion = self.service._motion
        state = motion.state
        if (state.get('command')!='native_initialization' or state.get('profile_id')!=self.key
                or state.get('phase')!='uncertain' or not self.service._live.owns(self.record)):
            return
        self.observation.publish(status='Verifying that the failed acquisition has stopped')
        try:
            try:
                self.pointing('tracking', enabled=False, confirmation='TRACKING OFF')
            except RuntimeError:
                if motion.state.get('error')!='tracking_off_verified_prior_pointing_unreconciled':
                    return
            motion.action(dict(action='motion_reconcile_native', id=self.key))
            self.wait(motion.thread)
            if motion.state.get('phase')=='reconciled' and not motion.unsafe():
                self.observation.publish(tracking=False)
        except (OSError, RuntimeError, ValueError, PermissionError):
            # The original acquisition error remains visible. An unverified
            # recovery keeps its motion marker and blocks any new slew or stow.
            return

    def image(self, target, settings):
        o = self.observation
        if not self.emulated:
            self.image_outdoors(target, settings)
            return
        if settings['focus']:
            o.publish(phase='focusing', status='Checking the real focuser and restoring its position')
            self.indoor_focus()
            o.check_stop()
        self.short_photo(tracked=False)
        o.check_stop()
        # Do not count the physical indoor exposure as an astronomical sub.
        o.publish(status='Emulating astronomical stacking', stats=None)
        goal = min(12, (settings['minutes']*60 + settings['seconds']-1)//settings['seconds']) if settings['minutes'] else 12
        for accepted in range(1, goal+1):
            if o.stop.wait(.65):
                break
            o.publish(stats=dict(accepted=accepted, rejected=0, integration_seconds=accepted*settings['seconds'],
                                 emulated=True))
        o.publish(status=None)

    def indoor_move(self):
        o = self.observation
        live = self.service._scenery_live
        viewer = uuid4().hex
        with self.service.lock:
            state = live._start(self.key, 1, viewer=viewer, observing=True)
        session = state['session']
        try:
            deadline = monotonic()+38
            while live.thread.is_alive() and not live._status()['can_jog']:
                o.check_stop()
                if monotonic()>=deadline:
                    raise RuntimeError('Indoor preview did not supply fresh frames for the bounded move.')
                live.action(dict(action='attach', id=self.key, viewer=viewer), observing=True)
                live.thread.join(.2)
            if not live.thread.is_alive():
                raise RuntimeError(live.state.get('error') or 'Indoor preview stopped before the bounded move.')
            o.check_stop()
            # A hardware-qualified 0.25° step in Scenery substitutes for the
            # physical motion only. No celestial target is sent to the device.
            direction = 'right' if self.target is None else 'left'
            live.action(dict(action='jog', session=session, direction=direction, step='medium'), observing=True)
            deadline = monotonic()+25
            while live.thread.is_alive() and monotonic()<deadline:
                jog = live.state.get('jog') or {}
                if jog.get('phase') in ('complete', 'cancelled', 'stopped', 'failed', 'uncertain'):
                    break
                if o.stop.is_set():
                    live.action(dict(action='stop_jog', session=session), observing=True)
                    break
                live.thread.join(.15)
        finally:
            if live.thread.is_alive():
                live.action(dict(action='stop', session=session), observing=True)
                self.wait(live.thread)
            if live.state['phase']!='stopped' or live.state.get('idle_verified') is not True:
                raise RuntimeError('Indoor movement cleanup could not be verified. Check the telescope before continuing.')
            self.connect()
            self.pause_observer()
        o.check_stop()
        jog = live.state.get('jog') or {}
        if (jog.get('phase')!='complete' or jog.get('stationary_verified') is not True
                or jog.get('stop_acknowledged') is not True or type(jog.get('azimuth_delta')) not in (int,float)
                or not .02<=abs(jog['azimuth_delta'])<=.5):
            raise RuntimeError('The bounded indoor movement did not verify a completed change in position.')
        o.publish(movement_evidence={'requested_degrees':.25,'azimuth_delta':jog['azimuth_delta'],
                                     'stationary_verified':True})

    def indoor_focus(self):
        o = self.observation
        focus = self.service._native_arm
        before = None
        for direction in ('plus','minus'):
            focus.action(dict(action='native_arm_focus_'+direction, id=self.key, supervised=True,
                              no_other_controller=True), observing=True)
            self.wait(focus.thread)
            result = focus.state.get('result') or {}
            if focus.unsafe() or result.get('outcome')!='FOCUS_VERIFIED':
                raise RuntimeError('The indoor focuser step could not be verified. No compensating step was sent.')
            if before is None:
                before = result['initial_position']
            elif result['focus_position']!=before:
                raise RuntimeError('The focuser did not return to its original measured position.')
        o.publish(focus_evidence='Focuser motion and return verified · optical focus emulated')

    def short_photo(self, *, tracked):
        o = self.observation
        # Capture through the already-qualified stationary Telephoto path. An
        # indoor frame is preserved and displayed as such, outside sky statistics.
        session = self.service._session
        with self.service.lock:
            if session.busy() or self.service._hardware_lease is not None:
                raise RuntimeError('The telescope is finishing another operation. Try again when it is idle.')
            self.service._acquisition.report = None
            session._start('session_workbench_photo', self.key, photo_duration=1 if tracked else .05,
                           observing_photo='outdoor' if tracked else 'indoor')
        o.publish(phase='imaging', status='Saving a short tracked exposure' if tracked
                  else 'Taking a real 0.05 s indoor Telephoto exposure')
        self.wait(session.thread, on_stop=session.cancel.set)
        report = self.service._acquisition.report or {}
        capture_id = report.get('capture_id')
        if (session.error or report.get('state')!='complete' or not capture_id
                or report.get('original_preserved') is not True or report.get('final_state_verified') is not True
                or report.get('warning')=='capture_identity_unverified'):
            raise RuntimeError(session.error or report.get('error') or 'The exposure did not produce a verified new original.')
        original = report.get('original') or {}
        o.publish(captures=[dict(id=capture_id, camera=0, width=original.get('width'),
                                 height=original.get('height'), source='tracked_exposure' if tracked else 'physical_indoor')],
                  preview_id=capture_id, status=None, capture_evidence='Tracked Telephoto FITS' if tracked else 'Real indoor Telephoto FITS',
                  preview_kind='Short tracked exposure' if tracked else 'Indoor Telephoto photograph · no astronomical stack')
        return o.state['captures'][0]

    def image_outdoors(self, target, settings):
        o = self.observation
        service = self.service
        live = service._scenery_live
        report = live._sky_readiness(self.key)
        expected_mode='EQ' if self.observation.state.get('mount_mode')=='EQ' else 'Alt/Az'
        if report['mount_mode']!=expected_mode or report['mount_stationary'] is not True or report['camera_idle'] is not True:
            raise RuntimeError('Verify an idle camera and stationary mount in the selected mode before imaging.')
        if report['volume_state']!='mounted' or not report['free_mb'] or report['free_mb']<256:
            raise RuntimeError('Telescope storage is not ready. Mount a volume with at least 256 MiB free before imaging.')
        if type(report['save_accepted_frames']) is not bool or type(report['continuous_capture']) is not bool:
            raise RuntimeError('The telescope did not report its frame retention and stacking settings.')
        o.publish(storage_free_mib=report['free_mb'], storage_total_mib=report.get('total_mb'), mount_mode=report['mount_mode'])
        o.check_stop()
        # Acquisition gates remain in the workers. One matching tracked FITS
        # must be preserved before any native stack exposure is requested.
        if self.short_capture:
            o.publish(captures=[self.short_capture], preview_id=self.short_capture['id'],
                      preview_kind='Short tracked exposure', capture_evidence='Tracked Telephoto FITS')
        else:
            self.short_capture = self.short_photo(tracked=True)
        o.check_stop()
        if settings['focus'] and self.focus_target != target['id']:
            o.publish(phase='focusing', status='Autofocusing on the acquired target')
            receipt = self.sky_stage('focus')
            if (receipt.get('focus') or {}).get('outcome')!='COMPLETE':
                raise RuntimeError('Autofocus did not complete. Retry with autofocus off only if the target is already in focus.')
            self.focus_target = target['id']
            o.publish(focus_evidence='Native autofocus complete')
        o.check_stop()
        if self.imaging_unlocked():
            o.publish(phase='imaging',status='Starting imaging')
            self.sky_stage('observe', minutes=settings['minutes'], seconds=settings['seconds'])
            o.publish(status=None,archive_note='Retained astronomical subs are stored on the telescope.')
            return
        if live.sky_single_operation != service._motion.state['operation_id']:
            o.publish(phase='imaging',status='Checking the first 10-second exposure')
            self.sky_stage('single')
        o.check_stop()
        o.publish(phase='imaging',status='Starting the qualification stack')
        self.sky_stage('stack', minutes=settings['minutes'])
        o.publish(status=None,stack_ready=True,
                  archive_note='Check the native preview and an onboard FITS in the telescope album before continuing.')

    def imaging_unlocked(self):
        operation = self.service._motion.state.get('operation_id')
        return bool(operation and self.service._scenery_live.sky_imaging_operation==operation)

    def verify_stack(self):
        self.service._scenery_live.action(dict(action='sky_verify',id=self.key,verified=True),observing=True)

    def sky_stage(self, stage, *, minutes=None, seconds=10):
        o = self.observation
        live = self.service._scenery_live
        motion = self.service._motion.state
        if (motion.get('phase')!='complete' or motion.get('profile_id')!=self.key
                or motion.get('target_id')!=self.target or motion.get('operator_path') is not True
                or not self.service._live.owns(self.record)):
            raise PermissionError('The originally acquired and tracked target is no longer verified.')
        task = sky_task(dict(stage=stage, seconds=seconds, target=motion['native_task'],
                             **({'mount_mode':'EQ'} if motion.get('equatorial') is True else {}),
                             **({'minutes':minutes} if stage=='observe' else {}),
                             **({'configure_retention':True} if stage!='focus' else {})))
        task['context'] = live._sky_context(motion)
        with self.service.lock:
            started = live._start(self.key, 0, stargazing=True, sky_task=task, observing=True)
        native_started = datetime.now(timezone.utc)
        native_session=started['session']
        # Firmware integration is stage-relative. Count the already verified
        # 10-second sub once in the combined Observe session.
        earlier_integration = (o.state.get('stats') or {}).get('integration_seconds') if stage=='stack' else 0
        earlier_integration = earlier_integration if type(earlier_integration) is int else 0
        stopped=False
        while live.thread.is_alive():
            with self.service.lock:
                snapshot=live._status()
            sky=snapshot.get('sky') or {}
            count=sky.get('stats') or {}
            integration=sky.get('integration_seconds')
            total_integration = earlier_integration + integration if type(integration) is int else None
            if sky.get('phase')=='sky_initializing':
                o.publish(status='Telescope is completing its first-session alignment',tracking=None)
            elif sky.get('tracking') is True:
                o.publish(tracking=True)
            if not stopped and stage!='focus' and sky.get('phase')=='sky_stacking':
                o.publish(status='Stacking on the telescope', native_session=native_session,
                          stats=dict(accepted=total_integration//seconds if total_integration is not None else None,
                                     rejected=count.get('rejected'), integration_seconds=total_integration))
            if not stopped and (o.stop.is_set() or minutes and total_integration is not None and total_integration>=60*minutes):
                live.action(dict(action='stop', session=native_session), observing=True)
                stopped=True
            live.thread.join(.4)
        receipt = live.state.get('sky_result') or {}
        if (o.preservation and stage in ('stack','observe') and receipt.get('stop_acknowledged') is True
                and not receipt.get('cleanup_error') and ((receipt.get('stats') or {}).get('accepted') or 0)>0):
            from zoneinfo import ZoneInfo
            try:
                config,_ = SettingsStore(self.service.directory).read()
                site = next((site for site in config['sites'] if site['id']==config['active_site_id']),None)
                zones = [timezone.utc,ZoneInfo(site['timezone'])] if site else [timezone.utc]
                ended = datetime.now(timezone.utc)
                windows = [(native_started.astimezone(zone).strftime('%Y%m%d-%H%M%S'),
                            ended.astimezone(zone).strftime('%Y%m%d-%H%M%S')) for zone in zones]
                o.preservation.automatic(task['target']['name'],windows,self.key)
            except (OSError,KeyError,ValueError,RuntimeError):
                o.preservation.event('deferred')

        if o.stop.is_set() and live.state['phase']=='stopped' and live.state.get('idle_verified') is True:
            o.publish(tracking=False)
            o.check_stop()
        if live.state['phase']=='uncertain' or receipt.get('tracking_retained') is not True:
            raise RuntimeError('Final camera or tracking state could not be verified. Check the telescope before resuming.')
        o.check_stop()
        if receipt.get('outcome')!='CHECKED':
            raise RuntimeError('The telescope did not verify '+('autofocus' if stage=='focus' else 'an accepted frame')+'. Check the session receipt.')
        return receipt


def pointing_error(error):
    explanations = {
        'native_centering_mount_failed': 'The telescope solved the sky but could not make its final centring move. Verify the mount is stationary and check its north-facing setup before retrying.',
        'native_centering_step_failed': 'The telescope recognized stars but could not centre the target. Confirm the logo side faces north and check that the telescope can move freely before retrying.',
        'pointing_mount_not_stationary_connected': 'The mount is moving or disconnected.',
        'pointing_test_requires_altaz_and_frame_1': 'The outdoor workflow requires Alt/Az mode.',
        'pointing_driver_eq_mode_unverified': 'The telescope driver did not confirm current EQ mode or the required coordinate frame.',
        'pointing_requires_deployed_logically_unparked_mount': 'The driver still reports the mount parked. Check the arm and mount state.',
        'pointing_requires_recent_native_open_readback': 'The deployed arm or selected mount mode could not be verified.',
        'pointing_clock_mismatch': 'The telescope clock differs from the observatory clock. Correct it before GoTo.',
        'pointing_saved_site_required': 'Save and select your observing site in Settings, then try again.',
        'pointing_device_and_observatory_site_differ': 'The telescope location and saved observing site disagree.',
        'outside_first_outdoor_qualification_envelope': 'The target is outside the current altitude or Sun limits.',
    }
    return explanations.get(error, 'Acquisition could not be verified. See Technical diagnostics for the device receipt.')

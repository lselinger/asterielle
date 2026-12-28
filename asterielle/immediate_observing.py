# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Backend-owned immediate observing, with explicitly separated sky sources."""

from copy import deepcopy
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from shutil import disk_usage
from threading import Event, Lock, RLock, Thread
from time import monotonic
from uuid import uuid4

from .imaging import ACTIVE
from .holodeck_observing import OBSERVING_FILTERS, SimulatedSky, observing_filter_key
from .observatory_context import virtual_data_root
from .personal_targets import LocalLibrary
from .settings import SettingsStore
from . import visit_revisions


ALT_AZ_EXPOSURES = (10, 20, 30)
EQ_EXPOSURES = (10, 20, 30, 60)


class ObservingCancelled(Exception):
    pass


class ObservingStop(Event):
    def __init__(self):
        super().__init__()
        self.dispatch = Lock()

    def set(self):
        with self.dispatch:
            super().set()


class ImmediateObserving:
    def __init__(self, telescope, imaging, *, recorded_datasets=None, pulse=None, preservation=None):
        self.telescope = telescope
        self.imaging = imaging
        self.preservation = preservation
        self.pulse = pulse
        self.pulse_timings = {}
        self.pulse_storage_at = None
        self.lock = RLock()
        self.control = RLock()
        self.magic_owner = None
        self.worker = None
        self.stop = ObservingStop()
        self.closed = False
        self.hardware_reserved = Event()
        self.adapter = None
        self.steering_intent = None
        self.preview_interrupt = None
        self.preview_stow = None
        self.field_reference = None
        self.recorded_datasets = recorded_datasets or {}
        from .storage import Paths
        legacy_recordings = Path(telescope.directory) / 'recorded-sky'
        self.recorded_root = (legacy_recordings if legacy_recordings.exists() else
                              Paths.read(telescope.directory).data / 'recorded-sky')
        from .observatory_storage import ObservatoryStorage
        self.storage = ObservatoryStorage(telescope.directory, self.recorded_root)
        self.virtual_root = virtual_data_root(telescope.directory)
        self.virtual_stow = False
        self.recorded_source = None
        self.recorded_previews = {}
        self.recorded_history = None
        self.state = dict(source=None, phase='disconnected', target=None, error=None)

    def snapshot(self, *, all_recordings=False):
        with self.lock:
            state = deepcopy(self.state)
            state['busy'] = bool(self.worker and self.worker.is_alive())
            state['camera_preview'] = self.camera_preview()
            state['plan_visit'] = self.verified_plan_visit()
            state.pop('plan_visit_request', None)
            if isinstance(self.adapter, SimulatedSky) and self.adapter.camera_peer:
                state['camera_readback_available'] = self.adapter.rig.camera_readback_available
            state['can_verify_field'] = bool(self.field_reference and self.field_reference[0] == state.get('id')
                                             and state['phase'] == 'stopped' and state['source'] in ('alpaca','recorded'))
            state['recovery_profile'] = None if state['source'] in ('simulator','recorded') else self.residual_mount()
            if state.get('source') == 'alpaca' and self.adapter:
                state['focuser'] = self.adapter.focus_snapshot()
                state['heater'] = self.adapter.heater_snapshot()
                state['partial_arm'] = self.adapter.stopped_arm_altitude is not None
                state['camera_link'] = self.adapter.link_state()
                state['mount_link'] = self.adapter.link_state(mount=True)
                state['mount_profile_id'] = self.adapter.key
                state['independent_pointing_available'] = self.adapter.catalogue_pointing
                state['dither_available'] = (self.adapter.catalogue_pointing and
                    (state.get('encoder_report') or {}).get('canpulseguide') is True)
                if self.telescope.lock.acquire(blocking=False):
                    try:
                        record = next((item for item in self.telescope._store['devices']
                                       if item['id']==self.adapter.key and item['source']=='alpaca'), None)
                        groups = self.telescope._inspector.view(record)['groups'] if record else []
                        mount = next((group['properties'] for group in groups if group['key']=='telescope:0'), {})
                        if 'tracking' in mount:
                            state['tracking'] = mount['tracking']['value']
                    finally:
                        self.telescope.lock.release()
                state['motion_stop_check'] = (state['phase'] == 'action_required'
                                              and self.telescope._motion.can_check_stop(self.adapter))
                state['pointing_hold_stow'] = (state['phase'] == 'action_required'
                                               and self.telescope._motion.can_stow_after_pointing_hold(self.adapter))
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
            if self.telescope._context.saved['mode'] == 'simulator':
                from .recorded_sky import history
                active = self.state.get('id') if self.worker and self.worker.is_alive() else None
                state['recorded_history'] = history(self.product_root(), virtual=True, active=active)
            elif self.recorded_history is None:
                from .recorded_sky import history
                active = self.state.get('id') if self.worker and self.worker.is_alive() else None
                self.recorded_history = history(self.recorded_root, active=active)
            if self.recorded_history and 'recorded_history' not in state:
                state['recorded_history'] = deepcopy(self.recorded_history if all_recordings else self.recorded_history[:12])
            if self.recorded_source is not None and (state['source']=='recorded' or state.get('independent_stack')):
                state['stats'] = dict(state.get('stats') or {}, **self.recorded_source.snapshot())
                state['stats']['elapsed_seconds'] = round(monotonic() - self.recorded_started, 1)

            state['operating_context'] = self.telescope.operating_context()
        if state['source'] == 'simulator':
            report = state['operating_context'].get('simulator_telemetry')
            state.update(tracking=report['tracking'], encoder_report=report['encoder'],
                         mount_link='verified' if report['connected'] else 'checking',
                         camera_link='verified' if report['connected'] and state.get('camera_readback_available',True) else 'checking')
        state['storage'] = self.storage_status(state.get('settings'))
        return state

    def camera_preview(self):
        """Return the producer state and age of its most recent verified frame."""
        preview = self.state.get('camera_preview')
        if preview is None:
            return None
        result = dict(preview)
        deadline = result.pop('fresh_until')
        observed = result.get('last_frame_at')
        result['last_frame_age_seconds'] = (round(max(0, (datetime.now(timezone.utc) -
            datetime.fromisoformat(observed)).total_seconds()), 1) if observed else None)
        if result['state'] in ('acquiring', 'active') and monotonic() >= deadline:
            result.update(state='stalled', message='Waiting for a fresh camera frame.')
        return result

    def storage_status(self, settings=None):
        with self.telescope.lock:
            profile = self.telescope._store['selected_id']
            if self.telescope._context.saved['mode']=='simulator' and not self.telescope.live_in_use():
                profile = None
        adapter = self.adapter
        if (self.preservation and self.state.get('source') == 'alpaca'
                and self.hardware_reserved.is_set() and getattr(adapter,'key',None) == profile):
            self.preservation.refresh_share_capacity(adapter.record)
        sample = self.preservation.storage_observation(profile) if self.preservation else None
        return self.storage.snapshot(sample, profile, settings or {})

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

    def observing_step(self, step, result):
        with self.lock:
            self.publish(observing_sequence={**(self.state.get('observing_sequence') or {}), step:result})

    def interrupt_observing_step(self):
        with self.lock:
            sequence = self.state.get('observing_sequence')
            if sequence:
                self.publish(observing_sequence={step:'interrupted' if result=='active' else result
                                                 for step,result in sequence.items()})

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
        with self.control, self.lock:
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

    def claim_magic(self, owner, *, simulator):
        with self.control, self.lock:
            mode = self.telescope.operating_context()['mode']
            if (self.magic_owner is not None or self.closed or self.worker and self.worker.is_alive()
                    or self.adapter is not None or self.hardware_reserved.is_set()
                    or (self.imaging.snapshot().get('session') or {}).get('state') in ACTIVE
                    or self.state.get('phase') in ('action_required','recovering')
                    or simulator != (mode == 'simulator')):
                raise PermissionError('Finish the current operation and disconnect Observe before authorizing MAGIC in the matching mode.')
            with self.telescope.lock:
                if self.telescope.live_in_use():
                    raise PermissionError('Release existing equipment ownership before authorizing MAGIC.')
            self.magic_owner = owner

    def release_magic(self, owner):
        with self.control:
            if self.magic_owner is owner:
                self.magic_owner = None

    def action(self, value, *, equipment_profile=None, owner=None, session_id=None, physical_visit=None):
        with self.control:
            if self.magic_owner is not owner:
                raise PermissionError('MAGIC owns Observe. Use MAGIC Pause or Stop before taking manual control.')
            if physical_visit is not None and (owner is None or value.get('action') != 'field_image' or not session_id):
                raise PermissionError('Physical visit evidence requires the executing MAGIC owner.')
            return self._action(value, equipment_profile=equipment_profile, session_id=session_id,
                                physical_visit=physical_visit)

    def _action(self, value, *, equipment_profile=None, session_id=None, physical_visit=None):
        action = value.get('action')
        fields = {
            'connect': {'source', 'profile_id'},
            'recover': {'profile_id', 'setup_confirmed'},
            'disconnect': set(),
            'operating_mode': {'mode'},
            'simulator_environment': {'scenario','utc','charging'},
            'simulator_wedge': set(),
            'simulator_profile': {'simulator_model','simulator_site'},
            'target': {'target_id'},
            'goto': {'setup_confirmed', 'settings'},
            'image': {'setup_confirmed', 'settings'},
            'mount_mode': {'mode','setup_confirmed'},
            'polar_align': {'recheck','setup_confirmed'},
            'stop': set(),
            'recorded_start': {'dataset','speed'},
            'field_capture': {'seconds','count'},
            'field_snapshot': {'seconds','clear_of_sun'},
            'survey_capture': {'site','placement','conditions','environment','clear_of_sun','grid','seconds'},
            'survey_stop': set(),
            'field_preview_start': {'seconds','clear_of_sun','camera'},
            'field_preview_stop': set(),
            'field_preview_save': {'frame_id'},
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
        optional = {
            'recorded_start': {'reject_trails','reject_clouds'},
            'recover': {'source'},
            'field_image': {'dither','filter'},
            'field_snapshot': {'camera'},
            'survey_capture': {'resume'},
            'image': {'plan_visit'},
            'field_steering_start': {'x','y'},
        }.get(action, set())
        if action not in fields or set(value)-optional != fields[action] | {'action'}:
            raise ValueError('Choose a supported observing action.')
        if action.startswith('field_') or action in ('simulator_environment','simulator_wedge'):
            with self.lock:
                if self.telescope._context.saved['mode'] == 'simulator':
                    if self.closed:
                        raise RuntimeError('The Simulator is shutting down.')
                    return self.virtual_action(action, value, equipment_profile)
        if action == 'field_preview_save':
            from .alpaca_observing import AlpacaCamera

            with self.lock:
                if self.closed or not isinstance(self.adapter, AlpacaCamera):
                    raise PermissionError('Connect the telescope to save a preview.')
                profile_id = self.adapter.key
            return self.telescope._acquisition.save_preview(profile_id, value['frame_id'])
        with self.lock:
            if self.closed:
                raise RuntimeError('The observing service is shutting down.')
            busy = self.worker and self.worker.is_alive()
            if action in ('simulator_environment','simulator_wedge'):
                raise PermissionError('Enter Simulator to change the virtual environment.')
            if action == 'operating_mode':
                return self.change_operating_mode(value['mode'], busy)
            if action == 'simulator_profile':
                with self.telescope.lock:
                    if busy or self.telescope.live_in_use() or self.telescope._context.saved['mode'] != 'simulator':
                        raise PermissionError('Finish the current operation before changing the Simulator profile.')
                    self.telescope._context.save(simulator_model=value['simulator_model'],
                                                 simulator_site=value['simulator_site'])
                    if isinstance(self.adapter, SimulatedSky):
                        self.adapter.connect()
                    self.publish(target=None, visibility=None, alignment=None, acquired_target=None,
                                 camera_preview=None, terrestrial_snapshot=None)
                return self.snapshot()
            if action in ('field_stow', 'field_close_arm') and busy and self.preview_interrupt is not None:
                self.check_stow(value, equipment_profile)
                if self.preview_stow is not None:
                    raise RuntimeError('The telescope is already preparing to stow.')
                self.preview_stow = (value['attended'], action == 'field_close_arm')
                self.stop.set()
                self.preview_interrupt.set()
                self.adapter.abort.set()
                if self.steering_intent is not None:
                    self.steering_intent.ended.set()
                self.publish(status='Stopping preview before stowing', preview_stowing=True,
                             camera_preview=dict(self.state['camera_preview'], state='stopping', message=None))
                return self.snapshot()
            if action == 'field_preview_stop':
                if busy and self.preview_interrupt is not None and self.preview_stow is None:
                    self.stop.set()
                    self.preview_interrupt.set()
                    self.adapter.abort.set()
                    self.publish(status=('Stopping · verifying mount position' if self.state['phase']=='nudging'
                                         else 'Finishing the current preview exposure'))
                    self.publish(camera_preview=dict(self.state['camera_preview'], state='stopping', message=None))
                return self.snapshot()
            if action in ('field_steering_update', 'field_steering_stop'):
                intent = self.steering_intent
                if (not busy or not intent or self.state['phase'] not in ('nudging','terrestrial_preview')
                        or self.state['source'] != 'alpaca' or intent.gesture != value['gesture']
                        or equipment_profile != self.adapter.key):
                    return {'active': False}
                if action == 'field_steering_stop':
                    intent.ended.set()
                    if self.preview_interrupt is None:
                        self.stop.set()
                    if self.state['phase'] == 'nudging':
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
                if self.preview_interrupt is not None and self.steering_intent is not None:
                    self.steering_intent.ended.set()
                else:
                    self.stop.set()
                self.publish(status='Stopping · verifying mount position')
                return self.snapshot()
            if action == 'field_abort':
                if busy and self.state['source']=='alpaca' and self.state['phase']=='snapshot':
                    self.adapter.abort.set()
                    self.stop.set()
                    self.publish(status='Stopping the snapshot and checking the camera')
                    return self.snapshot()
                if (not busy or self.state.get('source') != 'alpaca' or not self.state.get('independent_stack')
                        or self.state['phase'] not in ('preparing','imaging','stopping')):
                    raise PermissionError('There is no active independent camera exposure.')
                self.adapter.abort.set()
                self.stop.set()
                self.publish(phase='stopping',status='Verifying camera completion')
                return self.snapshot()
            if action in ('survey_stop', 'stop') and busy and self.state.get('survey_capture', {}).get('state') == 'running':
                self.stop.set()
                self.publish(status='Stopping survey · keeping saved frames')
                return self.snapshot()
            if action == 'survey_stop':
                return self.snapshot()
            if action == 'stop':
                if busy and self.state['phase'] in ('preparing', 'acquiring', 'focusing', 'configuring', 'imaging', 'aligning', 'stopping'):
                    self.stop.set()
                    self.publish(phase='stopping', status=None)
                return self.snapshot()
            if busy and not (action == 'field_steering_start' and self.state['phase'] in ('terrestrial_preview','nudging')
                             and self.preview_interrupt is not None and not self.stop.is_set()):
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
                                           value.get('reject_trails', True), value.get('reject_clouds', False), session_id=session_id)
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
                    self.hardware_reserved.set()
                    adapter.finish_mount_stop(pose['altitude'])
                    self.publish(phase='ready', status='Mount stationary', tracking=False,
                                 arm_evidence='Arm stopped · position verified. Use Close Arm if partially open.')

                self.publish(status='Checking the mount position', error=None)
                self.start(check_stop)
                return self.snapshot()
            if action == 'field_steering_start':
                from .alpaca_observing import AlpacaCamera
                from .axis_steering import SteeringIntent

                gesture = value['gesture']
                if (not isinstance(self.adapter, AlpacaCamera) or self.state['phase'] not in ('ready', 'stopped','terrestrial_preview','nudging')
                        or equipment_profile != self.adapter.key
                        or type(gesture) is not str or len(gesture) != 32
                        or any(char not in '0123456789abcdef' for char in gesture)):
                    raise PermissionError('Connect an idle Alt/Az telescope before steering.')
                intent = SteeringIntent(gesture)
                if 'x' in value or 'y' in value:
                    if not {'x','y'} <= value.keys():
                        raise ValueError('Both joystick coordinates are required.')
                    intent.update(0, value['x'], value['y'])
                if self.preview_interrupt is not None:
                    if self.steering_intent is not None and self.steering_intent.read() is not None:
                        raise RuntimeError('Finish the current steering gesture first.')
                    self.steering_intent = intent
                    self.preview_interrupt.set()
                    self.adapter.abort.set()
                    self.publish(status='Pausing preview for steering', steering_position=None,
                                 camera_preview=dict(self.state['camera_preview'], state='paused', message=None))
                    return {'active': True}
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
                    status = 'Arm stopped partway. Close the arm before opening the camera.' if self.adapter.stopped_arm_altitude is not None else None
                    self.publish(phase='ready',status=status,arm='open' if result == 'open' else None,
                                 tracking=False,arm_evidence=evidence[result])
                self.publish(phase='deploying',status='Checking the folded arm',error=None,arm_evidence=None,stow_evidence=None)
                self.start(open_field_arm)
                return self.snapshot()
            if action in ('field_stow', 'field_close_arm'):
                self.check_stow(value, equipment_profile)
                held = (action == 'field_stow' and self.state['phase'] == 'action_required'
                        and value['attended'] is True
                        and self.telescope._motion.can_stow_after_pointing_hold(self.adapter))
                if self.state['phase'] not in ('ready', 'stopped', 'failed') and not held:
                    raise PermissionError('Finish the current operation before stowing.')
                self.publish(phase='stowing', status='Checking mount before stow', error=None)
                self.start(self.stow_field, value['attended'], action == 'field_close_arm')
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
                from .onboard_accessories import Accessory, DewHeater
                if (not isinstance(self.adapter, AlpacaCamera) or self.state['phase'] not in ('ready','stopped')
                        or equipment_profile is not None and self.adapter.key != equipment_profile):
                    raise PermissionError('Connect the independent camera and finish acquisition first.')
                kind=value['kind']
                if kind not in ('focuser','filterwheel','heater'):
                    raise ValueError('Choose filter, focus or heater control.')
                focus_stop = ObservingStop()
                with self.telescope.lock:
                    accessory = DewHeater(self.adapter) if kind == 'heater' else Accessory(self.adapter, kind)
                    accessory.bind_session(focus_stop)
                    if kind in ('focuser','heater'):
                        if kind == 'focuser':
                            self.adapter.manual_focus_readback = None
                        else:
                            self.adapter.heater_readback = None
                previous=self.state['phase']
                def run_accessory():
                    try:
                        data=accessory.run(value['selection'])
                    except ObservingCancelled:
                        self.publish(phase=previous, status=None)
                    except (OSError,ValueError,RuntimeError) as error:
                        if self.adapter.unsafe():
                            raise
                        if kind == 'heater':
                            self.adapter.heater_readback = None
                        self.publish(phase=previous,error=str(error),status=None,**{kind:None})
                    else:
                        if kind == 'heater':
                            with self.telescope.lock:
                                self.adapter.heater_readback = (dict(data,read_at=datetime.now(timezone.utc).isoformat()),
                                                                accessory.core_leases, accessory.tracked, monotonic())
                            self.publish(phase=previous, status=None)
                        elif kind == 'focuser':
                            with self.telescope.lock:
                                self.adapter.manual_focus_readback = (data, accessory.core_leases, accessory.tracked)
                            self.publish(phase=previous, status=None)
                        else:
                            self.publish(phase=previous, status=None, filterwheel=data)
                moving_focus = kind == 'focuser' and value['selection'] is not None
                self.publish(phase='focusing' if moving_focus else 'configuring',
                             status='Adjusting focus' if moving_focus else 'Checking '+kind, error=None)
                self.start(run_accessory, stop=focus_stop)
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
                    dither = value.get('dither', False)
                    if type(value['autofocus']) is not bool or type(dither) is not bool:
                        raise ValueError('Choose whether to use automatic focus and dithering.')
                    if dither and (self.state.get('encoder_report') or {}).get('canpulseguide') is not True:
                        raise PermissionError('This mount does not currently report pulse guiding for dithering.')
                    return self.start_field(value['seconds'], value['count'], target=target,
                                            autofocus=value['autofocus'], dither=dither,
                                            physical_visit=physical_visit, session_id=session_id,
                                            requested_filter=value.get('filter'))

                def point_field():
                    checks = self.recorded_root / 'pointing' / uuid4().hex
                    checks.mkdir(mode=0o700, parents=True)
                    verified = self.prepare_field(target, checks)
                    if not verified:
                        self.interrupt_observing_step()
                    self.publish(phase='ready' if verified else 'stopped', status=None)

                self.publish(phase='preparing', status='Checking site and mount', error=None, commanded_target=None,
                             observing_sequence=dict(slew='pending', centre='pending'),
                             field_solution=None, requested_filter=None, verified_filter=None, settings=None)
                self.start(point_field)
                return self.snapshot()
            if action == 'field_capture':
                return self.start_field(value['seconds'], value['count'])
            if action == 'survey_capture':
                from .assisted_survey import start
                return start(self, value)
            if action == 'field_snapshot':
                return self.start_field_snapshot(value['seconds'], value['clear_of_sun'], camera=value.get('camera', 0))
            if action == 'field_preview_start':
                return self.start_field_snapshot(value['seconds'], value['clear_of_sun'],
                                                 continuous=True, camera=value['camera'])
            if self.state['source']=='alpaca' and action not in ('connect','disconnect','target','recover'):
                raise PermissionError('The independent camera images its current field. Guided pointing needs a qualified mount connection.')
            if action in ('mount_mode','polar_align'):
                if not self.adapter or self.state['phase'] not in ('ready','stopped'):
                    raise PermissionError('Connect and stop the current observation before changing the mount setup.')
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
            if action == 'target':
                target = self.target(value['target_id'])
                self.publish(target=target, error=None, **self.visibility(target))
                return self.snapshot()
            if action == 'recover':
                if self.telescope._context.saved['mode'] == 'simulator':
                    raise PermissionError('Exit Simulator before recovering a physical telescope.')
                key = self.residual_mount()
                if (not key or value['profile_id']!=key or value['setup_confirmed'] is not True
                        or self.state['source']=='simulator'):
                    raise PermissionError('Confirm other controllers are closed before recovering a recorded connection.')
                from .alpaca_observing import AlpacaCamera
                if value.get('source', 'alpaca') != 'alpaca':
                    raise ValueError('Choose an Alpaca telescope for recovery.')
                if self.adapter is not None:
                    # Retain the existing adapter and any unresolved motion or
                    # acquisition state. Recovery never changes a live session.
                    if (not isinstance(self.adapter, AlpacaCamera) or self.adapter.key != key
                            or self.state['phase'] not in ('failed', 'action_required')
                            or self.adapter.tracked or self.telescope._session.owned(self.adapter.record)
                            or self.telescope._motion.unsafe() or self.telescope.retired_operation_pending()):
                        raise PermissionError('Resolve the current equipment operation before recovering control.')
                else:
                    self.adapter = AlpacaCamera(self, key)
                self.hardware_reserved.set()
                self.publish(source='alpaca', phase='recovering', error=None, status=None,
                             tracking=None, hardware_prepared=False, acquired_target=None)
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
                if source not in ('simulator', 'alpaca'):
                    raise ValueError('This observing source is unavailable.')
                if source == 'simulator':
                    if value['profile_id'] is not None:
                        raise ValueError('Simulator does not use a physical telescope profile.')
                    with self.telescope.lock:
                        if self.telescope.live_in_use():
                            raise PermissionError('Release the live telescope before connecting Simulator.')
                        self.telescope._context.save(mode='simulator')
                    self.adapter = SimulatedSky(self)
                else:
                    if self.telescope._context.saved['mode'] == 'simulator':
                        raise PermissionError('Switch to Live Observatory before connecting the telescope.')
                    key = value['profile_id']
                    with self.telescope.lock:
                        record = self.telescope._record(key)
                        if record['source']!='alpaca' or record['model_key']!='s30-pro':
                            raise PermissionError('Choose a verified S30 Pro.')
                        if self.telescope._store['selected_id']!=key:
                            self.telescope.action(dict(action='select', id=key))
                        self.telescope._preview_target(key, 0)
                        from .alpaca_observing import AlpacaCamera
                        self.adapter = AlpacaCamera(self, key)
                        self.hardware_reserved.set()
                self.publish(source=source, phase='connecting', error=None, status=None, tracking=None, observing_sequence=None, requested_filter=None, recorded_products=None,
                             id=None, observing_target=None, commanded_target=None, pointing_evidence=None, field_simulated=False, stats=None, captures=[], preview_id=None, independent_stack=False, image_source=None, stow_evidence=None, arm_evidence=None, recorded_outcome=None,
                             native_session=None, stack_revision=None, storage_free_mib=None, storage_total_mib=None,
                             stack_ready=False,imaging_unlocked=False,filterwheel=None,focuser=None,encoder_report=None,terrestrial_snapshot=None,camera_preview=None,
                             mount_mode=None,native_mount_mode=None,alignment=None,level=None,
                             hardware_prepared=False, acquisition_evidence=None, capture_evidence=None, verified_filter=None)
                self.start(self.connect)
            elif action == 'disconnect':
                if self.adapter:
                    if self.state['source'] == 'alpaca' and self.adapter.stopped_arm_altitude is not None:
                        raise PermissionError('Stow the partially open arm before releasing the telescope.')
                    self.publish(phase='disconnecting', error=None)
                    self.start(self.disconnect)
            else:
                target = self.state['target']
                if not self.adapter or self.state['phase'] in ('disconnected', 'action_required'):
                    raise PermissionError('Connect a ready telescope before observing.')
                if not target:
                    raise ValueError('Choose a catalogue target first.')
                if value['setup_confirmed'] is not True and self.state['source'] != 'simulator':
                    raise PermissionError('Confirm the physical setup and clear movement path before observing.')
                settings = validate_settings(value['settings'], self.state.get('mount_mode'))
                session = session_id or uuid4().hex
                visit = self.plan_visit_request(value.get('plan_visit'), target, settings, session)
                self.publish(id=session, phase='preparing', error=None, observing_target=target,
                             plan_visit_request=visit, requested_filter=settings['filter'], verified_filter=None,
                             observing_sequence=dict(filter='active', deploy='pending', slew='pending', centre='pending',
                                                     focus='pending' if action=='image' and settings['focus'] else 'skipped',
                                                     capture='pending' if action=='image' else 'skipped',
                                                     finish='pending' if action=='image' else 'skipped', stow='pending'),
                             settings=settings, stats=None, captures=[], preview_id=None, independent_stack=self.state['source']=='simulator',
                             preview_kind=None, native_session=None, status=None, capture_evidence=None, recorded_products=None, recorded_outcome=None,
                             archive_note=None, stack_revision=None, focus_evidence=None, virtual_optics=None, field_solution=None,
                             camera_read_retry_verified=None, image_transfer_retry_verified=None, simulated_recovery=None)
                self.recorded_previews.clear()
                self.start(self.run, action == 'image', target, settings)
            return self.snapshot()

    def virtual_action(self, action, value, equipment_profile):
        if equipment_profile not in (None, 'simulator'):
            raise PermissionError('The Simulator cannot control physical equipment.')
        rig = self.telescope._context.virtual
        busy = bool(self.worker and self.worker.is_alive())
        if action == 'simulator_environment':
            if busy:
                raise PermissionError('Stop the current operation before changing the virtual environment.')
            if not isinstance(self.adapter, SimulatedSky) and self.state['source']:
                raise PermissionError('Leave the current observing source before changing the virtual environment.')
            rig.configure(value['scenario'], value['utc'], value['charging'])
            self.publish(**self.visibility(self.state.get('target')))
            return self.snapshot()
        if not isinstance(self.adapter, SimulatedSky) or not rig.connected:
            raise PermissionError('Connect Simulator from Observe or Workbench.')
        previewing = self.state['phase'] in ('terrestrial_preview','snapshot')
        if action.startswith('field_steering_') and (not busy or previewing):
            return rig.steer(action.removeprefix('field_steering_'), value)
        if action == 'field_stop_nudge':
            with rig.lock:
                rig.tick()
                rig.intent = None
        elif action == 'field_check':
            pass
        elif action == 'field_preview_stop':
            if previewing:
                self.stop.set()
        elif action == 'field_abort':
            self.stop.set()
        elif action == 'field_stop_arm' and rig.arm_motion:
            self.stop.set()
        elif action in ('field_stow','field_close_arm') and previewing:
            self.virtual_stow = True
            self.publish(status='Stopping virtual preview before stowing')
            self.stop.set()
        elif action == 'field_preview_save':
            frame = rig.frames.get(value['frame_id']) if type(value['frame_id']) is str else None
            if frame is None:
                raise ValueError('Choose a current virtual camera frame.')
            return self.adapter.save(frame[0], frame[2])
        elif busy and not (previewing and action=='field_accessory'):
            raise RuntimeError('Wait for the current virtual operation or press Stop.')
        elif action in ('field_open_arm','field_stow','field_close_arm'):
            opened = action == 'field_open_arm'
            self.publish(phase='deploying', status='Opening virtual arm' if opened else 'Stowing virtual arm')
            self.start(self.adapter.arm, opened)
        elif action in ('field_preview_start','field_snapshot'):
            seconds, camera = value['seconds'], value.get('camera', 0)
            if (type(seconds) not in (int,float) or not .01 <= seconds <= 30
                    or type(camera) is not int or camera not in (0,1) or camera == 1 and not rig.wide):
                raise ValueError('Choose a supported virtual camera and exposure.')
            if rig.arm != 'deployed' or rig.tracking:
                raise PermissionError('Deploy the virtual arm and stop tracking before starting preview.')
            continuous = action == 'field_preview_start'
            self.publish(phase='terrestrial_preview' if continuous else 'snapshot', error=None,
                         camera_preview=dict(state='acquiring', frame_count=0, last_frame_at=None,
                                             fresh_until=monotonic()+3, camera=camera, message='Synthetic camera'))
            self.start(self.virtual_preview, seconds, camera, continuous)
        elif action == 'simulator_wedge':
            if rig.mount_mode!='EQ' or not self.state.get('alignment'):
                raise PermissionError('Measure polar alignment before adjusting the virtual wedge.')
            rig.tracking = False
            rig.polar_error = (.3,-.2)
            rig.wedge_adjusted = True
            self.publish(alignment={**self.state['alignment'],'ready':False,'wedge_adjusted':True}, status='Virtual wedge adjusted · recheck alignment')
        elif action == 'field_accessory':
            kind, selection = value['kind'], value['selection']
            from .holodeck import FILTERS

            if kind == 'focuser' and type(selection) is int and abs(selection) <= 100:
                rig.focus = min(1000, max(0, rig.focus + selection))
            elif kind == 'filterwheel' and type(selection) is str and selection in FILTERS:
                rig.filter = selection
            elif kind == 'heater' and type(selection) is bool:
                rig.heater = selection
            elif (kind, selection) not in (('focuser',None), ('filterwheel',None)):
                raise ValueError('Choose a supported virtual accessory operation.')
        else:
            raise PermissionError('Use the virtual equipment controls in Observe or Workbench.')
        return self.snapshot()

    def virtual_preview(self, seconds, camera, continuous):
        try:
            self.adapter.preview(seconds, camera, continuous=continuous)
        finally:
            with self.lock:
                stow = self.virtual_stow
                self.virtual_stow = False
                if stow:
                    self.stop.clear()
                    self.publish(phase='deploying', status='Stowing virtual arm')
            if stow:
                self.adapter.arm(False)

    def product_root(self):
        return self.virtual_root / 'recorded-sky' if self.telescope._context.saved['mode'] == 'simulator' else self.recorded_root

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
        from .optical_recovery import target_direction

        adapter = self.adapter
        continuing = adapter.tracked
        if continuing:
            previous = self.state.get('verified_field_target')
            if not previous or target_direction(previous) != target_direction(target):
                raise PermissionError('Stow and reconnect before slewing to a different independent target.')
            if adapter.optical_context() != adapter.verified_tracking_context:
                raise PermissionError('The former field belongs to a different site or equipment connection. Recheck Equipment.')
        self.publish(verified_field_target=None, field_solution=None, commanded_target=target)
        verified = False
        try:
            if not continuing:
                self.observing_step('slew', 'active')
                if not adapter.point(target):
                    return False
            self.observing_step('slew', 'done')
            self.observing_step('centre', 'active')
            if not adapter.centre(target, checks):
                return False
            self.publish(verified_field_target=target)
            self.observing_step('centre', 'done')
            verified = True
            return True
        finally:
            if not verified and (not adapter.unsafe()
                                 or self.telescope._motion.can_stow_after_pointing_hold(adapter)):
                adapter.stop_tracking()

    def check_stow(self, value, equipment_profile):
        from .alpaca_observing import AlpacaCamera

        if (not isinstance(self.adapter, AlpacaCamera) or type(value['attended']) is not bool
                or equipment_profile not in (None, self.adapter.key)
                or value['action'] == 'field_close_arm' and value['attended'] is not True):
            raise PermissionError('Confirm telescope clearance before stowing.')

    def stow_field(self, clearance, keep_connected):
        evidence = self.adapter.stow(clearance_confirmed=clearance, keep_connected=keep_connected)
        if keep_connected:
            self.publish(phase='ready', status=None, tracking=False, arm='stowed', arm_evidence=None,
                         hardware_prepared=False, acquired_target=None, stow_evidence=evidence,
                         verified_field_target=None, field_solution=None)
            return
        self.adapter = None
        self.hardware_reserved.clear()
        self.publish(phase='disconnected', source=None, status=None, tracking=None, arm=None, arm_evidence=None,
                     stow_evidence=evidence + ' · all seven interfaces verified released', verified_field_target=None, field_solution=None)

    def start_field_snapshot(self, seconds, clear_of_sun, *, continuous=False, camera=0):
        from .acquisition import SCENERY_STILL_SECONDS
        from .alpaca_observing import AlpacaCamera
        from .camera_observation import wide_camera_identity

        adapter = self.adapter
        previous = self.state['phase']
        if (not isinstance(adapter, AlpacaCamera) or previous not in ('ready', 'stopped')
                or adapter.tracked or adapter.unsafe() or clear_of_sun is not True):
            raise PermissionError('Connect an idle telescope and confirm it is pointed clear of the Sun.')
        if type(seconds) not in (float, int) or seconds not in SCENERY_STILL_SECONDS:
            raise ValueError('Choose a supported preview exposure.')
        if type(camera) is not int or camera not in (0, 1) or camera == 1 and not wide_camera_identity(adapter.record):
            raise ValueError('Choose an available telescope camera.')
        adapter.abort.clear()
        label = 'Wide Angle' if camera == 1 else 'Telephoto'
        interrupt = ObservingStop() if continuous else None
        self.preview_interrupt = interrupt

        def preview_state(**updates):
            self.publish(camera_preview=dict(self.state['camera_preview'], **updates))

        def capture():
            session = self.telescope._session
            stopped_reason = None
            failed = False
            try:
                if adapter.arm_readback(adapter.observe_mount()) != 'away':
                    raise PermissionError('Open the arm and stop motion and tracking before taking a snapshot.')
                if self.stop.is_set():
                    return
                if camera == 1:
                    adapter._action('session_wide_camera_connect')
                first_view_deadline = monotonic() + 20
                while not self.stop.is_set():
                    if continuous and monotonic() >= first_view_deadline:
                        with self.telescope.lock:
                            if not session.visible():
                                stopped_reason = 'The viewfinder tab was no longer visible.'
                                break
                    with self.lock:
                        intent = self.steering_intent if interrupt and interrupt.is_set() else None
                        if intent and intent.read() is not None:
                            self.publish(phase='nudging', status='Checking before steering')
                            preview_state(state='paused', message=None)
                        else:
                            if intent is not None:
                                self.steering_intent = None
                                preview_state(state='acquiring',
                                              fresh_until=monotonic()+25, message=None)
                            intent = None
                            if interrupt is not None and not self.stop.is_set():
                                interrupt.clear()
                                adapter.abort.clear()
                    if intent:
                        adapter.steer(intent, preview_camera=camera)
                        with self.lock:
                            intent.ended.set()
                            if self.steering_intent is intent:
                                self.steering_intent = None
                                preview_state(state='acquiring',
                                              fresh_until=monotonic()+25, message=None)
                            if self.preview_stow is None:
                                self.publish(phase='terrestrial_preview', status=f'Refreshing {label} preview')
                        continue
                    result = adapter.capture_frame(seconds, camera=camera, terrestrial=continuous or camera == 1,
                                                   interrupt=interrupt)
                    if result is None:
                        if continuous and not self.stop.is_set() and interrupt.is_set():
                            continue
                        break
                    if result.get('state') == 'preview_unchanged':
                        if not continuous:
                            raise RuntimeError('Wide Angle returned the previous raster. Change the view or exposure before taking another photo.')
                        with self.lock:
                            if not interrupt.is_set():
                                preview_state(state='stalled', message='Camera returned the previous image. Waiting for a fresh frame.')
                        continue
                    if not continuous and camera == 1:
                        # Save the verified transient through the existing owner.
                        # The core lease and the snapshot worker remain active.
                        saved = self.telescope._acquisition.save_preview(adapter.key, result['capture_id'])
                        result = {**result, **saved, 'transient':False}
                    with self.lock:
                        photo = dict(capture_id=result['capture_id'], original=result.get('original'), camera=camera,
                                     transient=bool(result.get('transient')), received_at=result.get('received_at'),
                                     source=result['source'])
                        if continuous:
                            status = self.state['camera_preview']
                            preview_state(state='stopping' if self.stop.is_set() else 'paused' if interrupt.is_set() else 'active',
                                          message=None, frame_count=status['frame_count']+1,
                                          last_frame_at=photo['received_at'], fresh_until=monotonic()+25)
                        self.publish(terrestrial_snapshot=photo)
                    if not continuous:
                        break
            except (OSError, ValueError, RuntimeError) as error:
                failed = True
                stopped_reason = str(error)
                raise
            finally:
                with self.lock:
                    if continuous:
                        if self.steering_intent is not None:
                            self.steering_intent.ended.set()
                            self.steering_intent = None
                try:
                    if camera == 1 and not adapter.unsafe(terrestrial_camera=1):
                        owner = self.telescope._equipment.owner('camera', 1)
                        if owner.owns(adapter.record):
                            adapter._action('session_wide_camera_disconnect')
                except (OSError, ValueError, RuntimeError) as error:
                    failed = True
                    stopped_reason = str(error)
                    raise
                finally:
                    with self.lock:
                        stow = self.preview_stow
                        self.preview_stow = None
                        self.preview_interrupt = None
                        if stow is not None:
                            self.publish(preview_stowing=False)
                        if continuous:
                            preview_state(state='stalled' if failed else 'stopped', message=stopped_reason)
                        if not failed:
                            if stow is None:
                                self.publish(phase=previous, status=None)
                            else:
                                self.publish(phase='stowing', status='Checking mount before stow', error=None)
                if stow is not None:
                    self.stow_field(*stow)

        if continuous:
            self.publish(terrestrial_snapshot=None, camera_preview=dict(
                camera=camera, state='acquiring', frame_count=0, last_frame_at=None,
                fresh_until=monotonic()+25, message=None))
        else:
            self.publish(camera_preview=None)
        self.publish(phase='terrestrial_preview' if continuous else 'snapshot',
                     status=f'Refreshing {label} preview' if continuous else f'Taking a {label} snapshot', error=None)
        self.start(capture)
        return self.snapshot()

    def start_field(self, seconds, count, *, target=None, autofocus=False, dither=False,
                    physical_visit=None, session_id=None, requested_filter=None):
        from .alpaca_observing import AlpacaCamera, CameraSource
        from .acquisition import FIELD_SECONDS
        from .pointing_parameters import outdoor_geometry, safe_catalogue_geometry
        from .recorded_sky import integrate, supported
        if not isinstance(self.adapter, AlpacaCamera) or self.state['phase'] not in ('ready','stopped','failed'):
            raise PermissionError('Connect the independent camera before acquiring.')
        if self.adapter.unsafe():
            raise PermissionError('Resolve the camera safety stop before starting another exposure.')
        if type(count) is not int or count < 0 or type(seconds) not in (int,float) or seconds not in FIELD_SECONDS:
            raise ValueError('Choose an exposure count and supported duration. Use 0 to acquire until stopped.')
        if not supported():
            raise RuntimeError('Install the portable Photon Engine before starting acquisition.')
        measured_target = self.state.get('verified_field_target') if self.adapter.tracked else None
        from .optical_recovery import target_direction
        if target and self.adapter.tracked and (not measured_target or target_direction(measured_target) != target_direction(target)):
            raise PermissionError('Stow and reconnect before imaging a different independent target.')
        if requested_filter is not None and requested_filter not in ('ircut','lp'):
            raise ValueError('Choose IR/CUT or LP explicitly.')
        if physical_visit and requested_filter not in (None,physical_visit.link['filter']):
            raise PermissionError('The selected filter differs from the authorized programme.')
        band = physical_visit.link['filter'] if physical_visit else requested_filter
        sky_target = target or measured_target

        def active_site():
            config, _ = SettingsStore(self.telescope.directory).read()
            return next((site for site in config['sites'] if site['id'] == config['active_site_id']), None)

        observation_site = active_site() if sky_target else None
        geometry_site = ({key:observation_site[key] for key in ('latitude','longitude','elevation_m','timezone')}
                         if observation_site else None)
        identifier = session_id or uuid4().hex
        if physical_visit:
            physical_visit.check_target(target, seconds, identifier)
            physical_visit.pin(self, target)
        folder = self.recorded_root / identifier
        self.recorded_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.storage.require_camera_integration_space(self.recorded_root)
        folder.mkdir(mode=0o700)
        from .recorded_sky import INTENT, _replace

        dataset = measured_target or {'name':'Camera 0 · current field'}
        intent = dict(id=identifier, source='alpaca', dataset=dataset, visit=None)
        _replace(folder / INTENT, json.dumps(intent, allow_nan=False).encode())
        originals = folder / 'exposures'
        originals.mkdir(mode=0o700)
        self.recorded_previews = {}
        self.pulse_timings = {}
        self.recorded_started = monotonic()
        name = measured_target['name'] if measured_target else 'Camera 0 · current field'
        self.publish(id=identifier, phase='preparing', observing_target=measured_target or {'name':name},
                     stats=None, error=None, captures=[], preview_id=None, stack_revision=None, focus_evidence=None, focus_samples=None,
                     recorded_outcome=None, recorded_products=[], field_solution=None, independent_stack=True, image_source='alpaca',
                     requested_filter=band, verified_filter=None,
                     observing_sequence=dict(slew='pending', centre='pending',
                                             focus='pending' if autofocus else 'skipped', capture='pending',
                                             finish='pending') if target else None,
                     dither_pulses=0, settings={'seconds':seconds,'count':count,'dither':dither},
                     status='Checking telephoto camera', preview_kind='Alpaca camera · independent integration')
        adapter = self.adapter
        adapter.abort.clear()
        if self.pulse:
            self.pulse.event('field-start',source='alpaca')

        def take():
            if physical_visit and not physical_visit.check_window(seconds):
                self.stop.set()
                return None
            if sky_target:
                if observation_site is None or active_site() != observation_site:
                    raise RuntimeError('The observing site changed. Tracking will stop and completed images will be saved.')
                now = datetime.now(timezone.utc)
                if not all(safe_catalogue_geometry(outdoor_geometry(sky_target,geometry_site,instant))
                           for instant in (now, now+timedelta(seconds=seconds))):
                    raise RuntimeError('The target is leaving the safe observing window. Completed images will be saved.')
            completed = len(self.state['captures'])
            if dither and completed and completed % 3 == 0:
                directions = (0, 1, 2, 3, 1, 0, 3, 2)
                self.publish(status='Dithering and checking mount settle')
                adapter.dither(target, directions[(completed // 3 - 1) % len(directions)])
            if band is None:
                frame = adapter.frame(seconds, originals)
            else:
                # A prior selection or exposure cannot verify this capture.
                self.publish(verified_filter=None)
                try:
                    frame = adapter.frame(seconds, originals, requested_filter=band)
                except (OSError, RuntimeError, ValueError):
                    self.publish(filterwheel=None)
                    raise
                if frame is not None:
                    if frame.filter_error:
                        self.publish(filterwheel=None)
                    else:
                        self.publish(verified_filter=frame.filter)
            return physical_visit.verify(frame, target) if physical_visit and frame else frame

        def run():
            label = name
            try:
                if physical_visit:
                    if not physical_visit.check_window(seconds):
                        raise ObservingCancelled()
                    wheel = physical_visit.select_filter(adapter)
                    self.publish(filterwheel=wheel)
                    if not physical_visit.check_window(seconds):
                        raise ObservingCancelled()
                elif requested_filter is not None:
                    from .onboard_accessories import select_observing_filter
                    wheel = select_observing_filter(adapter, requested_filter)
                    self.publish(filterwheel=wheel)
                if sky_target:
                    adapter.pointing_visit = physical_visit
                    checks = self.recorded_root / 'pointing' / identifier
                    checks.mkdir(mode=0o700, parents=True)
                    if not self.prepare_field(sky_target, checks):
                        raise ObservingCancelled()
                    for verified in ('slew','centre'):
                        self.observing_step(verified, 'done')
                    if autofocus:
                        if physical_visit and not physical_visit.check_window(seconds):
                            raise ObservingCancelled()
                        self.observing_step('focus','active')
                        self.publish(phase='focusing', status='Measuring stellar focus')
                        if not adapter.autofocus(sky_target, checks):
                            raise ObservingCancelled()
                        self.observing_step('focus','done')
                    self.observing_step('capture','active')
                    label = sky_target['name']
                    self.publish(phase='preparing', status='Checking telephoto camera', observing_target=sky_target)
                source = CameraSource(take, count or None, self.stop)
                integrate(self, 'camera0-'+adapter.key, label, source, folder, provenance='alpaca',
                          plan_visit=physical_visit.link if physical_visit else None)
                if target:
                    completed = (self.state.get('recorded_outcome') == 'completed'
                                 and bool((self.state.get('stats') or {}).get('accepted')))
                    self.observing_step('capture','done' if completed else 'interrupted')
                    if completed:
                        self.observing_step('finish','done')
            finally:
                adapter.pointing_visit = None
                if (sky_target or self.stop.is_set()) and adapter.tracked:
                    try:
                        # The mount worker independently verifies that the
                        # cameras are idle before sending tracking off.
                        adapter.stop_tracking()
                    except (OSError, RuntimeError, ValueError) as error:
                        message = self.state.get('error')
                        raise RuntimeError((message+' ' if message else '')+
                                           'Tracking-off could not be verified. '+str(error)) from error
        self.start(run)
        return self.snapshot()

    def start_recorded(self, key, speed, reject_trails=True, reject_clouds=False, *, session_id=None):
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
        session = session_id or uuid4().hex
        root = self.product_root()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        destination = root / session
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

    def start(self, task, *args, stop=None):
        from .finish_http import release_idle_cache

        release_idle_cache()
        self.stop = ObservingStop() if stop is None else stop
        self.worker = Thread(target=self.execute, args=(task, args), daemon=True, name='immediate-observing')
        self.worker.start()

    def execute(self, task, args):
        try:
            if self.state.get('source') == 'alpaca':
                # Let an admitted Alpaca poll finish before using the session.
                deadline = monotonic() + 12
                with self.telescope.lock:
                    session = self.telescope._session
                    reading = session.thread if session.busy() and session.job['action'] in (
                        'session_poll','session_observe_poll') else None
                if reading:
                    reading.join(max(0, deadline-monotonic()))
                    if reading.is_alive():
                        raise RuntimeError('The current equipment reading is still finishing. Try again shortly.')
            task(*args)
        except ObservingCancelled:
            self.interrupt_observing_step()
            self.publish(phase='stopped', status=None)
        except (OSError, ValueError, RuntimeError, PermissionError, TimeoutError) as error:
            self.interrupt_observing_step()
            unsafe = self.adapter and self.adapter.unsafe()
            survey = self.state.get('survey_capture')
            if survey and survey['state'] == 'running':
                self.publish(survey_capture={**survey, 'state':'recovery_required' if unsafe else 'interrupted',
                                             'error':str(error), 'current':None})
            if task == self.connect and not unsafe and not (self.state.get('source')=='alpaca' and self.telescope._session.owned(self.adapter.record)):
                self.adapter = None
                self.hardware_reserved.clear()
                self.publish(source=None, phase='disconnected', error=str(error))
            else:
                if unsafe:
                    self.hardware_reserved.clear()
                self.publish(phase='action_required' if unsafe else 'failed', error=str(error), status=None,
                             **({'tracking':None} if unsafe else {}))

    def change_operating_mode(self, mode, busy):
        if mode not in ('live', 'simulator'):
            raise ValueError('Choose Live Observatory or Simulator.')
        with self.telescope.lock:
            live = self.telescope.live_in_use()
            current = 'live' if live else self.telescope._context.saved['mode']
            if mode == current:
                if mode == 'live' and self.telescope._context.saved['mode'] != mode:
                    self.telescope._context.save(mode=mode)
                return self.snapshot()
            other_imaging = self.imaging.snapshot().get('session') if self.imaging else None
            if busy or live or self.state['source'] == 'recorded' or (other_imaging or {}).get('state') in ACTIVE:
                raise PermissionError('Finish the current observation and disconnect before changing observatory mode.')
            self.telescope._context.save(mode=mode)
            if isinstance(self.adapter, SimulatedSky):
                self.adapter.disconnect()
                self.adapter = None
            self.state = dict(source=None, phase='disconnected', target=None, error=None)
            self.recorded_previews.clear()
        return self.snapshot()

    def connect(self):
        self.adapter.connect()
        self.publish(phase='ready')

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

    def apply_observing_filter(self, requested):
        if requested is None:
            return
        self.check_stop()
        self.observing_step('filter','active')
        self.publish(status=f'Verifying {OBSERVING_FILTERS[requested]} observing filter', verified_filter=None)
        wheel = self.adapter.apply_observing_filter(requested)
        if observing_filter_key(wheel['name']) != requested:
            raise RuntimeError('The requested observing filter could not be verified. Acquisition has stopped.')
        self.publish(verified_filter=OBSERVING_FILTERS[requested], filterwheel=wheel)
        self.observing_step('filter','done')
        self.check_stop()

    def run(self, image, target, settings):
        if self.state.get('mount_mode')=='EQ':
            alignment=self.state.get('alignment') or {}
            mode_source=self.state.get('source')
            if not alignment.get('ready') or alignment.get('source')!=('native' if mode_source=='telescope' else 'emulated'):
                raise PermissionError('Measure and verify EQ polar alignment before acquiring a target.')
        self.adapter.admit('image' if image else 'goto', settings)
        self.apply_observing_filter(settings['filter'])
        self.check_stop()
        self.adapter.acquire(target, settings)
        self.check_stop()
        if not image:
            self.publish(phase='acquired')
            return
        self.adapter.image(target, settings)
        if self.state['source']=='simulator' or not self.state.get('independent_stack'):
            self.publish(phase='stopped', status=None)

    def plan_visit_request(self, value, target, settings, session):
        if value is None:
            return None
        if self.state['source'] != 'simulator':
            raise ValueError('Verified plan-visit credit is available for Holodeck sessions.')
        field = [target.get(key) for key in ('id', 'ra_hours', 'dec_degrees', 'frame')]
        if (type(value) is not dict or set(value) - {'revision'} != {'plan', 'entry', 'field'}
                or value['field'] != field):
            raise ValueError('The acquisition centre or plan visit changed. Reopen it from Mission Control.')
        key = visit_revisions.visit_key(value['plan'], value['entry'], value.get('revision'))
        visit_revisions.admit_start(self.virtual_root, key)
        link = dict(value, session=session, mode='simulator',
                    filter=settings['filter'], seconds=settings['seconds'])
        if target['id'].startswith('FIELD:'):
            from .projects import observing_projects
            observing_projects(self).pin_session(key, link, target)
        return link

    def split_plan_visit(self, value):
        if set(value) != {'plan', 'entry', 'revision', 'total', 'first'}:
            raise ValueError('Invalid acquisition split.')
        key = visit_revisions.visit_key(value['plan'], value['entry'], value['revision'])
        with self.lock:
            if self.closed:
                raise RuntimeError('The observing service is shutting down.')
            try:
                return visit_revisions.commit_split(self.virtual_root, key, value['total'], value['first'],
                                                     lambda: self.visit_started(*key[:2]))
            except (KeyError, AttributeError) as error:
                raise RuntimeError('Visit history unavailable. Retry when the observatory can verify this visit.') from error

    def visit_started(self, plan, entry):
        # A requested visit blocks a split even before optical verification.
        # Only verified_plan_visit supplies credit.
        from .recorded_sky import acquisition_intent, open_registered

        def matches(link):
            return link is not None and (link['plan'].lower(), link['entry'].lower()) == (plan.lower(), entry.lower())

        with self.lock:
            if matches(self.state.get('plan_visit_request')):
                return True
            root = self.virtual_root / 'recorded-sky'
            try:
                sessions = list(root.iterdir())
            except FileNotFoundError:
                return False
            for folder in sessions:
                if not re.fullmatch('[0-9a-f]{32}', folder.name):
                    continue
                if folder.is_symlink():
                    raise ValueError('Invalid Holodeck session directory')
                if folder.name == self.state.get('id') and self.worker and self.worker.is_alive():
                    continue  # Active request was checked under this lock.
                try:
                    with open_registered(folder / 'session.json') as stream:
                        report = json.load(stream)
                    if report['id'] != folder.name or report['source'] != 'synthetic_fixture':
                        raise ValueError('Invalid Holodeck receipt')
                    if matches(report.get('plan_visit')):
                        return True
                except FileNotFoundError:
                    try:
                        if matches(acquisition_intent(folder, 'synthetic_fixture')['visit']):
                            return True
                    except FileNotFoundError:
                        # Legacy incomplete folders have no attribution evidence.
                        # Any admitted visit in the current ledger is already
                        # blocked by commit_split, independent of the receipt.
                        continue
                    except (ValueError, OSError, KeyError, TypeError) as error:
                        raise RuntimeError('An interrupted Holodeck association could not be verified.') from error
                except (ValueError, OSError, KeyError, TypeError) as error:
                    raise RuntimeError('A saved Holodeck receipt could not be verified.') from error
            return False

    def verified_plan_visit(self):
        visit = self.state.get('plan_visit_request')
        field = self.state.get('verified_field_target') or {}
        if (visit and self.state.get('source') == 'simulator'
                and visit['session'] == self.state.get('id')
                and (self.state.get('observing_sequence') or {}).get('centre') == 'done'
                and [field.get(key) for key in ('id', 'ra_hours', 'dec_degrees', 'frame')] == visit['field']
                and self.state.get('acquired_target') == field.get('id')
                and self.state.get('verified_filter') == OBSERVING_FILTERS[visit['filter']]):
            return deepcopy(visit)
        return None

    def check_stop(self):
        if self.stop.is_set():
            raise ObservingCancelled()

    def target(self, identifier):
        if type(identifier) is not str or not 0 < len(identifier) <= 100:
            raise ValueError('Choose one fixed catalogue target.')
        rows = LocalLibrary(self.telescope.directory).lookup([identifier])
        if len(rows) != 1 or rows[0].get('frame') != 'J2000':
            raise ValueError('This target does not have a supported fixed sky position.')
        row = rows[0]
        target = {key: row[key] for key in ('id', 'name', 'frame', 'ra_hours', 'dec_degrees')}
        if 'composition_revision' in row:
            target['composition_revision'] = row['composition_revision']
        return target

    def visibility(self, target):
        from .pointing_parameters import outdoor_geometry

        if self.telescope._context.saved['mode'] == 'simulator':
            geometry = self.telescope._context.virtual.geometry(target) if target else None
            return dict(visibility={key: geometry[key] for key in ('altitude_degrees', 'azimuth_degrees',
                        'sun_altitude_degrees', 'horizon_degrees')} if geometry else None)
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
            return None

    def shutdown(self):
        with self.lock:
            self.closed = True
            self.stop.set()
            if self.preview_interrupt is not None:
                self.preview_interrupt.set()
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


def rehearse_alignment(observation, recheck):
    if observation.stop.wait(.85):
        raise ObservingCancelled()
    azimuth,altitude=(.3,-.2) if recheck else (1.45,-1.2)
    observation.publish(alignment=dict(azimuth=azimuth,altitude=altitude,
                                       ready=recheck,source='emulated'))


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

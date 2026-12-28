# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent Camera 0 acquisition through the onboard Alpaca driver."""
import json
import os
from dataclasses import replace
from datetime import datetime, timezone
from itertools import count
from threading import Event
from time import monotonic, sleep

from .acquisition import FIELD_SECONDS
from .acquisition_parameters import FIELDS
from .alpaca import AlpacaError
from .captures import CaptureStore
from .fits_export import write
from .mount_recovery import S30_AUX_INTERFACES, DispatchPose, manual_mount_driver, s30_alpaca_v3, stationary_span
from .recorded_acquisition import Exposure, ExposureSource


CENTRING_TOLERANCE_ARCMIN = 3


class CameraSource(ExposureSource):
    """A frame is offered only after durable preservation and device completion."""
    drain_on_stop = True

    def __init__(self, take, count, stop):
        super().__init__(stop)
        self.take = take
        self.discovered = count

    def frames(self):
        for _ in count() if self.discovered is None else range(self.discovered):
            if self.stop.is_set():
                break
            frame = self.take()
            yield frame
            if frame is not None and frame.filter_error:
                raise RuntimeError(frame.filter_error)


class AlpacaCamera:
    def __init__(self, observing, key):
        self.observing = observing
        self.service = observing.telescope
        self.key = key
        self.abort = Event()
        self.tracked = False
        self.managing_mount = False
        self.mount_support = False
        self.stopped_arm_altitude = None
        self.park_pose = None
        self.optical_recovery = None
        self.verified_tracking_context = None
        self.pointing_visit = None
        self.manual_focus_readback = None
        self.heater_readback = None

    @property
    def catalogue_pointing(self):
        return self.mount_support and not getattr(self.service, 'indoor_pointing_proof', False)

    @property
    def record(self):
        return self.service._record(self.key)

    def unsafe(self, *, connecting=False, terrestrial_camera=0, accessory_owner=None):
        service = self.service
        with service.lock:
            camera = service._equipment.owner('camera', 0)
            if service._session.safety or service._equipment.conflict(self.key, observe_core=connecting):
                return True
            owners = [service._live, *service._equipment.owners.values()]
            if accessory_owner in owners and accessory_owner.owns(self.record):
                owners.remove(accessory_owner)
            if self.managing_mount and service._live.owns(self.record):
                owners.remove(service._live)
            if terrestrial_camera == 1:
                wide = service._equipment.owner('camera', 1)
                if wide in owners and wide.owns(self.record):
                    owners.remove(wide)
            def unresolved(owner):
                # A true GET by this backend does not confer ownership. Connect
                # can recheck that observation; active operations cannot use it.
                if connecting and owner in (service._live, camera):
                    link = owner.links.get(self.key, {})
                    if link.get('intent') == 'external' and link.get('phase') != 'safety_stop' and not owner.busy():
                        return False
                return owner.unsafe()
            if any(unresolved(owner) for owner in owners if owner is not camera):
                return True
            return (unresolved(camera) and not camera.owns(self.record)
                    or service._motion.unsafe() or service.retired_operation_pending())

    def core_leases(self, record):
        """Return the current Camera 0 and optional mount leases under the service lock."""
        owned = set(self.service._session.owned(record))
        camera = ('camera', 0)
        mount = ('telescope', 0)
        if owned not in ({camera}, {camera, mount}) or self.tracked and mount not in owned:
            return ()
        camera_owner = self.service._equipment.owner(*camera)
        leases = (camera_owner._leases[record['id']],)
        if mount in owned:
            leases += (self.service._live._leases[record['id']],)
        return leases

    def owns_core(self, record, expected):
        current = self.core_leases(record)
        return bool(current) and len(current) == len(expected) and all(
            current_lease is expected_lease for current_lease, expected_lease in zip(current, expected))

    def heater_snapshot(self):
        if self.heater_readback is None or not self.service.lock.acquire(blocking=False):
            return None
        try:
            data, leases, tracked, stamp = self.heater_readback
            if self.tracked != tracked or self.unsafe() or not self.owns_core(self.record, leases):
                self.heater_readback = None
                return None
            age = max(0, monotonic()-stamp)
            return dict(data, age_seconds=round(age,1), state='available' if age < 30 else 'stale',
                        source='device_readback')
        finally:
            self.service.lock.release()

    def focus_snapshot(self):
        """Both panels project the same manual readback for its original equipment state."""
        if self.manual_focus_readback is None or not self.service.lock.acquire(blocking=False):
            return None
        try:
            if self.manual_focus_readback is None:
                return None
            data, leases, tracked = self.manual_focus_readback
            if self.tracked == tracked and not self.unsafe() and self.owns_core(self.record, leases):
                return data
            self.manual_focus_readback = None
            return None
        finally:
            self.service.lock.release()

    def link_state(self, *, mount=False, verifying_connection=False):
        service = self.service
        if not service.lock.acquire(blocking=verifying_connection):
            return 'checking'
        try:
            owner = service._live if mount else service._equipment.owner('camera', 0)
            if mount and not self.managing_mount:
                return 'disconnected'
            if not owner.owns(self.record) or service._session.safety:
                return 'recovery'
            # The dashboard also needs working instrument readbacks. A
            # connection admission itself checks the lease, then reads state.
            if not verifying_connection and service._inspector.interrupted(self.key, owner.kind, owner.number):
                return 'stale'
            stamp = owner.links[self.key].get('observed_at')
            if stamp and 0 <= (datetime.now(timezone.utc)-datetime.fromisoformat(stamp)).total_seconds() < 30:
                return 'verified'
            return 'stale'
        finally:
            service.lock.release()

    def observe_mount(self, *, include_site=False, include_connections=False):
        """Read onboard encoders only on connection or an explicit status check."""
        from .alpaca import AlpacaDevice, AlpacaEndpoint, ReadPermit, confirmation_token, property_path
        record = self.record
        members = ('driverversion','alignmentmode','athome','altitude','azimuth','slewing','tracking','atpark','interfaceversion',
                   'equatorialsystem','canslewasync','cansettracking','canpark','canpulseguide')
        if include_connections:
            members = ('connected',) + members
        if include_site:
            members += ('sitelatitude','sitelongitude','siteelevation')
        endpoint = AlpacaEndpoint(record['ip'], record['port'])
        paths = tuple(property_path('telescope',0,member) for member in members)
        permit = ReadPermit(endpoint, paths, True, confirmation_token(endpoint,paths,len(paths)), len(paths))
        inventory = tuple(AlpacaDevice(d['device_type'],d['number'],d['name']) for d in record['alpaca']['interfaces'])
        mount = next(device for device in inventory if (device.device_type,device.number)==('telescope',0))
        observations = {}
        with self.service.lock:
            self.service._begin_hardware(read_only=True)
        try:
            with self.service._setup.client_factory(endpoint,permit=permit) as client:
                client.use_verified_inventory(inventory,tuple(record['alpaca']['api_versions']))
                for member in members:
                    from .alpaca_connection import read_interface_property
                    result = read_interface_property(self.service, record, client, mount, member)
                    if result.outcome == 'success' and result.socket_closed:
                        observations[member] = result.value
                    elif result.outcome not in ('not_implemented','not_connected'):
                        break
                    with self.service.lock:
                        self.service._inspector.property_readback(record,'telescope',0,member,result)
        finally:
            with self.service.lock:
                self.service._end_hardware()
        self.mount_support = (record.get('model_key') == 's30-pro'
                              and s30_alpaca_v3(observations.get('driverversion'), observations.get('interfaceversion'))
                              and observations.get('alignmentmode') == 0
                              and observations.get('equatorialsystem') == 1
                              and all(observations.get(member) is True for member in ('canslewasync','cansettracking','canpark')))
        observations['read_at'] = datetime.now(timezone.utc).isoformat()
        self.observing.publish(encoder_report=observations)
        return observations

    def check_link(self):
        # Equipment may have opened both interfaces on this backend before
        # Observe had an adapter. Reuse only its confirmed local lease.
        with self.service.lock:
            self.managing_mount = self.service._live.owns(self.record)
            owned = self.service._equipment.owner('camera', 0).owns(self.record)
            if self.unsafe() or not owned:
                raise RuntimeError('Control is unavailable. Disconnect the controlling observatory, then reconnect here.')
        self._action('session_read_state')
        if self.link_state(verifying_connection=True) != 'verified':
            raise RuntimeError('Camera connection could not be verified. Check Equipment.')
        self.observe_mount()
        if self.observing.state['phase'] == 'action_required' and self.managing_mount:
            self.observing.hardware_reserved.set()
            self.observing.publish(phase='ready', error=None, status=None)

    def _action(self, action, *, camera_handoff=False, independent_recovery=False, **fields):
        session = self.service._session
        session.action(dict(action=action, id=self.key, **fields), observing=True,
                       field_handoff=self if camera_handoff else None, independent_recovery=independent_recovery)
        worker = session.thread
        if worker:
            worker.join()
        if session.error:
            raise RuntimeError(session.error)

    def connect(self):
        session = self.service._session
        core = {('telescope', 0), ('camera', 0)}
        motion = self.service._motion
        with self.service.lock:
            needs_folded_check = motion.released_marker(self.record) is not None
        if needs_folded_check:
            self.observing.publish(status='Verifying the telescope is folded and idle…')
            motion.reconcile_released(self.record, cancelled=self.observing.stop.is_set)
            self._action('session_reconcile')
        with self.service.lock:
            owned = set(session.owned(self.record))
            if owned - core or self.service.retired_operation_pending():
                raise PermissionError('Finish the existing equipment operation before using Observe.')
            self.managing_mount = ('telescope', 0) in owned
            if self.unsafe(connecting=True):
                raise PermissionError('Resolve the existing equipment connection before using Observe.')
        try:
            # Reuse the guided Equipment owner. It only opens and verifies
            # interfaces, including when the telescope is at home.
            self._action('session_guided_connect')
        finally:
            with self.service.lock:
                self.managing_mount = self.service._live.owns(self.record)
        if self.link_state(verifying_connection=True) != 'verified':
            raise RuntimeError('Camera control could not be verified. If another observatory is connected, disconnect it there and try again.')
        self.observe_mount()
        self.observing.publish(evidence='Onboard Alpaca equipment', tracking=None)

    def recover(self):
        motion = self.service._motion
        with self.service.lock:
            needs_folded_check = motion.released_marker(self.record) is not None
        if needs_folded_check:
            self.connect()
            return
        self._action('session_recover_idle', independent_recovery=True,
                     supervised=True, no_other_controller=True)
        self.connect()

    def _pointing(self, action, *, correction=None, recovery=None, intended=None, **fields):
        mount = self.service._motion
        mount._pointing_action(dict(action=action, id=self.key, supervised=True,
                                    no_other_controller=True, clearance_confirmed=True,
                                    outdoor_setup_confirmed=True, **fields),
                               observing=True, independent_observe=True, correction=correction, owner=self, recovery=recovery, intended=intended)
        while mount.thread.is_alive():
            mount.thread.join(.15)
            if (action == 'motion_pointing_execute' and self.observing.stop.is_set()
                    and mount.state['phase'] in ('executing', 'observing_target')
                    and mount.abort_receipt is None):
                try:
                    mount._pointing_action(dict(action='motion_pointing_stop', id=self.key),
                                           observing=True, independent_observe=True)
                except PermissionError:
                    # The worker may have completed after the phase check.
                    if mount.thread.is_alive() and mount.state['phase'] in ('executing', 'observing_target'):
                        raise
        if (action == 'motion_pointing_execute' and self.observing.stop.is_set()
                and mount.state['phase'] == 'uncertain'):
            self._recover_stopped_slew()
        if mount.state.get('error'):
            raise RuntimeError(mount.state['error'])
        return mount.state

    def _recover_stopped_slew(self):
        mount = self.service._motion
        settled = None
        if mount.abort_thread:
            mount.abort_thread.join(5)
            if mount.abort_thread.is_alive():
                raise RuntimeError('Abort response is still pending. Check Equipment before another operation.')
        try:
            self._pointing('motion_pointing_tracking', enabled=False, confirmation='TRACKING OFF')
        except (PermissionError, RuntimeError):
            # Before removing the guard, reconcile through independent stationary
            # readings. An Abort or Track ACK is insufficient by itself.
            mount.action(dict(action='motion_reconcile', id=self.key,
                               observation='encoder_stationary', confirmed=True), field_recovery=self)
            mount.thread.join()
            if mount.state['phase'] != 'reconciled':
                raise RuntimeError('Stop could not verify stationary, tracking-off encoders: '+str(mount.state['error']))
            settled = mount.state['after']
        self.tracked = False
        self.verified_tracking_context = None
        self.observing.publish(tracking=False, field_solution=None, verified_field_target=None)
        return settled

    def point(self, target):
        service = self.service
        if not self.catalogue_pointing:
            raise PermissionError('Catalogue pointing requires the verified S30 Pro Alt/Az driver. Use Check equipment to refresh the mount readback.')
        owned = set(service._session.owned(self.record))
        if self.unsafe() or ('camera', 0) not in owned:
            raise PermissionError('A locally owned idle telephoto camera is required.')
        # Pointing owns the mount alone. Existing camera data is untouched.
        if owned == {('camera', 0), ('telescope', 0)} and self.managing_mount and not self.tracked:
            self._action('session_camera_disconnect', camera_handoff=True)
        elif owned == {('camera', 0)}:
            self.disconnect()
            self.managing_mount = True
            self._action('session_connect', mount_only=True)
        else:
            raise PermissionError('Release the existing mount connection before independent pointing.')
        if set(service._session.owned(self.record)) != {('telescope', 0)}:
            raise RuntimeError('Mount ownership could not be verified.')
        return self._move(target)

    def _move(self, target, correction=None, *, recovery=None):
        service = self.service
        review = self._pointing('motion_pointing_prepare', target_id=target['id'], correction=correction, recovery=recovery, intended=target)
        if review['phase'] != 'pointing_prepared':
            raise RuntimeError('The mount did not return a usable pointing review.')
        if self.observing.stop.is_set():
            self.stop_tracking()
            self._action('session_disconnect')
            return False
        result = self._pointing('motion_pointing_execute', target_id=target['id'], correction=correction, recovery=recovery, intended=target,
                                review_id=service._motion.pointing_preparation['id'],
                                confirmation='ONE SUPERVISED GOTO')
        if self.observing.stop.is_set() and result['phase'] == 'reconciled':
            return False
        if (result['phase'] != 'complete' or result.get('after', {}).get('tracking') is not True
                or result.get('verification') != 'mount_encoder_and_reported_equatorial_coordinates'):
            raise RuntimeError('Pointing did not produce verified tracking and mount coordinates.')
        self.tracked = True
        simulated = result.get('source') == 'synthetic_fixture'
        self.observing.publish(tracking=True, field_simulated=simulated,
                               pointing_evidence='Mount encoders verified; optical field not verified')
        if self.observing.stop.is_set():
            self.stop_tracking()
            return False
        self._action('session_camera_connect', camera_handoff=True)
        if set(service._session.owned(self.record)) != {('camera', 0), ('telescope', 0)}:
            raise RuntimeError('Tracking is active but telephoto camera ownership was not verified.')
        self.observe_mount()
        return True

    def check_pointing_window(self):
        visit = self.pointing_visit
        return visit is None or visit.check_window(5)

    def optical_context(self):
        """Capture the current site and mount lease without deriving authority from GET."""
        from .settings import SettingsStore
        config, _ = SettingsStore(self.service.directory).read()
        site = next((s for s in config['sites'] if s['id'] == config['active_site_id']), None)
        live = self.service._live
        with self.service.lock:
            lease = live._leases.get(self.key) if live.owns(self.record) else None
            if not site or not lease:
                raise RuntimeError('The site or telescope ownership changed. Reconnect and review Equipment.')
            return site, (lease['epoch'], lease['marker'], lease['issued_at'])

    def check_tracking_pose(self):
        # Refresh both owner links, then check the mount activity independently.
        self._action('session_read_state')
        from time import monotonic
        started = monotonic()
        report = self.observe_mount(include_connections=True)
        if (report.get('connected') is not True or report.get('tracking') is not True
                or report.get('slewing') is not False or report.get('atpark') is not False
                or report.get('athome') is not False or report.get('alignmentmode') != 0
                or report.get('equatorialsystem') != 1 or not self.service._live.owns(self.record)
                or not self.service._equipment.owner('camera', 0).owns(self.record)):
            raise RuntimeError('Stationary tracking or Camera 0 ownership could not be verified.')
        if not all(axis in report for axis in ('altitude', 'azimuth')):
            raise RuntimeError('Tracking encoders are unavailable.')
        return DispatchPose(report, started, monotonic())

    def record_optical_sync(self, recovery, state):
        from .recorded_sky import _replace
        suffix = '.sync-pending.json' if state['state'] == 'pending' else '.sync-verified.json'
        _replace(recovery['receipt'].with_suffix(suffix),
                 json.dumps(state, allow_nan=False).encode())

    def check_optical_recovery(self, item, target, site, *, context=None):
        from .field_astrometry import file_identity
        from .optical_recovery import target_direction

        if (item is not self.optical_recovery or self.observing.stop.is_set()
                or item['site'] != site or target_direction(item['target']) != target_direction(target)):
            raise AlpacaError('Optical evidence or observation context changed. Reacquire the field.')
        try:
            current_context = self.optical_context() if context is None else context
            current_identity = file_identity(item['path'].stat(follow_symlinks=False))
        except (OSError, ValueError, RuntimeError) as error:
            raise AlpacaError('Could not revalidate the pointing exposure and equipment. Reacquire the field.') from error
        if current_context != (site, item['lease']) or current_identity != item['identity']:
            raise AlpacaError('Optical evidence or observation context changed. Reacquire the field.')
        self.check_optical_recovery_age(item)

    @staticmethod
    def check_optical_recovery_age(item):
        from time import monotonic

        if monotonic() - item['captured'] > 90:
            raise AlpacaError('The pointing exposure expired. Reacquire the field.')

    def centre(self, target, folder):
        from uuid import uuid4
        from time import monotonic
        from astropy.coordinates import SkyCoord
        from astropy import units as u
        from .blind_astrometry import resolve
        from .field_astrometry import file_identity, verify
        from .recorded_sky import _replace
        from .sky_feedback import recenter
        from .optical_recovery import observe_tracking

        direction = SkyCoord(target['ra_hours'] * u.hourangle, target['dec_degrees'] * u.deg,
                             frame='icrs' if target['frame']=='ICRS' else 'fk5').icrs
        wanted = float(direction.ra.deg), float(direction.dec.deg)
        self.verified_tracking_context = None
        self.observing.publish(field_solution=None)
        sync_used = correction_used = False
        seen_rasters = set()
        # One original frame, one post-Sync frame and one post-correction frame.
        for attempt in range(3):
            if not self.check_pointing_window():
                self.observing.stop.set()
                return False
            context = self.optical_context() if self.tracked else None
            trajectory = [self.check_tracking_pose()] if context is not None else []
            motion = self.service._motion.state
            operation = motion.get('operation_id')
            self.observing.publish(status='Measuring the target field from a new exposure')
            frame = self.frame(5, folder, display=False)
            if frame is None:
                return False
            captured = monotonic()
            receipt_path = folder / f'pointing-{attempt + 1}.json'
            receipt = dict(schema_version=1, target=target,
                           mount={key: motion.get(key) for key in
                                  ('operation_id', 'source', 'before', 'after', 'geometry',
                                   'command_coordinates', 'reported_separation_degrees', 'job', 'history', 'optical_sync')},
                           encoder_report=self.observing.state.get('encoder_report'),
                           exposure=dict(file=frame.path.name, commanded_at=frame.commanded_at,
                                         device_start=frame.observed, measured_seconds=frame.seconds,
                                         requested_seconds=frame.requested_seconds, filter=frame.filter))

            def save():
                _replace(receipt_path, json.dumps(receipt, allow_nan=False).encode())

            try:
                if self.observing.stop.is_set():
                    receipt.update(optical=dict(state='stopped'))
                    return False
                if frame.invalid or not frame.commanded_at:
                    raise ValueError('No verified fresh pointing capture was available.')
                identity = file_identity(frame.path.stat(follow_symlinks=False))
                receipt['exposure']['identity'] = identity
                try:
                    result = verify(frame.path, target, identity=identity, fingerprint=True)
                except ValueError as error:
                    receipt['local_failure'] = str(error)
                    self.observing.publish(status='Searching the sky for the measured stars')
                    result = resolve(frame.path, identity, self.observing.stop)
                if trajectory:
                    observe_tracking(trajectory, self.check_tracking_pose())
                    receipt['tracking_poses'] = [pose.values for pose in trajectory]
                raster = result['raster_sha256']
                if (raster in seen_rasters or self.service._motion.state.get('operation_id') != operation
                        or file_identity(frame.path.stat(follow_symlinks=False)) != identity
                        or context is None or self.optical_context() != context):
                    raise ValueError('Pointing frame or equipment context was repeated or changed.')
                if not self.check_pointing_window():
                    receipt.update(optical=dict(state='stopped', reason='The physical visit is no longer authorized.'))
                    return False
                seen_rasters.add(raster)
                measured = result['ra_degrees'], result['dec_degrees']
                offset = float(direction.separation(SkyCoord(*measured * u.deg)).arcmin)
                result['offset_arcmin'] = round(offset, 3)
                receipt.update(optical=result)
            except InterruptedError:
                receipt.update(optical=dict(state='stopped'))
                return False
            except (ValueError, OSError, RuntimeError) as error:
                receipt.update(optical=dict(state='unverified', reason=str(error)))
                raise RuntimeError('The stars did not verify a usable field. Pointing exposure saved. '
                                   + str(error)) from error
            finally:
                save()
            if self.observing.stop.is_set():
                return False
            self.observing.publish(field_solution=result)
            if offset <= CENTRING_TOLERANCE_ARCMIN:
                self.verified_tracking_context = context
                self.observing.publish(pointing_evidence='Centre verified against catalogue stars')
                return True
            if correction_used:
                break
            if self.unsafe() or not self.tracked:
                raise RuntimeError('Equipment state changed before optical correction.')
            correction = None
            if offset <= 20:
                correction = recenter(wanted, measured, wanted, max_arcmin=20)
                correction_used = True
                self.observing.publish(status='Correcting the remaining pointing error')
            elif not sync_used and offset <= 1200:
                sync_used = True
                self.observing.publish(status='Synchronizing the measured field and returning to the target')
            else:
                raise RuntimeError('Optical pointing is outside the supervised correction range. Recheck telescope setup.')
            site, lease = context
            recovery = dict(id=uuid4().hex, site=site, lease=lease, target=dict(target), captured=captured,
                            path=frame.path, identity=identity, solution=result, receipt=receipt_path,
                            tracking_samples=trajectory)
            self._action('session_camera_disconnect', camera_handoff=True)
            session = self.service._session
            if session.error or set(session.owned(self.record)) != {('telescope', 0)}:
                raise RuntimeError('Camera release before optical correction was not verified.')
            self.optical_recovery = recovery
            needs_stationary_check = False
            try:
                if not self._move(target, correction, recovery=recovery):
                    return False
            except RuntimeError:
                state = self.service._motion.state
                sync = state.get('optical_sync') or {}
                needs_stationary_check = (
                    correction is None and not self.observing.stop.is_set() and self.pointing_visit is None
                    and state.get('profile_id') == self.key and state.get('phase') == 'uncertain'
                    and sync.get('state') == 'awaiting_stationary_optical_check'
                    and sync.get('evidence_id') == recovery['id'])
                if not needs_stationary_check:
                    raise
            finally:
                self.optical_recovery = None
                _replace(receipt_path.with_suffix('.continuation.json'),
                         json.dumps(self.service._motion.pointing_receipts[-2:], allow_nan=False).encode())
            if needs_stationary_check:
                verified = self.verify_stationary_sync(target, receipt, recovery, folder)
                if verified is None or self.observing.stop.is_set():
                    return False
                self._action('session_camera_disconnect', camera_handoff=True)
                if session.error or set(session.owned(self.record)) != {('telescope', 0)}:
                    raise RuntimeError('Camera release before the original-target reslew was not verified.')
                self.optical_recovery = verified
                try:
                    if not self._move(target, recovery=verified):
                        return False
                finally:
                    self.optical_recovery = None
                    _replace(verified['receipt'].with_suffix('.continuation.json'),
                             json.dumps(self.service._motion.pointing_receipts[-2:], allow_nan=False).encode())
                seen_rasters.add(verified['solution']['raster_sha256'])
        raise RuntimeError('The measured field is still outside the three-arcminute centring tolerance.')

    def verify_stationary_sync(self, target, first, recovery, folder):
        """Measure the optical field again after reconciling the stopped mount."""
        from uuid import uuid4
        from time import monotonic
        from .field_astrometry import file_identity, verify
        from .optical_recovery import stationary_field_shift, sync_reference_matches
        from .recorded_sky import _replace

        site, lease = recovery['site'], recovery['lease']
        proof = folder / 'post-sync-field.json'
        record = dict(schema_version=1, target=target, previous=recovery['receipt'].name,
                      state='unverified')
        def stationary(pose):
            return (pose.get('connected') is True and pose.get('equatorialsystem') == 1
                    and pose.get('atpark') is False and self.arm_readback(pose) == 'away')

        try:
            self.check_optical_recovery_age(recovery)
            self.observing.publish(status='Stopping tracking to check the reported Sync')
            settled = self.stop_tracking()
            if self.observing.stop.is_set():
                return None
            if self.optical_context() != (site, lease):
                raise RuntimeError('The site or original mount ownership changed after Sync.')
            self._action('session_camera_connect', camera_handoff=True)
            with self.service.lock:
                core = self.core_leases(self.record)
            if len(core) != 2:
                raise RuntimeError('The optical check requires both owned equipment interfaces.')
            before = self.observe_mount(include_connections=True)
            record['mount_before'] = before
            samples = settled.get('stationary_samples', (settled,)) if settled is not None else ()
            if not samples or not stationary(before) or not stationary_span(*samples, before):
                raise RuntimeError('The settled encoder position changed before the post-Sync exposure.')
            self.observing.publish(status='Checking the optical field after Sync without moving')
            frame = self.frame(5, folder, display=False)
            captured = monotonic()
            if frame is None or self.observing.stop.is_set():
                return None
            record['exposure'] = dict(file=frame.path.name, commanded_at=frame.commanded_at,
                                      requested_seconds=frame.requested_seconds,
                                      device_start=frame.observed, measured_seconds=frame.seconds,
                                      filter=frame.filter)
            if frame.invalid or not frame.commanded_at:
                raise RuntimeError('No valid fresh exposure was available after Sync.')
            identity = file_identity(frame.path.stat(follow_symlinks=False))
            first_optical = first['optical']
            seed = dict(name='Pre-Sync optical field', frame='ICRS',
                        ra_hours=first_optical['ra_degrees'] / 15, dec_degrees=first_optical['dec_degrees'])
            optical = verify(frame.path, seed, identity=identity, fingerprint=True)
            record['exposure']['identity'] = identity
            record['optical'] = optical
            after = self.observe_mount(include_connections=True)
            record['mount_after'] = after
            with self.service.lock:
                same_core = self.owns_core(self.record, core)
            if (not stationary(after) or not same_core or self.optical_context() != (site, lease)
                    or file_identity(frame.path.stat(follow_symlinks=False)) != identity
                    or optical['raster_sha256'] == first_optical['raster_sha256']):
                raise RuntimeError('The post-Sync exposure, mount pose or ownership changed.')
            if not stationary_span(*samples, before, after):
                raise RuntimeError('The settled encoder position changed during the post-Sync optical check.')
            shift, direction = stationary_field_shift(first, record, site)
            record.update(horizontal_shift_arcmin=shift, measured_geometry=direction)
            if (shift > CENTRING_TOLERANCE_ARCMIN or not sync_reference_matches(before, direction)
                    or not sync_reference_matches(after, direction)):
                raise RuntimeError('The fresh optical position did not confirm the stationary post-Sync field.')
            record['state'] = 'verified_stationary_field'
            return dict(id=uuid4().hex, site=site, lease=lease, target=dict(target), captured=captured,
                        path=frame.path, identity=identity, solution=optical, receipt=proof,
                        stationary_sync=True, poses=[*samples, before, after])
        except (OSError, ValueError, RuntimeError) as error:
            record['reason'] = str(error)
            raise
        finally:
            _replace(proof, json.dumps(record, allow_nan=False).encode())

    def autofocus(self, target, folder):
        from .field_astrometry import verify
        from .onboard_accessories import Accessory
        from .sky_feedback import stellar_focus

        with self.service.lock:
            self.manual_focus_readback = None
        focuser = Accessory(self, 'focuser')

        def focus(offset=None):
            return focuser.run(offset, focus_scan=True)['position']

        def measure():
            frame = self.frame(5, folder, display=False)
            if frame is None or self.observing.stop.is_set():
                return None
            result = verify(frame.path, target, measure_focus=True)
            if result['offset_arcmin'] > CENTRING_TOLERANCE_ARCMIN + .5:
                raise RuntimeError('The target moved outside the verified focus field.')
            return result['stellar_fwhm_px']

        limits = focuser.run(focus_scan=True)
        home = current = limits['position']
        if not 20 <= home <= limits['max_step']-20 or limits['max_increment'] < 40:
            raise RuntimeError('The existing focus position cannot accommodate a complete bounded stellar sweep.')
        try:
            samples = []
            for offset in (-20, -10, 0, 10, 20):
                if self.observing.stop.is_set():
                    return False
                requested = home+offset
                current = focus(requested-current)
                if current != requested:
                    raise RuntimeError('The focus encoder did not reach the sampling position.')
                width = measure()
                if width is None:
                    return False
                samples.append((current, width))
            solution = stellar_focus(samples)
            if self.observing.stop.is_set():
                return False
            current = focus(solution['position']-current)
            final = measure()
            if final is None:
                return False
            if current != solution['position'] or final > min(width for _, width in samples)+.12:
                raise RuntimeError('A new exposure did not confirm the fitted stellar focus.')
        except (OSError, RuntimeError, ValueError):
            if not self.observing.stop.is_set() and not self.unsafe():
                measured = focus()
                if measured != home and focus(home-measured) != home:
                    raise RuntimeError('Autofocus failed and the previous position could not be restored.')
            raise
        self.observing.publish(focus_evidence=f'Measured stellar focus · position {current} · FWHM {final:.2f} px',
                               focus_samples=samples)
        return True

    def stop_tracking(self):
        mount = self.service._motion
        settled = None
        held = self.unsafe() and mount.can_stow_after_pointing_hold(self)
        if not self.tracked and not held:
            return
        if held:
            settled = self._recover_stopped_slew()
        else:
            result = self._pointing('motion_pointing_tracking', enabled=False, confirmation='TRACKING OFF')
            if (result['phase'] != 'complete' or result.get('verification') not in
                    ('tracking_readback_only', 'tracking_already_off_readback')):
                raise RuntimeError('Tracking-off readback was not verified.')
            self.tracked = False
            self.verified_tracking_context = None
        self.observing.publish(tracking=False, encoder_report=None, field_solution=None, verified_field_target=None)
        observed = self.observe_mount()
        if settled is not None:
            samples = tuple(mount.state['stationary_samples'])
            self.require_stow_pose(*samples, observed)
            return dict(observed, stationary_samples=(*samples, observed))
        return observed

    def dither(self, target, direction):
        if not self.tracked or self.observing.stop.is_set():
            return
        status = self._pointing('motion_pointing_dither', target_id=target['id'], direction=direction)
        if status.get('verification') != 'guide_pulse_finished_tracking_readback':
            raise RuntimeError('The mount did not verify that the dither had settled.')
        previous = self.observing.state.get('dither_pulses', 0)
        self.observing.publish(dither_pulses=previous+1)

    def _preserve_unread_camera_buffer(self):
        """Attempt local custody before release without starting another exposure."""
        from .acquisition import FIELDS, needs_camera_preservation
        from .captures import CaptureError

        service = self.service
        record = self.record
        # Partial-arm and legacy mount-only sessions may have no advertised
        # camera to preserve. Their physical release still needs to work.
        inventory = record.get('alpaca', {}).get('interfaces', ())
        if not any((item['device_type'], item['number']) == ('camera', 0) for item in inventory):
            return ''
        message = 'An image still needs saving. Check communication and storage, then retry Disconnect in Observe.'
        try:
            if not needs_camera_preservation(service, record, 0):
                return ''
            session = service._session
            with service.lock:
                camera = service._equipment.owner('camera', 0)
                if not camera.owns(record) or session.busy() or service._hardware_lease is not None:
                    raise RuntimeError(message)
                mount = service._live
                lease = mount._leases.get(self.key) if mount.owns(record) else None
                selection = dict.fromkeys(FIELDS)
                selection.update(camera=0,duration_seconds=5)
                target = service._acquisition.prepare(record, selection, True, preserve_existing=True,
                    workbench=True, observing='field_idle' if lease is not None else 'field')
                target = replace(target, preserve_only=True, mount_lease=lease)
                session._start('session_field_camera',self.key,preview=target,observing=True)
                worker = session.thread
            worker.join()
            report = service._acquisition.report or {}
            if report.get('state') != 'previous_buffer_preserved':
                raise RuntimeError(message)
            return ' · previous image preserved'
        except (CaptureError, AlpacaError, OSError, PermissionError, ValueError) as error:
            raise RuntimeError(message) from error

    def disconnect(self):
        with self.service.lock:
            self.managing_mount = self.service._live.owns(self.record)
        if self.unsafe():
            raise RuntimeError('Camera completion is uncertain. Check equipment recovery before disconnecting.')
        self.stop_tracking()
        custody = self._preserve_unread_camera_buffer()
        if self.service._session.owned(self.record):
            self._action('session_disconnect')
        if self.service._session.owned(self.record):
            raise RuntimeError('Camera 0 release could not be verified.')
        self.managing_mount = False
        return custody

    @staticmethod
    def arm_readback(report):
        """Calibrated encoder signatures for this Alt/Az driver. No motion authority."""
        altitude = report.get('altitude')
        if (not manual_mount_driver(report.get('driverversion'), report.get('interfaceversion'))
                or report.get('alignmentmode') != 0 or report.get('slewing') is not False
                or report.get('tracking') is not False or type(altitude) not in (int,float)):
            return None
        if report.get('athome') is True and -90 <= altitude <= -89:
            return 'home'
        if report.get('athome') is False and 0 <= altitude <= 80:
            return 'away'
        return None

    def open_arm(self):
        service = self.service
        if self.tracked or self.unsafe() or service._session.owned(self.record) != [('telescope',0),('camera',0)]:
            raise PermissionError('Connect both equipment interfaces and stop tracking before opening the arm.')
        pose = self.observe_mount()
        if self.arm_readback(pose) != 'home':
            raise PermissionError('Open Arm requires the verified folded position in Alt/Az.')
        self._action('session_camera_disconnect',camera_handoff=True)
        try:
            result, after = service._motion.deploy_arm(self)
        except (OSError, RuntimeError, ValueError):
            if not service._motion.unsafe():
                self.connect()
            raise
        if result == 'open':
            self.stopped_arm_altitude = None
            self.connect()
        else:
            self.finish_mount_stop(after['altitude'])
        return result

    def finish_mount_stop(self, altitude):
        if -89 < altitude < 0:
            # Keep the existing mount owner for stow. Opening the camera would
            # require a normal handoff, which correctly rejects a partial pose.
            self.stopped_arm_altitude = altitude
            if (self.unsafe() or self.service._session.owned(self.record) != [('telescope', 0)]
                    or self.stow_pose() != 'away'):
                raise RuntimeError('The stopped arm position or ownership could not be verified. Check Equipment.')
        else:
            self.stopped_arm_altitude = None
            self.connect()

    def steer(self, intent, *, preview_camera=None):
        from .mount_recovery import UPDATED_MANUAL_DRIVER

        service = self.service
        expected = [('telescope',0),('camera',0)]
        if preview_camera == 1:
            expected += [('camera',1)]
        if (self.tracked or self.unsafe(terrestrial_camera=preview_camera)
                or service._session.owned(self.record) != expected):
            raise PermissionError('Connect the telescope and stop tracking before steering.')
        if intent.read() is None or self.observing.stop.is_set():
            return
        report = self.observing.state.get('encoder_report') or {}
        if report.get('driverversion') == UPDATED_MANUAL_DRIVER:
            # The shared worker excludes exposure and telemetry jobs during
            # steering. Verify the connected camera is idle on the wire.
            pose = service._motion.steer(self, intent, keep_idle_camera=True,keep_idle_wide=preview_camera == 1)
            if pose is not None:
                self.observing.publish(encoder_report={**report, **pose, 'read_at':datetime.now(timezone.utc).isoformat()})
            return pose
        if preview_camera == 1:
            self._action('session_wide_camera_disconnect')
        self._action('session_camera_disconnect', camera_handoff=True)
        try:
            service._motion.steer(self, intent)
            return self.observe_mount()
        finally:
            if not service._motion.unsafe():
                self.connect()
                if preview_camera == 1 and not self.observing.stop.is_set():
                    self._action('session_wide_camera_connect')

    def nudge(self, axis, degrees):
        service = self.service
        if (self.tracked or self.unsafe()
                or service._session.owned(self.record) != [('telescope', 0), ('camera', 0)]
                or self.arm_readback(self.observe_mount()) != 'away'):
            raise PermissionError('Open the arm in Alt/Az and stop tracking before moving it.')
        if self.observing.stop.is_set():
            return
        self._action('session_camera_disconnect', camera_handoff=True)
        try:
            receipt = service._motion.nudge(self, axis, degrees)
            if receipt.get('stationary_verified'):
                self.observe_mount()
        finally:
            if not service._motion.unsafe():
                self.connect()
        if receipt.get('error'):
            raise RuntimeError(receipt['error'])

    def stow_pose(self, report=None):
        if report is None:
            report = self.observe_mount()
        pose = self.arm_readback(report)
        stopped_at = getattr(self,'stopped_arm_altitude',None)
        altitude = report.get('altitude')
        if (stopped_at is not None and report.get('atpark') is False and type(altitude) in (int,float)
                and abs(altitude-stopped_at)<.15 and report.get('alignmentmode')==0
                and manual_mount_driver(report.get('driverversion'), report.get('interfaceversion'))
                and report.get('tracking') is False
                and report.get('slewing') is False):
            return 'away'
        return pose

    def require_stow_pose(self, *samples):
        if self.stow_pose(samples[-1]) is None or not stationary_span(*samples):
            raise RuntimeError('Stationary mount pose changed. Review Equipment before confirming stow again.')

    def check_stow_connections(self, owned):
        from .alpaca import AlpacaEndpoint
        from .survey import AxisPulse
        service = self.service
        record = self.record
        with service.lock:
            service._begin_hardware(read_only=True)
        try:
            probe = AxisPulse(AlpacaEndpoint(record['ip'], record['port']), factory=service._motion.factory,
                              connection_context=(service, record))
            for kind, number in (('telescope', 0), *S30_AUX_INTERFACES):
                connected = probe.get(kind, number, 'connected')
                if connected is not ((kind, number) in owned):
                    raise PermissionError('An equipment connection changed. Check its controller before stowing.')
        finally:
            with service.lock:
                service._end_hardware()

    def stow(self, *, clearance_confirmed=True, keep_connected=False):
        service = self.service
        owned = set(service._session.owned(self.record))
        held = self.unsafe() and service._motion.can_stow_after_pointing_hold(self)
        if held and clearance_confirmed is not True:
            raise PermissionError('Confirm the arm path before recovering the mount for stow.')
        if (self.unsafe() and not held or
                owned not in ({('camera', 0)}, {('telescope', 0)}, {('camera', 0), ('telescope', 0)})):
            raise PermissionError('Locally owned idle equipment is required.')
        self.check_stow_connections(owned)
        stopped = self.stop_tracking()
        if self.unsafe():
            raise PermissionError('Equipment recovery is still required before stowing.')
        reference = self.observe_mount()
        samples = list(stopped.get('stationary_samples', (stopped,))) if stopped is not None else []

        def check_pose(sample):
            self.require_stow_pose(*samples, sample)
            samples.append(sample)

        check_pose(reference)
        initial = self.stow_pose(reference)
        if initial is None or type(reference.get('azimuth')) not in (int, float) or type(reference.get('atpark')) is not bool:
            raise PermissionError('The mount did not report a qualified stationary Alt/Az position.')
        sleep(.35)
        check_pose(self.observe_mount())
        if initial == 'home':
            recovering_partial = self.stopped_arm_altitude is not None
            if recovering_partial and not self.parked_home():
                raise RuntimeError('Verify stationary Home and Park before leaving partial-arm recovery.')
            self.stopped_arm_altitude = None
            custody = ''
            if not keep_connected:
                self.check_stow_connections(owned)
                custody = self.disconnect()
            final = self.observe_mount()
            check_pose(final)
            if not keep_connected and service._session.owned(self.record):
                raise RuntimeError('Equipment release could not be verified.')
            if not keep_connected:
                self.check_stow_connections(set())
            evidence = ('Stationary Home and Park verified' if final.get('atpark') is True
                        else 'Stationary Home verified · logical Park unverified')
            return evidence + custody
        if clearance_confirmed is not True:
            raise PermissionError('Confirm that the arm and its path are clear before stowing.')
        # Refresh an expired identity before releasing the camera or preparing
        # Park. A management failure leaves the existing interfaces intact.
        service._session._ensure_management(self.record, fresh_for=45)
        self.check_stow_connections(owned)
        check_pose(self.observe_mount())
        custody = ''
        if ('telescope', 0) in owned:
            if ('camera', 0) in owned:
                custody = self._preserve_unread_camera_buffer()
                self._action('session_camera_disconnect', camera_handoff=True)
        else:
            custody = self.disconnect()
            self._action('session_connect', mount_only=True)
        mount = service._motion
        if service._session.owned(self.record) != [('telescope',0)]:
            raise RuntimeError('Mount ownership changed before Park.')
        check_pose(self.observe_mount())
        self.park_pose = samples
        try:
            for action, fields in (('motion_prepare',{'command':'park'}),
                                   ('motion_execute',{'confirmation':'ARM PARK'})):
                if keep_connected and action == 'motion_execute':
                    self.observing.publish(status='Closing arm · waiting for the home encoder')
                mount.action(dict(action=action,id=self.key,**fields),field_stow=self)
                mount.thread.join()
                if mount.state.get('error'):
                    raise RuntimeError('Park failed verification. Inspect Equipment before retrying: '+mount.state['error'])
        finally:
            self.park_pose = None
        if mount.state.get('phase') != 'awaiting_observer':
            raise RuntimeError('Park did not complete. Keep clear and check Equipment.')
        parked_pose = self.observe_mount()
        if self.arm_readback(parked_pose) != 'home' or parked_pose.get('atpark') is not True:
            raise RuntimeError('The mount acknowledged Park but its home encoder is unverified.')
        sleep(.7)
        self.require_stow_pose(parked_pose, self.observe_mount())
        with service.lock:
            if (mount.state.get('profile_id') != self.key or mount.state.get('command') != 'park'
                    or mount.state.get('phase') != 'awaiting_observer' or not mount.state.get('logical_complete')
                    or service._session.owned(self.record) != [('telescope',0)]):
                raise RuntimeError('The Park receipt or mount ownership changed. Check Equipment.')
            mount._clear()
            mount.state.update(phase='complete',verification='park_and_two_home_encoder_reads',
                               physically_confirmed=False)
        # Both stow controls keep the mount session available if Park is
        # withheld. Only a verified stow reaches the release or camera handoff.
        self.stopped_arm_altitude = None
        self.check_stow_connections({('telescope', 0)})
        if keep_connected:
            self.connect()
        else:
            self.disconnect()
            self.check_stow_connections(set())
        self.require_stow_pose(parked_pose, self.observe_mount())
        return 'Stationary Home and Park verified' + custody

    def parked_home(self):
        report = self.observe_mount()
        return self.arm_readback(report) == 'home' and report.get('atpark') is True

    def frame(self, seconds, destination, *, display=True, requested_filter=None):
        self.observing.storage.require_camera_integration_space(destination)
        result = self.capture_frame(seconds, requested_filter=requested_filter)
        if result is None:
            return None
        store = CaptureStore(self.service.directory)
        identifier = result['capture_id']
        path = destination / (identifier+'.fits')
        with store.root() as fd:
            pixels, meta = store.image(fd, identifier)
        frame = preserve_camera_fits(path, pixels, meta)
        if requested_filter is not None:
            from .project_history import normalize_band
            reason = result.get('filter_error')
            if not reason and normalize_band(frame.filter) != requested_filter:
                reason = 'The retained exposure does not verify the requested filter. Original retained.'
            if reason:
                frame = replace(frame, invalid=reason, filter_error=reason)
        if not display:
            return frame
        # The estimate includes the files actually written by this capture
        # and the independently preserved FITS copy.
        try:
            with store.root() as fd:
                capture_bytes = sum(os.stat(identifier+suffix, dir_fd=fd, follow_symlinks=False).st_size
                                    for suffix in ('.pixels', '.json', '.preview.png'))
            self.observing.storage.note_frame(self.key, 0, seconds, capture_bytes, path.stat().st_size)
        except OSError:
            pass  # A missing size must not change the preserved exposure's result.
        with self.observing.lock:
            self.observing.state.setdefault('captures', []).append(
                dict(id=identifier,camera=0,width=pixels.width,height=pixels.height,source='alpaca'))
            self.observing.publish(preview_id=identifier)
        return frame

    def capture_frame(self, seconds, *, camera=0, terrestrial=False, interrupt=None, survey_frame=False,
                      requested_filter=None):
        """Acquire one verified preview or original through the shared owner."""
        if seconds not in FIELD_SECONDS:
            raise ValueError('Select a qualified camera exposure duration.')
        service = self.service
        session = service._session
        selection = dict.fromkeys(FIELDS)
        selection.update(camera=camera, duration_seconds=seconds)
        with service.lock:
            if self.observing.stop.is_set() or interrupt is not None and interrupt.is_set():
                return None
            expected = {('camera', 0)}
            if self.managing_mount or self.tracked:
                expected.add(('telescope', 0))
            if terrestrial and camera == 1:
                expected.add(('camera', 1))
            if (self.unsafe(terrestrial_camera=camera if terrestrial else 0) or session.busy()
                    or service._hardware_lease is not None or set(session.owned(self.record)) != expected):
                raise RuntimeError('Camera ownership or availability changed. Check Equipment.')
            context = ('field_terrestrial' if terrestrial else 'field_tracking' if self.tracked
                       else 'field_idle' if self.managing_mount else 'field')
            target = service._acquisition.prepare(self.record, selection, True, preserve_existing=True,
                                                  workbench=True, observing=context)
            visit = self.pointing_visit
            target = replace(target,field_stop=interrupt if interrupt is not None else self.observing.stop,field_abort=self.abort,
                             survey_frame=survey_frame,
                             mount_lease=service._live._leases[self.key] if ('telescope', 0) in expected else None,
                             visit_admission=visit.prepare_pointing if visit else None,
                             requested_filter=requested_filter)
            service._acquisition.report = None
            session._start('session_field_camera', self.key, preview=target, observing=True)
            worker = session.thread
        # Stop drains a single bounded exposure. A cancelled network transaction
        # could leave a physically active sensor and must never trigger a retry.
        worker.join()
        result = service._acquisition.report or {}
        if (result.get('state') == 'cancelled_before_start'
                or result.get('final_state_verified') and
                (result.get('abort_verified') or result.get('state') == 'preview_yielded')):
            return None
        if (terrestrial and not session.error and result.get('state') == 'preview_unchanged'
                and result.get('final_state_verified') and result.get('source') == 'native_alpaca'):
            return result
        if (session.error or result.get('state') not in ('complete','inconclusive_constant_pixels')
                or not result.get('final_state_verified')
                or not result.get('transient' if terrestrial else 'original_preserved')
                or result.get('warning') or result.get('source') != 'native_alpaca'):
            raise RuntimeError(result.get('error') or session.error or
                               'The camera could not verify a new exposure. Inspect the retained original and Equipment.')
        return result


def preserve_camera_fits(path, pixels, meta):
    """Publish only a complete, new FITS raster. Never replace an existing exposure."""
    partial = path.with_suffix('.partial')
    with partial.open('xb') as stream:
        try:
            write(stream, pixels, meta)
            stream.flush()
            os.fsync(stream.fileno())
            os.link(partial, path)
        finally:
            partial.unlink(missing_ok=True)
    observed = meta.get('captured_at')
    duration = meta.get('actual_exposure_seconds')
    requested = meta.get('requested_exposure_seconds')
    commanded = meta.get('command_sent_at')
    known_request = requested and commanded and meta.get('source') in ('native_alpaca','archived_rehearsal')
    invalid = None if (observed and duration) or known_request else 'Exposure timestamp or duration unavailable. Original retained.'
    if meta.get('filter_name')=='Dark':
        invalid='The telescope reported its dark filter. Original retained.'
    return Exposure(path, observed, duration, filter=meta.get('filter_name'), invalid=invalid, requested_seconds=requested, commanded_at=commanded)

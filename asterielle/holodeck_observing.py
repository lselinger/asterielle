# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Virtual camera and mount adapter for the normal Observe operation owner."""
from datetime import datetime, timezone
from sqlite3 import Error as DatabaseError
import json
import os
from time import monotonic
from uuid import uuid4

from .holodeck import FILTERS
from .imaging import ACTIVE


OBSERVING_FILTERS = {'ircut': 'IR/CUT', 'lp': 'LP'}


def observing_filter_key(name):
    return ''.join(character for character in name.casefold() if character.isalnum())



class SimulatedSky:
    key = 'simulator'

    def __init__(self, observation):
        self.observation = observation
        self.camera_peer = None

    @property
    def rig(self):
        return self.observation.telescope._context.virtual

    @staticmethod
    def reserve(root, width, height):
        from .observatory_storage import fits_bytes, integration_budget, require_capacity

        require_capacity((root, integration_budget(width, height, rejection_map=False)
                          + fits_bytes(width * height * 2, 3) + 65536, 8))

    def admit(self, action, settings):
        o, rig = self.observation, self.rig
        if (o.imaging.snapshot().get('session') or {}).get('state') in ACTIVE:
            raise RuntimeError('Stop the other Simulator capture first.')
        if not rig.connected:
            raise RuntimeError('Connect the Simulator before observing.')
        if not rig.charging and rig.battery <= 5:
            raise RuntimeError('Virtual battery is low. Enable simulated charging and retry.')
        if action == 'image' and rig.storage_free <= 0:
            raise RuntimeError('Virtual storage is full. Select a different scenario to continue.')
        if action == 'image':
            from .https_certificates import private_directory

            os.close(private_directory(o.virtual_root))
            from .holodeck import SCIENCE_SHAPE
            self.reserve(o.virtual_root, *SCIENCE_SHAPE)

    def connect(self):
        from .holodeck_transport import CameraPeer

        self.camera_peer = CameraPeer(self.rig)
        self.rig.connect()
        self.observation.publish(evidence='Simulator · synthetic sky and camera', mount_mode=self.rig.mount_mode,
                                 phase='ready', simulator_model=self.observation.telescope.operating_context()['simulator_name'])

    def disconnect(self):
        self.rig.reset()

    def unsafe(self):
        return False

    def set_mount_mode(self, mode):
        self.rig.target = None
        self.rig.tracking = False
        self.rig.mount_mode = mode
        self.observation.publish(mount_mode=mode, tracking=False)

    def align(self, recheck):
        o, rig = self.observation, self.rig
        for sample in range(1,4):
            o.publish(status=f'Sampling virtual polar alignment · {sample}/3')
            self.wait(.28)
        azimuth, altitude = rig.polar_error
        o.publish(alignment=dict(azimuth=azimuth,altitude=altitude,ready=max(abs(azimuth),abs(altitude))<=1,
                                 source='emulated', wedge_adjusted=rig.wedge_adjusted))

    def wait(self, seconds):
        self.observation.stop.wait(seconds)
        self.observation.check_stop()

    def arm(self, opened):
        o, rig = self.observation, self.rig
        if not opened and o.state.get('observing_sequence'):
            o.observing_step('stow','active')
        rig.move_arm(opened)
        try:
            while rig.arm_motion:
                self.wait(.1)
                rig.tick()
        finally:
            with rig.lock:
                if rig.arm_motion:
                    rig.tick()
                    if rig.arm_motion:
                        rig.arm_motion = None
                        rig.arm = 'deployed'
        if not opened and o.state.get('observing_sequence'):
            o.observing_step('stow','done')
        o.publish(phase='ready', status=None, tracking=False,
                  virtual_optics=o.state.get('virtual_optics') if opened else None,
                  stow_evidence=None if opened else 'Virtual home verified')

    def publish_optics(self, frame, label):
        with self.rig.lock:
            identifier = self.rig.cache_preview(self.rig.pixels(frame), 0)
        self.observation.publish(virtual_optics={'id':identifier,'label':label})

    def acquire(self, target, settings):
        from .sky_feedback import recenter

        o, rig = self.observation, self.rig
        geometry = rig.geometry(target)
        if geometry['altitude_degrees'] <= geometry['horizon_degrees']:
            raise ValueError('The target is below the simulated horizon. Choose another target or change the virtual time.')
        if geometry['sun_altitude_degrees'] > -6:
            raise ValueError('The virtual sky is too bright. Select a nighttime UTC time for this site.')
        if rig.arm != 'deployed':
            o.observing_step('deploy','active')
            o.publish(status='Deploying virtual arm')
            self.arm(True)
        o.observing_step('deploy','done')
        o.observing_step('slew','active')
        o.publish(phase='acquiring', tracking=False, status='Slewing to target', acquired_target=None)
        with rig.lock:
            rig.intent, rig.target, rig.tracking = None, None, False
            rig.slew = (rig.clock(), (rig.az,rig.alt), (geometry['azimuth_degrees'],geometry['altitude_degrees']))
        try:
            self.wait(.52)
        finally:
            with rig.lock:
                rig.tick()
                rig.slew = None
        from .synthetic_sky import solve_virtual_field
        from .synthetic_sky import catalogue_raster

        o.observing_step('slew','done')
        o.observing_step('centre','active')
        o.publish(commanded_target=target, status='Solving virtual pointing frame')
        want = (target['ra_hours'] * 15, target['dec_degrees'])
        mount_error = (72., -21.)
        simulated_cloud = rig.once('solve')

        def solve(direction, label, *, cloudy=False):
            frame = catalogue_raster(direction, offset=mount_error, cloudy=cloudy)
            o.check_stop()
            self.publish_optics(frame, label)
            self.wait(.28)
            return solve_virtual_field(frame, want)

        try:
            result = solve(want, 'Initial pointing field', cloudy=simulated_cloud)
        except ValueError:
            o.publish(status='First virtual solve failed · taking a fresh pointing frame',
                      field_solution={'state':'checking'}, simulated_recovery='Fresh pointing frame')
            self.wait(.35)
            result = solve(want, 'Pointing field after retry')
        measured = (result['ra_degrees'], result['dec_degrees'])
        correction = recenter(want, measured, want, max_arcmin=12)
        o.publish(status='Applying virtual centring correction')
        self.wait(.3)
        checked = solve((correction['ra_degrees'], correction['dec_degrees']), 'Corrected pointing field')
        residual = recenter(want, (checked['ra_degrees'], checked['dec_degrees']), want, max_arcmin=12)
        if residual['offset_arcmin'] > 1.:
            raise ValueError('Virtual centring residual exceeded one arcminute.')
        o.publish(field_solution={**checked, 'source':'synthetic_fixture',
                  'initial_offset_arcmin':round(correction['offset_arcmin'],3),
                  'offset_arcmin':round(residual['offset_arcmin'],3)})
        o.observing_step('centre','done')
        rig.target, rig.tracking = target, True
        rig.tracking_at = -float('inf')
        o.publish(acquired_target=target['id'], verified_field_target=target, tracking=True, status=None,
                  acquisition_evidence='Synthetic catalogue exposure · measured solve and centring')

    def autofocus(self):
        from .recorded_stack import stars
        from .sky_feedback import stellar_focus
        from .synthetic_sky import focus_scan

        o, rig = self.observation, self.rig
        o.observing_step('focus','active')
        o.publish(phase='focusing', status='Sampling virtual focus')
        samples = []
        initial = rig.focus
        positions = focus_scan(samples, initial, 1000)
        try:
            while positions:
                position = positions.pop(0)
                rig.focus = position
                self.wait(.15)
                frame = rig.frame(0)
                self.publish_optics(frame, f'Focus sample at step {position}')
                points, metrics = stars(frame)
                if len(points) < 12:
                    raise ValueError('Too few measurable virtual stars for focus.')
                samples.append((position, metrics['fwhm_px']))
                o.publish(status=f'Virtual focus · {len(samples)} samples')
                if not positions:
                    positions = focus_scan(samples, initial, 1000)
            result = stellar_focus(samples)
            rig.focus = result['position']
            frame = rig.frame(0)
            self.publish_optics(frame, f'Verified focus at step {rig.focus}')
            _, check = stars(frame)
            if check['fwhm_px'] > min(samples[0][1], samples[-1][1]):
                raise ValueError('The virtual focus check did not verify an improvement.')
            o.observing_step('focus','done')
            o.publish(focus_evidence={**result, 'source':'synthetic_fixture', 'verification_fwhm_px':check['fwhm_px']})
        except Exception:
            rig.focus = initial
            raise

    def apply_observing_filter(self, requested):
        rig = self.rig
        with rig.lock:
            if rig.exposing or rig.intent:
                raise RuntimeError('Finish the current virtual operation before changing the filter.')
            rig.filter = next(name for name in FILTERS if observing_filter_key(name) == requested)
            return {'name': rig.filter, 'names': list(FILTERS), 'index': FILTERS.index(rig.filter)}

    def image(self, target, settings):
        from .fits_export import write
        from .recorded_acquisition import Exposure
        from .recorded_stack import DisplayRenderer, Stack, UnusableFrame

        o, rig = self.observation, self.rig
        if settings['focus']:
            self.autofocus()
        o.observing_step('capture','active')
        started = monotonic()
        o.publish(phase='imaging', preview_kind='Simulation · synthetic integration',
                  status=None)
        seconds = settings['seconds']
        goal = None if settings['minutes'] is None else settings['minutes'] * 60
        count = rejected = consecutive_rejections = 0
        previews = None
        destination = o.virtual_root / 'recorded-sky' / o.state['id']
        destination.mkdir(mode=0o700, parents=True)
        from .recorded_sky import INTENT, _replace

        request = o.state.get('plan_visit_request')
        visit_intent = {key: request[key] for key in ('plan', 'entry')} if request else None
        _replace(destination / INTENT, json.dumps(dict(id=destination.name, source='synthetic_fixture',
                                                       dataset=target, visit=visit_intent), allow_nan=False).encode())
        originals = destination / 'exposures'
        originals.mkdir(mode=0o700)

        stack = Stack()
        renderer = DisplayRenderer()
        rig.exposing = True
        error = None
        from .holodeck import SCIENCE_SHAPE
        from .recorded_sky import save_integration
        from .observatory_storage import FinalizationSpaceError
        try:
            while not o.stop.is_set() and (goal is None or stack.requested_integration < goal):
                self.reserve(destination, *SCIENCE_SHAPE)
                o.publish(status='Acquiring virtual exposure')
                pixels = self.camera_peer.capture(
                    0, seconds, .45, lambda: rig.pixels(rig.frame(
                        0, clouded=rig.scenario == 'clouds' and (count+1)%3 == 2, seconds=seconds, science=True)),
                    o.stop, self.publish_recovery)
                if pixels is None:
                    break
                count += 1
                stamp = self.camera_peer.stamp
                metadata = dict(source='synthetic_fixture', target=target, frame_role='light',
                                bayer_pattern='GRBG', row_order='TOP-DOWN', exposure_source='SIMULATED',
                                requested_exposure_seconds=seconds, time_source='SIMULATED',
                                captured_at=stamp, filter_name=rig.filter)
                if len(pixels.data) + 8640 > rig.storage_free:
                    raise RuntimeError('Virtual storage is full. Completed frames were retained.')
                identifier = uuid4().hex
                path = originals / f'Simulated-{identifier}.fits'
                with path.open('xb') as stream:
                    write(stream, pixels, metadata)
                rig.used += path.stat().st_size
                metrics = {}
                try:
                    stack.add(Exposure(path, stamp, None, filter=rig.filter, requested_seconds=seconds),
                              lambda stage: o.publish(status=stage), metrics)
                    consecutive_rejections = 0
                except UnusableFrame as rejection:
                    rejected += 1
                    consecutive_rejections += 1
                    o.publish(status=str(rejection))
                with (destination / 'frames.jsonl').open('a') as stream:
                    stream.write(json.dumps(dict(source='synthetic_fixture', observed_at=stamp,
                        requested_seconds=seconds, filter=rig.filter,
                        rejected=consecutive_rejections>0, **metrics), allow_nan=False)+'\n')
                if not settings['save_subs']:
                    path.unlink()
                if stack.accepted:
                    previews = renderer.render(*stack.display_snapshot())
                    with o.lock:
                        o.recorded_previews[str(count)] = previews
                        while len(o.recorded_previews) > 3:
                            del o.recorded_previews[next(iter(o.recorded_previews))]
                o.publish(captures=[*o.state.get('captures', []), {'id':identifier, 'file':path.name}][-24:] if settings['save_subs'] else [],
                          stack_revision=count, stats=dict(accepted=stack.accepted, rejected=rejected,
                          integration_seconds=stack.requested_integration, emulated=True,
                                     elapsed_real_seconds=round(monotonic()-started,1)))
                if consecutive_rejections >= 6:
                    raise RuntimeError('Six successive virtual frames were rejected. Check the selected conditions and focus.')
        except (OSError, ValueError, RuntimeError) as failure:
            error = str(failure) if isinstance(failure, RuntimeError) else None
            if isinstance(failure, FinalizationSpaceError):
                error = str(failure)
            if not error:
                error = 'Could not preserve every simulated exposure. Check storage and review saved originals.'
            raise
        finally:
            rig.exposing = False
            rig.tracking = False
            o.publish(tracking=False)
            products = ['report']
            if count:
                products.append('frames')
            if stack.accepted:
                try:
                    save_integration(stack, destination, target['name'], previews, source='synthetic_fixture')
                    products.append('fits')
                    if previews:
                        _replace(destination / 'stack.jpg', previews['artistic'])
                        _replace(destination / 'stack-actual.jpg', previews['actual'])
                        products.extend(('preview', 'actual'))
                except (OSError, ValueError, RuntimeError) as failure:
                    error = (str(failure) if isinstance(failure, FinalizationSpaceError) else
                             'Could not finish the simulated stack. Free space and process the retained FITS again.')
            if not settings['save_subs'] and not any(originals.iterdir()):
                originals.rmdir()
            report = dict(id=o.state['id'], dataset=target, ended_at=rig.now().isoformat(),
                          source='synthetic_fixture', error=error, outcome='failed' if error else 'stopped' if o.stop.is_set() else
                          'completed' if goal and stack.requested_integration >= goal else 'incomplete',
                          pointing=o.state.get('field_solution'), focus=o.state.get('focus_evidence'),
                          scenario=rig.scenario, transport=self.camera_peer.receipt(), stats=dict(captured=count, accepted=stack.accepted, rejected=rejected,
                                     integration_seconds=stack.requested_integration),
                          products=products)
            with o.lock:
                visit = o.verified_plan_visit()
            if visit:
                report['plan_visit'] = visit
            report['project_site'] = rig.site.get('name')
            try:
                _replace(destination / 'session.json', json.dumps(report, allow_nan=False).encode())
            except OSError as failure:
                o.publish(recorded_products=[kind for kind in products if kind != 'report'], recorded_outcome='failed')
                raise RuntimeError('Could not save the Holodeck session report. Free space and review the retained originals in Sessions & Images.') from failure
            if visit and target['id'].startswith('FIELD:'):
                from .projects import LOG, observing_projects
                try:
                    observing_projects(o).index(report['id'])
                except (OSError, ValueError, DatabaseError) as error:
                    LOG.warning('Project receipt indexing deferred (%s)', type(error).__name__)
            if report['outcome']=='completed':
                o.observing_step('capture','done')
                o.observing_step('finish','done')
            else:
                o.observing_step('capture','interrupted')
            o.publish(recorded_products=products, recorded_outcome=report['outcome'])
            if error:
                raise RuntimeError(error)

    def publish_recovery(self, **receipt):
        # The same retry helper produces the receipt for live acquisition.
        status = ('Recovered the same virtual exposure' if any(k.endswith('_verified') for k in receipt)
                  else 'Checking the virtual camera and retrying its read')
        self.observation.publish(status=status, simulated_recovery=status, **receipt)

    def save(self, pixels, camera):
        from .acquisition import preserve

        o = self.observation
        identifier = uuid4().hex
        metadata = dict(source='synthetic_fixture', imaging_mode='terrestrial',
                        received_at=datetime.now(timezone.utc).isoformat())
        preserve(o.virtual_root, pixels, identifier, capture_metadata=metadata, camera=camera)
        return {'capture_id':identifier}

    def preview(self, seconds, camera, *, continuous):
        o, rig = self.observation, self.rig
        count = 0
        failure = None
        rig.exposing = True
        try:
            while not o.stop.is_set():
                pixels = self.camera_peer.capture(camera, seconds, min(.3 + seconds/20, 1.2),
                    lambda: rig.pixels(rig.frame(camera, preview=True, seconds=seconds)), o.stop, self.publish_recovery)
                if pixels is None:
                    break
                with o.lock:
                    stamp = datetime.now(timezone.utc).isoformat()
                    identifier = rig.cache_preview(pixels, camera)
                    count += 1
                    o.publish(terrestrial_snapshot=dict(capture_id=identifier, camera=camera,
                              received_at=stamp, source='synthetic_fixture', transient=True, pose=rig.preview_pose),
                              camera_preview=dict(state='active', frame_count=count, last_frame_at=stamp,
                                                  fresh_until=monotonic() + 3, camera=camera, message=('Synthetic scene · '+f'{rig.optics[camera][2]:.2f}° modelled field')))
                if not continuous:
                    break
        except (ValueError,OSError) as error:
            failure = str(error)
            raise
        finally:
            rig.exposing = False
            with o.lock:
                o.publish(phase='ready', status=None, camera_preview=dict(o.state['camera_preview'],
                          state='stalled' if failure else 'stopped', message=failure))

    def control_snapshot(self):
        o, rig = self.observation, self.rig
        state = o.state
        previewing = state['phase'] in ('terrestrial_preview','snapshot')
        return dict(profile_id=self.key, source='simulator', busy=bool(o.worker and o.worker.is_alive()),
                    phase=state['phase'], error=state.get('error'),
                    camera_link='verified' if rig.connected and rig.camera_readback_available else 'checking',
                    mount_link='verified' if rig.connected else 'disconnected',
                    arm_moving=bool(rig.arm_motion), directional_moving=bool(rig.intent),
                    preview_active=previewing, preview_stowing=bool(o.virtual_stow),
                    camera_preview=o.camera_preview(), controls_ready=rig.connected and state['phase'] in ('ready','stopped','acquired','failed'),
                    encoder=rig.encoder(), status=state.get('status'), terrestrial_snapshot=state.get('terrestrial_snapshot'),
                    stow_evidence=state.get('stow_evidence'), focuser={'position':rig.focus},
                    filterwheel={'names':list(FILTERS), 'name':rig.filter})

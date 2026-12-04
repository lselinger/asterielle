# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""One native Scenery startup probe, using the existing signed view/Stop path."""

from math import isfinite
from queue import Empty
from time import time

from .native_arm import ArmStop, autofocus_status_readback
from .native_autofocus import INACTIVE, TERMINAL, NativeAutofocusOperation

# Angle and speed are firmware joystick units, separate from Alpaca MoveAxis.
JOG_DIRECTIONS = {'right':0,'up':90,'left':180,'down':270}
JOG_STEPS = {
    'medium': (.25, 60, 1, .14, .36),
    'wide': (1, 240, 1, .78, 1.2),
}


class NativeSceneryProbe(NativeAutofocusOperation):
    MAX_SECONDS = 45

    def event(self, data):
        try:
            return super().event(data)
        except ArmStop as exc:
            # Only the precisely validated off/false notification gets this
            # treatment. Keep its fault and read current states on the same
            # socket. A tracking-on read or a different fault still stops.
            if str(exc) != 'autofocus_tracking_fault' or not self.tracking_faults:
                raise
            self.tracking_faults[-1]['offset'] = round(self.now()-self.start,3)
            return True

    def run_probe(self, *, approved=False, live=False, camera=1):
        """Prove the selected native view before opening its existing RTSP feed."""
        if self.used or approved is not True:
            raise PermissionError('One explicitly approved Scenery probe is required')
        if type(camera) is not int or camera not in (0,1) or (camera == 0 and not live):
            raise ValueError('Unsupported Scenery camera')
        self.used = True
        self.camera = camera
        self.preview_device_readback = None
        planned_pose = {'close':False, 'tracking':False, 'equ_mode':False}
        error, cleanup_error, views, cleaned = None, None, [], False
        start_acknowledged = False
        try:
            self.state(self.authenticate(), closed=False)
            self.view()
            self.app(require_idle_view=True)
            self._idle_readback(planned_pose)
            if self.cancel_requested.is_set():
                raise ArmStop('scenery_cancelled_before_start')
            self.rpc('iscope_start_view', {'mode':'scenery'})
            confirmed_start = self.now()
            start_acknowledged = True
            end = confirmed_start + 8
            stable = stable_rtsp = 0
            candidate_announced = False
            while self.now() < end and not self.cancel_requested.is_set():
                views = self._scenery_views(planned_pose)
                stable = stable + 1 if self._camera_view(views, camera) else 0
                ready_rtsp = self._camera_view(views,camera,require_rtsp=True)
                stable_rtsp = stable_rtsp + 1 if ready_rtsp else 0
                if live and not candidate_announced and ready_rtsp:
                    candidate_announced = True
                    self.progress(dict(phase=f'camera_{camera}_preview_candidate',camera=camera))
                if (live and stable_rtsp >= 2) or (self.now() - confirmed_start >= 3 and stable >= 2):
                    break
                self.stop.wait(.25)
            else:
                raise ArmStop('selected_camera_scenery_not_ready')
            self.progress({'phase':f'camera_{camera}_preview_ready','camera':camera,'views':views,
                           'rtsp_reported_working':self._camera_view(views,camera,require_rtsp=True),
                           'tracking_faults':self.tracking_faults})
            # Live View is owned by the viewer heartbeat; the diagnostic sample still expires.
            window_start = self.now()
            end = window_start + 12
            while (live or self.now() < end) and not self.cancel_requested.is_set():
                if not self._camera_view(self._scenery_views(planned_pose),camera):
                    raise ArmStop('selected_camera_scenery_changed')
                self._preview_iteration()
                if live and self.now() - window_start >= 30:
                    # Renew the wire budget only after verified Scenery readback.
                    # Keep the partial line and bounded recent evidence; tracking faults are retained separately.
                    self.received, self.frames = len(self.buffer), 0
                    self.rows[:] = self.rows[-128:]
                    self.tracking_faults[:] = self.tracking_faults[-32:]
                    window_start = self.now()
                self._wait_for_preview_control(1 if live else .5)
        except Exception as problem:
            error = self._reason(problem)
        finally:
            if self.preview_owned:
                try:
                    self.rpc('iscope_stop_view', {'stage':None})
                    self.view()
                    self.app(require_idle_view=True)
                    self._idle_readback(planned_pose)
                    self._preview_cleanup()
                    cleaned = True
                except Exception as problem:
                    cleanup_error = self._reason(problem)
            if self.sock is not None:
                self.sock.close()
        return dict(outcome=('READY_WITH_207_AND_CLOSED' if error is None and cleaned and self.tracking_faults else
                             'READY_AND_CLOSED' if error is None and cleaned else
                             'STOPPED_WITH_FAULT' if cleaned else
                             'UNKNOWN' if self.preview_owned else 'BLOCKED'),
                    error=error, cleanup_error=cleanup_error, camera=camera, views=views, starts=self.preview_requests,
                    start_acknowledged=start_acknowledged, timeline=self.rows,
                    stops=self.preview_stop_requests, stop_acknowledged=self.preview_stop_acknowledged,
                    idle_verified=cleaned, tracking_faults=self.tracking_faults,
                    **self._preview_receipt())

    def check_idle(self):
        """Reconcile a lost Scenery receipt using readbacks only."""
        try:
            before = self.authenticate()
            mount = before['result']['mount']
            closed = mount.get('close')
            if type(closed) is not bool or mount.get('move_type') != 'none':
                raise ArmStop('scenery_mount_not_confirmed_stationary')
            pose = self.state(before, closed=closed)
            self.view()
            af = self.app(require_idle_view=True)
            if af and af.get('state') in ('start','working'):
                raise ArmStop('scenery_autofocus_active')
            self._idle_readback(pose)
            position = self.position()
            self.stop.wait(.25)
            if position != self.position():
                raise ArmStop('scenery_focuser_not_stationary')
            final = self.rpc('get_device_state')
            if self.state({'result':final}, closed=closed) != pose or final['mount'].get('move_type') != 'none':
                raise ArmStop('scenery_mount_not_confirmed_stationary')
            return dict(outcome='IDLE_VERIFIED', native_state=pose, focus_position=position)
        except (ArmStop, OSError, TimeoutError, TypeError, KeyError) as exc:
            return dict(outcome='INCOMPLETE', error=self._reason(exc))
        finally:
            if self.sock is not None:
                self.sock.close()

    def _wait_for_preview_control(self, seconds):
        self.stop.wait(seconds)

    def _preview_iteration(self):
        pass

    def _preview_receipt(self):
        return {}

    def _preview_cleanup(self):
        pass

    def _idle_readback(self, planned_pose):
        camera = self.rpc('get_camera_state')
        if type(camera) is not dict or camera.get('state') != 'idle':
            raise ArmStop('scenery_camera_not_idle')
        device = self.rpc('get_device_state')
        if self.state({'result':device}, closed=planned_pose['close']) != planned_pose:
            raise ArmStop('scenery_mount_state_changed')

    def _scenery_views(self, planned_pose):
        # Consume activity events and check native tracking before reporting a frame source.
        device = self.rpc('get_device_state')
        if self.state({'result':device}, closed=False) != planned_pose:
            raise ArmStop('scenery_mount_state_changed')
        self.preview_device_readback = (device,self.now())
        app_state = self.rpc('iscope_get_app_state')
        if type(app_state) is not dict:
            raise ArmStop('scenery_app_state_unknown')
        status = autofocus_status_readback(app_state)
        if any(r['state'] in ('start','working') for r in status['records']):
            raise ArmStop('scenery_unexpected_autofocus')
        for feature in ('ViewPlan','Stack','DarkLibrary','AutoGoto','ScopeGoto','PlateSolve','ObjectTrack','AviRecord'):
            value = app_state.get(feature)
            if value is not None and (type(value) is not dict or value.get('state') not in INACTIVE):
                raise ArmStop('scenery_unexpected_activity')
        for view in status['views']:
            if view['state'] in ('start','working') and view['mode'] != 'scenery':
                raise ArmStop('scenery_view_mode_changed')
            # Firmware can report a working RTSP substate before copying its
            # label into the view's stage field.
            raw = app_state[view['path']]
            rtsp = raw.get('RTSP')
            if rtsp is None:
                continue
            if (type(rtsp) is not dict or 'error' in rtsp
                    or ('code' in rtsp and (type(rtsp['code']) is not int or rtsp['code'] != 0))):
                raise ArmStop('scenery_rtsp_rejected')
            if raw.get('stage') in (None,'','RTSP') and rtsp.get('state') == 'working':
                view.update(stage='RTSP',stage_state='working')
        return status['views']

    @staticmethod
    def _camera_view(views,camera,*,require_rtsp=False):
        path = 'View' if camera == 0 else 'SecondView'
        return any(v['path'] == path and v['reported_cam_id'] == camera and v['mode'] == 'scenery'
                   and v['state'] == 'working'
                   and (not (require_rtsp or camera == 0)
                        or (v['stage'],v['stage_state']) == ('RTSP','working')) for v in views)

    @staticmethod
    def _reason(problem):
        if isinstance(problem, ArmStop):
            return str(problem)
        return 'timeout' if isinstance(problem, TimeoutError) else type(problem).__name__


class NativeSceneryLive(NativeSceneryProbe):
    MAX_SECONDS = float('inf')
    MAX_BYTES = 4 * 1024 * 1024
    EXTRA_READS = ('scope_get_horiz_coord',)

    def __init__(self, *args, jog_requests=None, jog_stop=None, focus_request=None, control_ready=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.control_ready = control_ready
        self.jog_requests = jog_requests
        self.jog_stop = jog_stop
        self.jog = None
        self.jog_history = []
        self.focus_request = focus_request
        self.focus = None
        self.position_due = 0

    def _stationary_position(self, data=None):
        if data is None:
            data = self.rpc('get_device_state')
        self.state({'result':data}, closed=False)
        if data['mount'].get('move_type') != 'none':
            raise ArmStop('scenery_jog_mount_not_stationary')
        return self._horizontal_position()

    def _horizontal_position(self, *, timeout=None, interrupt=None):
        position = (self.rpc('scope_get_horiz_coord') if timeout is None
                    else self._exchange('scope_get_horiz_coord',None,timeout=timeout,interrupt=interrupt))
        if (type(position) is not list or len(position) != 2
                or any(type(n) not in (int,float) or not isfinite(n) for n in position)
                or abs(position[0]) > 90 or not 0 <= position[1] <= 360):
            raise ArmStop('scenery_jog_position_unknown')
        return position

    def _settled_position(self, first_device=None):
        first = self._stationary_position(first_device)
        self.stop.wait(.45)
        last = self._stationary_position()
        delta_az = (last[1]-first[1]+180)%360-180
        if abs(last[0]-first[0]) > .02 or abs(delta_az) > .02:
            raise ArmStop('scenery_jog_position_not_settled')
        return last

    def _wait_for_preview_control(self, seconds):
        if self.control_ready is None:
            super()._wait_for_preview_control(seconds)
        else:
            self.control_ready.wait(seconds)

    def _preview_iteration(self):
        if self.control_ready is not None:
            self.control_ready.clear()
        self._control_iteration()
        if not self.cancel_requested.is_set() and self.now() >= self.position_due:
            self.progress(dict(phase='scenery_position', position=self._horizontal_position()))
            if self.preview_device_readback:
                data = self.preview_device_readback[0]
                mount = data['mount']
                battery = data.get('pi_status')
                self.progress(dict(phase='scenery_hud',pose=dict(
                    close=mount.get('close'),tracking=mount.get('tracking'),
                    mount={'none':'Stationary','slew':'Moving'}.get(mount.get('move_type')),
                    battery=battery.get('battery_capacity') if isinstance(battery,dict) else None)))
            self.position_due = self.now()+5

    def _control_iteration(self):
        if (self.camera == 0 and self.focus is None and self.focus_request is not None
                and self.focus_request.is_set() and not self.cancel_requested.is_set()):
            self._focus_in_view()
            return
        if self.jog_requests is None or self.cancel_requested.is_set():
            return
        try:
            direction, step = self.jog_requests.get_nowait()
        except Empty:
            return
        # Each request sends one bounded pulse. Movement and Stop travel over
        # the signed socket that started the wide view.
        self.jog = dict(phase='checking', direction=direction, requested_degrees=JOG_STEPS[step][0],
                        move_sent=False, stop_acknowledged=False)
        self.jog_history.append(self.jog)
        self.progress(dict(phase='scenery_jog_checking', jog=self.jog))
        try:
            if len(self.jog_history) > 40:
                raise ArmStop('scenery_jog_preview_expiring')
            self._run_jog(direction, step)
        except (ArmStop, OSError, TimeoutError) as exc:
            self.jog.update(phase='failed', error=self._reason(exc), firmware_code=self.rpc_error_code)
            self.progress(dict(phase='scenery_jog_result', jog=self.jog))
            raise
        self.progress(dict(phase='scenery_jog_result', jog=self.jog))

    def _room_for_pulse(self, position, angle, speed):
        return True

    def _run_jog(self, direction, step):
        angle = JOG_DIRECTIONS[direction]
        _, speed, duration, minimum, maximum = JOG_STEPS[step]
        # The vertical motor lost about 0.11° to startup in both directions
        # on a one-second 1° command. Keep the pulse bound and tune its rate.
        if angle in (90,270) and step == 'wide':
            speed = 268
        started = self.now()
        timing = self.jog['timing'] = {}
        clock = self.jog['timestamps'] = {}
        def mark(key):
            timing[key] = round(self.now() - started, 3)
            clock[key] = time()
        # The Scenery loop just read the pose on this same socket. Reuse that
        # sample for the first stationarity check only, then read again as usual.
        verified = self.preview_device_readback
        initial_device = verified[0] if verified and 0 <= started-verified[1] <= .25 else None
        if self.cancel_requested.is_set() or self.jog_stop.is_set():
            self.jog.update(phase='cancelled')
            return
        before = self._stationary_position(initial_device)
        if not self._room_for_pulse(before, angle, speed):
            self.jog.update(phase='cancelled', reason='travel_limit', stationary_verified=True,
                            before=before, after=before)
            return
        if self.cancel_requested.is_set() or self.jog_stop.is_set():
            self.jog.update(phase='cancelled',stationary_verified=True)
            return
        stop = dict(angle=angle,speed=0,dur_sec=1)
        self._exchange('scope_speed_move', stop)
        self.jog['zero_rate_preflight_acknowledged'] = True
        # One stationary sample on each side of the acknowledged zero-rate
        # command proves the same position without two separate settle cycles.
        self.stop.wait(.15)
        # The owned loop already checked the current device state. A second
        # fresh position after the acknowledged Stop checks for residual motion.
        zero_position = self._horizontal_position()
        if abs(zero_position[0]-before[0]) > .02 or abs((zero_position[1]-before[1]+180)%360-180) > .02:
            raise ArmStop('scenery_jog_zero_rate_changed_position')
        if self.cancel_requested.is_set() or self.jog_stop.is_set():
            self.jog.update(phase='cancelled', stationary_verified=True)
            return
        self.jog.update(phase='dispatching', before=before, move_sent=True)
        mark('dispatched')
        self.progress(dict(phase='scenery_jog_dispatching', jog=self.jog))
        try:
            self._exchange('scope_speed_move', dict(stop,speed=speed,dur_sec=duration), timeout=2)
            self.jog.update(move_acknowledged=True, phase='moving')
            mark('acknowledged')
            self.progress(dict(phase='scenery_jog_moving', jog=self.jog))
            interrupted = self.jog_stop.wait(duration)
        finally:
            self._exchange('scope_speed_move', stop, self.pending_rpc)
            self.jog['stop_acknowledged'] = True
            mark('stop_acknowledged')
        after = self._settled_position()
        mark('stationary_verified')
        alt, az = after[0]-before[0], (after[1]-before[1]+180)%360-180
        self.jog.update(after=after, altitude_delta=alt, azimuth_delta=az, stationary_verified=True)
        along, cross = (az,alt) if angle in (0,180) else (alt,az)
        directed = -along if angle in (180,270) else along
        if (not (-.02 if interrupted else minimum) <= directed <= maximum
                or abs(cross) > .04):
            raise ArmStop('scenery_jog_displacement_outside_envelope')
        self.jog['phase'] = 'stopped' if interrupted else 'complete'

    def notify(self, phase):
        if self.focus is not None:
            self.phase=phase
            self.progress(dict(phase='scenery_focus', focus=dict(
                phase=phase, acknowledged=self.accepted, position=self.focus.get('latest_position'))))
        else:
            super().notify(phase)

    def _focus_in_view(self):
        self.focus = dict(outcome='BLOCKED', requested=False, acknowledged=False, positions=[])
        try:
            self.notify('checking')
            mount=self._settled_position()
            self.focus['mount_before']=mount
            self.view(active=True)
            self.focus['view_before']=dict(self.view_summary)
            self.setting_readback={}
            self.select_camera0()
            self.wheel_idle(for_focus=True)
            af=self.app()
            if self.unexpected_af or af and af['state'] in ('start','working'):
                raise ArmStop('autofocus_already_active')
            self.focus['initial_position']=self.position()
            if self.cancel_requested.is_set():
                return
            if self.buffer:
                raise ArmStop('autofocus_queued_activity_before_af')
            self.focus['requested']=True
            self.notify('starting_autofocus')
            self.rpc('start_auto_focuse')
            self.accepted=True
            self.focus['acknowledged']=True
            self.notify('focusing')

            def sample(position):
                self.focus['positions'].append(position)
                self.focus['latest_position']=position
                self._stationary_position()
                if self.view(active=True) is None:
                    raise ArmStop('autofocus_left_telephoto_view')
                self.notify('focusing')

            self.await_focus(self.now()+60,sample=sample)
            af=self.app()
            if not af or self.terminal not in TERMINAL or af['state']!=self.terminal:
                raise ArmStop('autofocus_terminal_readback_mismatch')
            last=self.position()
            self.stop.wait(.25)
            if last!=self.position():
                raise ArmStop('autofocus_position_not_stationary')
            if self.view(active=True) is None:
                raise ArmStop('autofocus_left_telephoto_view')
            after=self._settled_position()
            if abs(after[0]-mount[0])>.035 or abs((after[1]-mount[1]+180)%360-180)>.035:
                raise ArmStop('autofocus_mount_changed')
            self.focus.update(outcome={'complete':'COMPLETE','fail':'FAILED','cancel':'CANCELLED'}[self.terminal],
                              terminal=self.terminal, terminal_verified=True, final_position=last,
                              view_after=dict(self.view_summary), mount_after=after, tracking=False)
        except Exception as exc:
            self.focus.update(outcome='UNKNOWN' if self.dispatched or self.unexpected_af else 'BLOCKED',
                              error=self._reason(exc), failed_method=self.failed_method)
            if (self.dispatched or self.unexpected_af) and not self.stop_requests:
                try:
                    self.rpc('stop_auto_focuse')
                except Exception as stop_error:
                    self.focus['cleanup_error']=self._reason(stop_error)
            raise
        finally:
            self.focus.update(acknowledged=self.accepted, stop_acknowledged=self.af_stop_acknowledged,
                              firmware_code=self.event_code if self.event_code is not None else self.rpc_error_code)
            self.progress(dict(phase='scenery_focus_result',focus=self.focus))

    def _preview_receipt(self):
        return dict(jog=self.jog, jog_history=self.jog_history, focus=self.focus)

    def _preview_cleanup(self):
        if self.dispatched or self.unexpected_af:
            device=self.rpc('get_device_state')
            self.state({'result':device},closed=False)
            focuser=device.get('focuser')
            af=self.app(require_idle_view=True)
            if (type(focuser) is not dict or focuser.get('state')!='idle'
                    or af and af['state'] not in ('idle',*TERMINAL)):
                raise ArmStop('autofocus_cleanup_unverified')
            first=self.position()
            self.stop.wait(.25)
            if first!=self.position():
                raise ArmStop('autofocus_position_not_stationary')
            if self.focus is not None:
                self.focus.update(idle_after_view_stop=True, position_after_view_stop=first)


class NativeSceneryReadback(NativeAutofocusOperation):
    """Read current state and native time/site without adopting or stopping a view."""

    MAX_SECONDS = 24
    EXTRA_READS = ('pi_get_time', 'get_user_location', 'scope_get_horiz_coord', 'scope_get_state', 'get_disk_volume', 'get_albums', 'get_dark_files')
    READS = (*EXTRA_READS, 'get_device_state', 'get_camera_state', 'get_view_state',
             'iscope_get_app_state', 'get_focuser_position', 'get_setting')

    def event(self, data):
        # The inherited decoder preserves raw notifications separately. This
        # observer uses only correlated replies to establish current state.
        return isinstance(data, dict) and 'Event' in data

    def rpc(self, method, params=None):
        if method=='get_img_file_page_number' and params=={'dir':'MyWorks','skip_avi':False}:
            return self._exchange(method,params,timeout=3)
        if method not in self.READS or params is not None:
            raise ArmStop('scenery_readback_read_only')
        return super().rpc(method)

    def run_readback(self):
        from datetime import datetime, timezone

        results = {}
        key = None
        qualified_firmware = False
        try:
            status = self.authenticate()
            device = (status.get('result') or {}).get('device') or {}
            qualified_firmware = (device.get('firmware_ver_int'),device.get('firmware_ver_string'))==(2975,'9.75')
            for key, method in (
                ('device_before', 'get_device_state'),
                ('camera', 'get_camera_state'),
                ('view', 'get_view_state'),
                ('app', 'iscope_get_app_state'),
                ('focus_before', 'get_focuser_position'),
                ('clock', 'pi_get_time'),
                ('site', 'get_user_location'),
                ('focus_after', 'get_focuser_position'),
                ('mount_state', 'scope_get_state'),
                ('mount_position', 'scope_get_horiz_coord'),
                ('exposure_settings', 'get_setting'),
                ('disk', 'get_disk_volume'),
                ('device_after', 'get_device_state'),
                ('albums', 'get_albums'),
                ('dark_library', 'get_dark_files'),
                ('archive_pages', 'get_img_file_page_number'),
            ):
                before = datetime.now(timezone.utc).isoformat()
                try:
                    value = self.rpc(method,{'dir':'MyWorks','skip_avi':False} if key=='archive_pages' else None)
                except ArmStop as exc:
                    results[key] = {'error':str(exc), 'code':self.rpc_error_code}
                    if str(exc) != 'autofocus_rpc_rejected':
                        raise
                    self.rpc_error_code = None
                    continue
                if method == 'get_device_state' and isinstance(value, dict):
                    value = {name:value.get(name) for name in ('mount','camera','second_camera','focuser','second_focuser','storage')}
                if method == 'get_setting' and isinstance(value, dict):
                    exposure=value.get('exp_ms')
                    stack=value.get('stack')
                    storage={k:stack[k] for k in ('save_discrete_frame','save_discrete_ok_frame','cont_capt')
                             if isinstance(stack,dict) and type(stack.get(k)) is bool}
                    if isinstance(stack,dict) and type(stack.get('light_duration_min')) is int:
                        storage['light_duration_min']=stack['light_duration_min']
                    usb=value.get('typec_mode')
                    preview=value.get('preview')
                    transfer=preview.get('image_transfer_mode') if isinstance(preview,dict) else None
                    dither=value.get('stack_dither')
                    enabled=dither.get('enable') if isinstance(dither,dict) else None
                    value={**{k:value[k] for k in ('auto_af','stack_after_goto','wide_cam')
                              if type(value.get(k)) is bool},
                           'storage':storage, 'usb_mode':usb if usb in ('file','net') else None,
                           'stack_preview_mode':transfer if transfer in ('Jpg','Raw') else None,
                           'stack_dither_enabled':enabled if type(enabled) is bool else None,
                           'exp_ms':{k:exposure[k] for k in ('continuous','stack_l','more_exposure')
                                     if k in exposure and type(exposure[k]) in (int,float,bool)}
                           if isinstance(exposure,dict) else None}
                if method in ('get_albums','get_dark_files') and isinstance(value,dict):
                    groups = value.get('list')
                    if isinstance(groups,list):
                        archive = value.get('path')
                        value = dict(groups=len(groups), entries=sum(
                            len(g['files']) for g in groups
                            if isinstance(g,dict) and isinstance(g.get('files'),list)))
                        if isinstance(archive,str) and len(archive)<=256:
                            value['path']=archive
                    else:
                        value = None
                results[key] = {'result':value, 'sent_utc':before,
                                'received_utc':datetime.now(timezone.utc).isoformat()}
        except (ArmStop, OSError, TimeoutError) as exc:
            if key in ('albums','dark_library','archive_pages') and 'result' in results.get('device_after',{}):
                # An optional archive index may exceed this bounded observation.
                return {'outcome':'OBSERVED','readings':results,'qualified_firmware':qualified_firmware}
            return {'outcome':'INCOMPLETE', 'error':str(exc) if isinstance(exc,ArmStop) else type(exc).__name__,
                    'readings':results}
        finally:
            if self.sock is not None:
                self.sock.close()
        return {'outcome':'OBSERVED','readings':results,'qualified_firmware':qualified_firmware}


def verify_disconnected_mount(endpoint, *, tracking=False):
    """Read the stationary mount and both camera links without changing them."""
    from .alpaca import AlpacaClient, MANAGEMENT, ReadPermit, confirmation_token, property_path

    checks = [('telescope',0,'connected'), ('telescope',0,'tracking'), ('telescope',0,'slewing'),
              ('camera',0,'connected'), ('camera',1,'connected')]
    paths = tuple(MANAGEMENT[name] for name in ('apiversions','configureddevices','description'))
    paths += tuple(property_path(*check) for check in checks)
    permit = ReadPermit(endpoint,paths,True,confirmation_token(endpoint,paths,len(paths)),len(paths))
    with AlpacaClient(endpoint,permit=permit,client_id=41028,timeout=2) as client:
        versions,devices,description = client.api_versions(),client.discover(),client.description()
        if (any(r.outcome != 'success' for r in (versions,devices,description))
                or description.value.get('ManufacturerVersion') != '1.3.1-1'):
            raise RuntimeError('Current S30 Pro driver could not be verified')
        inventory = {(d.device_type,d.number):d for d in devices.value}
        mount = inventory.get(('telescope',0))
        if not mount or not mount.name.startswith('Seestar S30 Pro'):
            raise RuntimeError('Current telescope identity could not be verified')
        for kind,number,member in checks:
            device = inventory.get((kind,number))
            if device is None:
                raise RuntimeError('Expected S30 Pro interface is unavailable')
            reading = client.read_property(device,member)
            expected = bool(tracking and kind=='telescope' and member in ('connected','tracking'))
            if reading.outcome != 'success' or reading.value is not expected:
                message = ('Imaging requires the connected tracking mount, no slew and both camera links released'
                           if tracking else 'Scenery requires disconnected Alpaca interfaces and a stationary, non-tracking mount')
                raise RuntimeError(message)


def capture_rtsp_frame(executable, host):
    from struct import unpack_from
    from subprocess import DEVNULL, PIPE, run, TimeoutExpired

    # One Camera 1 frame. The device address is bound to the verified telescope.
    try:
        result = run((executable,'-nostdin','-loglevel','error','-rtsp_transport','tcp',
                      '-i',f'rtsp://{host}:4555/stream','-map','0:v:0','-frames:v','1',
                      '-vf','scale=768:768:force_original_aspect_ratio=decrease',
                      '-f','image2pipe','-c:v','png','pipe:1'), stdin=DEVNULL,
                     stdout=PIPE,stderr=DEVNULL,timeout=7,check=False)
    except TimeoutExpired:
        raise RuntimeError('Camera 1 RTSP did not deliver a frame in time') from None
    data = result.stdout
    if result.returncode or len(data) < 45 or len(data) > 2*1024*1024 or data[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR':
        raise RuntimeError('Camera 1 RTSP did not deliver a valid frame')
    width,height = unpack_from('>II',data,16)
    if not 0 < width <= 768 or not 0 < height <= 768:
        raise RuntimeError('Camera 1 returned unexpected preview dimensions')
    return data,width,height


def read_scenery_frame(command, endpoint, executable, *, receipt):
    """Read one ready-frame signal and wait for the owned worker's cleanup receipt."""
    import json
    from queue import Queue, Empty
    from subprocess import DEVNULL, PIPE, Popen, TimeoutExpired
    from threading import Thread
    import time

    with Popen(command,stdin=PIPE,stdout=PIPE,stderr=DEVNULL) as worker:
        events = Queue()
        def read_results():
            try:
                for line in worker.stdout:
                    events.put(json.loads(line))
            finally:
                events.put(None)
        reader = Thread(target=read_results,daemon=True)
        reader.start()
        deadline = time.monotonic()+48
        image = frame_error = None
        sampled = False
        try:
            while time.monotonic() < deadline:
                item = events.get(timeout=max(.01,deadline-time.monotonic()))
                if item is None:
                    break
                if item.get('type') == 'result':
                    receipt.update(item['result'])
                    break
                if (not sampled and item.get('type') == 'progress'
                        and item.get('value',{}).get('phase') == 'camera_1_preview_ready'):
                    sampled = True
                    try:
                        image = capture_rtsp_frame(executable,endpoint.host)
                    except (OSError, RuntimeError) as exc:
                        frame_error = str(exc) if isinstance(exc,RuntimeError) else 'RTSP decoder unavailable'
                    worker.stdin.write(b'{"cancel":true}\n')
                    worker.stdin.flush()
        except (Empty, BrokenPipeError):
            pass
        finally:
            try:
                worker.wait(timeout=max(.1,deadline-time.monotonic()))
            except TimeoutExpired:
                worker.terminate()
                worker.wait(timeout=3)
        if receipt.get('idle_verified') is not True:
            if receipt.get('starts') == 0:
                raise RuntimeError('Scenery start blocked: '+str(receipt.get('error') or 'preflight failed'))
            raise RuntimeError('Scenery Stop or idle state could not be verified. The hardware guard is retained.')
        if image is None:
            raise RuntimeError(frame_error or 'Camera 1 Scenery never became ready. The view is closed.')
        return image

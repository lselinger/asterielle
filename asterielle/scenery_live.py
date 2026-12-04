# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""One owned Scenery session with a single RTSP decoder and latest-frame buffer."""

import json
from math import isfinite
import re
from collections import deque
from .acquisition import SCENERY_STILL_SECONDS
from queue import Empty, Queue
from shutil import which
from struct import unpack
from subprocess import DEVNULL, PIPE, Popen, TimeoutExpired, run
from threading import Condition, Event, Thread
from time import monotonic, time
from uuid import uuid4

from .native_arm_control import provider_command
from .native_scenery import JOG_DIRECTIONS, verify_disconnected_mount

PNG = b'\x89PNG\r\n\x1a\n'
MAX_FRAME = 2 * 1024 * 1024
FRAME_FRESH = 3
STEERING_FRAME_FRESH = .65
VIEW_TIMEOUT = 8
VIEW_HANDOFF = 12
STEERING_VIEW_FRESH = 2
RECONNECT_LIMIT = 2
SCENERY_STOP_TIMEOUT = 16
FRAME_WAIT = .45
RTSP_PORT = {0:4554,1:4555}


def read_png(stream):
    signature = stream.read(8)
    if not signature:
        return None
    if signature != PNG:
        raise ValueError('Invalid PNG frame signature')
    image = bytearray(signature)
    while len(image) < MAX_FRAME:
        header = stream.read(8)
        if len(header) != 8:
            break
        length, kind = unpack('>I4s',header)
        if len(image) + 12 + length > MAX_FRAME:
            break
        body = stream.read(length+4)
        if len(body) != length+4:
            break
        image.extend(header)
        image.extend(body)
        if kind == b'IEND' and length == 0:
            return bytes(image)
    raise ValueError('Incomplete or oversized PNG frame')


class LiveScenery:
    def __init__(self, service):
        self.service = service
        self.thread = None
        self.state = {'phase':'idle'}
        self.frame = None
        self.interrupt = Event()
        self.cancel_reconnect = Event()
        self.pending_jog = None
        self.cancelled_jogs = deque(maxlen=64)
        self.accepted_jogs = set()
        self.stop_jog = False
        self.pending_focus = False
        self.steering_command = None
        self.cancelled_steering = deque(maxlen=64)
        self.viewers = {}
        self.waiting_viewers = set()
        self.frame_ready = None
        self.decoder_verified = Event()
        self.steering_origins = {}
        self.sky_single_operation = None
        self.sky_stack_operation = None
        self.sky_imaging_operation = None
        self.sky_preview = None
        self.sky_preview_attempt = None
        self.sky_preview_busy = False

    def _attach(self, key, viewer):
        if self.state.get('profile_id') != key or (self.state['phase'] not in (
                'starting','live','stopping','capturing','reconnecting','action_required')
                and not (self.state['phase']=='uncertain' and self.state.get('requested'))):
            raise RuntimeError('No active Live View for this telescope')
        self.service._record(key)
        now = monotonic()
        self.viewers = {key:last for key,last in self.viewers.items() if now-last <= VIEW_HANDOFF}
        if viewer not in self.viewers and len(self.viewers) >= 8:
            raise RuntimeError('Too many viewers are attached')
        self.viewers[viewer] = self.last_view = now
        return self._status()

    def action(self, value, *, observing=False):
        if type(value) is not dict:
            raise ValueError('Preview action required')
        action = value.get('action')
        owner=getattr(self.service,'immediate_observing',None)
        coordinated_stop=(action=='stop' and self.state.get('observing_owner') is True
                          and value.get('session')==self.state.get('session'))
        if owner and owner.hardware_reserved.is_set() is True and not observing and not coordinated_stop and action not in ('status','frame','sky_frame','detach'):
            raise PermissionError('The Observe page is controlling the telescope. Stop or disconnect it there first.')
        expected = {'start':{'action','id'}, 'stop':{'action','session'},
                    'frame':{'action','session','after'}, 'status':{'action','session'},
                    'check_idle':{'action','id'}, 'attach':{'action','id','viewer'},
                    'detach':{'action','session','viewer'},
                    'jog':{'action','session','direction','step'}, 'stop_jog':{'action','session'},
                    'focus':{'action','session'}, 'steering_arm':{'action','session','viewer','request_id'},
                    'steer':{'action','session','viewer','angle','speed','sequence','request_id'},
                    'steering_stop':{'action','session'},
                    'steering_release':{'action','session','viewer','request_id'}, 'photo':{'action','session'},
                    'cancel_photo':{'action','session'},'stargazing':{'action','id'},
                    'sky_readiness':{'action','id'},
                    'sky_stage':{'action','id','stage','seconds','attended','viewer'},
                    'sky_frame':{'action','session'},'sky_verify':{'action','id','verified'}}
        fields = expected.get(action) if type(action) is str else None
        optional={'sky_stage':{'minutes'},'start':{'camera','viewer'},'stargazing':{'viewer'},'frame':{'viewer'},'photo':{'duration_seconds'},'jog':{'request_id'},'stop_jog':{'request_id'},'steering_stop':{'request_id'}}.get(action,set()) if fields is not None else set()
        if fields is None or not fields <= set(value) <= fields | optional:
            raise ValueError('Invalid live preview action')
        viewer = value.get('viewer')
        if 'viewer' in value and (type(viewer) is not str or not re.fullmatch(r'[a-zA-Z0-9_-]{8,64}',viewer)):
            raise ValueError('Invalid viewer')
        request_id = value.get('request_id')
        if 'request_id' in value and (type(request_id) is not str or not re.fullmatch(r'[a-zA-Z0-9_-]{8,64}',request_id)):
            raise ValueError('Invalid movement request')
        if action=='sky_frame':
            return self._sky_frame(value['session'])
        if action=='sky_readiness':
            return self._sky_readiness(value['id']), None
        with self.service.lock:
            if action == 'attach':
                return self._attach(value['id'],viewer), None
            if action == 'start':
                return self._start(value['id'], value.get('camera',1), viewer=viewer), None
            if action=='sky_verify':
                operation=self._sky_operation(value['id'],observing=observing)
                receipt=self.state.get('sky_result') or {}
                if (value['verified'] is not True or self.sky_stack_operation!=operation['operation_id']
                        or self.state.get('profile_id')!=value['id']
                        or self.state['phase']!='stopped'
                        or receipt.get('stage')!='stack' or receipt.get('outcome')!='CHECKED'
                        or receipt.get('tracking_retained') is not True):
                    raise PermissionError('Finish the 10-second qualification stack and check its preview and onboard FITS first')
                self.sky_imaging_operation=operation['operation_id']
                return self.summary(),None
            if action=='sky_stage':
                task = self._sky_task(value)
                return self._start(value['id'],0,stargazing=True,viewer=viewer,sky_task=task), None
            if action == 'stargazing':
                return self._start(value['id'],0,stargazing=True,viewer=viewer),None
            if action == 'check_idle':
                self._start_idle_check(value['id'])
                return self._status(), None
            if not self.state.get('session') or value['session'] != self.state['session']:
                raise PermissionError('Live preview session expired')
            if action == 'detach':
                self.viewers.pop(viewer,None)
                if self.state.get('steering_owner')==viewer:self._stop_steering('viewer_lost')
                return self._status(), None
            if action == 'steering_arm':
                if request_id in self.cancelled_steering:
                    return self._status(), None
                if not self._can_arm_steering() or not self._viewer_current(viewer):
                    raise RuntimeError('Steering is paused until Live View has fresh frames and the mount is ready')
                self.state.update(steering_owner=viewer,steering_sequence=-1,steering_request=request_id,
                                  steering={'phase':'preparing'})
                self.state.pop('steering_input_at',None)
                self.steering_command={'steering_arm':True}
            elif action == 'steer':
                from .native_steering import CARDINALS,STEERING_RATES
                angle,speed,sequence=value['angle'],value['speed'],value['sequence']
                if (type(angle) is not int or angle not in CARDINALS or type(speed) is not int or speed not in STEERING_RATES[self.state.get('camera', 1)]
                        or type(sequence) is not int or not 0<=sequence<2**31):
                    raise ValueError('Invalid joystick input')
                if (not self._steering_video_current() or self.state.get('steering_owner')!=viewer
                        or request_id!=self.state.get('steering_request') or not self._viewer_current(viewer)
                        or self._steering_phase() not in ('ready','moving')):
                    raise RuntimeError('Joystick needs an armed view and fresh camera frames')
                if sequence>self.state['steering_sequence']:
                    self.state['steering_sequence']=sequence
                    self.steering_command={'steer':[angle,speed]}
                    if 'steering_input_at' not in self.state:
                        self.state['steering_input_at']=time()
            elif action in ('steering_stop','steering_release'):
                if request_id and (action=='steering_stop' or viewer in self.viewers):
                    self.cancelled_steering.append(request_id)
                if action=='steering_stop' or (self.state.get('steering_owner')==viewer
                        and self.state.get('steering_request')==request_id):
                    self._stop_steering('emergency' if action=='steering_stop' else 'release')
            elif action == 'stop':
                if owner and coordinated_stop and not observing:
                    owner.stop.set()
                self._cancel_intent()
                if self.state.get('photo') is not None:
                    self.state['suppress_resume']=True
                self._stop()
            elif action == 'photo':
                duration=value.get('duration_seconds',SCENERY_STILL_SECONDS[0])
                if type(duration) not in (int,float) or duration not in SCENERY_STILL_SECONDS:
                    raise ValueError('Choose a supported Telephoto still exposure')
                if not self._can_photo():
                    raise RuntimeError('Capture Photo needs a fresh, idle Telephoto view')
                self._cancel_intent()
                self.state['photo']=dict(state='closing_live_view',duration_seconds=duration)
                self._stop()
            elif action == 'cancel_photo':
                if self.state['phase']!='stopping' or (self.state.get('photo') or {}).get('state')!='closing_live_view':
                    raise RuntimeError('The still handoff has already been dispatched; wait for the result')
                self.state['photo']=dict(state='cancelled')
                self.state['suppress_resume']=True
            elif action == 'focus':
                if not self._can_focus():
                    raise RuntimeError('Auto Focus needs a fresh Telephoto view. Start a new Live View for another attempt.')
                self.pending_focus=True
                self.state['focus']=dict(phase='checking')
            elif action == 'jog':
                direction, step = value['direction'], value['step']
                if direction not in JOG_DIRECTIONS or step not in ('medium','wide'):
                    raise ValueError('Choose a cardinal precision step')
                if request_id and request_id in self.accepted_jogs:
                    return self._status(), None
                if request_id and request_id in self.cancelled_jogs:
                    if self._can_jog():
                        self.state['jog'] = dict(phase='cancelled',direction=direction,request_id=request_id,
                                                 move_sent=False)
                    return self._status(), None
                if not self._can_jog():
                    raise RuntimeError('Wait for fresh video and for the mount to finish stopping')
                if request_id:self.accepted_jogs.add(request_id)
                self.pending_jog = direction, step
                self.state['jog_count'] += 1
                self.state['jog'] = dict(phase='queued',direction=direction,request_id=request_id,backend_received_at=time())
            elif action == 'stop_jog':
                jog = self.state.get('jog') or {}
                if request_id and request_id not in self.cancelled_jogs:
                    self.cancelled_jogs.append(request_id)
                if (self.state['phase'] == 'live'
                        and (request_id is None or jog.get('request_id') == request_id)
                        and jog.get('phase') in ('queued','checking','dispatching','moving')):
                    self.stop_jog = True
            elif action == 'frame':
                if type(value['after']) is not int or value['after'] < 0:
                    raise ValueError('Invalid frame sequence')
                if viewer is not None and viewer not in self.viewers:
                    raise PermissionError('Attach this viewer before requesting frames')
                self.last_view = monotonic()
                if viewer is not None:
                    self.viewers[viewer] = self.last_view
                    if self.frame_ready is not None and self.state['phase']=='live' and self.state['sequence'] <= value['after']:
                        request = value['session'],viewer
                        if request in self.waiting_viewers:
                            return self._status(), None
                        self.waiting_viewers.add(request)
                        try:
                            self.frame_ready.wait(FRAME_WAIT)
                        finally:
                            self.waiting_viewers.discard(request)
                        if self.state['session'] != value['session'] or viewer not in self.viewers:
                            raise PermissionError('Live preview session expired')
                if self.frame and self.state['sequence'] > value['after'] and self._fresh():
                    return dict(self._status(),frame_queue_ms=max(0,round((monotonic()-self.last_frame)*1000))), self.frame
            return self._status(), None

    def _sky_operation(self,key,*,observing=False):
        service = self.service
        if not (observing or service.supervised_pointing and service._acquisition.tracked and service._acquisition.camera==0):
            raise PermissionError('Use attended tracked qualification after centring a target outdoors')
        motion=service._motion.state
        if (motion.get('profile_id')!=key or motion.get('phase')!='complete'
                or not motion.get('operation_id') or motion.get('command')!='native_initialization'
                or (motion.get('operator_path') if observing else motion.get('physically_confirmed')) is not True
                or not service._live.owns(service._record(key))):
            raise PermissionError('Use Initialize & centre target and verify tracking first')
        report=service._acquisition.view(service._record(key)).get('report') or {}
        if (report.get('state')!='complete' or report.get('final_state_verified') is not True
                or report.get('original_preserved') is not True
                or report.get('mount_requirement')!='connected_tracking_on'):
            raise PermissionError('Save the initial short tracked exposure before continuing')
        return motion

    def _sky_task(self,value):
        from .native_sky_session import sky_task

        if value['attended'] is not True:
            raise PermissionError('Confirm that this astronomical run is attended')
        motion=self._sky_operation(value['id'])
        task=sky_task(dict(target=motion['native_task'],stage=value['stage'],seconds=value['seconds'],
                           **({'minutes':value['minutes']} if 'minutes' in value else {})))
        if task['stage']=='stack' and self.sky_single_operation!=motion['operation_id']:
            raise PermissionError('Verify the first 10-second sub before starting a qualification stack')
        if task['stage']=='observe':
            if self.sky_imaging_operation!=motion['operation_id']:
                raise PermissionError('Verify the 10-second stack, preview and onboard FITS first')
            task['context']=self._sky_context(motion)
        return task

    def _sky_context(self,motion):
        from .personal_targets import LocalLibrary
        from .settings import SettingsStore
        service=self.service
        prepared=service._motion.pointing_preparation or {}
        config,_=SettingsStore(service.directory).read()
        site=next((site for site in config['sites'] if site['id']==config['active_site_id']),None)
        if not site or prepared.get('site')!=site or prepared.get('target_id')!=motion.get('target_id'):
            raise PermissionError('The observing site or target changed. Review the pointing setup')
        targets=LocalLibrary(service.directory).lookup([motion['target_id']])
        if len(targets)!=1:
            raise PermissionError('The selected target is unavailable')
        return targets[0],{key:site[key] for key in ('latitude','longitude','elevation_m','timezone')}

    @staticmethod
    def _sky_in_window(context):
        from datetime import datetime, timezone
        from .pointing_parameters import outdoor_geometry

        target,site=context
        geometry=outdoor_geometry(target,site,datetime.now(timezone.utc))
        return (20 <= geometry['altitude_degrees'] <= 80 and geometry['sun_altitude_degrees'] <= -6
                and geometry['sun_separation_degrees'] >= 30)

    def _sky_frame(self, session_id):
        from .native_preview import CameraSocket
        from .stack_reader import StackReadError, fetch_jpeg

        def active():
            return (self.state.get('session')==session_id and self.state['phase']=='live'
                    and self.state.get('sky_stage') in ('single','stack','observe'))
        with self.service.lock:
            if not active():
                raise PermissionError('A verified stack stage must be active before reading its preview')
            count = ((self.state.get('sky') or {}).get('stats') or {}).get('accepted',0)
            if not count:
                return {'preview_status':'Waiting for the first accepted frame'},None
            if self.sky_preview and self.sky_preview[0]==count:
                return {},self.sky_preview[1]
            if self.sky_preview_busy:
                return {'preview_status':'Reading stack preview'},None
            if self.sky_preview_attempt==count:
                return {'preview_status':'Preview unavailable for this frame'},None
            endpoint = self.service._preview_target(self.state['profile_id'],0)
            self.sky_preview_busy=True
            self.sky_preview_attempt=count
        try:
            jpeg=fetch_jpeg(CameraSocket(endpoint,0),cancelled=lambda:not active() or self.service._stopped)
            with self.service.lock:
                if not active():
                    return {'preview_status':'Stack stage ended'},None
                if self.sky_preview and self.sky_preview[1]==jpeg:
                    return {'preview_status':'Stack image has not changed yet'},None
                self.sky_preview=(count,jpeg)
                return {},jpeg
        except StackReadError:
            return {'preview_status':'Firmware stack preview unavailable for this frame'},None
        finally:
            with self.service.lock:
                self.sky_preview_busy=False

    def _sky_readiness(self, key):
        from .native_stargazing import readiness_report
        from .settings import SettingsStore

        service = self.service
        with service.lock:
            if self.thread and self.thread.is_alive():
                raise RuntimeError('Stop Live View or imaging before checking astronomical setup')
            endpoint = service._acquire_preview_lease(key, 0)
        try:
            settings, _ = SettingsStore(service.directory).read()
            site = next((s for s in settings['sites'] if s['id']==settings['active_site_id']), None)
            command = provider_command('scenery-readback',endpoint.host,directory=service.directory)
            worker = run(command,stdin=DEVNULL,stdout=PIPE,stderr=DEVNULL,timeout=26,check=False)
            if worker.returncode:
                raise RuntimeError('Could not read the telescope. Check the connection and try again.')
            messages = [json.loads(line) for line in worker.stdout.splitlines()]
            result = next((row['result'] for row in messages if row.get('type')=='result'), {})
            report = readiness_report(result,site)
            with service.lock:
                self.sky_storage_observation = (key, monotonic(), report.get('free_mb'))
            return report
        except (OSError, TimeoutExpired, ValueError, TypeError, KeyError) as exc:
            raise RuntimeError('Could not read the telescope setup or storage. Check the connection and try again.') from exc
        finally:
            with service.lock:
                service._end_hardware()

    def _start_idle_check(self, key):
        if (self.state.get('profile_id') != key or self.state['phase'] != 'uncertain'
                or self.state.get('stargazing') or self.state.get('photo')
                or self.thread and self.thread.is_alive()):
            raise RuntimeError('No finished Live View shutdown is available to check')
        endpoint = self._idle_check_endpoint(key)
        self.state.update(recovering=True,recovery_attempted=True,recovery_error=None)
        self.thread = Thread(target=self._check_idle,args=(endpoint,),daemon=True)
        try:
            self.thread.start()
        except BaseException:
            self.state['recovering'] = False
            raise

    def _idle_check_endpoint(self, key):
        service = self.service
        if (service._hardware_lease is None or service._stopped or service._session.busy()
                or service._session.safety or service._native_autofocus.unsafe()
                or service._native_arm.unsafe() or service._native_filter.unsafe() or service._motion.unsafe()):
            raise RuntimeError('Resolve the other telescope operation before checking Live View')
        return service._preview_target(key,self.state['camera'])

    def _check_idle(self, endpoint, *, auto_retry=False):
        service = self.service
        error = None
        try:
            verify_disconnected_mount(endpoint)
            command = provider_command('scenery-idle-check',endpoint.host,directory=service.directory)
            worker = run(command,stdin=DEVNULL,stdout=PIPE,stderr=DEVNULL,timeout=25,check=False)
            messages = [json.loads(line) for line in worker.stdout.splitlines()]
            result = messages[0]['result'] if len(messages)==1 and messages[0].get('type')=='result' else {}
            if worker.returncode or result.get('outcome')!='IDLE_VERIFIED':
                raise RuntimeError(result.get('error') or 'Native idle state was not verified')
            verify_disconnected_mount(endpoint)
            with service.lock:
                service._native_arm.audit('scenery-idle-recovery',dict(result,session=self.state['session']))
                service._end_hardware()
                phase = self._terminal_phase(True,dict(idle_verified=True),auto_retry)
                self.state.update(phase=phase,attached=False,idle_verified=True,error=None)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, TimeoutExpired) as exc:
            error = str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__
        finally:
            with service.lock:
                self.state.update(recovering=False,recovery_error=error)

    def _status(self):
        state=dict(self.state,fresh=bool(self.frame) and self._fresh(),can_jog=self._can_jog(),
                   can_focus=self._can_focus(),can_photo=self._can_photo(),can_arm_steering=self._can_arm_steering(),
                   viewers=sum(self._viewer_current(viewer) for viewer in self.viewers),
                   still_exposures=SCENERY_STILL_SECONDS if self.state.get('camera')==0 else ())
        if state['phase']=='capturing':
            report=self.service._acquisition.report or {}
            state['photo']=dict(state=report.get('state','preparing'))
        return state

    def _fresh(self):
        return self.state['phase'] == 'live' and monotonic()-self.last_frame < FRAME_FRESH

    def _can_jog(self):
        return (bool(self.frame) and self._fresh() and self._optics_idle()
                and self._motion_idle() and self.state['jog_count'] < 40)

    def _motion_idle(self):
        return (not self.state.get('steering_owner')
                and (self.state.get('jog') or {}).get('phase') in (None,'complete','stopped','cancelled'))

    def _optics_idle(self):
        focus = self.state.get('focus')
        return self.state.get('photo') is None and (
            focus is None or focus.get('outcome') in ('COMPLETE','FAILED','CANCELLED','BLOCKED'))

    def _steering_phase(self):
        return (self.state.get('steering') or {}).get('phase')

    def _steering_video_current(self):
        return self.state['phase']=='live' and bool(self.frame) and (
            monotonic()-self.last_frame < STEERING_FRAME_FRESH)

    def _viewer_current(self, viewer):
        return viewer in self.viewers and monotonic()-self.viewers[viewer] <= STEERING_VIEW_FRESH

    def _can_arm_steering(self):
        return (self.state.get('steering_origin_verified') is True and self._steering_video_current()
                and self._motion_idle() and self._optics_idle())

    def _stop_steering(self, reason):
        if not self.state.get('steering_owner') or self._steering_phase() in ('stopping','stopped'):
            return
        self.state['steering']={'phase':'stopping'}
        self.steering_command={'steering_stop':reason}

    def _can_focus(self):
        return (self.state.get('camera')==0 and self.state.get('focus') is None
                and bool(self.frame) and self._fresh() and self._motion_idle())

    def _can_photo(self):
        return (self.state.get('camera')==0 and bool(self.frame) and self._fresh()
                and self.service._acquisition.workbench_enabled and self._motion_idle() and self._optics_idle())

    def reconcile_focus(self, operation_id):
        if self.state.get('session')==operation_id and self.state['phase']=='uncertain':
            self.state.update(phase='stopped',attached=False,idle_verified=True)

    def position(self, key):
        if self.state['phase'] != 'live' or self.state.get('profile_id') != key:
            return None
        sample = self.state.get('position')
        if not sample or not 0 <= time()-sample['timestamp'] < 12:
            return None
        return sample

    def summary(self):
        motion=getattr(getattr(self.service,'_motion',None),'state',{})
        operation=motion.get('operation_id') if motion.get('phase')=='complete' else None
        return {key:self.state.get(key) for key in ('profile_id','phase','requested','attached','camera','stargazing',
            'recovering','recovery_error','recovery_attempted','sky_stage')} | {
            'photo_recovery':self.state.get('photo') is not None and self.state['phase']=='uncertain',
            'first_sub_verified':bool(operation and self.sky_single_operation==operation),
            'short_stack_verified':bool(operation and self.sky_stack_operation==operation),
            'imaging_unlocked':bool(operation and self.sky_imaging_operation==operation)}

    def hud(self, key):
        if self.state.get('profile_id') != key:
            return {}
        result = self.summary()
        pose = self.state.get('hud_pose')
        if self.state['phase']=='live' and pose:
            age = monotonic()-pose['at']
            if 0 <= age < 12:
                result['pose'] = pose
            if 0 <= age < 120:
                result['battery'] = pose['battery']
        steer = self._steering_phase()
        jog = (self.state.get('jog') or {}).get('phase')
        result['fresh'] = bool(self.frame) and self._fresh()
        result['moving'] = steer=='moving' or jog=='moving'
        if (self.state.get('sky_stage') and self.state['phase']=='live'
                and 0 <= monotonic()-self.state.get('sky_read_at',-100) < 4
                and (self.state.get('sky') or {}).get('tracking') is True):
            result['tracking']=True
            result['stacking']=True
        if self.state.get('sky_stage') and self.state['phase'] in ('starting','live','stopping'):
            result['operation'] = ('Stopping astronomical imaging' if self.state['phase']=='stopping' else
                                   'Focusing on target' if self.state['sky_stage']=='focus' else 'Astronomical imaging')
        elif steer=='stopping':
            result['operation'] = 'Stopping motion'
        elif result['moving']:
            result['operation'] = 'Steering telescope'
        elif steer in ('preparing','ready') or jog in ('queued','checking','dispatching'):
            result['operation'] = 'Preparing movement'
        elif self.state.get('focus') and not self.state['focus'].get('outcome'):
            result['operation'] = 'Focusing Telephoto'
        return result

    def disconnect(self, key):
        if type(key) is not str or key != self.state.get('profile_id'):
            return False
        if self.state.get('sky_stage') and self.state['phase'] in ('starting','live','stopping','uncertain'):
            raise PermissionError('Stop the astronomical stage, then stop tracking before disconnecting')
        self._cancel_intent()
        if self.state['phase'] == 'uncertain':
            raise PermissionError('Live View shutdown could not be verified. Review telescope recovery in Equipment.')
        if self.state['phase'] in ('starting','live','stopping','capturing','reconnecting','action_required'):
            self.state['disconnect_requested'] = True
            self.state['suppress_resume']=True
            # When startup still owns the original links, let the guarded
            # release finish and skip opening the stream.
            if self.state['phase'] != 'starting' or not self.service._session.owned(self.service._record(key)):
                self._stop()
            return True
        record = self.service._record(key)
        if self.state.get('attached'):
            self.state.update(attached=False,disconnect_requested=True)
            return not self.service._session.owned(record)
        return False

    def _start(self, key, camera=1, *, stargazing=False, viewer=None, sky_task=None, observing=False):
        executable = None if stargazing else which('ffmpeg')
        if executable is None and not stargazing:
            raise RuntimeError('Live View needs the optional video decoder. See Technical diagnostics.')
        if not self.service.experimental_motion and not observing:
            raise PermissionError('Live View is unavailable in this application mode')
        if self.thread is not None and self.thread.is_alive():
            raise RuntimeError('A Live View session is already running, reconnecting or stopping')
        if self.state['phase'] == 'uncertain':
            raise PermissionError('Live View shutdown could not be verified. Review telescope recovery in Equipment.')
        if type(key) is not str or type(camera) is not int or camera not in RTSP_PORT:
            raise ValueError('Select a telescope and camera')
        self.service._preview_target(key,camera)
        self.state = dict(phase='starting',profile_id=key,camera=camera,attached=False,session=uuid4().hex,sequence=0,received_at=None,error=None,
                          jog=None,jog_count=0,can_jog=False,focus=None,can_focus=False,photo=None,can_photo=False,
                          stargazing=stargazing,sky=None,requested=not stargazing,reconnect_attempt=0,
                          observing_owner=observing,
                          sky_stage=sky_task['stage'] if sky_task else None,
                          sky_target=sky_task['target']['name'] if sky_task else None)
        self.sky_preview = None
        self.sky_preview_attempt = None
        self.last_view = monotonic()
        self.viewers = {viewer:self.last_view} if viewer else {}
        self.cancelled_jogs.clear()
        self.accepted_jogs.clear()
        self.cancelled_steering.clear()
        self.cancel_reconnect = Event()
        self.frame_ready = Condition(self.service.lock)
        self._reset_worker()
        self.thread = Thread(target=self._run_requested,args=(key,camera,executable,stargazing),
                             kwargs={'sky_task':sky_task} if sky_task else {},daemon=True)
        try:
            self.thread.start()
        except BaseException:
            self.state.update(phase='stopped',error='Could not start preview worker')
            raise
        return self._status()

    def _reset_worker(self):
        self.decoder_verified.clear()
        self.frame = None
        self.pending_jog = None
        self.stop_jog = False
        self.pending_focus = False
        self.steering_command = None
        self.state['steering_origin_verified'] = False
        self.state.pop('hud_pose',None)
        self.state.pop('position',None)
        self.interrupt = Event()

    def _cancel_intent(self):
        self.cancel_reconnect.set()
        self.state['requested'] = False
        phase = self.state['phase']
        if phase=='action_required' or phase=='reconnecting' and self.interrupt.is_set():
            self.state['phase'] = 'stopped'

    def _run_requested(self, key, camera, executable, stargazing, *, sky_task=None):
        while True:
            if sky_task:
                self._run(key,camera,executable,stargazing,sky_task=sky_task)
            else:
                self._run(key,camera,executable,stargazing)
            endpoint = None
            with self.service.lock:
                if self.state['phase']=='uncertain' and self.state.get('recover_transient') and self.state.get('requested'):
                    try:
                        endpoint = self._idle_check_endpoint(key)
                    except (RuntimeError,OSError,ValueError,KeyError) as fault:
                        self.state.update(recovery_attempted=True,recovery_error=str(fault))
                    else:
                        self.state.update(recovering=True,recovery_attempted=True,recovery_error=None)
            if endpoint is not None:
                self._check_idle(endpoint,auto_retry=True)
            with self.service.lock:
                if self.state['phase']!='reconnecting':
                    return
                attempt = self.state['reconnect_attempt']
            if self.cancel_reconnect.wait(attempt):
                return
            with self.service.lock:
                if not self.state.get('requested') or self.service._stopped:
                    return
                self._reset_worker()
                # Preserve the logical session, viewer registrations and
                # sequence, so reload and long-poll clients can rejoin it.
                self.state.update(jog=None,focus=None,steering=None,steering_owner=None,
                                  idle_verified=False,received_at=None,recover_transient=False,
                                  recovery_attempted=False,recovery_error=None)
                self.state.pop('first_frame_at',None)

    def _terminal_phase(self, safe, receipt, transient):
        if not safe:
            return 'uncertain'
        if not self.state.get('requested'):
            return 'stopped'
        if (transient and receipt.get('idle_verified') is True and not self.service._stopped
                and self.state['reconnect_attempt']<RECONNECT_LIMIT):
            self.state['reconnect_attempt']+=1
            return 'reconnecting'
        return 'action_required'

    def _stop(self):
        if self.state['phase'] in ('starting','live','reconnecting'):
            self.state['phase'] = 'stopping'
            self.frame = None
            self.interrupt.set()
            if self.frame_ready is not None:self.frame_ready.notify_all()

    def shutdown(self):
        with self.service.lock:
            self._cancel_intent()
            self._stop()
        if self.thread:
            self.thread.join(43 if self.state.get('sky_stage') else SCENERY_STOP_TIMEOUT + 3)

    def _decode(self, stream):
        try:
            while not self.interrupt.is_set():
                png = read_png(stream)
                if png is None:
                    break
                with self.service.lock:
                    if self.state['phase'] not in ('starting','live','reconnecting'):
                        break
                    if not self.decoder_verified.is_set():
                        continue  # Warm the decoder without presenting unverified frames.
                    self.frame = png
                    self.state.setdefault('first_frame_at',time())
                    self.last_frame = monotonic()
                    self.state.update(phase='live',attached=True,sequence=self.state['sequence']+1,received_at=time())
                    if self.frame_ready is not None:self.frame_ready.notify_all()
        except (ValueError,OSError):
            pass
        finally:
            self.decoder_ended.set()

    def _prepare(self, key, camera=1):
        service = self.service
        session = service._session
        deadline = monotonic()+15
        while not self.interrupt.is_set():
            with service.lock:
                arm = service._native_arm
                if (session.busy() and session.job['record_id']==key and session.job['action'] in
                        ('session_poll','session_refresh','session_observe_poll','session_read_state')):
                    session.automatic=False
                    session.paused=True
                    session._automatic_revision+=1
                    background = session.thread
                elif (arm.busy() and arm.state['profile_id']==key and arm.state['operation']=='inspect'
                      and arm.state['phase'] in ('preparing','executing','observed')
                      and not arm.retained and not (arm.marker.exists() or arm.marker.is_symlink())):
                    # Even a read-only inspect is marked unsafe while its
                    # worker owns the lease. Wait, then check all guards again.
                    background = arm.thread
                else:
                    service._preview_endpoint(key,camera)
                    record = service._record(key)
                    if session.active and session.profile_id != key:
                        raise PermissionError('Disconnect the other telescope before starting Live View')
                    if not session.owned(record):
                        return service._acquire_preview_lease(key,camera)
                    session.automatic=False
                    session.paused=True
                    session._start('session_disconnect',key,prepare_live_view=True)
                    worker, job = session.thread, session.job
                    break
            if monotonic()>=deadline:
                raise RuntimeError('A telescope state check is still running. Try Live View when it finishes.')
            background.join(.25)
        else:
            return None
        worker.join()
        with service.lock:
            if job.get('error'):
                raise RuntimeError(job['error'])
            if self.interrupt.is_set():
                return None
            return service._acquire_preview_lease(key,camera)

    def _prepare_sky(self, key):
        service = self.service
        session = service._session
        deadline = monotonic()+15
        while monotonic()<deadline and not self.interrupt.is_set():
            with service.lock:
                if session.busy() and (session.job or {}).get('action') in (
                        'session_poll','session_refresh','session_observe_poll','session_read_state'):
                    background = session.thread
                else:
                    service._preview_endpoint(key,0)
                    record = service._record(key)
                    if not service._live.owns(record):
                        raise PermissionError('Mount ownership changed. Verify the telescope before continuing')
                    if ('camera',1) in session.owned(record):
                        raise PermissionError('Release the Wide Angle camera before continuing')
                    session.automatic = False
                    session.paused = True
                    if ('camera',0) not in session.owned(record):
                        return service._acquire_preview_lease(key,0)
                    session._start('session_camera_disconnect',key,sky_handoff=True)
                    worker,job = session.thread,session.job
                    break
            background.join(.25)
        else:
            if self.interrupt.is_set():
                return None
            raise RuntimeError('Wait for the telescope state check, then try again')
        worker.join()
        with service.lock:
            if job.get('error'):
                raise RuntimeError(job['error'])
            if self.interrupt.is_set():
                return None
            return service._acquire_preview_lease(key,0)

    def _run(self, key, camera, executable, stargazing=False, *, sky_task=None):
        receipt = {}
        error = None
        transient = False
        termination = None
        worker = decoder = decoder_reader = None
        safe = True
        focus_guard = False
        movement_received = []
        video_timing = {}
        endpoint = None
        sky_context = sky_task.get('context') if sky_task else None
        try:
            if self.interrupt.is_set():
                return
            if sky_context and not self._sky_in_window(sky_context):
                raise RuntimeError('The target is outside the current altitude or Sun limits')
            endpoint = self._prepare_sky(key) if sky_task else self._prepare(key,camera)
            if endpoint is None:
                return
            if sky_task:
                verify_disconnected_mount(endpoint,tracking=True)
            else:
                verify_disconnected_mount(endpoint)
            with self.service.lock:
                if self.state.get('disconnect_requested'):
                    receipt = {'idle_verified':True,'starts':0,'stops':0}
                    return
            origin_key = (key,endpoint.host)
            origin = self.steering_origins.get(origin_key)
            command = provider_command('sky-stage' if sky_task else 'stargazing-check' if stargazing else 'scenery-live',endpoint.host,
                                       directory=self.service.directory,camera=None if stargazing else camera,
                                       steering_origin=None if stargazing else origin)
            if self.interrupt.is_set():
                return
            worker = Popen(command,stdin=PIPE,stdout=PIPE,stderr=DEVNULL)
            video_timing['native_worker_started_at']=time()
            safe = False
            if sky_task:
                if sky_task['stage']=='focus':
                    with self.service.lock:
                        self.service._native_autofocus.begin_live_focus(key,self.state['session'])
                        focus_guard=True
                worker_task={key:value for key,value in sky_task.items() if key!='context'}
                worker.stdin.write(json.dumps({'initialization':worker_task}).encode()+b'\n')
                worker.stdin.flush()
            events = Queue()
            def pump():
                try:
                    for line in worker.stdout:
                        events.put(json.loads(line))
                finally:
                    events.put(None)
            Thread(target=pump,daemon=True).start()
            self.decoder_ended = Event()
            self.last_frame = monotonic()
            stop_sent = None
            next_sky_check = monotonic()+30
            while True:
                now = monotonic()
                if sky_context and now>=next_sky_check and not self.interrupt.is_set():
                    next_sky_check=now+30
                    try:
                        in_window=self._sky_in_window(sky_context)
                    except (TypeError,ValueError,RuntimeError,OSError):
                        in_window=False
                    if not in_window:
                        error='The target left the observing limits or the limits could not be verified. Check tracking.'
                        with self.service.lock:
                            self._stop()
                jog = None
                request_stop = False
                request_focus = False
                steering = None
                with self.service.lock:
                    client_lost = stargazing and not sky_context and now-self.last_view > VIEW_HANDOFF
                    stall = bool(decoder) and (self.decoder_ended.is_set() or now-self.last_frame > VIEW_TIMEOUT)
                    if not self.interrupt.is_set() and (client_lost or stall):
                        error = 'Viewer disconnected or stopped responding' if client_lost else 'Live video interrupted'
                        transient = not client_lost
                        termination = dict(source='viewer' if client_lost else 'decoder',
                            viewer_age_s=round(now-self.last_view,3),frame_age_s=round(now-self.last_frame,3),
                            decoder_ended=self.decoder_ended.is_set())
                        self._stop()
                    if not self.interrupt.is_set():
                        jog, self.pending_jog = self.pending_jog, None
                        request_stop, self.stop_jog = self.stop_jog, False
                        request_focus, self.pending_focus = self.pending_focus, False
                        owner = self.state.get('steering_owner')
                        if owner and not self._viewer_current(owner):
                            self._stop_steering('viewer_lost')
                        elif owner and not self._steering_video_current():
                            self._stop_steering('video_lost')
                        steering, self.steering_command = self.steering_command,None
                if self.interrupt.is_set() and stop_sent is None:
                    try:
                        worker.stdin.write(b'{"cancel":true}\n')
                        worker.stdin.flush()
                    except BrokenPipeError:
                        pass
                    stop_sent = now
                    if decoder is not None and decoder.poll() is None:
                        try:decoder.terminate()  # Release the video reader while native Stop verifies idle.
                        except ProcessLookupError:pass
                if steering:
                    if steering=={'steering_arm':True}:
                        verify_disconnected_mount(endpoint)
                    with self.service.lock:
                        if steering=={'steering_arm':True} and self._steering_phase()!='preparing':
                            self.state.update(steering_owner=None,steering={'phase':'idle'})
                        elif 'steer' in steering and (self._steering_phase() not in ('ready','moving')
                                or not self._steering_video_current()):
                            self._stop_steering('video_lost')
                        elif not self.interrupt.is_set():
                            worker.stdin.write(json.dumps(steering).encode()+b'\n')
                            worker.stdin.flush()
                if jog or request_stop:
                    if jog:
                        with self.service.lock:
                            movement_received.append(dict(self.state.get('jog') or {}))
                    try:
                        self._dispatch_jog(worker, endpoint, jog, request_stop)
                    except (OSError, RuntimeError) as exc:
                        error = str(exc) if isinstance(exc,RuntimeError) else 'Precision motion worker unavailable'
                        with self.service.lock:
                            self._stop()
                if request_focus:
                    try:
                        verify_disconnected_mount(endpoint)
                        with self.service.lock:
                            if not self.interrupt.is_set() and self._fresh() and monotonic()-self.last_view <= VIEW_TIMEOUT:
                                self.service._native_autofocus.begin_live_focus(key,self.state['session'])
                                focus_guard=True
                                worker.stdin.write(b'{"focus":true}\n')
                                worker.stdin.flush()
                            else:
                                self.state['focus']=dict(outcome='BLOCKED',error='No fresh frame for focus')
                    except (OSError,RuntimeError) as exc:
                        error = str(exc) if isinstance(exc,(RuntimeError,PermissionError)) else 'Auto Focus request could not be sent'
                        with self.service.lock:
                            self._stop()
                if stop_sent is not None and now-stop_sent > (40 if sky_task else SCENERY_STOP_TIMEOUT):
                    raise RuntimeError('Timed out verifying telescope Stop')
                try:
                    item = events.get(timeout=.05 if not stargazing else .25)
                except Empty:
                    continue
                if item is None:
                    raise RuntimeError('No Scenery cleanup receipt received')
                if item.get('type') == 'result':
                    receipt = item['result']
                    safe = receipt.get('starts') == 0 and (not stargazing or receipt.get('outcome')=='BLOCKED')
                    if sky_task and receipt.get('tracking_retained') is True and receipt.get('outcome')!='UNKNOWN':
                        verify_disconnected_mount(endpoint,tracking=True)
                        safe = True
                    if receipt.get('idle_verified') is True:
                        verify_disconnected_mount(endpoint)
                        last_jog = receipt.get('jog') or {}
                        safe = not last_jog.get('move_sent') or (
                            last_jog.get('stop_acknowledged') is True
                            and last_jog.get('stationary_verified') is True)
                        safe = safe and all(
                            not any(c.get('speed') for c in gesture.get('commands',()))
                            or gesture.get('stop_acknowledged') is True and gesture.get('stationary_verified') is True
                            for gesture in receipt.get('steering_history',()))
                        if focus_guard:
                            focus = receipt.get('focus') or {}
                            safe = safe and (focus.get('outcome')=='BLOCKED' and focus.get('requested') is False
                                or focus.get('terminal_verified') is True and focus.get('idle_after_view_stop') is True)
                    if receipt.get('error'):
                        error = receipt['error']
                        termination = dict(source='native_worker',error=error,backend_observation=termination)
                        transient = error in ('timeout','peer_closed_or_invalid_transport','selected_camera_scenery_changed')
                    error = error or receipt.get('cleanup_error')
                    if receipt.get('cleanup_error'):
                        transient = False
                    break
                update = item.get('value',{})
                if stargazing and update.get('phase') in ('sky_view','sky_notified','sky_tracking_on','sky_focusing','sky_stacking','sky_initializing'):
                    with self.service.lock:
                        if not self.interrupt.is_set():
                            self.state.update(phase='live',attached=True,sky=update,sky_read_at=monotonic())
                if update.get('phase') == 'scenery_steering_origin':
                    pair = update.get('position')
                    if (type(pair) is list and len(pair)==2
                            and all(type(n) in (float,int) and isfinite(n) for n in pair)
                            and -90 <= pair[0] <= 90 and 0 <= pair[1] <= 360):
                        with self.service.lock:
                            saved = self.steering_origins.setdefault(origin_key,pair)
                            self.state['steering_origin_verified'] = pair==saved
                if update.get('phase') == 'scenery_hud':
                    pose = update.get('pose', {})
                    if (type(pose.get('close')) is bool and type(pose.get('tracking')) is bool
                            and pose.get('mount') in (None,'Stationary','Moving')):
                        battery = pose.get('battery')
                        pose['battery'] = battery if type(battery) in (int,float) and 0 <= battery <= 100 else None
                        with self.service.lock:
                            self.state['hud_pose'] = dict(pose,at=monotonic())
                if update.get('phase') == 'scenery_position':
                    pair=update.get('position')
                    if (type(pair) is list and len(pair)==2
                            and all(type(n) in (float,int) and isfinite(n) for n in pair)
                            and -90 <= pair[0] <= 90 and 0 <= pair[1] <= 360):
                        with self.service.lock:
                            self.state['position']=dict(altitude=pair[0],azimuth=pair[1],timestamp=time())
                if update.get('phase') in ('steering_ready','steering_moving','steering_stopped','steering_disarmed'):
                    with self.service.lock:
                        phase=update['phase'].removeprefix('steering_')
                        if phase=='disarmed':
                            self.state['steering_owner']=None
                            if self._steering_phase()!='stopped':self.state['steering']={'phase':'idle'}
                        elif phase=='stopped':
                            gesture=update['steering']
                            gesture['backend_input_at']=self.state.get('steering_input_at')
                            self.state['steering']={'phase':'stopped','reason':gesture['stop_reason']}
                            if gesture['commands'] and gesture['backend_input_at'] is not None:
                                self.state['steering']['dispatch_ms']=round(1000*(
                                    gesture['commands'][0]['dispatch_at']-gesture['backend_input_at']))
                        elif self._steering_phase()!='stopping':
                            self.state['steering']={'phase':phase}
                if update.get('phase') in ('scenery_focus','scenery_focus_result'):
                    with self.service.lock:
                        self.state['focus'] = update['focus']
                if update.get('phase') in ('scenery_jog_checking','scenery_jog_dispatching','scenery_jog_moving','scenery_jog_result'):
                    with self.service.lock:
                        self.state['jog'] = {**(self.state.get('jog') or {}),**update['jog']}
                if update.get('phase') == f'camera_{camera}_preview_ready' and update.get('camera') == camera:
                    video_timing['native_view_verified_at']=time()
                    self.decoder_verified.set()
                if (not stargazing and not self.interrupt.is_set() and decoder is None
                        and update.get('phase') in (f'camera_{camera}_preview_candidate',f'camera_{camera}_preview_ready')
                        and update.get('camera') == camera):
                    try:
                        decoder = Popen((executable,'-nostdin','-loglevel','error','-rtsp_transport','tcp',
                            '-fflags','nobuffer','-flags','low_delay','-threads','1','-analyzeduration','1000000','-probesize','65536',
                            '-i',f'rtsp://{endpoint.host}:{RTSP_PORT[camera]}/stream','-map','0:v:0',
                            '-vf',"select='isnan(prev_selected_t)+gte(t-prev_selected_t,0.20)',scale=768:768:force_original_aspect_ratio=decrease",
                            '-fps_mode','passthrough','-f','image2pipe','-c:v','png','-threads:v','1','pipe:1'),
                            stdin=DEVNULL,stdout=PIPE,stderr=DEVNULL)
                        self.last_frame = monotonic()
                        video_timing['decoder_started_at']=time()
                        with self.service.lock:
                            self.state['mount_mode']='altaz'
                            self.state['imaging_mode']='scenery'
                        decoder_reader = Thread(target=self._decode,args=(decoder.stdout,),daemon=True)
                        decoder_reader.start()
                    except OSError:
                        error = 'Could not start the video decoder'
                        with self.service.lock:
                            self._stop()
        except (OSError,RuntimeError,ValueError) as fault:
            error = str(fault) if isinstance(fault,(RuntimeError,PermissionError)) else 'Live View process failed'
        finally:
            with self.service.lock:
                self._stop()
            if worker is not None and not receipt and worker.poll() is None:
                try:
                    worker.stdin.write(b'{"cancel":true}\n')
                    worker.stdin.flush()
                    worker.wait(timeout=6)
                except (OSError,TimeoutExpired):
                    pass
            for process in (decoder,worker):
                if process is None:
                    continue
                try:
                    process.wait(timeout=1)
                except TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(timeout=1)
                    except TimeoutExpired:
                        process.kill()
                        process.wait()
                if process.stdin:
                    process.stdin.close()
                process.stdout.close()
            if decoder_reader is not None:
                decoder_reader.join(1)
            with self.service.lock:
                try:
                    self.service._native_arm.audit('sky-stage' if sky_task else 'stargazing-check' if stargazing else 'scenery-live',
                        dict(receipt,camera=camera,preview_error=error,termination=termination,frames=self.state['sequence'],movement_received=movement_received,
                             video_timing=dict(video_timing,first_frame_at=self.state.get('first_frame_at'))))
                    if focus_guard:
                        self.service._native_autofocus.finish_live_focus(
                            self.state['session'],receipt.get('focus'),safe=safe)
                except OSError:
                    safe=False
                    error='Live View cleanup receipt could not be saved'
                    if focus_guard:
                        self.service._native_autofocus.finish_live_focus(
                            self.state['session'],receipt.get('focus'),safe=False)
                finally:
                    if safe and endpoint is not None:
                        self.service._end_hardware()
                    self.state.update(phase=self._terminal_phase(safe,receipt,transient),error=error,
                                      recover_transient=transient and not safe,
                                      attached=safe and self.state['attached'] and not self.state.get('disconnect_requested'),
                                      idle_verified=receipt.get('idle_verified') is True and safe,
                                      tracking_faults=len(receipt.get('tracking_faults',[])))
                    if receipt.get('jog'):
                        self.state['jog'] = {**(self.state.get('jog') or {}),**receipt['jog']}
                    if receipt.get('focus'):
                        self.state['focus'] = receipt['focus']
                    if sky_task and safe and receipt.get('outcome')=='CHECKED' and sky_task['stage']=='single':
                        self.sky_single_operation = self.service._motion.state.get('operation_id')
                    if (sky_task and safe and receipt.get('outcome')=='CHECKED' and sky_task['stage']=='stack'
                            and sky_task['seconds']==10 and (receipt.get('stats') or {}).get('accepted',0)>0):
                        self.sky_stack_operation = self.service._motion.state.get('operation_id')
                    if stargazing:
                        self.state['sky_result']={k:receipt[k] for k in (
                            'outcome','error','cleanup_error','mount_mode','starts','start_acknowledged',
                            'stop_acknowledged','configuration_verified','settings_restored','view',
                            'tracking_on_seen','firmware_code','subexposure_seconds','stack_started',
                            'notifications','stage','stats','tracking_retained','save_accepted_frames','focus',
                            'stop_reason','elapsed_seconds','integration_seconds','goal_seconds') if k in receipt}
                    self.frame = None
                    if (self.state.get('photo') or {}).get('state')=='closing_live_view':
                        if safe and self.state['idle_verified'] and not self.service._stopped:
                            try:
                                self.service._acquisition.report=None
                                self.service._session._start('session_workbench_photo',key,
                                    photo_duration=self.state['photo']['duration_seconds'])
                                photo_job=self.service._session.thread
                                self.state['phase']='capturing'
                            except (OSError,RuntimeError) as exc:
                                photo_job=None
                                self.state['photo']=dict(state='error',error=str(exc))
                        else:
                            photo_job=None
                            self.state['photo']=dict(state='error',error='Live View shutdown was not verified; exposure not sent')
                    else:
                        photo_job=None
            if photo_job is not None:
                self._finish_photo(photo_job,endpoint)

    def _finish_photo(self, job, endpoint):
        job.join()
        service=self.service
        report=service._acquisition.report or {}
        error=(service._session.job or {}).get('error')
        idle=False
        try:
            if not service._session.safety:
                verify_disconnected_mount(endpoint)
                idle=True
        except (OSError,RuntimeError) as exc:
            error=error or str(exc)
        with service.lock:
            # Retain both original science files and recovery when post-capture
            # cleanup is uncertain. No resume can be inferred from saved pixels.
            if not idle:service._session.safety=True
            try:
                service._native_arm.audit('workbench-photo',dict(report,cleanup_error=error,idle_verified=idle))
            except OSError:
                error=error or 'The capture receipt could not be saved'
            self.state.update(phase='stopped' if idle else 'uncertain',idle_verified=idle,
                              attached=idle and not self.state.get('disconnect_requested'),
                              photo=dict(report or {'state':'error'},cleanup_error=error,
                                         ready_to_resume=idle and not error and report.get('state')=='complete'
                                         and not self.state.get('suppress_resume')))

    def _dispatch_jog(self, worker, endpoint, jog, request_stop):
        if jog and not request_stop:
            verify_disconnected_mount(endpoint)
        with self.service.lock:
            if self.interrupt.is_set():
                return
            if jog:
                if request_stop or self.stop_jog or not self._fresh() or monotonic()-self.last_view > VIEW_TIMEOUT:
                    self.stop_jog = False
                    self.state['jog'].update(phase='cancelled',move_sent=False)
                    return
                direction, step = jog
                worker.stdin.write(json.dumps(dict(jog=direction,step=step)).encode()+b'\n')
            elif request_stop:
                worker.stdin.write(b'{"stop_jog":true}\n')
            worker.stdin.flush()

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""A bounded coordinate-free Stargazing check on the signed native connection."""
from .native_arm import ArmStop
from .native_scenery import NativeSceneryLive
from .native_autofocus import INACTIVE


class NativeStargazingCheck(NativeSceneryLive):
    MAX_SECONDS = 55
    SUBEXPOSURE_MS = 10000

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.tracking_on = False
        self.last_view = None
        self.notifications = []
        self.closing = False

    def event(self, data):
        if type(data) is not dict:
            raise ArmStop('sky_event_mismatch')
        name, state = data.get('Event'), data.get('state')
        if name not in ('View','SecondView','Sleep','ScopeTrack','ContinuousExposure','Exposure'):
            return super().event(data)
        if 'method' in data or 'id' in data or data.get('jsonrpc','2.0')!='2.0':
            raise ArmStop('sky_event_mismatch')
        code = data.get('code',0)
        if type(code) is not int:
            raise ArmStop('sky_event_mismatch')
        row = dict(event=name,code=code,offset=round(self.now()-self.start,3))
        if state in ('on','off','start','working','complete','cancel','fail'):
            row['state']=state
        if name=='ScopeTrack':
            tracking=data.get('tracking')
            if (state,tracking) not in (('on',True),('off',False)) or type(tracking) is not bool:
                raise ArmStop('sky_tracking_event_unknown')
            row['tracking']=tracking
            self.rows.append(row)
            if tracking:
                self.tracking_on=True
                if self.preview_owned and not self.closing:
                    self.progress(dict(phase='sky_tracking_on',mount_mode='altaz',tracking=True))
            if code and (code!=207 or tracking):
                raise ArmStop('sky_tracking_failed')
            return True
        if name in ('View','SecondView'):
            mode=data.get('mode')
            camera=0 if name=='View' else 1
            if (mode not in ('star','none') or data.get('cam_id')!=camera
                    or not (self.preview_owned or state in INACTIVE)):
                raise ArmStop('sky_foreign_view')
            row['mode']=mode
        if name=='Sleep' and (not self.preview_owned or data.get('route')!=['SecondView']
                              or state not in ('start','working','complete','cancel') or 'error' in data):
            raise ArmStop('sky_auxiliary_sleep_mismatch')
        self.rows.append(row)
        if code and not (self.closing and code==514 and name in ('ContinuousExposure','Exposure')):
            raise ArmStop('sky_view_event_failed')
        if self.preview_owned and not self.closing and name in ('View','ContinuousExposure','Exposure'):
            self.notifications.append(row)
            if name=='View' and row.get('mode')=='star' and state=='working':
                self.progress(dict(phase='sky_notified',view=dict(mode='star',camera=0,state=state)))
        return True

    def _read_pose(self):
        device=self.rpc('get_device_state')
        mount=device.get('mount') if isinstance(device,dict) else None
        if type(mount) is dict and mount.get('tracking') is True:
            self.tracking_on=True
            raise ArmStop('sky_tracking_enabled')
        self.state({'result':device},closed=False)
        if mount.get('move_type')!='none':
            raise ArmStop('sky_mount_not_stationary')

    def _view(self, *, idle):
        result=self.rpc('iscope_get_app_state')
        if type(result) is not dict:
            raise ArmStop('sky_app_state_unknown')
        for key in ('SecondView','AutoGoto','ScopeGoto','ViewPlan','Stack','AutoFocus','PlateSolve','DarkLibrary','ObjectTrack'):
            task=result.get(key)
            if (key=='SecondView' and not idle and type(task) is dict
                    and task.get('mode')=='star' and task.get('cam_id')==1
                    and task.get('state') in ('start','working')
                    and task.get('stage') in ('Sleep',None,'') and 'error' not in task):
                continue
            if task is not None and (type(task) is not dict or task.get('state') not in INACTIVE):
                raise ArmStop('sky_competing_or_unexpected_activity')
        view=result.get('View')
        if view is None:
            if idle:return None
            raise ArmStop('sky_view_missing')
        if type(view) is not dict:
            raise ArmStop('sky_view_unknown')
        if idle and view.get('state') in INACTIVE and view.get('mode') in ('none',None):
            return None
        if idle or view.get('mode')!='star' or view.get('cam_id')!=0:
            raise ArmStop('sky_view_identity_mismatch')
        state,stage=view.get('state'),view.get('stage')
        if state not in ('start','working','fail','cancel') or stage not in (None,'','ContinuousExposure'):
            raise ArmStop('sky_unexpected_view_stage')
        activity=view.get('ContinuousExposure')
        if type(activity) is dict and activity.get('state') in ('start','working'):
            stage='ContinuousExposure'
        self.last_view=dict(mode='star',camera=0,state=state,stage=stage or None)
        if state in ('fail','cancel'):
            raise ArmStop('sky_view_ended')
        return self.last_view

    def _idle(self):
        self._read_pose()
        self._view(idle=True)
        camera=self.rpc('get_camera_state')
        if type(camera) is not dict or camera.get('state')!='idle':
            raise ArmStop('sky_camera_not_idle')
        return self._settled_position()

    def _settings(self):
        settings=self.rpc('get_setting')
        exposure=settings.get('exp_ms') if isinstance(settings,dict) else None
        if (type(exposure) is not dict or type(exposure.get('stack_l')) is not int
                or not 0<exposure['stack_l']<=180000
                or type(exposure.get('continuous')) not in (float,int)
                or not 0<exposure['continuous']<=1000 or settings.get('wide_cam') is not False
                or any(type(settings.get(k)) is not bool for k in ('auto_af','stack_after_goto'))):
            raise ArmStop('sky_settings_unverified')
        return dict(exp_ms=dict(exposure),auto_af=settings['auto_af'],stack_after_goto=settings['stack_after_goto'])

    def run_check(self,*,approved=False):
        if self.used or approved is not True:
            raise PermissionError('One explicit Stargazing check required')
        self.used=True
        before=after=original=None
        error=cleanup_error=None
        configured=restored=stopped=stop_proved=False
        changes={}
        try:
            self.state(self.authenticate(),closed=False)
            before=self._idle()
            # Tracking-off is qualified on the same signed transport before
            # a Star view can be opened. There is no tracking-on or GoTo path.
            self._exchange('scope_set_track_state',False,timeout=2)
            self._read_pose()
            if self.tracking_on:
                raise ArmStop('sky_tracking_enabled')
            stop_proved=True
            original=self._settings()
            if self.cancel_requested.is_set():
                raise ArmStop('sky_cancelled_before_start')
            for flag in ('auto_af','stack_after_goto'):
                if original[flag]:
                    changes[flag]=True
                    self._exchange('set_setting',{flag:False})
            if original['exp_ms']['stack_l']!=self.SUBEXPOSURE_MS:
                changes['exp_ms']={'stack_l':original['exp_ms']['stack_l']}
                self._exchange('set_setting',{'exp_ms':{'stack_l':self.SUBEXPOSURE_MS}})
            expected=dict(exp_ms=dict(original['exp_ms'],stack_l=self.SUBEXPOSURE_MS),
                          auto_af=False,stack_after_goto=False)
            if self._settings()!=expected:
                raise ArmStop('sky_exposure_readback_mismatch')
            configured=True
            self._read_pose()
            if self.tracking_on:
                raise ArmStop('sky_tracking_enabled')
            if self.cancel_requested.is_set():
                raise ArmStop('sky_cancelled_before_start')
            self.preview_owned=True
            self.preview_requests=1
            self._exchange('iscope_start_view',{'mode':'star'},timeout=2)
            self.accepted=True
            end=self.now()+8
            while self.now()<end and not self.cancel_requested.is_set():
                if self.tracking_on:
                    raise ArmStop('sky_tracking_enabled')
                self._read_pose()
                view=self._view(idle=False)
                if self.tracking_on:
                    raise ArmStop('sky_tracking_enabled')
                self.progress(dict(phase='sky_view',mount_mode='altaz',tracking=False,
                                   view=view,subexposure_seconds=self.SUBEXPOSURE_MS/1000))
                self.cancel_requested.wait(.6)
        except Exception as fault:
            error=self._reason(fault)
        finally:
            if before is not None:
                try:
                    self.closing=True
                    if self.preview_owned:
                        interrupted=self.pending_rpc
                        try:
                            self.rpc('iscope_stop_view',{'stage':None})
                        finally:
                            # An ambiguous view Stop must still get the
                            # independent, already-verified tracking off.
                            self._exchange('scope_set_track_state',False,self.pending_rpc or interrupted,timeout=2)
                    after=self._idle()
                    if before is None or abs(after[0]-before[0])>.02 or abs((after[1]-before[1]+180)%360-180)>.02:
                        raise ArmStop('sky_mount_position_changed')
                    for key,value in reversed(tuple(changes.items())):
                        self._exchange('set_setting',{key:value})
                    restored=not changes or self._settings()==original
                    stopped=restored and (not self.preview_owned or self.preview_stop_acknowledged)
                except Exception as fault:
                    cleanup_error=self._reason(fault)
            if self.sock is not None:self.sock.close()
        return dict(outcome='CHECKED' if stopped and self.last_view and not error else
                    'STOPPED_WITH_FAULT' if stopped and self.preview_owned else
                    'UNKNOWN' if (changes or self.preview_owned) and not stopped else 'BLOCKED',
                    error=error,cleanup_error=cleanup_error,mount_mode='altaz' if before is not None else None,
                    starts=self.preview_requests,start_acknowledged=self.accepted,
                    stops=self.preview_stop_requests,stop_acknowledged=self.preview_stop_acknowledged,
                    idle_verified=stopped,tracking_off_preflight=stop_proved,tracking_on_seen=self.tracking_on,
                    coordinates_sent=False,stack_started=False,subexposure_seconds=self.SUBEXPOSURE_MS/1000,
                    configuration_verified=configured,settings_restored=restored,
                    settings_before=original,
                    view=self.last_view,notifications=self.notifications[-12:],
                    position_before=before,position_after=after,
                    firmware_code=self.rpc_error_code,timeline=self.rows)


def readiness_report(result, site):
    """Project only verified setup/storage fields. No position or site writes."""
    from datetime import datetime
    from math import isfinite
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    if result.get('outcome') != 'OBSERVED':
        raise RuntimeError('Could not complete the telescope readback. Check the connection and try again.')
    readings = result['readings']

    def read(key):
        return readings.get(key, {}).get('result')

    def number(value, low, high):
        return type(value) in (int, float) and isfinite(value) and low <= value <= high

    before, after = (read(key) or {} for key in ('device_before', 'device_after'))
    mounts = [device.get('mount') or {} for device in (before, after)]
    mode = next((label for eq, label in ((True, 'EQ'), (False, 'Alt/Az'))
                 if all(mount.get('equ_mode') is eq for mount in mounts)), None)
    disk = read('disk') or {}
    total, free = (disk.get(name) for name in ('totalMB', 'freeMB'))
    disk_verified = number(total, 1, 10**9) and number(free, 0, total)
    settings = read('exposure_settings') or {}
    storage = settings.get('storage') or {}
    exposure = (settings.get('exp_ms') or {}).get('stack_l')
    clock_delta = None
    clock = read('clock') or {}
    try:
        zone = ZoneInfo(clock['time_zone'])
        fields = (clock[name] for name in ('year', 'mon', 'day', 'hour', 'min', 'sec'))
        native_time = datetime(*fields, tzinfo=zone)
        host_time = datetime.fromisoformat(readings['clock']['received_utc'])
        clock_delta = round((native_time-host_time).total_seconds(), 1)
    except (TypeError, ValueError, OverflowError, KeyError, ZoneInfoNotFoundError):
        pass
    site_report = 'Choose a saved observing site in Settings'
    native_site = read('site')
    if site:
        site_report = 'Telescope location unavailable'
        if (isinstance(native_site,list) and len(native_site)==2
                and number(native_site[0],-180,180) and number(native_site[1],-90,90)):
            lon_offset = (native_site[0]-site['longitude']+180)%360-180
            site_report = ('Matches the selected site' if abs(lon_offset)<=.01
                           and abs(native_site[1]-site['latitude'])<=.01
                           else 'Telescope location differs from the selected site')
    camera = read('camera') or {}
    albums = read('albums') or {}
    entries = albums.get('entries')
    archive = albums.get('path')
    pages = read('archive_pages')
    storage_status = after.get('storage') or {}
    selected_volume = storage_status.get('cur_storage')
    volumes = storage_status.get('storage_volume')
    matches = [volume for volume in volumes if isinstance(volume,dict) and volume.get('name')==selected_volume
               ] if isinstance(volumes,list) and isinstance(selected_volume,str) else []
    volume_state = matches[0].get('state') if len(matches)==1 else None
    return dict(mount_mode=mode,
                mount_stationary=all(m.get('move_type')=='none' for m in mounts),
                tracking_off=all(m.get('tracking') is False for m in mounts),
                camera_idle=camera.get('state')=='idle',
                subexposure_seconds=exposure/1000 if number(exposure,1,180000) else None,
                save_accepted_frames=storage.get('save_discrete_ok_frame'),
                save_discrete_frames=storage.get('save_discrete_frame'),
                continuous_capture=storage.get('cont_capt'),
                stack_after_goto=settings.get('stack_after_goto'),
                free_mb=free if disk_verified else None, total_mb=total if disk_verified else None,
                album_entries=entries if type(entries) is int and entries>=0 else None,
                archive_path=archive if archive=='MyWorks' else None,
                archive_pages=pages if type(pages) is int and pages>=0 else None,
                volume=selected_volume if selected_volume in ('emmc','udisk','tf') else None,
                volume_state=volume_state if volume_state in ('connected','mounted') else None,
                usb_mode=settings.get('usb_mode'),clock_offset_s=clock_delta,site=site_report)

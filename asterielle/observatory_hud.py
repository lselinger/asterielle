# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compact read-only projection of the shared telescope session."""

from collections import deque
from datetime import datetime, timezone

from .telemetry_catalogue import catalogue


def fresh(value):
    if (value.get('state') in ('available', 'cached')
            and value.get('evidence') == 'device_observed'
            and 0 <= value['age_seconds'] < value['fresh_for_seconds']):
        return value['value']
    return None


class ObservatoryHUD:
    def __init__(self):
        self.history = deque(maxlen=12)
        self.previous = None

    def snapshot(self, service):
        now = datetime.now(timezone.utc)
        key = service._store['selected_id']
        record = service._record(key) if key else {}
        connected, activity, warning, warning_link = 'Disconnected', None, None, None
        battery = arm = mount = tracking = camera = None
        if record.get('source') == 'simulated':
            connected = 'Simulator'
        elif record.get('source') == 'alpaca':
            session = service._session.view(key)
            native = service._native_arm.view(record)
            live = service._scenery_live.hud(key)
            phase = live.get('phase')
            fields = catalogue(service._inspector.view(record), native)['fields']
            battery = live.get('battery')
            if battery is None:
                battery = fresh(fields['battery'])
            slewing = fresh(fields.get('telescope:0/slewing', {}))
            tracking = fresh(fields.get('telescope:0/tracking', {}))
            camera_state = fresh(fields.get('camera:0/camerastate', {}))
            if live.get('pose'):
                pose = live['pose']
                arm = 'Stowed' if pose['close'] else 'Open'
                tracking = pose['tracking']
                mount = 'Moving' if live.get('moving') else pose['mount']
            else:
                if native.get('observed_at') and native.get('native_state'):
                    age = (now - datetime.fromisoformat(native['observed_at'])).total_seconds()
                    if 0 <= age < 30 and not native['unsafe']:
                        pose = native['native_state']
                        arm = 'Stowed' if pose['close'] else 'Open'
                        if tracking is None:
                            tracking = pose['tracking']
                mount = 'Moving' if slewing is True else 'Stationary' if slewing is False else None
            if live.get('moving'):
                mount = 'Moving'
            if phase == 'live':
                connected = 'Connected'
                if live.get('stargazing'):
                    activity = live.get('operation') or 'Astronomical imaging check'
                    if live.get('tracking') is True:
                        tracking = True
                    if live.get('stacking') is True:
                        camera = 'Telephoto stacking'
                elif live.get('fresh'):
                    camera = 'Telephoto Live View' if live['camera'] == 0 else 'Wide Angle Live View'
            elif phase in ('starting', 'reconnecting', 'stopping', 'capturing'):
                connected = 'Connected' if live.get('attached') else 'Preparing'
                activity = {'starting':'Starting Live View', 'reconnecting':'Reconnecting Live View',
                            'stopping':'Stopping Live View', 'capturing':'Capturing photograph'}[phase]
            else:
                connected = {'connected':'Connected', 'partial':'Partial connection', 'connecting':'Connecting',
                             'disconnecting':'Disconnecting', 'stale':'Checking connection',
                             'attention':'Control needs attention'}.get(session.get('control_state',session['state']), 'Disconnected')
                if session['state']=='partial':
                    if fresh(fields.get('telescope:0/connected', {})) is True:
                        connected = 'Mount only'
                    elif fresh(fields.get('camera:0/connected', {})) is True:
                        connected = 'Camera only'
                camera = {0:'Camera idle', 1:'Camera preparing', 2:'Exposing',
                          3:'Reading image', 4:'Transferring image'}.get(camera_state) if type(camera_state) is int else None
            # A signed status confirms device reachability while Alpaca equipment
            # readings refresh. It does not verify either Alpaca control link.
            signed = native.get('status_observation') or {}
            try:
                signed_age=(now-datetime.fromisoformat(signed['observed_at'])).total_seconds()
            except (KeyError, TypeError, ValueError):
                signed_age=None
            if (connected=='Checking connection' and 'telescope:0' in session.get('owned_interfaces',())
                    and not native['unsafe'] and native.get('phase') != 'blocked'
                    and signed_age is not None and 0<=signed_age<25
                    and (signed.get('result') or {}).get('outcome')=='OBSERVED'):
                connected='Telescope responding'
            job = session.get('job') or {}
            job_activity = {
                'session_arm_open':'Opening arm', 'session_arm_close':'Closing arm',
                'session_workbench_photo':'Capturing photograph', 'session_acquire':'Capturing image',
            }.get(job.get('action')) if job.get('state')=='running' else None
            if native['busy'] and native.get('operation') in ('open-altaz','close-altaz'):
                job_activity = 'Opening arm' if native['operation']=='open-altaz' else 'Closing arm'
                arm = mount = None
            if job_activity and activity is None:
                activity = job_activity
            if activity is None and session['state'] in ('connecting','disconnecting') and phase!='live':
                activity = 'Connecting telescope' if session['state']=='connecting' else 'Disconnecting telescope'
            if live.get('operation'):
                activity = live['operation']
            observing = getattr(service, 'immediate_observing', None)
            if (activity is None and observing is not None
                    and getattr(observing.adapter, 'key', None) == key
                    and observing.hardware_reserved.is_set()
                    and observing.state.get('phase') == 'nudging'):
                activity = observing.state.get('status') or 'Preparing to steer'
            if phase == 'reconnecting' or live.get('recovering'):
                activity = 'Reconnecting Live View'
            if phase in ('uncertain', 'action_required'):
                warning_link = 'remote'
                warning = 'Check telescope state in Remote Control before resuming Live View.'
            elif native['unsafe'] and not native['busy']:
                warning_link = 'remote'
                warning = 'Check arm state in Remote Control before operating the telescope.'
            elif session['state'] == 'attention' or session.get('safety_stop'):
                warning_link = 'remote'
                warning = 'Open Remote Control to check the telescope connection.'
            elif camera_state == 5:
                warning_link = 'equipment'
                warning = 'The camera reports an error. Check Equipment before capturing.'
            elif battery is not None and battery <= 15:
                warning = 'Battery low. Connect power before starting a long observation.'
        status = (key, connected, arm, mount, tracking, camera, activity, warning)
        if status != self.previous:
            self.previous = status
            message = ' · '.join(part for part in (connected, arm, activity or camera or mount, warning) if part)
            self.history.appendleft({'at':now.isoformat(), 'message':message, 'warning':warning is not None})
        return dict(connection=connected, battery=battery, arm=arm, mount=mount, tracking=tracking,
                    camera=camera, activity=activity, warning=warning, warning_link=warning_link, history=list(self.history))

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

    def snapshot(self, service, context=None):
        now = datetime.now(timezone.utc)
        if context and context['mode'] == 'simulator':
            simulated = context['simulator_telemetry']
            return dict(connection='Simulator', arm=simulated['arm'], mount=(
                        'Moving' if simulated['encoder']['slewing'] else 'Stationary'),
                        battery=simulated['battery_percent'], tracking=simulated['tracking'],
                        camera='Camera '+simulated['camera_state'].lower(),
                        activity=context['simulator_name']+' · '+context['simulated_site']['name'],
                        history=[], operating_context=context)
        key = service._store['selected_id']
        record = service._record(key) if key else {}
        connected, activity, warning, warning_link = 'Disconnected', None, None, None
        battery = arm = mount = tracking = camera = None
        device_telemetry = {}
        profile_id = None
        if record.get('source') == 'alpaca':
            session = service._session.view(key)
            fields = catalogue(service._inspector.view(record))['fields']
            profile_id = key
            device_telemetry = {name: fields[name] for name in ('camera:0/ccdtemperature', 'dew_heater') if name in fields}
            slewing = fresh(fields.get('telescope:0/slewing', {}))
            tracking = fresh(fields.get('telescope:0/tracking', {}))
            camera_state = fresh(fields.get('camera:0/camerastate', {}))
            connected = {'connected':'Connected', 'partial':'Partial connection', 'connecting':'Connecting',
                         'disconnecting':'Disconnecting', 'stale':'Checking connection',
                         'attention':'Control needs attention'}.get(session.get('control_state',session['state']), 'Disconnected')
            if session['state']=='partial':
                if fresh(fields.get('telescope:0/connected', {})) is True:
                    connected = 'Mount only'
                elif fresh(fields.get('camera:0/connected', {})) is True:
                    connected = 'Camera only'
            camera = {0:'Camera idle', 1:'Camera preparing', 2:'Exposing', 3:'Reading image',
                      4:'Transferring image'}.get(camera_state)
            mount = 'Moving' if slewing is True else 'Stationary' if slewing is False else None
            observe = getattr(service, 'immediate_observing', None)
            if observe and getattr(observe.adapter, 'key', None)==key and observe.hardware_reserved.is_set():
                arm = {'stowed':'Stowed','open':'Open'}.get(observe.state.get('arm'))
                phase = observe.state.get('phase')
                if phase in ('deploying','stowing','stopping_arm','nudging','snapshot','terrestrial_preview'):
                    activity = observe.state.get('status')
                if observe.state.get('preview_stowing') or phase == 'stowing':
                    connected = 'Stowing'
                elif phase in ('terrestrial_preview','nudging') and observe.state.get('camera_preview') and connected != 'Control needs attention':
                    preview = observe.camera_preview()
                    preview_state = preview.get('state') if preview else None
                    connected = {'active':'Live preview','acquiring':'Acquiring preview',
                                 'paused':'Preview paused','stopping':'Stopping preview',
                                 'stalled':'Preview waiting'}.get(preview_state, connected)
            if session['state'] in ('connecting','disconnecting'):
                activity = 'Connecting telescope' if session['state']=='connecting' else 'Disconnecting telescope'
            if service.retired_operation_pending() or session['state']=='attention' or session.get('safety_stop'):
                warning_link = 'remote'
                warning = 'Open Remote Control to check the telescope connection.'
            elif camera_state==5:
                warning_link = 'equipment'
                warning = 'The camera reports an error. Check Equipment before capturing.'
        status = (key, connected, arm, mount, tracking, camera, activity, warning)
        if status != self.previous:
            self.previous = status
            message = ' · '.join(part for part in (connected, arm, activity or camera or mount, warning) if part)
            self.history.appendleft({'at':now.isoformat(), 'message':message, 'warning':warning is not None})
        return dict(connection=connected, battery=battery, device_telemetry=device_telemetry, telemetry_profile_id=profile_id, arm=arm, mount=mount, tracking=tracking,
                    camera=camera, activity=activity, warning=warning, warning_link=warning_link, history=list(self.history), operating_context=context)

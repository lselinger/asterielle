# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only companion projection of the shared telescope session."""
from time import monotonic

from .simulator import snapshot




def observe_status(observe, hud):
    phase = observe['phase']
    target = observe.get('observing_target') or observe.get('target') or {}
    stats = observe.get('stats')
    settings = observe.get('settings') or {}
    mode = observe['source']
    phase_names = dict(ready='idle',acquired='idle',stopped='idle',failed='idle',
                       action_required='unavailable',recovering='reconnecting',
                       disconnecting='stopping',acquiring='preparing',focusing='preparing',aligning='preparing')
    value = dict(hud=hud, phase=phase_names.get(phase,phase), source=mode,
                 session=observe.get('id'), target=target.get('name'),
                 can_stop=phase in ('preparing','acquiring','focusing','imaging'),
                 filter=observe.get('verified_filter'),mount_mode=observe.get('mount_mode'),
                 storage=observe.get('storage'), stop_verified=phase=='stopped',
                 outcome=observe.get('recorded_outcome'))
    if mode == 'alpaca':
        value['heater'] = observe.get('heater')
    if mode=='simulator' and observe.get('plan_visit',{}):
        value['verified_plan_visit'] = observe['plan_visit']['session'] == value['session']
    if phase in ('imaging','stopping','stopped','failed') and stats:
        subexposure = stats.get('cadence_seconds') if mode == 'recorded' else settings.get('seconds')
        goal = settings.get('minutes')
        value['stack'] = dict(stats, seconds=subexposure)
        if goal:
            value['stack'].setdefault('goal_seconds', goal * 60)
    if mode == 'recorded' or mode in ('alpaca','simulator') and observe.get('independent_stack'):
        label = {'recorded':'Recorded Sky','simulator':'Simulator · synthetic exposures','alpaca':'Onboard Alpaca'}[mode]
        value['picture'] = {key: observe.get(key) for key in
                            ('id','source','stack_revision','recorded_outcome','recorded_products','independent_stack','preview_id')}
        if mode != 'alpaca':
            hud.update(connection=label, tracking=None)
        if observe.get('error'):
            hud.update(warning=observe['error'], warning_link='observe')
        if mode == 'recorded':
            hud['battery'] = None
        if phase == 'imaging' and stats:
            if observe.get('stack_revision'):
                value.update(preview=f"/api/observe/v1/preview?session={value['session']}&revision={observe['stack_revision']}",
                             preview_label=label+' · evolving stack')
        elif phase == 'stopped' and 'preview' in observe.get('recorded_products', []):
            value.update(preview=f"/api/observe/v1/recorded/{value['session']}/preview",
                         preview_label=label+' · completed session preview')
        if mode=='alpaca' and observe.get('preview_id') and not value.get('preview'):
            value.update(preview=f"/api/captures/v1/{observe['preview_id']}/preview",preview_label='Onboard Alpaca · preserved camera exposure')
        return value
    if observe.get('mount_mode')=='EQ':
        alignment=observe.get('alignment') or {}
        value['alignment'] = ('Measuring polar alignment' if phase=='aligning' else
                              ('Emulated alignment ready' if alignment.get('source')=='emulated' else 'Polar alignment ready')
                              if alignment.get('ready') else
                              'Alignment needs adjustment' if alignment else 'Polar alignment pending')
    hud['tracking'] = observe.get('tracking') if mode and phase not in ('stopped','disconnected','failed') else None
    if mode=='simulator':
        hud.update(connection='Simulator',battery=(observe.get('operating_context', {}).get('simulator_telemetry') or {}).get('battery_percent'))
    if observe.get('error'):
        hud.update(warning=observe['error'],warning_link='observe')
    if phase=='imaging' and stats:
        session = value['session']
        if mode=='simulator' and observe.get('stack_revision'):
            value.update(preview=f"/api/observe/v1/preview?session={session}&revision={observe['stack_revision']}",
                         preview_label='Simulated stack')
        elif mode=='indoor' and observe.get('preview_id'):
            value.update(preview=f"/api/captures/v1/{observe['preview_id']}/preview",
                         preview_label='Real indoor Telephoto exposure')
        elif mode=='telescope' and observe.get('native_session') and stats.get('accepted'):
            value.update(preview=f"/api/observe/v1/preview?session={session}",
                         preview_label='Latest native stack preview')
    return value


def status(service):
    owner = getattr(service,'immediate_observing',None)
    observe = owner.snapshot() if owner else None
    with service.lock:
        hud = service.hud_snapshot()
        if observe and (observe['source'] or observe.get('id') and observe['phase']=='stopped'):
            return observe_status(observe,hud)
        if hud['connection'] == 'Simulator':
            return dict(hud=hud, phase='idle', source='simulator', storage=observe.get('storage') if observe else None)
        phase = ('disconnected' if hud['connection']=='Disconnected' else
                 'reconnecting' if hud['connection']=='Checking connection' else 'idle')
        return dict(hud=hud, phase=phase, storage=observe.get('storage') if observe else None)


def demo(scenario, tick):
    sample = snapshot(scenario, tick)
    telemetry, session = sample['telemetry'], sample['session']
    fresh = telemetry['freshness'] == 'fresh'
    imaging = session['phase'] == 'imaging' and fresh
    warning = {'low-battery':'Simulator battery is low.', 'stale':'Simulator telemetry is temporarily unavailable.',
               'unsupported-camera':'The simulated camera does not provide a stack preview.'}.get(scenario)
    hud = dict(connection='Simulator' if sample['connection'] == 'connected' else 'Disconnected',
               battery=telemetry['battery_percent'] if fresh else None,
               tracking=telemetry['tracking'] if fresh else None, warning=warning,
               history=[dict(event, warning=False) for event in sample['events']])
    if warning:
        hud['history'].insert(0, dict(at=sample['clock'], message=warning, warning=True))
    if imaging:
        accepted = session['frames']
        return dict(hud=hud, source='simulated', phase='imaging', session='demo',
                    can_stop=True, target=session['target'], mount_mode='Alt/Az', filter='IR/CUT',
                    storage_gb=telemetry['storage_free_gb'], preview=sample['preview']['url'],
                    stack=dict(seconds=session['exposure_seconds'], accepted=accepted, rejected=5,
                               integration_seconds=accepted*session['exposure_seconds'],
                               goal_seconds=session['planned_seconds'], elapsed_seconds=session['elapsed_seconds']+50))
    return dict(hud=hud, source='simulated', phase={'stale':'reconnecting','disconnected':'disconnected',
                     'unsupported-camera':'unavailable'}.get(scenario,'idle'))


def stop(service, session):
    owner = getattr(service,'immediate_observing',None)
    observe = owner.snapshot() if owner else None
    if observe and observe['source']:
        owner.stop_current(session)
        return
    raise PermissionError('That astronomical imaging session is no longer active')

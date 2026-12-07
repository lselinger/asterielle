# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only companion projection of the shared telescope session."""
from time import monotonic

from .native_filter import FILTERS
from .simulator import snapshot


STACK_STAGES = ('single', 'stack', 'observe')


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
                 storage_mib=observe.get('storage_free_mib'), stop_verified=phase=='stopped')
    if mode == 'recorded' or mode in ('alpaca','simulator') and observe.get('independent_stack'):
        label = {'recorded':'Recorded Sky','simulator':'Simulator · archived camera exposures','alpaca':'Onboard Alpaca'}[mode]
        value['picture'] = {key: observe.get(key) for key in
                            ('id','source','stack_revision','recorded_outcome','recorded_products','independent_stack','preview_id')}
        if mode != 'alpaca':
            hud.update(connection=label, tracking=None)
        if observe.get('error'):
            hud.update(warning=observe['error'], warning_link='observe')
        if mode == 'recorded':
            hud['battery'] = None
        if phase == 'imaging' and stats:
            value['stack'] = dict(stats, seconds=stats.get('cadence_seconds') if mode=='recorded' else settings.get('seconds'))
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
        hud.update(connection='Simulator',battery=None)
    if observe.get('error'):
        hud.update(warning=observe['error'],warning_link='observe')
    if phase=='imaging' and stats:
        value['stack'] = dict(stats,seconds=settings.get('seconds'),
                              goal_seconds=settings['minutes']*60 if settings.get('minutes') else None)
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
        live = service._scenery_live
        state = live.state
        key = service._store.get('selected_id')
        active = (key is not None and state.get('profile_id') == key and state.get('sky_stage') in STACK_STAGES
                  and state['phase'] in ('starting', 'live', 'stopping', 'uncertain'))
        phase = ('disconnected' if hud['connection'] == 'Disconnected' else
                 'reconnecting' if hud['connection'] == 'Checking connection' else 'idle')
        result = dict(hud=hud, phase=phase)
        if not active:
            if (key is not None and state.get('profile_id') == key
                    and state.get('sky_stage') in STACK_STAGES and state['phase'] == 'stopped'):
                result['session'] = state['session']
                result['stop_verified'] = (state.get('sky_result') or {}).get('tracking_retained') is True
            return result
        age = monotonic() - state.get('sky_read_at', -100)
        sky = state.get('sky') or {}
        fresh = 0 <= age < 4 and sky.get('phase') == 'sky_stacking'
        result['phase'] = {'starting':'preparing', 'live':'imaging' if fresh else 'reconnecting',
                           'stopping':'stopping', 'uncertain':'unavailable'}[state['phase']]
        result['session'] = state['session']
        result['can_stop'] = state['phase'] in ('starting', 'live')
        result['target'] = state.get('sky_target')
        if fresh and state['phase'] == 'live':
            counts = sky.get('stats') or {}
            result['stack'] = {key:sky.get(key) for key in
                               ('seconds', 'integration_seconds', 'goal_seconds', 'elapsed_seconds')}
            result['stack'].update({name:counts.get(name) for name in ('accepted', 'rejected')})
            result['mount_mode'] = 'Alt/Az'  # Continuous worker samples verify this mode.
            wheel = service._native_filter.view(service._record(key))
            if wheel.get('fresh') and wheel.get('wheel_idle'):
                result['filter'] = FILTERS.get(wheel.get('position'))
        storage = getattr(live, 'sky_storage_observation', None)
        if storage and storage[0] == key and 0 <= monotonic() - storage[1] < 90:
            result['storage_mib'] = storage[2]
        if state['phase'] == 'uncertain':
            result['hud']['warning'] = 'Imaging shutdown is unverified. Check Astronomical Imaging before resuming.'
            result['hud']['warning_link'] = 'stargazing'
        return result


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
    with service.lock:
        state = service._scenery_live.state
        if (type(session) is not str or state.get('session') != session or
                state.get('sky_stage') not in STACK_STAGES or state['phase'] not in ('starting', 'live', 'stopping')):
            raise PermissionError('That astronomical imaging session is no longer active')
        if state['phase'] != 'stopping':
            service._scenery_live.action({'action':'stop', 'session':session})

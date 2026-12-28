# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Readiness facts from existing evidence only; never performs hardware I/O."""
def readiness(session):
    owned=set(session['owned_interfaces']);groups=session['telemetry']['groups'] if session['telemetry'] else []
    def interface(kind):
        group=next((g for g in groups if g['device_type']==kind and g['number']==0),None)
        props=group['properties'] if group else {}
        def fresh(name):
            p=props.get(name,{})
            return p.get('state')=='available' and p.get('age_seconds') is not None and p['age_seconds']<30
        connected=f'{kind}:0' in owned
        observed=(connected or session.get('observation_session',False)) and fresh('connected') and props['connected']['value'] is True
        responding=observed and not group.get('telemetry_interrupted') and (fresh('camerastate') and props['camerastate']['value']==0 if kind=='camera' else fresh('slewing') and props['slewing']['value'] is False)
        closed=fresh('connected') and props['connected']['value'] is False
        status='responding' if responding else 'connection_required' if closed else 'connected_readings_unavailable' if observed or connected else 'stale' if props.get('connected',{}).get('state')=='stale' else 'unavailable' if props.get('connected',{}).get('network_attempted') else 'not_checked'
        return dict(owned=connected,connection_verified=observed,responding=bool(responding),device_connected=False if closed else True if observed else None,
                    age_seconds=max((props[n].get('age_seconds') or 0 for n in ('connected','camerastate' if kind=='camera' else 'slewing') if n in props),default=None),
                    status=status,
                    observed_at=props.get('connected',{}).get('last_success',{}).get('received_at') if props.get('connected',{}).get('last_success') else None)
    mount,camera=interface('telescope'),interface('camera')
    ready=mount['responding'] and camera['responding'] and not session['safety_stop']
    control_ready=ready and mount['owned'] and camera['owned'] and not session.get('control_blocked', False)
    partial_readings=any(p.get('outcome') in ('timeout','invalid_value','invalid_response','transport_error','alpaca_error')
                         for g in groups if (g['device_type'],g['number']) in (('telescope',0),('camera',0)) for p in g['properties'].values())
    return dict(mount=mount,camera=camera,ready_for_sky=ready,ready_for_control=control_ready,imaging_ready=False,
                physical_preparation='unverified',alignment='unverified',partial_readings=partial_readings,
                telemetry_health='needs_attention' if session['error'] else 'updating' if session['polling']=='watching' else 'paused',
                message='Your sky is ready.' if ready else 'Your camera is responding, but the mount needs attention.' if camera['responding'] and not mount['responding'] else 'Your telescope is connected. Some equipment readings need attention.' if owned else 'Connect your telescope to begin.')

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Finite virtual mount steps, hosted by ImagingWorkspace. No transport or device I/O."""
from copy import deepcopy
from uuid import uuid4

DIRECTIONS={'N':(1,0),'NE':(1,1),'E':(0,1),'SE':(-1,1),
            'S':(-1,0),'SW':(-1,-1),'W':(0,-1),'NW':(1,-1)}
STEPS={'slow':0.1,'medium':0.5,'fast':1.5}
SCENARIOS=('ready','disconnected','stale','unknown_owner','external_busy')

class SyntheticRemote:
    """Revision + process-instance correlation; never replay an ambiguous step."""
    def __init__(self):
        self.id=uuid4().hex;self.revision=0
        self.state=dict(connected=True,owned=True,fresh=True,external_busy=False,
                       parked=True,arm='stowed',altitude=None,azimuth=None,
                       tracking=False,slewing=False,scenario='ready',last_action=None)

    def blockers(self,conflicts):
        s=self.state;reasons=list(conflicts)
        if not s['connected']:reasons.append('Simulator is disconnected.')
        if not s['owned']:reasons.append('Simulator ownership is unknown.')
        if not s['fresh']:reasons.append('Simulator state is stale.')
        if s['external_busy']:reasons.append('Synthetic external controller is active.')
        return reasons

    def snapshot(self,conflicts=()):
        return dict(source='synthetic_fixture',hardware_execution_enabled=False,
                    control_id=self.id,revision=self.revision,**deepcopy(self.state),
                    blockers=self.blockers(conflicts),steps_degrees=dict(STEPS),
                    note='Finite virtual Alt/Az steps. No hardware axis or AbortSlew mapping.')

    def action(self,value,conflicts=()):
        base={'action','source','control_id','revision','command'}
        command=value.get('command')
        extras={'nudge':{'direction','speed'},'tracking':{'enabled'},'scenario':{'scenario'},
                'deploy':set(),'park':set(),'stop':set()}
        if (command not in extras or set(value)!=base|extras[command]
                or value['source']!='synthetic_fixture'):
            raise ValueError('Exact simulation-only remote command required')
        if (value['control_id']!=self.id or type(value['revision']) is not int
                or value['revision']!=self.revision):
            raise RuntimeError('Simulator state changed; read it again. No command replayed.')
        s=self.state
        # Stop only halts this virtual mount; never changes another job or owner.
        if command=='stop':s.update(slewing=False,tracking=False,last_action='Stopped simulator')
        elif command=='scenario':
            if conflicts:raise RuntimeError('Finish conflicting local work before changing simulation scenario.')
            scenario=value['scenario']
            if scenario not in SCENARIOS:raise ValueError('Choose a known synthetic scenario')
            s.update(connected=scenario!='disconnected',owned=scenario!='unknown_owner',
                     fresh=scenario!='stale',external_busy=scenario=='external_busy',scenario=scenario,
                     last_action='Synthetic scenario: '+scenario)
        else:
            reasons=self.blockers(conflicts)
            if reasons:raise RuntimeError(' '.join(reasons))
            if command=='deploy':
                if not s['parked']:raise ValueError('Simulator is already deployed')
                s.update(parked=False,arm='deployed',altitude=45.0,azimuth=180.0,last_action='Deployed simulator')
            elif command=='park':
                if s['tracking'] or s['slewing']:raise RuntimeError('Stop simulator movement and tracking before stowing.')
                s.update(parked=True,arm='stowed',altitude=None,azimuth=None,last_action='Stowed simulator')
            else:
                if s['parked']:raise RuntimeError('Deploy the simulator before moving or tracking.')
                if command=='tracking':
                    if type(value['enabled']) is not bool:raise ValueError('Explicit tracking choice required')
                    s.update(tracking=value['enabled'],last_action='Simulated tracking '+('on' if value['enabled'] else 'off'))
                else:
                    if s['tracking'] or s['slewing']:raise RuntimeError('Stop simulator before manual nudging.')
                    if value['direction'] not in DIRECTIONS or value['speed'] not in STEPS:raise ValueError('Choose a direction and virtual step speed')
                    dy,dx=DIRECTIONS[value['direction']];step=STEPS[value['speed']]
                    altitude=round(s['altitude']+dy*step,6)
                    if not 0<=altitude<=85:raise RuntimeError('Step exceeds the virtual 0–85° altitude boundary.')
                    s.update(altitude=altitude,azimuth=round((s['azimuth']+dx*step)%360,6),
                             last_action=f"Nudged {value['direction']} by {step}° per selected virtual axis")
        self.revision+=1
        return self.snapshot(conflicts)

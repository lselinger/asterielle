# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed synthetic observing transitions. No device adapter, endpoint or I/O.

This rehearses an intended workflow; no transition qualifies a physical capability.
The real mount still requires separate qualification of deployment/GoTo/tracking.
"""
from copy import deepcopy
import re
from .pointing_parameters import validate_coordinates,review


class WorkflowUnknown(RuntimeError):pass


class SyntheticObservingWorkflow:
    fixture_only=True
    def __init__(self,target,*,uncertain_after=None):
        if type(target) is not dict or target.get('frame')!='J2000':raise ValueError('Synthetic workflow requires a catalogue J2000 target')
        coordinates=validate_coordinates(dict(ra_hours=target.get('ra_hours'),dec_degrees=target.get('dec_degrees'),frame=2))
        if uncertain_after not in (None,'deploy','goto','track','stow'):raise ValueError('Unknown fixture fault')
        self.target=deepcopy(target);self.coordinates=coordinates;self.fault=uncertain_after
        self.state=dict(source='synthetic_fixture',hardware_execution_enabled=False,stage='parked',arm='stowed',
            logical_parked=True,slewing=False,tracking=False,pointing=None,unknown=False,frames_saved=0,
            automatic_cleanup=False,events=[],qualification='simulation_only_not_physical_evidence')

    def snapshot(self):return deepcopy(self.state)

    def _event(self,stage,**changes):
        if len(self.state['events'])>=64:raise RuntimeError('Synthetic transition history limit')
        self.state.update(stage=stage,**changes)
        self.state['events'].append(dict(index=len(self.state['events'])+1,stage=stage,source='synthetic_fixture',
            arm=self.state['arm'],tracking=self.state['tracking'],slewing=self.state['slewing'],
            frames_saved=self.state['frames_saved']))

    def _known(self):
        if self.state['unknown']:raise WorkflowUnknown('Synthetic transition outcome remains unknown')

    def _fault(self,operation):
        if self.fault!=operation:return
        changes={'deploy':dict(arm=None,logical_parked=None),
                 'goto':dict(slewing=None,pointing=None),
                 'track':dict(tracking=None),
                 'stow':dict(arm=None,logical_parked=None)}[operation]
        self._event('unknown',unknown=True,reason='simulated_lost_'+operation+'_response',**changes)
        raise WorkflowUnknown('Simulated lost '+operation+' response; no retry or inverse cleanup')

    def _pointing_review(self):
        # Reuse the real pure review's state/frame gates. This virtual driver is
        # explicitly J2000 and never supplies hardware execution authority.
        values=dict(connected=True,canslewasync=True,cansettracking=True,
            atpark=self.state['logical_parked'],slewing=self.state['slewing'],tracking=self.state['tracking'],equatorialsystem=2)
        capabilities=dict(devices=[dict(device_type='telescope',number=0,connected=True,owned=False,
            driver_version='0.1',connection_generation='synthetic-observing-v1',
            properties={k:dict(state='supported' if v is not None else 'unavailable',value=v,provenance='simulated') for k,v in values.items()})])
        result=review(self.coordinates,capabilities)
        if not result['valid'] or result['execution_enabled']:raise RuntimeError('Synthetic pointing preconditions rejected')
        self.state['pointing_review']=result
        self._event('pointing_validated')

    def prepare(self):
        self._known()
        if self.state['stage']!='parked':raise RuntimeError('Synthetic workflow is single-use')
        self._event('target_validated')
        self._event('deploying');self._fault('deploy')
        self._event('deployed',arm='deployed',logical_parked=False)
        self._fault('track');self._event('tracking_enabled',tracking=True)
        self._pointing_review()
        self._event('slewing',slewing=True);self._fault('goto')
        self._event('on_target',slewing=False,pointing=deepcopy(self.coordinates))
        self._event('tracking',tracking=True)

    def begin_frame(self):
        self._known()
        if self.state['arm']!='deployed' or self.state['tracking'] is not True or self.state['slewing'] is not False or self.state['pointing']!=self.coordinates:
            raise RuntimeError('Synthetic mount is not ready for an exposure')
        self._event('capturing')

    def frame_saved(self,identifier):
        self._known()
        if self.state['stage']!='capturing' or type(identifier) is not str or not re.fullmatch('[0-9a-f]{32}',identifier):raise ValueError('Correlated saved frame required')
        self._event('saved',frames_saved=self.state['frames_saved']+1,last_capture_id=identifier)

    def stop(self,reason):
        if not self.state['unknown']:self._event('stopped',reason=reason)
        # No tracking change, deployment retry or stow follows stop/failure.

    def stow(self):
        self._known()
        if self.state['slewing'] is not False:raise RuntimeError('Synthetic mount activity is uncertain')
        if self.state['arm']=='stowed':return
        self._event('tracking_off',tracking=False)
        self._event('stowing');self._fault('stow')
        self._event('stowed',arm='stowed',logical_parked=True,pointing=None)

    def finish(self):
        self._known()
        if self.state['frames_saved']<1:raise RuntimeError('No original frame was saved')
        self.stow();self._event('complete')

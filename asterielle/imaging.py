# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local imaging plans and an explicit synthetic session. No hardware transport.

Hardware still uses Acquisition's separately armed single-exposure pipeline.
The simulator shares its pixel preservation/display/export functions, never its
command dispatch or ownership. Sessions are transient; completed files persist.
"""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
from threading import Condition, Thread
import struct
from uuid import UUID, uuid4

from .acquisition_parameters import validate, FIELDS, exposure_presets, finite_number
from .acquisition import preserve, save_display, statistics
from .preview import Pixels, display_png
from . import catalogue
from .observing_workflow import SyntheticObservingWorkflow,WorkflowUnknown
from .remote_control import SyntheticRemote
from .pointing_parameters import validate_coordinates

PLAN_FIELDS={'camera','duration_seconds','gain','count','mode','target_id'}
ACTIVE={'running','pause_pending','paused','stopping'}


class SyntheticOnlyError(PermissionError):pass


def synthetic_capabilities(*,observing_rehearsal=False):
    devices=[]
    for number,(width,height) in enumerate(((128,96),(160,90))):
        values=dict(connected=True,camerastate=0,exposuremin=.01,exposuremax=60 if observing_rehearsal else 30,
            exposureresolution=.01,binx=1,biny=1,maxbinx=1,maxbiny=1,
            canasymmetricbin=False,startx=0,starty=0,numx=width,numy=height,
            cameraxsize=width,cameraysize=height,gain=0,gainmin=0,gainmax=100,
            gains=[],offset=0,offsetmin=0,offsetmax=0,offsets=[],
            readoutmode=0,readoutmodes=['Synthetic monochrome'],imageready=False)
        props={key:dict(state='supported',value=value,provenance='simulated',received_at=None)
               for key,value in values.items()}
        devices.append(dict(device_type='camera',number=number,role='telephoto' if number==0 else 'wide_angle',
            connected=True,connection_state='connected',owned=True,driver_version='0.1',
            connection_generation='synthetic-imaging-v1',properties=props,
            exposure_presets_seconds=exposure_presets(props)))
    return dict(schema_version=1,devices=devices,source='synthetic_fixture')


def review(plan,capabilities,*,max_frames=20,directory=None,observing_rehearsal=False):
    if type(plan) is not dict or set(plan) not in (PLAN_FIELDS,PLAN_FIELDS|{'requested_duration_seconds'}):raise ValueError('Exact imaging plan fields required')
    if type(plan['camera']) is not int or plan['camera'] not in (0,1):raise ValueError('Choose Camera 0 or 1')
    if type(plan['count']) is not int or not 1<=plan['count']<=max_frames:raise ValueError(f'Choose 1–{max_frames} separate exposures')
    if plan['mode'] not in ('deep_sky','terrestrial'):raise ValueError('Choose Deep Sky or Terrestrial / Wildlife')
    if 'requested_duration_seconds' in plan:
        requested=plan['requested_duration_seconds'];exposure=plan['duration_seconds']
        if (plan['mode']!='deep_sky' or not finite_number(requested) or not 0<requested<=86400
                or not finite_number(exposure) or exposure<=0):
            raise ValueError('Requested duration must match the whole-exposure estimate; no overhead is assumed')
        budget,frame=Decimal(str(requested)),Decimal(str(exposure))
        if not frame*plan['count']<=budget<frame*(plan['count']+1):
            raise ValueError('Requested duration must match the whole-exposure estimate; no overhead is assumed')
    target=None
    if plan['mode']=='terrestrial':
        if plan['target_id'] is not None:raise ValueError('Terrestrial plans do not use celestial targets')
    else:
        if type(plan['target_id']) is not str or not 0<len(plan['target_id'])<=100:raise ValueError('Choose a catalogue target')
        from .personal_targets import LocalLibrary
        targets=(catalogue.lookup([plan['target_id']]) if directory is None else LocalLibrary(directory).lookup([plan['target_id']]))
        if not targets:raise ValueError('Unknown catalogue target')
        item=targets[0]
        if item.get('frame')!='J2000':raise ValueError('Catalogue coordinates require explicit J2000')
        validate_coordinates(dict(ra_hours=item.get('ra_hours'),dec_degrees=item.get('dec_degrees'),frame=2))
        target={k:item[k] for k in ('id','name','frame','ra_hours','dec_degrees')}
    device=next((d for d in capabilities['devices'] if (d['device_type'],d['number'])==('camera',plan['camera'])),None)
    selection={field:None for field in FIELDS}
    selection.update(camera=plan['camera'],duration_seconds=plan['duration_seconds'],gain=plan['gain'])
    if device:
        for field,member in (('bin_x','binx'),('bin_y','biny'),('start_x','startx'),('start_y','starty'),('num_x','numx'),('num_y','numy')):
            prop=device['properties'].get(member,{})
            selection[field]=prop.get('value') if prop.get('state')=='supported' else None
    synthetic=observing_rehearsal and plan['mode']=='deep_sky' and capabilities.get('source')=='synthetic_fixture'
    checked=validate(selection,capabilities,simulation=synthetic)
    return dict(schema_version=1,valid=checked['valid'],errors=checked['errors'],execution_enabled=False,
        selected=deepcopy(plan),target=target,kind='single' if plan['count']==1 else 'repeated',
        total_exposure_seconds=float(Decimal(str(plan['duration_seconds']))*plan['count']) if type(plan['duration_seconds']) in (int,float) and 0<plan['duration_seconds']<=(60 if synthetic else 30) else None,
        camera_review=checked,stacking=False,
        note='Separate original exposures; no stacking. No hardware command is sent. '+
             ('Catalogue J2000 is retained without conversion or GoTo. Pointing and tracking need separate qualification.' if target else
              'No astronomical tracking requirement. Live preview, focus and framing commands remain unqualified.'))


class ImagingWorkspace:
    """A bounded, shared, transient simulator; never acquires a telescope lease."""
    def __init__(self,directory,*,pace=None,workflow_factory=SyntheticObservingWorkflow,conflicts=lambda:()):
        self.remote=SyntheticRemote();self.conflicts=conflicts
        self.directory=directory;self.condition=Condition();self.thread=None;self.closed=False
        self.pace=pace or (lambda duration:min(1,max(.15,duration/10)))
        self.session=None;self.starts={}
        self.workflow=None;self.workflow_factory=workflow_factory

    def snapshot(self):
        with self.condition:
            return dict(schema_version=1,hardware_execution_enabled=False,
                capabilities=synthetic_capabilities(),session=deepcopy(self.session),
                remote=self.remote.snapshot(self._remote_conflicts()))

    def _remote_conflicts(self):
        reasons=list(self.conflicts())
        if self.session and self.session['state'] in ACTIVE:reasons.append('An imaging rehearsal is active or paused.')
        if self.session and self.session['state']=='unknown':reasons.append('An imaging outcome is unknown.')
        return reasons

    def action(self,value,*,observing_rehearsal=False):
        if type(value) is not dict:raise ValueError('Imaging action object required')
        action=value.get('action')
        if action=='remote_simulation':
            if value.get('source')!='synthetic_fixture':raise SyntheticOnlyError('Live remote control is not qualified')
            with self.condition:
                if self.closed:raise RuntimeError('Imaging workspace stopped')
                self.remote.action(value,self._remote_conflicts())
                return self.snapshot()
        if action=='review':
            if set(value)!={'action','plan'}:raise ValueError('Exact review fields required')
            return dict(self.snapshot(),review=review(value['plan'],synthetic_capabilities(),max_frames=8640,directory=self.directory),source='synthetic_fixture')
        if action=='start_simulation':
            fields={'action','plan','request_id','confirmed_simulation'}
            if set(value) not in (fields,fields|{'workflow'}) or value['confirmed_simulation'] is not True:
                raise ValueError('Explicit simulation confirmation required')
            kind=value.get('workflow','camera_only')
            if kind not in ('camera_only','deep_sky'):raise ValueError('Choose a supported synthetic workflow')
            try:
                if type(value['request_id']) is not str or str(UUID(value['request_id']))!=value['request_id']:raise ValueError()
            except (ValueError,AttributeError):raise ValueError('Canonical simulation request ID required') from None
            checked=review(value['plan'],synthetic_capabilities(observing_rehearsal=observing_rehearsal),
                           directory=self.directory,observing_rehearsal=observing_rehearsal)
            if not checked['valid']:raise ValueError('Simulation settings rejected: '+'; '.join(checked['errors']))
            if kind=='deep_sky' and value['plan']['mode']!='deep_sky':raise ValueError('An observing rehearsal requires a Deep Sky target')
            identity=dict(plan=value['plan'],workflow=kind)
            with self.condition:
                if self.closed:raise RuntimeError('Imaging workspace stopped')
                if self.remote.state['tracking'] or self.remote.state['slewing']:raise RuntimeError('Stop the manual simulator before starting an imaging rehearsal')
                prior=self.starts.get(value['request_id'])
                if prior is not None:
                    if prior!=identity:raise ValueError('Request ID was already used for a different plan or workflow')
                    return self.snapshot()
                if self.thread and self.thread.is_alive():raise RuntimeError('An imaging simulation is already active or finishing')
                if len(self.starts)>=128:raise RuntimeError('Simulation start limit reached; restart normally before more sessions')
                workflow=None
                if kind=='deep_sky':
                    if getattr(self.workflow_factory,'fixture_only',None) is not True:raise SyntheticOnlyError('Only a fixed synthetic workflow is permitted')
                    workflow=self.workflow_factory(checked['target'])
                    if workflow.fixture_only is not True:raise SyntheticOnlyError('Synthetic workflow provenance required')
                self.workflow=workflow
                self.starts[value['request_id']]=deepcopy(identity)
                self.session=dict(id=uuid4().hex,source='synthetic_fixture',state='running',phase='preparing',
                    plan=deepcopy(value['plan']),target=checked['target'],completed=0,captures=[],error=None,
                    started_at=datetime.now(timezone.utc).isoformat(),ended_at=None,
                    timing='Accelerated simulation; not measured camera exposure time',stacking=False,
                    workflow=workflow.snapshot() if workflow else None)
                self.thread=Thread(target=self._run,daemon=True,name='synthetic-imaging');self.thread.start()
                return self.snapshot()
        if action not in ('pause','resume','stop','stow_simulator') or set(value)!={'action','session_id'}:raise ValueError('Unsupported imaging action or fields')
        with self.condition:
            if not self.session or value['session_id']!=self.session['id']:raise ValueError('Imaging session changed; reload its state')
            if action=='stow_simulator':
                if self.thread and self.thread.is_alive():raise RuntimeError('Stop or finish the simulation before explicit stowing')
                if not self.workflow:raise ValueError('No synthetic mount exists in this session')
                self.workflow.stow();self.session['workflow']=self.workflow.snapshot()
                return self.snapshot()
            state=self.session['state']
            if state not in ACTIVE:return self.snapshot()
            if action=='pause' and state=='running':self.session['state']='pause_pending'
            elif action=='resume' and state in ('paused','pause_pending'):self.session['state']='running'
            elif action=='stop':self.session['state']='stopping'
            self.condition.notify_all()
            return self.snapshot()

    def _run(self):
        try:
            if self.workflow:
                with self.condition:
                    if not self.closed and self.session['state']!='stopping':self.workflow.prepare()
                    self.session['workflow']=self.workflow.snapshot()
            while True:
                with self.condition:
                    s=self.session;plan=s['plan']
                    if self.closed or s['state']=='stopping':
                        if self.workflow:self.workflow.stop('operator_or_backend_stop')
                        s['state']='stopped';break
                    if s['completed']>=plan['count']:
                        if self.workflow:self.workflow.finish()
                        s['state']='complete';break
                    if s['state']=='pause_pending':s['state']='paused';s['phase']='between_exposures'
                    if s['state']=='paused':self.condition.wait_for(lambda:self.closed or s['state']!='paused');continue
                    s['phase']='simulating_exposure';index=s['completed']+1
                    if self.workflow:self.workflow.begin_frame();s['workflow']=self.workflow.snapshot()
                    # Pause completes this frame; stop interrupts this simulated wait.
                    self.condition.wait_for(lambda:self.closed or s['state']=='stopping',timeout=self.pace(plan['duration_seconds']))
                    if self.closed or s['state']=='stopping':
                        if self.workflow:self.workflow.stop('operator_or_backend_stop')
                        s['state']='stopped';break
                    s['phase']='saving'
                width,height=((128,96),(160,90))[plan['camera']]
                # Explicitly synthetic scalar samples. No Bayer pattern or colour claim.
                data=struct.pack('<'+str(width*height)+'H',*((x*257+y*131+index*997+plan['camera']*8192)%65536 for x in range(width) for y in range(height)))
                image=Pixels(width,height,memoryview(data),struct.Struct('<H'));identifier=uuid4().hex
                stamp=datetime.now(timezone.utc).isoformat()
                meta=dict(source='synthetic_fixture',requested_exposure_seconds=plan['duration_seconds'],gain=plan['gain'],
                    received_at=stamp,imaging_mode=plan['mode'],sequence_id=s['id'],sequence_index=index,sequence_count=plan['count'])
                if s['target']:meta['target']=deepcopy(s['target'])
                preserve(self.directory,image,identifier,capture_metadata=meta,camera=plan['camera'])
                # Preservation commits a frame; stopping never deletes that original.
                summary=dict(id=identifier,camera=plan['camera'],index=index,width=width,height=height,
                    statistics=statistics(image,lambda:None),original_preserved=True,preview_warning=None)
                try:save_display(self.directory,identifier,display_png(image,lambda:None))
                except OSError:summary['preview_warning']='Original saved. Preview can be regenerated from Saved captures.'
                with self.condition:
                    s['captures'].append(summary);s['completed']+=1
                    if self.workflow:self.workflow.frame_saved(identifier);s['workflow']=self.workflow.snapshot()
                    self.condition.notify_all()
        except WorkflowUnknown as error:
            with self.condition:self.session.update(state='unknown',error=str(error))
        except Exception:
            with self.condition:
                if self.workflow:self.workflow.stop('local_failure')
                self.session.update(state='error',error='Local simulation or storage failed. Completed captures are preserved; no retry was attempted.')
        finally:
            with self.condition:
                if self.workflow:self.session['workflow']=self.workflow.snapshot()
                self.session.update(phase='idle',ended_at=datetime.now(timezone.utc).isoformat());self.condition.notify_all()

    def shutdown(self):
        with self.condition:self.closed=True;self.condition.notify_all()
        if self.thread:self.thread.join(5)

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local remembered inventory, bounded Alpaca management setup and fixture sessions.

Hardware control/proprietary authentication remain disabled. No automatic networking.
"""
from copy import deepcopy
from dataclasses import asdict
import ipaddress
import json
import os
from pathlib import Path
import stat
import tempfile
from threading import RLock, Event
import time
import uuid
from .application_connection import FixtureApplicationConnection, ConnectionState as State
from .device_registry import Device, Provenance, Capability, _unique
from .protocol_profiles import ProfileID
from .telescope_models import MODELS, models
from .telescope_fixtures import FixtureTransport, FixtureSigner, OUTCOMES

SIMULATED={f'fixture:telescope-{key}':key for key in MODELS}
FREE=(State.DISCONNECTED,State.FAILED)


def numeric_ip(value):
    if type(value) is not str or len(value)>64 or '%' in value:raise ValueError('Numeric unicast IP required')
    try:ip=ipaddress.ip_address(value)
    except ValueError:raise ValueError('Numeric unicast IP required; no lookup performed') from None
    if (ip.is_unspecified or ip.is_multicast or str(ip)=='255.255.255.255'
            or (ip.version==6 and ip.ipv4_mapped is not None)):raise ValueError('Numeric unicast IP required')
    return str(ip)


def name(value):
    if type(value) is not str or not 1<=len(value.strip())<=80 or not value.isprintable():raise ValueError('Name needs 1–80 printable characters')
    return value.strip()


def validate(value):
    if (type(value) is not dict or set(value)!={'schema_version','revision','devices','selected_id'}
            or type(value['schema_version']) is not int or value['schema_version'] not in (1,2)
            or type(value['revision']) is not int or not 0<=value['revision']<2**53
            or type(value['devices']) is not list or len(value['devices'])>32):raise ValueError('Invalid remembered telescope schema; original preserved')
    ids=set()
    for d in value['devices']:
        if type(d) is not dict:raise ValueError('Invalid telescope fields')
        expected={'id','name','source','ip','model_key'}
        if d.get('source')=='alpaca':expected|={'port','alpaca'}
        if set(d)!=expected:raise ValueError('Invalid telescope fields')
        if type(d['id']) is not str or d['id'] in ids:raise ValueError('Invalid telescope identity')
        name(d['name']);ids.add(d['id'])
        if d['source']=='simulated':
            if d['id'] not in SIMULATED or d['model_key']!=SIMULATED[d['id']] or d['ip'] is not None:raise ValueError('Invalid simulated record')
        elif d['source']=='manual_unverified':
            if not d['id'].startswith('device:') or str(uuid.UUID(d['id'][7:]))!=d['id'][7:]:raise ValueError('Invalid manual identity')
            if numeric_ip(d['ip'])!=d['ip']:raise ValueError('Noncanonical IP')
            if d['model_key'] is not None and (type(d['model_key']) is not str or d['model_key'] not in MODELS):raise ValueError('Unknown model selection')
        elif d['source']=='alpaca':
            if value['schema_version']!=2 or not d['id'].startswith('device:') or str(uuid.UUID(d['id'][7:]))!=d['id'][7:]:raise ValueError('Invalid Alpaca identity')
            validate_alpaca(d)
        else:raise ValueError('Discovery source not qualified')
    if value['selected_id'] is not None and (type(value['selected_id']) is not str or value['selected_id'] not in ids):raise ValueError('Unknown selection')
    return value


def validate_alpaca(record):
    from datetime import datetime
    from .alpaca import AlpacaEndpoint, DEVICE_TYPES, sanitized_text
    endpoint=AlpacaEndpoint(record['ip'],record['port'])
    if endpoint.host!=record['ip']:raise ValueError('Noncanonical endpoint')
    profile=record['alpaca']
    fields={'transport','model','interfaces','api_versions','server','last_verified_at',
            'last_attempted_at','verification_status','error','provenance'}
    if type(profile) is not dict or set(profile)!=fields or profile['transport']!='native_alpaca':raise ValueError('Invalid Alpaca profile')
    if profile['model'] not in (None, *(model['name'] for model in MODELS.values())):raise ValueError('Unknown reported model')
    expected=next((key for key,model in MODELS.items() if model['name']==profile['model']),None)
    if record['model_key']!=expected:raise ValueError('Conflicting reported model')
    if profile['provenance'] not in ('native_http_observation','synthetic_fixture'):raise ValueError('Invalid verification provenance')
    if profile['verification_status'] not in ('verified','failed','cancelled'):raise ValueError('Invalid verification status')
    if profile['error'] is not None and (type(profile['error']) is not str or not 1<=len(profile['error'])<=64 or not all(c.islower() or c=='_' for c in profile['error'])):raise ValueError('Invalid fixed error')
    for field in ('last_verified_at','last_attempted_at'):
        if type(profile[field]) is not str or len(profile[field])>64 or datetime.fromisoformat(profile[field]).tzinfo is None:raise ValueError('Invalid verification timestamp')
    if type(profile['api_versions']) is not list or not 1<=len(profile['api_versions'])<=32 or any(type(v) is not int or not 1<=v<=2**32-1 for v in profile['api_versions']):raise ValueError('Invalid API versions')
    interfaces=profile['interfaces'];seen=set()
    if type(interfaces) is not list or len(interfaces)>64:raise ValueError('Invalid interface inventory')
    for item in interfaces:
        if type(item) is not dict or set(item)!={'device_type','number','name'} or type(item.get('device_type')) is not str or item['device_type'] not in DEVICE_TYPES or type(item['number']) is not int or not 0<=item['number']<=2**32-1 or sanitized_text(item['name'])!=item['name']:raise ValueError('Invalid advertised interface')
        pair=(item['device_type'],item['number'])
        if pair in seen:raise ValueError('Duplicate advertised interface')
        seen.add(pair)
    if type(profile['server']) is not dict or set(profile['server'])-{'ServerName','Manufacturer','ManufacturerVersion'}:raise ValueError('Invalid server metadata')
    for text in profile['server'].values():
        if sanitized_text(text)!=text:raise ValueError('Unsanitized metadata')


def alpaca_profile(result):
    return {'transport':'native_alpaca','model':result['model'],'interfaces':deepcopy(result['interfaces']),
            'api_versions':list(result['api_versions']),'server':deepcopy(result['server']),
            'last_verified_at':result['verified_at'],'last_attempted_at':result['attempted_at'],
            'verification_status':'verified','error':None,'provenance':result['source']}


class TelescopeService:
    def __init__(self,directory,*,alpaca_client_factory=None,alpaca_discoverer=None,connection_transport_factory=None, experimental_equipment=False, experimental_motion=False, motion_transport_factory=None, session_scheduler=True, session_poll_limit=None, preview_fixture=None, first_light=(), first_light_qualification=(), first_light_acquisition=False,first_light_acquisition_camera=0,supervised_survey=False,supervised_horizontal_test=False,tracked_first_light=False,supervised_pointing=False,indoor_rehearsal=False,manual_control=False):
        if type(indoor_rehearsal) is not bool or indoor_rehearsal and (not first_light_acquisition or first_light_acquisition_camera!=1 or tracked_first_light or supervised_pointing or supervised_survey):raise ValueError('Indoor rehearsal excludes tracking, pointing and automated survey gates')
        if type(supervised_pointing) is not bool or supervised_pointing and (not experimental_motion or supervised_horizontal_test or supervised_survey or first_light_acquisition and not tracked_first_light):
            raise ValueError('Attended pointing requires motion and excludes indoor survey/acquisition gates')
        if type(manual_control) is not bool or manual_control and (not experimental_motion or supervised_survey or supervised_horizontal_test or supervised_pointing or first_light_acquisition or first_light or first_light_qualification or tracked_first_light or indoor_rehearsal):raise ValueError('Manual control requires motion and excludes other acquisition/survey/pointing gates')
        self.indoor_rehearsal=indoor_rehearsal
        self.supervised_pointing=supervised_pointing
        if type(tracked_first_light) is not bool or tracked_first_light and (not first_light_acquisition or supervised_survey or supervised_horizontal_test):
            raise ValueError('Tracked First Light requires exclusive one-exposure acquisition arming')
        if type(supervised_horizontal_test) is not bool:raise ValueError('Explicit horizontal-test arming required')
        if supervised_horizontal_test and (not experimental_motion or supervised_survey or first_light_acquisition and not indoor_rehearsal or first_light or first_light_qualification):
            raise ValueError('Horizontal test requires motion and excludes survey/acquisition arming')
        self.directory=Path(directory);self.path=self.directory/'telescopes.json'
        self.lock=RLock();self._owners={};self._requests={};self._stopped=False
        self._store=self._read()
        from .observatory_hud import ObservatoryHUD
        self._hud = ObservatoryHUD()
        from .network_contact import Contacts
        self._contacts=Contacts()
        self._epoch=uuid.uuid4().hex;self._attempt=0;self._qualification={}
        from .alpaca_setup import AlpacaSetup
        from .alpaca import AlpacaClient
        from .alpaca_connection import ConnectionTransport
        from .observatory_session import SessionTransport
        raw_client_factory=alpaca_client_factory or AlpacaClient
        raw_connection_factory=connection_transport_factory or ConnectionTransport
        def client_factory(endpoint,**kw):
            client=raw_client_factory(endpoint,**kw)
            client._transport=SessionTransport(self,client._transport)
            return client
        def connection_factory():return SessionTransport(self,raw_connection_factory())
        options={'client_factory':client_factory}
        if alpaca_discoverer is not None:options['discoverer']=alpaca_discoverer
        self._setup=AlpacaSetup(self,**options)
        from .alpaca_connection import LiveDashboard
        self._live=LiveDashboard(self,transport_factory=connection_factory)
        self.experimental_equipment=bool(experimental_equipment)
        self.experimental_motion=bool(experimental_motion)
        from .alpaca_equipment import Equipment
        from .alpaca_motion import Motion
        self._equipment=Equipment(self,transport_factory=connection_factory)
        self._motion=Motion(self,**({'transport_factory':motion_transport_factory} if motion_transport_factory else {}))
        self._resetting=(self.directory/'reset.pending.json').exists() or (self.directory/'reset.pending.json').is_symlink()
        self._hardware_lease=None
        from .equipment_inspector import EquipmentInspector
        self._inspector=EquipmentInspector(self)
        from .observatory_session import ObservatorySession
        self._session=ObservatorySession(self,scheduler=session_scheduler,poll_limit=session_poll_limit)
        from .preview import ExistingExposure
        self._preview=ExistingExposure(self,preview_fixture,first_light)
        from .first_light_session import FirstLightSession
        self._first_light=FirstLightSession(self,self._preview,first_light_qualification)
        from .acquisition import Acquisition
        self._acquisition=Acquisition(self,first_light_acquisition,camera=first_light_acquisition_camera,attempt_limit=3 if supervised_survey else 1,tracked=tracked_first_light,indoor_rehearsal=indoor_rehearsal)
        from .hardware_capabilities import CapabilityRegistry
        self._capabilities=CapabilityRegistry(self)
        for record in self._store['devices']:
            if record['source']=='alpaca':
                for link_owner in [self._live,*self._equipment.owners.values()]:link_owner.bind_profile(record)
        from .connection_journey import ConnectionJourney
        self._journey=ConnectionJourney(self)
        from .native_arm_control import NativeArmControl
        self._native_arm=NativeArmControl(self)
        from .scenery_live import LiveScenery
        self._scenery_live=LiveScenery(self)
        from .native_filter_control import NativeFilterControl
        self._native_filter=NativeFilterControl(self)
        from .native_autofocus_control import NativeAutofocusControl
        self._native_autofocus=NativeAutofocusControl(self)
        from .survey import Survey
        self._survey=Survey(self,supervised_survey or supervised_horizontal_test or manual_control,horizontal_test=supervised_horizontal_test,manual_control=manual_control)

    def _begin_hardware(self, *, autofocus_recovery=False):
        from .config_paths import HardwareLease
        if self._hardware_lease is not None:raise RuntimeError('A hardware operation is finishing')
        self._hardware_lease=HardwareLease(self.directory, autofocus_recovery=autofocus_recovery)

    def _end_hardware(self):
        lease=self._hardware_lease
        if lease is not None:
            lease.close();self._hardware_lease=None

    def _read(self):
        if self.directory.is_symlink():raise ValueError('Symlink data directory refused')
        try:info=self.path.lstat()
        except FileNotFoundError:return {'schema_version':1,'revision':0,'devices':[],'selected_id':None}
        if not stat.S_ISREG(info.st_mode) or info.st_size>1048576:raise ValueError('Invalid remembered telescope file')
        fd=os.open(self.path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):raise ValueError('Regular file required')
            raw=stream.read(1048577)
        if len(raw)>1048576:raise ValueError('Remembered telescope file too large')
        return validate(json.loads(raw,object_pairs_hook=_unique))

    def _save(self,value):
        if self._resetting or (self.directory/'reset.pending.json').exists():
            raise RuntimeError('Finish the configuration reset before saving profiles')
        validate(value)
        if value['revision']>=2**53-1:raise ValueError('Inventory revision limit reached; original preserved')
        if self.directory.is_symlink():raise ValueError('Symlink data directory refused')
        self.directory.mkdir(parents=True,exist_ok=True)
        lock=self.directory/'telescopes.lock'
        try:fd=os.open(lock,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        except FileExistsError:raise RuntimeError('Telescope inventory write busy; reload before retrying') from None
        os.close(fd);temporary=None
        try:
            if self._read()['revision']!=self._store['revision']:raise RuntimeError('Inventory changed elsewhere; restart to reload')
            if self._store['schema_version']==1 and self.path.exists():
                backup=self.directory/('telescopes-v1-backup-'+uuid.uuid4().hex+'.json')
                fd=os.open(backup,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                with os.fdopen(fd,'wb') as saved:
                    saved.write(json.dumps(self._store,ensure_ascii=True).encode());saved.flush();os.fsync(saved.fileno())
            value=deepcopy(value);value['schema_version']=2;value['revision']+=1
            if len(json.dumps(value).encode())>1048576:raise ValueError('Inventory size limit; original preserved')
            fd,temporary=tempfile.mkstemp(prefix='telescopes-',suffix='.tmp',dir=self.directory)
            with os.fdopen(fd,'w') as stream:
                json.dump(value,stream,ensure_ascii=True);stream.flush();os.fsync(stream.fileno())
            os.replace(temporary,self.path);temporary=None
            self._store=value
        finally:
            if temporary is not None:os.unlink(temporary)
            lock.unlink()

    def _record(self,key):
        if type(key) is not str:raise ValueError('Telescope ID required')
        for record in self._store['devices']:
            if record['id']==key:return record
        raise ValueError('Unknown remembered telescope')

    def hud_snapshot(self):
        with self.lock:
            return self._hud.snapshot(self)

    def snapshot(self):
        with self.lock:
            devices=[]
            for record in self._store['devices']:
                item=deepcopy(record);owner=self._owners.get(record['id'])
                view,history=owner.view() if owner else (None,('disconnected',))
                snap=asdict(view) if owner else {'generation':0,'state':'disconnected','failure':None,'source':'synthetic' if record['source']=='simulated' else 'unverified'}
                history=list(history)
                simulated=record['source']=='simulated'
                item.update(connection=snap,events=history,model_name=MODELS[record['model_key']]['name'] if record['model_key'] else 'Unknown model',
                    identity_confidence='synthetic_profile' if simulated else 'user_selected' if record['model_key'] else 'unknown',
                    firmware=None,firmware_provenance='unknown',authentication='simulated_verified' if simulated and snap['state']=='ready' else 'required_synthetic' if simulated else 'unknown',
                    credential_provisioned=False,simulation_signer_available=simulated,
                    last_status='Synthetic status reply received' if simulated and snap['state']=='ready' else None,
                    capabilities={'authentication':'simulated' if simulated else 'unknown','status':'simulated' if simulated else 'unknown','camera':'unknown','control':'unavailable'},
                    live_blocked=True,qualification=self._qualification[record['id']].public() if record['id'] in self._qualification else None)
                if record['source']=='alpaca':
                    profile=deepcopy(record['alpaca']);current=self._setup.current_for(record['ip'],record['port'])
                    from datetime import datetime, timezone
                    age=max(0,(datetime.now(timezone.utc)-datetime.fromisoformat(profile['last_verified_at'])).total_seconds())
                    stale=current is None or age>=300
                    profile.update(verification_stale=stale,service_reachable=current['service_reachable'] if current and not stale else None,
                                   management_verified=bool(current and current['management_verified'] and not stale),
                                   checked_this_run=current is not None,device_connected=None,control_ready=False)
                    item.update(alpaca=profile,model_name=profile['model'] or 'Unknown model',
                                identity_confidence='advertised_model' if profile['model'] else 'unknown',
                                authentication='not_used_for_alpaca_management',
                                last_status='Management API verified' if profile['management_verified'] else 'Historical verification; explicitly reverify',
                                capabilities={'management':'verified' if profile['management_verified'] else 'not_checked',
                                              'status':'not_queried','camera':'advertised_only','control':'unavailable'})
                    item['telemetry']=self._setup.telemetry_for(record,profile['management_verified'])
                    item['dashboard']=self._live.view(record['id'])
                    item['equipment']=self._equipment.view(record)
                    item['observatory']=self._session.view(record['id'])
                    item['inspection']=self._inspector.view(record)
                    item['hardware_capabilities']=self._capabilities.view(record,item['inspection'])
                    if self._preview.fixture is not None or (record['model_key']=='s30-pro' and profile['provenance']=='native_http_observation'):
                        item['preview']=self._preview.view(record,item['inspection'])
                        item['preview']['acquisition']=self._acquisition.view(record)
                    from .telemetry_catalogue import catalogue
                    item['native_arm']=self._native_arm.view(record)
                    item['device_telemetry']=catalogue(item['inspection'],item['native_arm'],self._scenery_live.position(record['id']))
                    item['native_filter']=self._native_filter.view(record)
                    item['native_autofocus']=self._native_autofocus.view(record)
                    item['network']=self._contacts.view(record,current)
                devices.append(item)
            observing=getattr(self,'immediate_observing',None)
            candidate = observing.adapter if observing else None
            can_check_motion = bool(candidate and observing.state['phase'] == 'action_required'
                                    and observing.state['source'] == 'alpaca' and self._motion.can_check_stop(candidate))
            adapter=observing.adapter if observing and observing.hardware_reserved.is_set() else None
            worker=observing.worker if adapter else None
            observe_control=dict(profile_id=adapter.key, source=observing.state['source'],
                                 busy=bool(worker and worker.is_alive()), error=observing.state.get('error'),
                                 arm_moving=observing.state['phase'] in ('deploying','stopping_arm'),
                                 directional_moving=observing.state['phase']=='nudging',
                                 controls_ready=observing.state['phase'] in ('ready','stopped','failed'),
                                 arm_evidence=observing.state.get('arm_evidence'),
                                 status=observing.state.get('status'), encoder=deepcopy(observing.state.get('encoder_report')),
                                 stow_evidence=observing.state.get('stow_evidence'), focuser=deepcopy(observing.state.get('focuser')),
                                 filterwheel=deepcopy(observing.state.get('filterwheel'))) if adapter else None
            return {'schema_version':self._store['schema_version'],'revision':self._store['revision'],'models':models(),
                    'observe_control':observe_control,
                    'motion_stop_check':candidate.key if can_check_motion else None,
                    'devices':devices,'selected_id':self._store['selected_id'],
                    'live_discovery':'explicit_alpaca_management_only','live_connection':'explicit_independent_observatory_interfaces','simulation_outcomes':list(OUTCOMES),
                    'live_operation':self._operation(),
                    'live_view':self._scenery_live.summary(),
                    'observatory_operation':deepcopy(self._session.job),'connection_journey':self._journey.view(),
                    'survey':self._survey.view(),'motion':self._motion.view(),'live_reset_blocked':self._scenery_live.state['phase'] in ('starting','live','stopping','capturing','reconnecting','uncertain') or self._survey.active() or self._session.busy() or self._live.unsafe() or self._equipment.unsafe() or self._motion.unsafe() or self._native_arm.unsafe() or self._native_filter.unsafe() or self._native_autofocus.unsafe(),
                    'alpaca_setup':self._setup.view()}

    def _operation(self):
        if self._scenery_live.state['phase'] in ('starting','live','stopping','reconnecting'):
            return dict(state='running',action='stargazing_check' if self._scenery_live.state.get('stargazing') else 'scenery_live')
        if self._survey.manual_control and self._survey.busy():return dict(state='running',action='manual_step',record_id=self._survey.state['profile_id'])
        if self._native_autofocus.busy():return dict(state='running',action='native_autofocus',record_id=self._native_autofocus.state['profile_id'])
        if self._native_filter.busy():return dict(state='running',action=self._native_filter.state['operation'],record_id=self._native_filter.state['profile_id'])
        if self._native_arm.busy():return dict(state='running',action='native_arm_'+self._native_arm.state['operation'],record_id=self._native_arm.state['profile_id'])
        if self._session.busy():return deepcopy(self._session.job)
        motion=self._motion.state.get('job')
        return self._equipment.operation() or (deepcopy(motion) if motion and motion['state']=='running' else deepcopy(self._live.job))

    def preview_bytes(self, identifier):
        with self.lock:
            return self._preview.bytes_for(identifier)

    def native_preview_sample(self, profile_id, camera, *, start_scenery=False):
        """Pull one existing frame or explicitly start, sample and close Scenery."""
        from .native_preview import CameraSocket, fetch, preview_png

        if type(profile_id) is not str or type(camera) is not int or camera not in (0, 1):
            raise ValueError('Select a real S30 Pro and Camera 0 or 1')
        if type(start_scenery) is not bool or (start_scenery and camera != 1):
            raise ValueError('Scenery preview is qualified for Camera 1 only')
        if start_scenery:
            from shutil import which
            executable = which('ffmpeg')
            if executable is None:
                raise RuntimeError('Camera 1 Scenery preview requires the optional FFmpeg executable. No view was started.')
            if not self.experimental_motion:
                raise PermissionError('Scenery startup is disabled on this backend')
        endpoint = self._acquire_preview_lease(profile_id,camera)
        retain_guard = False
        try:
            if start_scenery:
                from .native_arm_control import provider_command
                from .native_scenery import verify_disconnected_mount, read_scenery_frame
                verify_disconnected_mount(endpoint)
                command = provider_command('scenery-probe',endpoint.host,directory=self.directory)
                receipt = {}
                retain_guard = True
                try:
                    png, width, height = read_scenery_frame(command,endpoint,executable,receipt=receipt)
                finally:
                    if receipt.get('starts') == 0:
                        retain_guard = False
                    elif receipt.get('idle_verified') is True:
                        verify_disconnected_mount(endpoint)
                        retain_guard = False
                    self._native_arm.audit('scenery-preview',receipt)
            else:
                frame = fetch(CameraSocket(endpoint, camera), camera=camera, cancelled=lambda:self._stopped)
                png = preview_png(frame, self._check_preview_running)
                width, height = frame.width, frame.height
            with self.lock:
                self._check_preview_running()
                current = self._record(profile_id)
                if (self._store['selected_id'] != profile_id
                        or (current['ip'], current['port'], current['model_key'])
                        != (endpoint.host, endpoint.port, 's30-pro')):
                    raise RuntimeError('Telescope selection changed during the preview read')
            return png, width, height
        finally:
            if not retain_guard:
                with self.lock:
                    self._end_hardware()

    def _preview_target(self, profile_id, camera):
        from .alpaca import AlpacaEndpoint
        from .camera_observation import camera_role

        with self.lock:
            if profile_id != self._store['selected_id']:
                raise PermissionError('Select the telescope first')
            record = self._record(profile_id)
            expected_role = ('telephoto','wide_angle')[camera]
            if (record['source'] != 'alpaca' or record['model_key'] != 's30-pro'
                    or camera_role(record, camera) != expected_role):
                raise PermissionError('This camera is unavailable on the selected telescope')
            return AlpacaEndpoint(record['ip'], record['port'])

    def _preview_endpoint(self, profile_id, camera):
        with self.lock:
            endpoint = self._preview_target(profile_id,camera)
            if self._stopped or self._resetting or self._session.safety or any(
                    control.unsafe() for control in (self._motion,self._native_arm,self._native_filter,self._native_autofocus)):
                raise RuntimeError('Review telescope recovery before starting Live View')
            if self._session.busy():
                raise RuntimeError('Finish the current connection operation before starting Live View')
            if self._survey.active() or any(control.busy() for control in (
                    self._native_arm,self._native_filter,self._native_autofocus,self._live,self._equipment)):
                raise RuntimeError('Finish the current telescope operation before starting Live View')
            if self._hardware_lease is not None:
                raise RuntimeError('The telescope is still finishing another operation')
            if self._setup.job and self._setup.job['state'] in ('running','cancelling'):
                raise RuntimeError('Wait for telescope verification before starting Live View')
            return endpoint

    def _acquire_preview_lease(self, profile_id, camera):
        with self.lock:
            endpoint = self._preview_endpoint(profile_id, camera)
            self._begin_hardware()
            return endpoint

    def _check_preview_running(self):
        if self._stopped:
            raise RuntimeError('Preview read cancelled')

    def action(self,value):
        if type(value) is not dict or type(value.get('action')) is not str:raise ValueError('Action required')
        action=value['action']
        with self.lock:
            if self._resetting or (self.directory/'reset.pending.json').exists() or (self.directory/'reset.pending.json').is_symlink():
                raise RuntimeError('Configuration reset is in progress; reload afterward')
        observing=getattr(self,'immediate_observing',None)
        if action == 'session_check_stop' and set(value) == {'action', 'id'} and observing:
            observing.action({'action': 'field_check_stop'}, equipment_profile=value['id'])
            return self.snapshot()
        if observing and observing.hardware_reserved.is_set() and action != 'session_view':
            if (action=='session_read_state' and set(value)=={'action','id'}
                    and type(value['id']) is str and observing.state.get('source')=='alpaca'):
                # Use the existing owner and its idle, bounded read path.
                observing.action({'action':'field_check'},equipment_profile=value['id'])
                return self.snapshot()
            actions = {'session_close_arm': ('field_close_arm', {'attended'}),
                       'session_open_arm': ('field_open_arm', {'attended'}),
                       'session_stop_arm': ('field_stop_arm', set()),
                       'session_nudge': ('field_nudge', {'axis', 'degrees'}),
                       'session_stop_nudge': ('field_stop_nudge', set()),
                       'session_steering_start': ('field_steering_start', {'gesture'}),
                       'session_steering_update': ('field_steering_update', {'gesture','sequence','x','y'}),
                       'session_steering_stop': ('field_steering_stop', {'gesture'}),
                       'session_accessory': ('field_accessory', {'kind', 'selection'})}
            fields = {name: command[1] for name, command in actions.items()}
            if (action in fields and set(value) == fields[action] | {'action', 'id'}
                    and type(value['id']) is str and observing.state.get('source') == 'alpaca'):
                field_action = actions[action][0]
                result = observing.action(dict(action=field_action, **{key:value[key] for key in fields[action]}),
                                          equipment_profile=value['id'])
                return result if action.startswith('session_steering_') else self.snapshot()
            if (action=='session_auto' and set(value)=={'action','id','enabled'}
                    and type(value['id']) is str and type(value['enabled']) is bool):
                return observing.equipment_auto(value['id'],value['enabled'])
            raise PermissionError('The Observe page is controlling the telescope. Stop or disconnect it there first.')
        if action in ('session_disconnect','live_disconnect') and set(value)=={'action','id'}:
            with self.lock:
                if self._scenery_live.disconnect(value['id']):
                    return self.snapshot()
        with self.lock:
            if self._scenery_live.state['phase']=='capturing' and action!='session_view':
                raise RuntimeError('Wait for the current photo and telescope cleanup')
        if action.startswith('native_autofocus_'):return self._native_autofocus.action(value)
        if self._native_autofocus.unsafe() and action not in ('session_view',):
            raise PermissionError('Check or cancel the native autofocus operation before other device actions')
        if action.startswith('manual_'):return self._survey.action(value)
        if action.startswith('native_filter_'):return self._native_filter.action(value)
        if self._native_filter.unsafe() and action not in ('session_view',):
            raise PermissionError('Read and resolve the native filter operation before other device actions')
        if action.startswith('survey_'):return self._survey.action(value)
        if self._survey.active() and action not in ('session_view',):
            raise PermissionError('Stop or reconcile the active survey before another device action')
        if (self._motion.state.get('kind')=='pointing' and self._motion.unsafe()
                and action in ('select','forget','manual','remember_alpaca')):
            raise PermissionError('Finish or reconcile the active pointing operation before changing telescope identity')
        if (self._motion.state.get('kind')=='pointing' and self._motion.unsafe()
                and action=='session_auto' and value.get('enabled') is True):
            raise PermissionError('The pointing worker owns current telemetry; automatic observation must stay paused')
        from .connection_journey import ACTIONS as JOURNEY_ACTIONS
        if action.startswith('native_arm_'):return self._native_arm.action(value)
        if self._native_arm.unsafe() and action in ('forget','select','manual','discover'):
            raise RuntimeError('Finish or reconcile native arm control before changing devices')
        if action in JOURNEY_ACTIONS:return self._journey.action(value)
        if action in ('review_pointing','review_catalogue_pointing'):
            fields={'action','id','selection'} if action=='review_pointing' else {'action','id','target_id'}
            if set(value)!=fields:raise ValueError('Exact pointing review fields required')
            with self.lock:
                record=self._record(value['id'])
                if record['source']!='alpaca':raise ValueError('An Alpaca equipment profile is required')
                from .pointing_parameters import review,catalogue_review
                capabilities=self._capabilities.view(record,self._inspector.view(record))
                if action=='review_pointing':result=review(value['selection'],capabilities)
                else:
                    from .personal_targets import LocalLibrary
                    from .settings import SettingsStore
                    from datetime import datetime,timezone
                    targets=LocalLibrary(self.directory).lookup([value['target_id']])
                    if len(targets)!=1:raise ValueError('Choose one exact saved catalogue identity')
                    config,_=SettingsStore(self.directory).read()
                    site=next((s for s in config['sites'] if s['id']==config['active_site_id']),None)
                    if site is None:raise ValueError('Choose an observing site in Settings before converting catalogue coordinates')
                    result=catalogue_review(targets[0],capabilities,{k:site[k] for k in ('latitude','longitude','elevation_m','timezone')},datetime.now(timezone.utc))
                    result['site_name']=site['name'];result['site_id']=site['id']
                return dict(self.snapshot(),pointing_review=result)
        if action=='validate_acquisition':
            if set(value)!={'action','id','selection'}:raise ValueError('Exact dry-run fields required')
            with self.lock:
                record=self._record(value['id'])
                if record['source']!='alpaca':raise ValueError('An Alpaca equipment profile is required')
                from .acquisition_parameters import validate
                result=validate(value['selection'],self._capabilities.view(record,self._inspector.view(record)))
                self._capabilities.drafts[(record['id'],value['selection']['camera'])]=result
                return self.snapshot()
        if action.startswith('session_'):return self._session.action(value)
        with self.lock:
            if self._session.busy():raise RuntimeError('A connection or observation operation is pending')
            live_view=self._scenery_live.summary()
            if live_view['phase'] in ('starting','live','stopping','capturing','reconnecting','uncertain') and (
                    action=='select' and value.get('id')!=live_view['profile_id']
                    or action=='forget' and value.get('id')==live_view['profile_id']):
                raise PermissionError('Stop Live View and verify idle before changing telescopes')
            if action=='select' and self._session.active:
                self._session.paused=True;self._session.automatic=False
                if value.get('id')!=self._session.profile_id:raise PermissionError('Disconnect the current session before selecting another telescope')
            if action.startswith(('live_','equipment_','motion_')) or action in ('refresh_telemetry','reverify_alpaca'):
                self._session.paused=True;self._session.automatic=False
        if action.startswith('equipment_'):return self._equipment.action(value)
        if action.startswith('motion_'):return self._motion.action(value)
        if action=='live_stop' and set(value)=={'action','id'}:
            with self.lock:
                self._record(value['id'])
                if self._motion.unsafe():
                    self._motion.cancel.set()
                    self._motion.state.update(phase='uncertain',error='operator_stop_no_motor_abort_sent')
                for owner in self._equipment.owners.values():
                    if owner.busy():owner.cancel.set()
        if action.startswith('live_'):
            return self._live.action(value)
        from .alpaca_setup import ACTIONS
        if action in ACTIONS:
            with self.lock:
                if self._stopped:raise RuntimeError('Telescope service stopped')
            return self._setup.action(value)
        fields={'discover':{'action','mode'},'manual':{'action','ip','name','model_key'},
                'select':{'action','id'},'rename':{'action','id','name'},'forget':{'action','id'},
                'connect':{'action','id','outcome'},'disconnect':{'action','id'}}
        if action not in fields or set(value)!=fields[action]:raise ValueError('Unsupported action or fields; credentials are never accepted')
        with self.lock:
            if self._stopped:raise RuntimeError('Telescope service stopped')
            store=deepcopy(self._store)
            if action=='discover':
                if value['mode']!='simulated':raise PermissionError('Live native discovery is not qualified')
                known={d['id'] for d in store['devices']}
                for key,model in SIMULATED.items():
                    if key not in known:store['devices'].append({'id':key,'model_key':model,'name':MODELS[model]['name']+' · Simulator','source':'simulated','ip':None})
            elif action=='manual':
                ip=numeric_ip(value['ip']);label=name(value['name']);model=value['model_key']
                if model is not None and (type(model) is not str or model not in MODELS):raise ValueError('Unknown model')
                if any(d['source']=='manual_unverified' and d['ip']==ip for d in store['devices']):raise ValueError('That manual address is already remembered')
                key='device:'+str(uuid.uuid4())
                store['devices'].append({'id':key,'name':label,'ip':ip,'model_key':model,'source':'manual_unverified'})
                store['selected_id']=key
            else:
                record=self._record(value['id']);key=record['id'];owner=self._owners.get(key)
                if action in ('connect','disconnect'):
                    if record['source']!='simulated':raise PermissionError('Hardware connection and control are disabled here; use management verification for Alpaca')
                    if owner is None:
                        device=Device(key,MODELS[record['model_key']]['name'],Provenance.SYNTHETIC,
                                      status_capability=Capability.AVAILABLE,profile=ProfileID.AUTH,selection_evidence='Phase 1T explicit simulated connection')
                        owner=FixtureApplicationConnection(device,time.monotonic);self._owners[key]=owner
                    if action=='connect' and value['outcome'] not in OUTCOMES:raise ValueError('Unknown simulation outcome')
                elif action=='select':store['selected_id']=key
                elif action=='rename':
                    for d in store['devices']:
                        if d['id']==key:d['name']=name(value['name'])
                elif action=='forget':
                    if self._motion.unsafe():raise RuntimeError('Resolve the active safety workflow before forgetting')
                    if self._setup.busy_for(key):raise RuntimeError('Cancel verification before forgetting this telescope')
                    if key in self._requests or (owner and (owner.snapshot.state not in FREE or owner.snapshot.failure=='cleanup_failed')):raise RuntimeError('Disconnect successfully before forgetting; cleanup quarantine requires application restart')
                    if record['source']=='alpaca':
                        for link_owner in [self._live,*self._equipment.owners.values()]:link_owner.prepare_forget(record)
                        if self._session.profile_id==key and self._session.safety:raise PermissionError('Review the safety stop before forgetting')
                    store['devices']=[d for d in store['devices'] if d['id']!=key]
                    if store['selected_id']==key:store['selected_id']=None
            if action not in ('connect','disconnect'):
                self._save(store)
                if action=='forget':
                    self._owners.pop(key,None);self._qualification.pop(key,None)
                    self._setup.forget(key,record)
                    for link_owner in [self._live,*self._equipment.owners.values()]:link_owner.forget_cached(key)
                    self._session.forget(key);self._journey.forget(key);self._inspector.forget(key);self._contacts.forget(record)
                return self.snapshot()
            if action=='connect':
                if key in self._requests:raise RuntimeError('Connection attempt already running')
                cancellation=Event();self._requests[key]=cancellation
                self._attempt+=1;attempt=self._attempt
            elif key in self._requests:self._requests[key].set()
        # Existing request worker calls the shared manager; never start another worker.
        # A concurrent HTTP Disconnect can cancel it; manager rejects overlapping Connect.
        if action=='connect':
            def factory():
                if cancellation.is_set():owner.disconnect()
                return FixtureTransport(f'OpenSeestar synthetic {self._epoch} attempt {attempt}',value['outcome'])
            try:owner.connect(factory,FixtureSigner,approved=True)
            finally:
                with self.lock:self._requests.pop(key,None)
        else:owner.disconnect()
        return self.snapshot()

    def remember_alpaca(self,result,label):
        if not result['management_verified']:raise ValueError('Verified candidate required')
        store=deepcopy(self._store)
        existing=next((d for d in store['devices'] if d['source']=='alpaca' and d['ip']==result['ip'] and d['port']==result['port']),None)
        if existing:
            existing['alpaca']=alpaca_profile(result)
            existing['model_key']=next((key for key,model in MODELS.items() if model['name']==result['model']),None)
            store['selected_id']=existing['id']
        else:
            key='device:'+str(uuid.uuid4())
            store['devices'].append({'id':key,'name':name(label),'source':'alpaca','ip':result['ip'],
                                    'port':result['port'],'model_key':next((k for k,m in MODELS.items() if m['name']==result['model']),None),
                                    'alpaca':alpaca_profile(result)})
            store['selected_id']=key
        store['schema_version']=2
        selected=next(d for d in store['devices'] if d['id']==store['selected_id'])
        for link_owner in [self._live,*self._equipment.owners.values()]:link_owner.bind_profile(selected)
        self._save(store)

    def record_alpaca_verification(self,key,result,attempted,error):
        record=self._record(key)
        if record['source']!='alpaca':raise ValueError('Alpaca profile required')
        store=deepcopy(self._store)
        current=next(d for d in store['devices'] if d['id']==key)
        if result and result['management_verified']:
            current['alpaca']=alpaca_profile(result)
            current['model_key']=next((k for k,m in MODELS.items() if m['name']==result['model']),None)
        else:
            current['alpaca'].update(last_attempted_at=attempted,verification_status='cancelled' if error=='cancelled' else 'failed',
                                     error=error or (result['error'] if result else 'verification_failed'))
        self._save(store)

    def accept_qualification(self,key,evidence,*,reviewed=False):
        """Trusted internal adapter hook only, deliberately absent from HTTP routes.

        A record documents reviewed facts, not authorization or an active connection.
        No actual diagnostic is invoked and no remembered identity is upgraded.
        """
        from .connection_evidence import ConnectionEvidence
        if reviewed is not True:raise PermissionError('Explicit evidence review required')
        if type(evidence) is not ConnectionEvidence:raise ValueError('Typed evidence required')
        with self.lock:
            if self._stopped:raise RuntimeError('Telescope service stopped')
            record=self._record(key)
            if record['source']!='manual_unverified' or record['ip']!=evidence.ip:
                raise ValueError('Qualification target must match the selected unverified address')
            self._qualification[key]=evidence
        return self.snapshot()

    def shutdown(self):
        with self.lock:
            self._stopped=True;owners=tuple(self._owners.values())
            for cancellation in self._requests.values():cancellation.set()
        self._scenery_live.shutdown()
        self._survey.shutdown()
        self._native_autofocus.shutdown()
        self._native_filter.shutdown()
        self._native_arm.shutdown()
        self._journey.shutdown();self._session.shutdown()
        self._setup.shutdown()
        self._live.shutdown()
        self._equipment.shutdown()
        self._motion.shutdown()
        for owner in owners:owner.shutdown()

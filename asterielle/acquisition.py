# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""One explicitly armed camera First Light attempt; never connects equipment."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
import re
import struct
import time
from threading import Event, Lock
from typing import Callable
from urllib.parse import urlencode
from uuid import uuid4

from .acquisition_parameters import validate, FIELDS
from .alpaca import AlpacaEndpoint, AlpacaError, HTTPTransport, COMMON, PROPERTIES, _envelope, _property, _devices
from .alpaca_connection import ack
from .captures import CaptureError, CaptureStore
from .config_paths import directory_fd
from .first_light import ImageTransport, DRIVER, INTERFACE, Qualification, matching_camera
from .mount_recovery import s30_alpaca_v3
from .preview import PreviewError, PreviewSlot, display_png, display_description, colour_ready, MAX_NATIVE_DISPLAY_BYTES, MAX_PNG_BYTES, alpaca_error

CAPS = tuple('cameraxsize cameraysize exposuremin exposuremax exposureresolution maxbinx maxbiny canasymmetricbin gain gainmin gainmax binx biny startx starty numx numy offset readoutmode'.split())
CAMERA = ('connected','camerastate','interfaceversion','driverversion','imageready') + CAPS
COLOUR = ('sensortype','bayeroffsetx','bayeroffsety')
EXPOSURE_METADATA = ('lastexposureduration','lastexposurestarttime')
SCENERY_STILL_SECONDS = (.05,.2,1)
FIELD_SECONDS = (*SCENERY_STILL_SECONDS, 5, 10)
PREVIEW_SIDE = 480
LIMIT = 61
PRESERVE_LIMIT = 70  # One prior-image GET + eight independent fresh state GETs.
SECONDS = 240


def recover_camera_read(read, *, can_retry, notify):
    """Repeat one verified read without ever replaying an exposure command."""
    try:
        return read()
    except (TimeoutError, ConnectionError, AlpacaError) as error:
        if isinstance(error, AlpacaError) and str(error) != 'truncated_response':
            raise
        if not can_retry():
            raise
        notify(camera_read_retry_attempted=True)
        result = read()
        notify(camera_read_retry_verified=True)
        return result


def recover_image_read(read, *, expected_identity, identity, ready, notify):
    """Retry a transfer only while it still refers to the same completed exposure."""
    try:
        return read()
    except (TimeoutError, ConnectionError):
        if expected_identity is None or not ready():
            raise
        if identity() != expected_identity:
            raise PreviewError('image_transfer_buffer_changed') from None
        notify(image_transfer_retry_attempted=True)
        pixels = read()
        if identity() != expected_identity:
            raise PreviewError('image_transfer_buffer_changed') from None
        notify(image_transfer_retry_verified=True)
        return pixels


def read_survey_buffer(pixels, prior, read, *, ready, delay):
    """Wait for this exposure's buffer without restarting the shutter."""
    samples = [hashlib.sha256(pixels.data).hexdigest()]
    for seconds in (.5, 1.):
        if prior is None or samples[-1] != prior or not delay(seconds) or not ready():
            break
        pixels = read()
        samples.append(hashlib.sha256(pixels.data).hexdigest())
    return pixels, samples


class PreviewInterrupted(Exception):
    """Yield a preview between exchanges before opening the shutter."""


# ASCOM Camera reports UTC FITS timestamps, with seconds and optional fractional
# seconds. Require precision representable by the host and the FITS writer.
EXPOSURE_TIMESTAMP = re.compile(
    r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}'
    r'(\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})?'
)


def exposure_timestamp(value):
    """Parse the camera time for identity comparisons in a single time zone."""
    if type(value) is not str or not EXPOSURE_TIMESTAMP.fullmatch(value):
        raise ValueError('Invalid camera timestamp.')
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    try:
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except OverflowError as error:
        raise ValueError('Invalid camera timestamp.') from error


def bound_exposure_start(observed, commanded, received, seconds, previous=None):
    """Correlate measured device timing with this command and image transfer."""
    if type(seconds) not in (int, float) or not 0 < seconds <= max(FIELD_SECONDS):
        raise ValueError('Measured exposure timing is incomplete.')
    start, sent, arrival = map(exposure_timestamp, (observed, commanded, received))
    # A whole-second reading can identify a start within that displayed
    # second. Fractional readings must be at or after the command. Neither
    # form can make the shutter start before the host could have opened it.
    whole_second = '.' not in observed
    earliest = max(sent, start)
    if ((previous is not None and start <= previous)
            or start < (sent.replace(microsecond=0) if whole_second else sent)
            or (arrival - earliest).total_seconds() < seconds):
        raise ValueError('Measured exposure timing does not match this camera capture.')
    return start

def allowed(method, path, number=0, *, workbench=False):
    """No arbitrary methods, setters, peer image reads or endpoint variants."""
    if type(number) is not int or number not in (0,1):return False
    return (method == 'GET' and path in {'/management/v1/configureddevices','/management/apiversions',
        *('/api/v1/telescope/0/'+m for m in ('connected','tracking','slewing','altitude','azimuth','alignmentmode')),
        *(f'/api/v1/camera/{1-number}/'+m for m in ('connected','camerastate')),
        *(f'/api/v1/camera/{number}/'+m for m in (*CAMERA,*COLOUR,'imagearray',*(EXPOSURE_METADATA if workbench else ())))}) or (method=='PUT' and path==f'/api/v1/camera/{number}/startexposure')

@dataclass(frozen=True)
class ExposureTarget:
    number: int
    owner: object
    selection: dict
    capabilities: dict
    qualification: object = None
    preserve_existing: bool = False
    measure_pointing: bool = False
    full_frame: bool = False
    tracked: bool | None = None
    observing: bool = False
    field_camera: bool = False
    terrestrial: bool = False
    survey_frame: bool = False
    prior_original: str | None = None
    field_stop: Event | None = None
    field_abort: Event | None = None
    mount_lease: dict | None = None
    visit_admission: Callable | None = None
    requested_filter: str | None = None

def statistics(image, check):
    count=0; total=0; squares=0; nonzero=0; low=None; high=None
    try:
        import numpy as np
    except ImportError:
        np = None
    if image.element.format == '<H' and np is not None:
        data=np.frombuffer(image.data,dtype='<u2')
        for first in range(0,len(data),65536):
            check()
            block=data[first:first+65536].astype(np.int64)
            lo,hi=int(block.min()),int(block.max())
            low=lo if low is None else min(low,lo)
            high=hi if high is None else max(high,hi)
            total+=int(block.sum()); squares+=int(block @ block)
            nonzero+=int(np.count_nonzero(block)); count+=len(block)
    else:
        for (v,) in struct.iter_unpack(image.element.format,image.data):
            if count % 65536 == 0: check()
            low=v if low is None else min(low,v);high=v if high is None else max(high,v)
            count+=1;total+=v;squares+=v*v;nonzero+=v!=0
    check();mean=total/count
    return dict(pixels=image.width*image.height,**({'samples':count,'channels':3} if image.channels==3 else {}),minimum=low,maximum=high,mean=mean,stddev=math.sqrt(max(0,squares/count-mean*mean)),**({'nonzero_samples':nonzero} if image.channels==3 else {'nonzero_pixels':nonzero}),varies=low!=high)

def preserve(directory, image, identifier, check=lambda:None, capture_metadata=None, *, camera=0):
    """Unmodified raster + layout, outside display cache and config-reset inventory.

    A failure never deletes an original or substitutes a PNG. O_EXCL/O_NOFOLLOW
    prevent replacement and symlink traversal. At most one 32 MiB raster per arm.
    """
    if type(camera) is not int or camera not in (0,1):raise ValueError('Known capture camera required')
    from .storage import area_fd
    child=area_fd(directory,'captures',create=True)
    try:
        metadata=dict(format='Alpaca unmodified integer raster',width=image.width,height=image.height,
                      element=image.element.format,order='X-major (Alpaca)',camera=camera,
                      sha256=hashlib.sha256(image.data).hexdigest(),bytes=len(image.data),**({'channels':3} if image.channels==3 else {}))
        if capture_metadata is not None:
            from .captures import details
            metadata['capture']=details(capture_metadata)
        for name,data in ((identifier+'.pixels',image.data),(identifier+'.json',json.dumps(metadata).encode())):
            out=os.open(name,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600,dir_fd=child)
            try:
                view=memoryview(data)
                while view:
                    check();written=os.write(out,view[:65536])
                    if written<=0: raise OSError('Capture write incomplete')
                    view=view[written:]
                os.fsync(out)
            finally:os.close(out)
        if capture_metadata and capture_metadata.get('survey'):
            os.fsync(child)
        return metadata
    finally:os.close(child)

def save_display(directory,identifier,png):
    if len(png)>MAX_PNG_BYTES:raise PreviewError('response_limit')
    from .storage import area_fd
    child=area_fd(directory,'captures')
    try:
        out=os.open(identifier+'.preview.png',os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600,dir_fd=child)
        with os.fdopen(out,'wb') as stream:stream.write(png)
    finally:os.close(child)

def require_space(directory, images):
    from .storage import area_fd
    from .preview import IMAGE_BYTES

    child = area_fd(directory, 'captures', create=True)
    try:
        space = os.fstatvfs(child)
        if space.f_bavail * space.f_frsize < images * (IMAGE_BYTES + MAX_PNG_BYTES) + 131072:
            raise PreviewError('insufficient_local_storage')
        probe_name = '.capture-writecheck-' + uuid4().hex
        test = os.open(probe_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=child)
        try:
            os.unlink(probe_name, dir_fd=child)
            os.write(test, b'1')
        finally:
            os.close(test)
    finally:
        os.close(child)


@dataclass
class TransientFrame:
    owner: object
    identifier: str
    pixels: object
    metadata: dict
    png: bytes
    saved: dict | None = None

    def matches(self, pixels):
        return ((self.pixels.width, self.pixels.height, self.pixels.element.format, self.pixels.channels)
                == (pixels.width, pixels.height, pixels.element.format, pixels.channels)
                and self.pixels.data == pixels.data)


class Acquisition:
    def __init__(self,service,enabled=False,*,camera=0,attempt_limit=1,tracked=False,indoor_rehearsal=False,transport_factory=HTTPTransport,image_factory=ImageTransport):
        if type(indoor_rehearsal) is not bool or indoor_rehearsal and (not enabled or tracked or camera!=1):raise ValueError('Indoor rehearsal requires stationary Camera 1 acquisition')
        self.indoor_rehearsal=indoor_rehearsal;self.short_qualified=False
        if indoor_rehearsal:attempt_limit=7
        if type(enabled) is not bool: raise ValueError('Strict First Light acquisition gate required')
        if type(tracked) is not bool or tracked and (not enabled or attempt_limit!=1):raise ValueError('Tracked First Light requires a separate one-exposure gate')
        if type(camera) is not int or camera not in (0,1):raise ValueError('Strict camera-specific acquisition gate required')
        if type(attempt_limit) is not int or attempt_limit not in ((7,) if indoor_rehearsal else (1,3)):raise ValueError('Only one attempt, three-position survey, or separately armed seven-frame indoor budget is supported')
        self.attempt_limit=attempt_limit;self.attempts=0
        self.service=service;self.enabled=enabled;self.camera=camera;self.tracked=tracked;self.used=False;self.target=None
        self.factory=transport_factory;self.image_factory=image_factory;self.report=None
        self.transient = {}
        self.preview_save_lock = Lock()
        self.native_display_lock = Lock()

    def preview_bytes(self, identifier):
        return next((frame.png for frame in self.transient.values() if frame.identifier == identifier), None)

    def native_preview(self, identifier):
        with self.native_display_lock:
            with self.service.lock:
                frame = next((frame for frame in self.transient.values() if frame.identifier == identifier), None)
            if frame is None:
                return None
            png = display_png(frame.pixels, lambda: None, colour=frame.metadata, native=True)
            return png if len(png) <= MAX_NATIVE_DISPLAY_BYTES else None

    def save_preview(self, profile_id, identifier, *, survey=None):
        # Disk writes never hold the telescope state lock or occupy its request scheduler.
        with self.preview_save_lock:
            with self.service.lock:
                frame = next((frame for frame in self.transient.values()
                              if frame.owner.profile_id == profile_id and frame.identifier == identifier), None)
            if frame is None:
                raise ValueError('This preview has refreshed. Save the latest frame.')
            if frame.saved is None:
                try:
                    require_space(self.service.directory, 1)
                except PreviewError as error:
                    raise RuntimeError('There is insufficient local storage to save this preview.') from error
                capture_id = uuid4().hex
                metadata = frame.metadata
                if survey is not None:
                    if frame.owner.number != 1 or metadata.get('source') != 'native_alpaca':
                        raise ValueError('Survey pose requires a genuine Wide Angle capture.')
                    metadata = dict(metadata, survey=survey)
                original = preserve(self.service.directory, frame.pixels, capture_id,
                                    capture_metadata=metadata, camera=frame.owner.number)
                frame.saved = dict(capture_id=capture_id, original=original)
                if survey is None:
                    try:
                        save_display(self.service.directory, capture_id, frame.png)
                    except OSError:
                        pass  # The preserved raster can regenerate its display copy.
            return deepcopy(frame.saved)

    def buffer_review_required(self,record):
        return bool(self.enabled and self.used and self.target and self.report
            and self.report.get('error')=='existing_buffer_requires_review'
            and self.report.get('exposure_started') is False and self.target.owner.profile_id==record['id']
            and self.service._preview.matches(self.service._first_light.owned_target(record,self.camera),self.target.owner))

    def view(self,record):
        recovery=self.buffer_review_required(record)
        return dict(enabled=self.enabled and self.attempt_limit in (1,7) and (not self.used or recovery) and record.get('model_key')=='s30-pro',
                    camera=self.camera,max_duration_seconds=30 if self.indoor_rehearsal and self.short_qualified else 1,indoor_rehearsal=self.indoor_rehearsal,mount_requirement='connected_tracking_on' if self.tracked else 'stationary_tracking_off',attempts_remaining=max(1 if recovery else 0,self.attempt_limit-self.attempts) if self.enabled else 0,
                    existing_buffer_preservation_supported=True,
                    existing_buffer_review_required=recovery,
                    running=bool(self.service._session.job and self.service._session.job['record_id']==record['id'] and self.service._session.job['action']=='session_acquire' and self.service._session.job['state']=='running'),
                    report=deepcopy(self.report) if self.target and self.target.owner.profile_id==record['id'] else None)

    @property
    def workbench_enabled(self):
        return self.enabled and self.camera==0 and not self.tracked and self.attempt_limit==1 and self.service.experimental_motion

    def prepare_workbench(self, record, duration):
        from threading import current_thread
        session=self.service._session
        observing=(session.job or {}).get('observing_photo')
        if (not (self.workbench_enabled or observing) or session.thread is not current_thread()
                or not session.job or session.job['action']!='session_workbench_photo'
                or session.job['record_id']!=record['id']):
            raise PermissionError('Workbench photo requires the active Telephoto coordinator')
        if observing=='outdoor':
            motion=self.service._motion.state
            if (motion.get('profile_id')!=record['id'] or motion.get('command')!='native_initialization'
                    or motion.get('phase')!='complete' or motion.get('operator_path') is not True
                    or (motion.get('after') or {}).get('tracking') is not True):
                raise PermissionError('Verify the firmware-acquired target before starting a tracked exposure')
        if type(duration) not in (int,float) or duration not in SCENERY_STILL_SECONDS:
            raise ValueError('Choose a supported Telephoto still exposure')
        selection=dict.fromkeys(FIELDS)
        selection.update(camera=0,duration_seconds=duration)
        return self.prepare(record,selection,True,preserve_existing=True,workbench=True,observing=observing)

    def prepare(self,record,selection,confirmed,*,preserve_existing=False,survey=None,workbench=False,observing=None):
        if self.attempt_limit==3 and not observing and (survey is not self.service._survey or not survey.active() or survey.state['phase']!='capturing' or survey.state['profile_id']!=record['id']):
            raise PermissionError('The three-position allowance is reserved for the active supervised survey')
        if type(preserve_existing) is not bool:raise ValueError('Explicit existing-image preservation choice required')
        if confirmed is not True or not (self.enabled or observing) or not workbench and self.used and not (preserve_existing and self.buffer_review_required(record)):
            raise PermissionError('Explicit one-attempt First Light authorization is required')
        terrestrial = observing == 'field_terrestrial'
        camera = selection.get('camera') if terrestrial and isinstance(selection, dict) else 0 if observing else self.camera
        field_camera=observing in ('field','field_idle','field_tracking','field_terrestrial')
        tracked=observing in ('outdoor','field_tracking') if observing else self.tracked
        if type(selection) is not dict or selection.get('camera')!=camera or type(camera) is not int or camera not in (0,1):
            raise ValueError('Only the explicitly armed camera may acquire')
        if record['alpaca']['provenance']!='native_http_observation':
            raise PermissionError('Verified native camera required; fixture permission cannot authorize acquisition')
        owner=self.service._first_light.owned_target(record,camera)
        if owner is None: raise PermissionError('Current selected-camera OpenSeestar ownership required')
        if tracked and not self.service._live.owns(record):raise PermissionError('Tracked First Light also requires current mount ownership')
        caps=self.service._capabilities.view(record,self.service._inspector.view(record))
        if set(selection)!=FIELDS or type(selection['duration_seconds']) not in (int,float) or not 0<selection['duration_seconds']<=(max(FIELD_SECONDS) if field_camera else 30 if self.indoor_rehearsal and self.short_qualified else 1) or not math.isfinite(selection['duration_seconds']):
            raise ValueError('Exposure exceeds the current separately armed acquisition limit; qualify a short frame first')
        for key,v in selection.items():
            if key not in ('camera','duration_seconds') and v is not None and (type(v) is not int or v<0):raise ValueError('Invalid acquisition selection')
        device=next(d for d in caps['devices'] if d['device_type']=='camera' and d['number']==camera)
        gain=selection['gain'];lo=device['properties'].get('gainmin',{});hi=device['properties'].get('gainmax',{})
        if gain is not None and lo.get('state')==hi.get('state')=='supported' and not lo['value']<=gain<=hi['value']:
            raise ValueError('Gain is outside current reported limits')
        # Missing current settings mean "leave unchanged", not guessed defaults.
        # Full capability validation below uses fresh GETs before the only setter.
        recovery=preserve_existing and self.buffer_review_required(record)
        if not recovery and not workbench:self.attempts+=1
        self.used=self.attempts>=self.attempt_limit
        self.target=ExposureTarget(camera,owner,deepcopy(selection),deepcopy(caps),
                                   preserve_existing=preserve_existing,full_frame=workbench,
                                   measure_pointing=workbench and not tracked and not field_camera,tracked=tracked,
                                   observing=bool(observing and observing not in ('field','terrestrial')),field_camera=field_camera,
                                   terrestrial=terrestrial);return self.target

    def run(self,record,target,budget):
        from .observatory_session import SessionTransport
        endpoint=AlpacaEndpoint(record['ip'],record['port']);raw=self.factory()
        transport=SessionTransport(self.service,raw);image=None;begun=False;tx=0;baseline={}
        tracked=self.tracked if target.tracked is None else target.tracked
        report=dict(state='checking',camera=target.number,exposure_seconds=target.selection['duration_seconds'],
                    mount_requirement='connected_tracking_on' if tracked else 'stationary_tracking_off',
                    source='synthetic_fixture' if getattr(raw,'fixture_only',None) is True else 'native_alpaca',
                    indoor_rehearsal=self.indoor_rehearsal,celestial_acquisition='not_performed' if self.indoor_rehearsal else 'not_established',
                    exposure_started=False,final_state_verified=False,original_preserved=False,received_at=None)
        with self.service.lock:self.report=report
        began = time.monotonic()
        if target.terrestrial:
            report['stage_seconds'] = {'checking': 0.0}
        def publish(**fields):
            with self.service.lock:report.update(fields)
        def check():
            if budget.cancel.is_set():raise PreviewError('cancelled')
            if time.monotonic()>=budget.deadline:raise PreviewError('timeout')
            with self.service.lock:
                if self.service._stopped or not self.service._preview.matches(self.service._first_light.owned_target(record,target.number),target.owner):
                    raise PreviewError('ownership_lost')
                if tracked or target.observing:
                    mount = self.service._live
                    if (not mount.owns(record) or target.mount_lease is not None
                            and mount._leases.get(record['id']) is not target.mount_lease):
                        raise PreviewError('mount_ownership_lost')
        def state(value):
            with self.service.lock:
                report['state']=value
                if target.terrestrial:
                    report['stage_seconds'][value] = round(time.monotonic()-began, 4)
        telemetry = {}

        def note_read(kind,number,member,value,tx,data):
            if target.field_camera:
                source = 'synthetic_fixture' if raw.fixture_only else 'native_http_observation'
                telemetry[kind,number,member] = (value,datetime.now(timezone.utc).isoformat(),source,
                                                data['ErrorNumber'] or None,tx,data['ServerTransactionID'])

        def get(kind,number,member):
            nonlocal tx
            check()
            if (target.terrestrial and not report['exposure_started']
                    and target.field_stop and target.field_stop.is_set()):
                raise PreviewInterrupted
            tx+=1;path=f'/api/v1/{kind}/{number}/{member}'
            data=_envelope(transport.get(endpoint,path+'?'+urlencode(dict(ClientID=41020,ClientTransactionID=tx)),5),tx)
            if transport.closed is not True:raise PreviewError('socket_closure_unverified')
            check()
            if data['ErrorNumber']:
                note_read(kind,number,member,None,tx,data)
                raise alpaca_error(data['ErrorNumber'])
            if member=='lastexposurestarttime':
                value=data['Value']
                if type(value) is not str or len(value)>40 or not value.isascii():
                    raise PreviewError('invalid_exposure_timestamp')
                return value
            value = _property(data['Value'],(COMMON|PROPERTIES[kind])[member])
            note_read(kind,number,member,value,tx,data)
            return value
        duration = target.selection['duration_seconds']
        read_retry_used = False

        def completion_read(kind, number, member):
            nonlocal read_retry_used
            try:
                return get(kind, number, member)
            except (TimeoutError, ConnectionError, AlpacaError) as error:
                if (not target.field_camera or read_retry_used or transport.closed is not True
                        or isinstance(error, AlpacaError) and str(error) != 'truncated_response'):
                    raise
                # Retry only a read under the original owner and request budget.
                read_retry_used = True
                publish(camera_read_retry_attempted=True)
                value = get(kind, number, member)
                publish(camera_read_retry_verified=True)
                return value

        def capture_identity(previous):
            try:
                reported = completion_read('camera', target.number, 'lastexposurestarttime')
                stamp = exposure_timestamp(reported)
                actual = completion_read('camera', target.number, 'lastexposureduration')
            except (ValueError, OverflowError):
                raise PreviewError('exposure_identity_unverified_after_lost_reply') from None
            sent = exposure_timestamp(report['command_sent_at'])
            upper = min(datetime.now(timezone.utc)+timedelta(seconds=1), sent+timedelta(seconds=6))
            if (stamp <= previous or not sent-timedelta(seconds=1) <= stamp <= upper
                    or not 0 < actual or abs(actual-duration) > min(.1, max(.005, duration*.02))):
                raise PreviewError('exposure_identity_unverified_after_lost_reply')
            return stamp, actual, reported

        def peers(read=get):
            result={}
            for m in ('connected','tracking','slewing'):result['mount_'+m]=read('telescope',0,m)
            if tracked:
                if result['mount_connected'] is not True or result['mount_tracking'] is not True or result['mount_slewing'] is not False:
                    raise PreviewError('tracked_capture_requires_connected_tracking_mount')
            elif result['mount_tracking'] or result['mount_slewing']:raise PreviewError('mount_not_idle')
            if target.observing and result['mount_connected'] is not True:raise PreviewError('mount_ownership_lost')
            result['peer_connected']=read('camera',1-target.number,'connected')
            if result['peer_connected']:
                if target.terrestrial and not self.service._equipment.owner('camera',1-target.number).owns(record):
                    raise PreviewError('other_camera_not_owned')
                result['peer_state']=read('camera',1-target.number,'camerastate')
                if result['peer_state']!=0:raise PreviewError('peer_not_idle')
            return result
        def pointing():
            values={k:get('telescope',0,k) for k in ('altitude','azimuth','alignmentmode','tracking','slewing')}
            if values['alignmentmode']!=0 or values['tracking'] is not False or values['slewing'] is not False:
                raise PreviewError('mount_not_idle')
            values['measured_at']=datetime.now(timezone.utc).isoformat();return values

        def filter_position():
            return get('filterwheel', 0, 'names'), get('filterwheel', 0, 'position')

        def read_filter():
            from .project_history import normalize_band
            names, position = filter_position()
            if not 0 <= position < len(names):
                raise PreviewError('filter_position_not_settled')
            observed = normalize_band(names[position])
            if observed is not None and sum(normalize_band(name) == observed for name in names) != 1:
                raise PreviewError('filter_position_ambiguous')
            return position, names[position]

        try:
            marker=getattr(raw,'fixture_only',None)
            # Both production (False) and synthetic (True) transports declare
            # an actual Boolean. Missing/coerced markers authorize neither.
            if type(marker) is not bool:
                publish(source='unverified');raise PreviewError('invalid_fixture_provenance')
            with self.service.lock:
                check();self.service._begin_hardware();begun=True
            for path in ('/management/v1/configureddevices','/management/apiversions'):
                check();data=_envelope(transport.get(endpoint,path,5),0)
                if data['ErrorNumber']:raise alpaca_error(data['ErrorNumber'])
                if path.endswith('configureddevices'):
                    devices=_devices(data['Value'])
                    if not any(d.device_type=='telescope' and d.number==0 for d in devices) or not all(any(d.device_type=='camera' and d.number==n and matching_camera(d.name,n) for d in devices) for n in (0,1)):
                        raise PreviewError('identity_changed')
                    name=next(d.name for d in devices if d.device_type=='camera' and d.number==target.number)
                    if not any(d['name']==name and d['device_type']=='camera' and d['number']==target.number for d in record['alpaca']['interfaces']):raise PreviewError('identity_changed')
                elif type(data['Value']) is not list or any(type(v) is not int for v in data['Value']) or 1 not in data['Value']:
                    raise PreviewError('unsupported_api_version')
            read = completion_read if target.field_camera else get
            baseline=peers(read);publish(before=dict(baseline))
            values={m:read('camera',target.number,m) for m in CAMERA}
            if values['connected'] is not True or values['camerastate']!=0:raise PreviewError('camera_not_idle_or_disconnected')
            driver = values['driverversion']
            standard_field = (target.field_camera and target.full_frame and target.observing
                              and s30_alpaca_v3(driver, values['interfaceversion']))
            if values['interfaceversion']!=INTERFACE or driver!=DRIVER and not standard_field:
                raise PreviewError('unsupported_camera_driver')
            # Tracking intentionally changes the horizontal encoders. Its own
            # pre/post check requires an owned and tracking, non-slewing mount.
            measure_pointing = target.measure_pointing or (driver != DRIVER and not tracked)
            geometry = tuple(values[m] for m in ('numx','numy','binx','biny','startx','starty'))
            full_frame = (2160, 3840, 1, 1, 0, 0)
            if target.full_frame and (baseline['mount_connected'] and not target.observing
                    or baseline['peer_connected'] and not target.terrestrial
                    or geometry != full_frame or geometry[:2] != (values['cameraxsize'], values['cameraysize'])):
                raise PreviewError('full_frame_telephoto_required' if target.number == 0 else 'full_frame_wide_angle_required')
            # Colour-layout facts can expire while the Human reviews a capture.
            # Read them in this attempt; cached/unsupported CFA is never a basis
            # for reconstruction. Only NotImplemented is an optional absence;
            # disconnection, malformed replies and timeouts still stop preflight.
            cfa={m:None for m in COLOUR}
            for member in COLOUR:
                if member!='sensortype' and cfa['sensortype']!=2:continue
                try:cfa[member]=get('camera',target.number,member)
                except PreviewError as exc:
                    if exc.error_number!=1024:raise
            if cfa['sensortype'] is not None and cfa['sensortype'] not in range(6):raise PreviewError('unknown_sensor_type')
            publish(colour_layout_readback=dict(source='fresh_capture_preflight',observed_at=datetime.now(timezone.utc).isoformat(),**cfa))
            existing=values['imageready'] is True
            if existing and not target.preserve_existing:raise PreviewError('existing_buffer_requires_review')
            caps=deepcopy(target.capabilities);device=next(d for d in caps['devices'] if d['device_type']=='camera' and d['number']==target.number)
            # Current, correlated preflight reads supersede cached connection state.
            # Ownership was rechecked throughout those reads; no lease is inferred.
            device.update(connected=values['connected'],owned=True,driver_version=values['driverversion'])
            for member,v in values.items():device['properties'][member]=dict(state='supported',value=v)
            selection=deepcopy(target.selection)
            current={'bin_x':'binx','bin_y':'biny','start_x':'startx','start_y':'starty','num_x':'numx','num_y':'numy'}
            for key,member in current.items():
                if selection[key] is None:selection[key]=values[member]
            unchanged={'gain':'gain','bin_x':'binx','bin_y':'biny','start_x':'startx','start_y':'starty','num_x':'numx','num_y':'numy','offset':'offset','readout_mode':'readoutmode'}
            if any(selection[k] is not None and selection[k]!=values[m] for k,m in unchanged.items()):
                raise PreviewError('settings_change_requires_separate_authorization')
            checked_selection=dict(selection)
            # These optional settings were just proved unchanged by fresh GETs.
            # Their stale choice lists cannot authorize a change or block a read.
            checked_selection.update(offset=None,readout_mode=None)
            validated=validate(checked_selection,caps)
            if target.full_frame:
                publish(exposure_capabilities={m:values[m] for m in ('exposuremin','exposuremax','exposureresolution')})
                if not validated['valid']:publish(settings_errors=validated['errors'])
            if not validated['valid']:raise PreviewError('current_capabilities_reject_settings')
            publish(gain=values['gain'],before=dict(baseline,camera_connected=True,camera_state=0,image_ready=existing))
            if not target.terrestrial:
                state('storage_check')
                require_space(self.service.directory, 2 if existing else 1)
            if target.field_stop and target.field_stop.is_set():
                publish(state='cancelled_before_start')
                return
            if existing:
                state('preserving_existing');check();tx+=1
                old_image=self.image_factory(endpoint,target.number,cancel=budget.cancel)
                old=budget.call(old_image,'GET',endpoint,f'/api/v1/camera/{target.number}/imagearray',5,
                    lambda t:old_image.get_image(endpoint,f'/api/v1/camera/{target.number}/imagearray',t,client_id=41020,transaction=tx))
                check()
                with self.service.lock:
                    retained = self.transient.get(target.number)
                own_preview = (retained is not None
                               and self.service._preview.matches(retained.owner, target.owner)
                               and retained.matches(old))
                prior_digest = hashlib.sha256(old.data).hexdigest()
                old_id=uuid4().hex;received=datetime.now(timezone.utc).isoformat()
                old_original = None
                if not own_preview and target.prior_original:
                    store = CaptureStore(self.service.directory)
                    try:
                        with store.root() as fd:
                            prior, prior_metadata = store.image(fd,target.prior_original)
                    except (OSError, CaptureError):
                        pass
                    else:
                        if (prior_metadata.get('camera') == target.number
                                and (prior.width,prior.height,prior.element.format,prior.channels) ==
                                    (old.width,old.height,old.element.format,old.channels) and prior.data == old.data):
                            old_id = target.prior_original
                            old_original = {'sha256': prior_digest}
                        del prior
                if not own_preview and old_original is None:
                    # The current settings cannot establish prior exposure metadata.
                    try:
                        if target.terrestrial:
                            require_space(self.service.directory, 1)
                        old_original=preserve(self.service.directory,old,old_id,check,
                            dict(source=report['source'],model='Seestar S30 Pro',received_at=received,
                                 captured_at=None,requested_exposure_seconds=None,gain=None),camera=target.number)
                        if not target.terrestrial:
                            save_display(self.service.directory,old_id,display_png(old,check))
                    except OSError:raise PreviewError('existing_buffer_preservation_failed') from None
                publish(prior_buffer_digest=prior_digest)
                if own_preview:
                    publish(existing_buffer_is_preview=True)
                else:
                    publish(existing_buffer_preserved=True,existing_buffer_capture_id=old_id,
                            existing_buffer_original=old_original,existing_buffer_received_at=received)
                del old,old_image
                if target.field_stop and target.field_stop.is_set():
                    publish(state='cancelled_before_start')
                    return
                if peers()!=baseline:raise PreviewError('state_changed_after_buffer_preservation')
                if (get('camera',target.number,'connected') is not True or get('camera',target.number,'camerastate')!=0
                        or get('camera',target.number,'imageready') is not True):
                    raise PreviewError('buffer_state_changed_after_preservation')
            if target.field_camera and baseline['peer_connected'] and not target.terrestrial:
                raise PreviewError('Independent acquisition requires exclusive Camera 0.')
            if target.field_camera and not target.observing and baseline['mount_connected']:
                raise PreviewError('Stationary capture without mount ownership requires the mount disconnected.')
            if measure_pointing:publish(pointing_before=pointing())
            if target.field_stop and target.field_stop.is_set():
                publish(state='cancelled_before_start')
                return
            can_abort = target.field_camera and get('camera',target.number,'canabortexposure')
            if driver!=DRIVER and not can_abort:
                raise PreviewError('stationary_capture_requires_abort_capability')
            previous_start = None
            if target.field_camera:
                try:
                    previous_start = exposure_timestamp(get('camera', target.number, 'lastexposurestarttime'))
                except (TimeoutError, ConnectionError, ValueError, OverflowError):
                    # An unsupported timestamp still allows normal acknowledged acquisition.
                    pass
                if target.field_stop and target.field_stop.is_set():
                    publish(state='cancelled_before_start')
                    return
            field_filter = None
            if target.field_camera and target.number == 0:
                if target.requested_filter is None:
                    # Keep the legacy, current-filter capture contract.
                    try:
                        names, position = filter_position()
                    except PreviewError:
                        pass
                    else:
                        if not 0 <= position < len(names):
                            raise PreviewError('filter_position_not_settled')
                        field_filter = (position, names[position])
                else:
                    from .project_history import normalize_band
                    band = {'ircut': 'IR/CUT', 'lp': 'LP'}[target.requested_filter]
                    # The capture owns the instrument. Read the wheel after the
                    # rest of preflight, just before the guarded exposure request.
                    try:
                        field_filter = read_filter()
                    except (ValueError, OSError) as error:
                        reason = f'Cannot verify the requested {band} filter. Check the wheel and retry.'
                        publish(filter_error=reason)
                        raise PreviewError(reason) from error
                    publish(filter_before=field_filter[1])
                    if normalize_band(field_filter[1]) != target.requested_filter:
                        reason = f'Requested {band}, but the wheel reports {field_filter[1]}. Check the wheel and retry.'
                        publish(filter_error=reason)
                        raise PreviewError(reason)
            check();tx+=1;state('starting')
            dispatched_at = None
            admit_visit = None

            def mark_dispatched():
                nonlocal dispatched_at
                # Once bytes may have left, an ambiguous acknowledgement is never retried.
                dispatched_at = time.monotonic()
                publish(exposure_started=True, exposure_acknowledged=False,
                        command_sent_at=datetime.now(timezone.utc).isoformat())

            def before_send(prepare_write):
                def commit():
                    prepare_write()
                    mark_dispatched()

                if admit_visit is None:
                    commit()
                elif not admit_visit(commit):
                    raise PreviewInterrupted

            @contextmanager
            def start_guard():
                nonlocal admit_visit
                # Read authoritative programme evidence before taking the
                # equipment and Stop locks. The returned guard commits locally.
                if target.field_stop.is_set():
                    raise PreviewInterrupted
                if target.visit_admission is not None:
                    admit_visit = target.visit_admission(duration)
                    if admit_visit is None:
                        raise PreviewInterrupted
                # The socket is ready. Hold ownership and Stop through the
                # bounded request write, with acknowledgement outside these locks.
                with self.service.lock, target.field_stop.dispatch:
                    if target.field_stop.is_set():
                        raise PreviewInterrupted
                    check()
                    deadline = min(budget.deadline, target.owner.lease['expires_at'])
                    if target.mount_lease is not None:
                        deadline = min(deadline, target.mount_lease['expires_at'])
                    yield deadline

            dispatch_options = {}
            if target.field_stop is not None:
                dispatch_options = dict(write_guard=start_guard, before_send=before_send)
            else:
                mark_dispatched()
            body=urlencode(dict(ClientID=41020,ClientTransactionID=tx,Duration=duration,Light='true'))
            start_path=f'/api/v1/camera/{target.number}/startexposure'
            start_unconfirmed = False

            def send_start(timeout):
                try:
                    return raw._exchange(endpoint,'PUT',start_path,timeout,body,**dispatch_options)
                except PreviewInterrupted:
                    # The transport closed without sending a command.
                    return None

            try:
                data = transport.call('PUT',endpoint,start_path,5,send_start)
                if data is None:
                    raise PreviewInterrupted
                response = ack(data, tx)
            except (TimeoutError, ConnectionError, AlpacaError) as error:
                if (not report['exposure_started'] or not target.field_camera
                        or previous_start is None or transport.closed is not True
                        or isinstance(error, AlpacaError) and str(error) not in ('invalid_ack', 'truncated_response')):
                    raise
                start_unconfirmed = True
                publish(state='checking_interrupted_exposure')
            else:
                if transport.closed is not True:raise PreviewError('socket_closure_unverified')
                if response['ErrorNumber']:raise alpaca_error(response['ErrorNumber'])
                publish(exposure_acknowledged=True)
                state('exposing')
            ready=False
            ready_before_duration = False
            seen_pending = False
            # An explicit indoor gate allows longer exposures without increasing
            # GET polling or request budgets. Cancellation never starts another frame.
            if self.indoor_rehearsal and target.selection['duration_seconds']>1:
                if budget.cancel.wait(target.selection['duration_seconds']):raise PreviewError('cancelled')
                check()
            # Query at a bounded cadence; only the owned in-flight exposure can be aborted.
            window = max(10, math.ceil(target.selection['duration_seconds'])+7) if target.field_camera else 10
            complete = False
            for cycle in range(window*2 if target.terrestrial else window):
                period = min(.2,duration) if target.terrestrial and cycle==0 else (
                    .5 if target.terrestrial or not target.field_camera else 1.)
                if budget.cancel.wait(period):raise PreviewError('cancelled')
                status=completion_read('camera',target.number,'camerastate');ready=completion_read('camera',target.number,'imageready')
                publish(completion_checks=cycle+1)
                if status not in (0,1,2,3,4):raise PreviewError('camera_error_state')
                if not ready or status != 0:
                    seen_pending = True
                if ready and status == 0:
                    eligible = not target.survey_frame or time.monotonic() >= dispatched_at + duration
                    if eligible:
                        complete = True
                        break
                    ready_before_duration = True
                if can_abort and target.field_abort and target.field_abort.is_set() and status in (1,2):
                    if start_unconfirmed:
                        publish(abort_waiting_for_exposure_verification=True)
                        continue
                    check()
                    tx+=1
                    abort_path=f'/api/v1/camera/{target.number}/abortexposure'
                    abort_body=urlencode(dict(ClientID=41020,ClientTransactionID=tx))
                    publish(abort_dispatched=True)
                    response=ack(transport.call('PUT',endpoint,abort_path,5,
                        lambda t:raw._exchange(endpoint,'PUT',abort_path,t,abort_body)),tx)
                    if not transport.closed or response['ErrorNumber']:raise PreviewError('abort_unverified')
                    for _ in range(5):
                        if get('camera',target.number,'camerastate')==0:break
                        if budget.cancel.wait(.4):raise PreviewError('cancelled')
                    else:raise PreviewError('abort_idle_unverified')
                    if peers()!=baseline or get('camera',target.number,'connected') is not True:
                        raise PreviewError('post_abort_state_changed')
                    publish(state='aborted',final_state_verified=True,abort_verified=True)
                    return
            if not complete:raise PreviewError('completion_timeout')
            if target.survey_frame:
                publish(survey_readiness=dict(ready_before_duration=ready_before_duration, pending_seen=seen_pending,
                                              seconds=round(time.monotonic()-dispatched_at,3)))
            if (target.terrestrial and not start_unconfirmed and target.field_abort
                    and target.field_abort.is_set()):
                # A completed preview still in the camera can wait. Leave the
                # buffer untouched; the next capture will protect it if unknown.
                if (peers(completion_read)!=baseline
                        or completion_read('camera',target.number,'connected') is not True
                        or completion_read('camera',target.number,'camerastate')!=0):
                    raise PreviewError('post_state_changed')
                publish(state='preview_yielded',final_state_verified=True)
                return
            measured_identity = capture_identity(previous_start) if start_unconfirmed else None
            if measured_identity is not None and peers(completion_read) != baseline:
                raise PreviewError('exposure_identity_unverified_after_lost_reply')
            def read_image():
                nonlocal image, tx
                check()
                tx += 1
                image = self.image_factory(endpoint,target.number,cancel=budget.cancel)
                path = f'/api/v1/camera/{target.number}/imagearray'
                return budget.call(image,'GET',endpoint,path,5,
                                   lambda t: image.get_image(endpoint,path,t,client_id=41020,transaction=tx))

            survey_identity = None
            if target.survey_frame and previous_start is not None and seen_pending:
                try:
                    survey_identity = capture_identity(previous_start)
                except (PreviewError, OverflowError):
                    pass
            state('transferring')
            try:
                pixels = read_image()
            except (TimeoutError, ConnectionError):
                if (not target.field_camera or image is None or image.closed is not True
                        or peers(completion_read) != baseline
                        or completion_read('camera',target.number,'connected') is not True
                        or completion_read('camera',target.number,'camerastate') != 0
                        or completion_read('camera',target.number,'imageready') is not True):
                    raise
                # The only retry is the read of the same completed buffer.
                publish(image_transfer_retry_attempted=True)
                pixels = read_image()
                publish(image_transfer_retry_verified=True)
            if target.survey_frame:
                prior = report.get('prior_buffer_digest')
                def survey_delay(seconds):
                    if target.field_stop and target.field_stop.is_set():
                        return False
                    if budget.cancel.wait(seconds):
                        raise PreviewError('cancelled')
                    return not (target.field_stop and target.field_stop.is_set())

                def survey_ready():
                    if peers(completion_read) != baseline:
                        raise PreviewError('post_state_changed')
                    return (completion_read('camera',target.number,'camerastate') == 0 and
                            completion_read('camera',target.number,'imageready'))

                # Keep this pointing and exposure while a driver publishes the
                # newly completed buffer. An unchanged digest is still unverified.
                pixels, observed = read_survey_buffer(pixels, prior, read_image,
                                                      ready=survey_ready, delay=survey_delay)
                publish(survey_transfer=dict(prior=prior, reads=observed))
            received_at=datetime.now(timezone.utc).isoformat();received_mono=self.service._preview.clock()
            check()
            if measured_identity is not None:
                if (capture_identity(previous_start) != measured_identity
                        or completion_read('camera', target.number, 'camerastate') != 0
                        or completion_read('camera', target.number, 'imageready') is not True):
                    raise PreviewError('exposure_identity_unverified_after_lost_reply')
                publish(exposure_completion_reconciled=True)
            if (pixels.width,pixels.height)!=(values['numx'],values['numy']):raise PreviewError('image_geometry_changed')
            if target.full_frame and pixels.element.format!='<H':raise PreviewError('capture_bit_depth_changed')
            identifier=uuid4().hex
            metadata=dict(source=report['source'],model='Seestar S30 Pro',requested_exposure_seconds=target.selection['duration_seconds'],
                          gain=values['gain'],command_sent_at=report['command_sent_at'],received_at=received_at,captured_at=None)
            # Persist only settings already verified by this bounded preflight; no new GETs.
            metadata.update(offset=values['offset'],readout_mode=values['readoutmode'],bin_x=values['binx'],bin_y=values['biny'],start_x=values['startx'],start_y=values['starty'])
            verify_timing = target.field_camera and not target.terrestrial and target.full_frame
            device_start = None
            if target.full_frame:
                timing_readback = {}
                for member in EXPOSURE_METADATA:
                    try:
                        value=get('camera',target.number,member)
                        timing_readback[member] = {'value': value}
                        if member=='lastexposureduration' and 0<value<=(max(FIELD_SECONDS) if target.field_camera else 1):
                            metadata['actual_exposure_seconds']=value
                        if member=='lastexposurestarttime':
                            if verify_timing:
                                device_start = value
                                continue
                            date=datetime.fromisoformat(value.replace('Z','+00:00'))
                            if date.tzinfo is None:date=date.replace(tzinfo=timezone.utc)
                            sent=datetime.fromisoformat(report['command_sent_at'])
                            if abs((date-sent).total_seconds())<=5:
                                metadata['captured_at']=date.astimezone(timezone.utc).isoformat()
                    except (ValueError, OverflowError, TimeoutError, ConnectionError) as failure:
                        timing_readback[member] = {'unavailable':getattr(failure,'reason','invalid_value'), 'error_number':getattr(failure,'error_number',None)}
                publish(exposure_timing_readback=timing_readback)
                metadata['driver_version'] = values['driverversion']
                if target.terrestrial or not target.field_camera:
                    metadata['imaging_mode'] = 'terrestrial'
            if measured_identity is not None:
                captured_at, actual_duration, device_start = measured_identity
                metadata.update(actual_exposure_seconds=actual_duration, captured_at=captured_at.isoformat())
            if verify_timing:
                try:
                    if previous_start is None and not seen_pending:
                        raise ValueError('The camera did not establish a new exposure.')
                    start = bound_exposure_start(device_start, metadata['command_sent_at'],
                                                 received_at, metadata.get('actual_exposure_seconds'),
                                                 previous_start)
                except (ValueError, OverflowError):
                    # Preserve the raster and request even if its device
                    # timing does not identify this particular exposure.
                    metadata.pop('actual_exposure_seconds', None)
                    metadata['captured_at'] = None
                else:
                    metadata['captured_at'] = start.isoformat(timespec='microseconds' if '.' in device_start else 'seconds')
                publish(exposure_timing_verified=metadata['captured_at'] is not None)
            if target.full_frame:
                publish(actual_exposure_seconds=metadata.get('actual_exposure_seconds'),
                        captured_at=metadata['captured_at'])
            if target.requested_filter is not None:
                try:
                    after_filter = read_filter()
                except (ValueError, OSError):
                    after_filter = None
                publish(filter_after=after_filter[1] if after_filter else None)
                if after_filter == field_filter:
                    metadata['filter_name'] = field_filter[1]
                else:
                    ending = f'the wheel reports {after_filter[1]}' if after_filter else 'wheel readback is unavailable'
                    publish(filter_error=f'Cannot verify {band} for this exposure. Before capture the wheel '
                                         f'reported {field_filter[1]}, and afterward {ending}. Original retained.')
            elif field_filter:
                try:
                    after_filter = get('filterwheel',0,'position')
                except PreviewError:
                    after_filter = None
                if after_filter == field_filter[0]:
                    metadata['filter_name'] = field_filter[1]
                else:
                    publish(warning='filter_position_changed_or_unavailable')
            offsets=[cfa[k] for k in ('bayeroffsetx','bayeroffsety')]
            if (pixels.channels==1 and cfa['sensortype']==2 and values['binx']==values['biny']==1
                    and all(type(v) is int and v in (0,1) for v in offsets)):
                metadata.update(bayer_pattern='RGGB',bayer_offset_x=(offsets[0]+values['startx'])%2,
                                bayer_offset_y=(offsets[1]+values['starty'])%2,bayer_source='alpaca_sensor_type_and_offsets')
            digest = hashlib.sha256(pixels.data).hexdigest()
            if (target.full_frame or target.terrestrial) and report.get('prior_buffer_digest') == digest:
                same_with_identity = False
                if survey_identity is not None:
                    try:
                        identity = capture_identity(previous_start)
                    except (PreviewError, OverflowError):
                        pass
                    else:
                        stamp, actual, _ = identity
                        same_with_identity = (survey_identity == identity and
                                              metadata['captured_at'] == stamp.isoformat() and
                                              metadata['actual_exposure_seconds'] == actual)
                if not same_with_identity:
                    publish(warning='capture_identity_unverified')
                else:
                    publish(survey_identical_with_timing=True)
            save_failed = False
            if not target.terrestrial:
                state('saving')
                try:
                    original=preserve(self.service.directory,pixels,identifier,check,metadata,camera=target.number)
                except (CaptureError,OSError):
                    save_failed = True
                else:
                    publish(original_preserved=True,original=original,capture_id=identifier,received_at=received_at)
            state('verifying')
            after=peers(completion_read)
            connected=completion_read('camera',target.number,'connected')
            status=completion_read('camera',target.number,'camerastate')
            gain=completion_read('camera',target.number,'gain')
            if after!=baseline or connected is not True or status!=0 or gain!=values['gain']:
                raise PreviewError('post_state_changed')
            if target.field_stop is not None:
                with self.service.lock:
                    owners = [self.service._equipment.owner('camera', target.number)]
                    if after['mount_connected']:
                        owners.append(self.service._live)
                    if after['peer_connected'] and target.terrestrial:
                        owners.append(self.service._equipment.owner('camera', 1-target.number))
                    for owner in owners:
                        if owner.owns(record):
                            link = owner.links[record['id']]
                            link.update(connected=True, observed_at=datetime.now(timezone.utc).isoformat(),
                                        source='native_http_observation')
                            owner._renew(record, link)
            if measure_pointing:
                after_pointing=pointing()
                publish(pointing_after=after_pointing)
                if target.full_frame:
                    before_pointing=report['pointing_before']
                    az=(after_pointing['azimuth']-before_pointing['azimuth']+180)%360-180
                    if abs(az)>.02 or abs(after_pointing['altitude']-before_pointing['altitude'])>.02:
                        raise PreviewError('mount_position_changed_during_capture')
            publish(after=dict(after,camera_connected=connected,camera_state=status,gain=gain),final_state_verified=True)
            if save_failed:
                state('saving')
                raise PreviewError('local_save_failed')
            if target.terrestrial:
                if report.get('warning') == 'capture_identity_unverified':
                    # Ready may still describe the preceding raster. Keep the
                    # last verified frame and let the owner continue preview.
                    publish(state='preview_unchanged')
                    return
                if target.survey_frame:
                    from .survey_display import exposure_quality
                    publish(survey_quality=exposure_quality(pixels))
                state('rendering')
                png = display_png(pixels,check,colour=metadata,display_side=PREVIEW_SIDE)
                if len(png)>MAX_PNG_BYTES:raise PreviewError('response_limit')
                with self.service.lock:
                    check()
                    self.transient[target.number] = TransientFrame(target.owner, identifier, pixels, metadata, png)
                    report.update(state='complete', transient=True,capture_id=identifier,received_at=received_at)
                return
            state('validating');stats=statistics(pixels,check);publish(statistics=stats)
            state('rendering')
            png=display_png(pixels,check,colour=metadata)
            state('rendered')
            publish(colour_preview=pixels.channels==3 or colour_ready(metadata),display_transform=display_description(pixels,metadata))
            if len(png)>MAX_PNG_BYTES:raise PreviewError('response_limit')
            try:save_display(self.service.directory,identifier,png)
            except OSError:publish(preview_save_warning='Original pixels saved; display-copy file could not be saved. Reopen from local history.')
            check()
            # A newly verified stationary frame is scoped to this owner and
            # exposure. A formal reusable First Light qualification still
            # requires the labelled, previously qualified driver.
            receipt=Qualification(endpoint,target.number,name,INTERFACE,driver,pixels.element.format,pixels.channels) if driver==DRIVER else None
            owner=replace(target.owner,qualification=receipt)
            frame=dict(png=png,digest=hashlib.sha256(pixels.data).digest(),layout=(pixels.width,pixels.height,pixels.element.format),first_seen=received_mono,metadata=dict(id=identifier,width=pixels.width,height=pixels.height,captured_at=None,received_at=received_at,statistics=stats,original_preserved=True,display_transform=display_description(pixels,metadata)))
            with self.service.lock:
                check()
                self.service._preview._slots[target.number]=PreviewSlot(owner,dict(state='available',acquired=True,source=report['source']),frame)
                report.update(state='inconclusive_identity' if report.get('warning') else
                              'complete' if stats['varies'] else 'inconclusive_constant_pixels',received_at=frame['metadata']['received_at'])
                if self.indoor_rehearsal and target.selection['duration_seconds']<=1 and report['final_state_verified']:
                    self.short_qualified=True
            # This single result does not mint a reusable image-transfer receipt.
        except PreviewInterrupted:
            publish(state='cancelled_before_start')
        except Exception as error:
            failed_stage = report['state']
            publish(state='error', error_stage=failed_stage,
                    error=str(error) if isinstance(error,(PreviewError,AlpacaError)) else 'timeout' if isinstance(error,TimeoutError) else 'local_storage_unavailable' if failed_stage=='storage_check' else 'local_save_failed' if failed_stage=='saving' else 'acquisition_failed',
                    error_number=getattr(error,'error_number',None))
        finally:
            with self.service.lock:
                if target.terrestrial:
                    report['stage_seconds']['done'] = round(time.monotonic()-began, 4)
                for (kind,number,member),(value,stamp,source,error,client_tx,server_tx) in telemetry.items():
                    self.service._inspector.record_readback(record,kind,number,member,value,stamp,source,
                        error=error,client_tx=client_tx,server_tx=server_tx)
                report['request_count']=budget.requests
                if report['exposure_started'] and not report['final_state_verified']:
                    self.service._session.safety=True
                    report['recovery']='The exposure outcome could not be verified. Check the camera state before another exposure.'
                if begun:self.service._end_hardware()

# SPDX-License-Identifier: GPL-3.0-or-later
"""Plan and collect bounded terrestrial surveys through the shared Observe owner."""

from copy import deepcopy
from math import ceil, copysign
import os
from threading import Event, Lock
from time import monotonic
from uuid import uuid4

from .clear_horizon import _identity
from .horizon import finite
from .survey import difference

SURVEY_SECONDS = (.05, .2, 1, 5)

MAX_FRAMES = 32
TARGET_MARGIN = 1.2


def survey_points(start, span, low, high, step):
    if not all(finite(value, *limits) for value, limits in (
            (start, (0, 359.999999)), (span, (0, 360)),
            (low, (0, 80)), (high, (0, 80)), (step, (5, 30)))) or low > high:
        raise ValueError('Choose valid encoder bearings, elevations and spacing inside the supported mount range.')
    columns, rows = ceil(span / step), ceil((high - low) / step)
    count = (columns + (span < 360)) * (rows + 1)
    if count > MAX_FRAMES:
        raise ValueError(f'Use at most {MAX_FRAMES} frames per pass. Survey additional sectors in a separate pass.')
    bearings = [(start + span * i / max(1, columns)) % 360 for i in range(columns + (span < 360))]
    return [(az, low + (high - low) * j / max(1, rows))
            for j in range(rows + 1) for az in (bearings if j % 2 == 0 else reversed(bearings))]


def validate_survey_capture(value):
    """Validate metadata associated with a newly preserved Wide Angle original."""
    fields = {'run_id', 'index', 'total', 'site', 'placement', 'instrument', 'conditions',
              'environment', 'before', 'after'}
    if type(value) is not dict or not fields <= set(value) <= fields | {'grid', 'quality'}:
        raise ValueError('Invalid survey capture receipt.')
    from .captures import ID
    if (not isinstance(value['run_id'], str) or not ID.fullmatch(value['run_id'])
            or not _identity(value['site']) or not _identity(value['placement']) or not _identity(value['instrument'])
            or not _identity(value['conditions']) or value['environment'] not in ('indoor', 'outdoor')
            or type(value['index']) is not int or type(value['total']) is not int
            or not 1 <= value['index'] <= value['total'] <= MAX_FRAMES):
        raise ValueError('Invalid survey capture identity.')
    for pose in (value['before'], value['after']):
        if (type(pose) is not list or len(pose) != 2
                or not finite(pose[0], 0, 360) or not finite(pose[1], 0, 80)):
            raise ValueError('Survey capture does not have a valid Alt/Az encoder pose.')
    if abs(difference(value['before'][0], value['after'][0])) > .03 or abs(value['before'][1]-value['after'][1]) > .03:
        raise ValueError('Mount position changed during the survey exposure.')
    if 'grid' in value:
        grid = value['grid']
        if not isinstance(grid,list) or len(grid)!=5:
            raise ValueError('Invalid saved survey grid.')
        points = survey_points(*grid)
        if len(points)!=value['total']:
            raise ValueError('Capture count does not agree with the saved survey grid.')
        target_az, target_alt = points[value['index']-1]
        if (abs(difference(value['before'][0],target_az))>TARGET_MARGIN or
                abs(value['before'][1]-target_alt)>TARGET_MARGIN):
            raise ValueError('The encoder pose does not match the saved survey position.')
    if 'quality' in value:
        quality = value['quality']
        if (type(quality) is not dict or set(quality) != {'p02','p50','p998','full_scale_fraction'}
                or not all(finite(quality[k],0,65535) for k in ('p02','p50','p998'))
                or not quality['p02'] <= quality['p50'] <= quality['p998']
                or not finite(quality['full_scale_fraction'],0,1)):
            raise ValueError('Invalid measured exposure statistics.')
    return value


class EncoderMove:
    """A survey target expressed as an intent for the existing steering watchdog."""

    def __init__(self, axis, goal, origin):
        self.axis = axis
        self.goal = goal
        self.origin = origin
        self.pose = origin
        self.ended = Event()
        self.lock = Lock()
        self.deadline = monotonic() + 120

    def error(self, pose):
        if self.axis == 0:
            return difference(self.goal, pose['azimuth'])
        return self.goal - pose['altitude']

    def position(self, pose):
        with self.lock:
            self.pose = pose

    def read(self):
        with self.lock:
            error = self.error(self.pose)
            initial = self.error(self.origin)
            if (self.ended.is_set() or monotonic() >= self.deadline or abs(error) <= .38
                    or error * initial <= 0 or self.axis == 0 and abs(error - initial) > 180):
                return None
            speed = min(.60, max(.055, abs(error) / 14))
            return (copysign(speed, error), 0) if self.axis == 0 else (0, copysign(speed, error))


def verified_pose(adapter):
    pose = adapter.observe_mount()
    if (adapter.arm_readback(pose) != 'away' or pose.get('atpark') is not False
            or not finite(pose.get('azimuth'), 0, 360)):
        raise PermissionError('Open the arm in Alt/Az and verify it is stationary with tracking off.')
    return pose


def start(observing, request):
    from .acquisition import require_space
    from .preview import PreviewError
    from .storage import area_fd
    from .alpaca_observing import AlpacaCamera
    from .camera_observation import wide_camera_identity

    adapter = observing.adapter
    if (not isinstance(adapter, AlpacaCamera) or observing.state['phase'] not in ('ready', 'stopped')
            or adapter.tracked or adapter.unsafe() or not wide_camera_identity(adapter.record)
            or request['clear_of_sun'] is not True):
        raise PermissionError('Connect an idle S30 Pro and confirm the camera and movement path are clear of the Sun.')
    if type(request['seconds']) not in (int, float) or request['seconds'] not in SURVEY_SECONDS:
        raise ValueError('Select a supported wide-angle exposure.')
    if (not all(_identity(request[key]) for key in ('site', 'placement', 'conditions'))
            or request['environment'] not in ('indoor', 'outdoor')):
        raise ValueError('Identify the site, telescope placement and capture conditions.')
    grid = request['grid']
    existing = {}
    resume = request.get('resume')
    if resume is not None:
        from .captures import CaptureStore, ID
        if not isinstance(resume,str) or not ID.fullmatch(resume):
            raise ValueError('Choose an existing capture from the interrupted pass.')
        if grid is not None:
            raise ValueError('A continued pass uses its original grid.')
        library = CaptureStore(observing.telescope.directory)
        with library.root() as fd:
            _, meta, _, _ = library.metadata(fd,resume)
        receipt = meta.get('survey') or {}
        grid = receipt.get('grid')
        if not grid or any(receipt.get(key)!=request[key] for key in ('site','placement','conditions','environment')) or receipt.get('instrument')!=adapter.key:
            raise PermissionError('Continue with the original site, placement, conditions and instrument.')
        inventory = library.list(survey_run=receipt['run_id'])
        if inventory['truncated']:
            raise ValueError('The full pass could not be verified within the capture inventory. Preserve the files and start a new covering pass.')
        for frame in inventory['captures']:
            saved = frame['survey']
            if saved.get('grid') != grid or any(saved.get(key) != receipt.get(key) for key in
                    ('site','placement','conditions','environment','instrument','total')) or saved['index'] in existing:
                raise ValueError('Conflicting capture receipts. Preserve the originals and review the pass.')
            existing[saved['index']] = dict(id=frame['id'], **saved)
        if not any(row['id']==resume for row in existing.values()):
            raise ValueError('The supporting original is unavailable.')
    if grid is None:
        points = [None]
    else:
        if request['environment'] != 'indoor':
            raise PermissionError('Automated surveys are qualified on the indoor bench. Outdoors, capture at the current pose.')
        if type(grid) is not list or len(grid) != 5:
            raise ValueError('Choose the encoder start bearing, span, elevations and spacing.')
        points = survey_points(*grid)
    remaining = len(points)-len(existing)
    if not remaining:
        raise ValueError('Every planned position already has a verified capture.')
    try:
        require_space(observing.telescope.directory, remaining)
    except PreviewError as error:
        raise ValueError('Insufficient capture storage. Free space or choose a smaller pass.') from error
    captures = area_fd(observing.telescope.directory, 'captures')
    try:
        space = os.fstatvfs(captures)
        if space.f_files and space.f_favail < 2*remaining:
            raise ValueError('Insufficient file slots to preserve the survey originals and receipts.')
    finally:
        os.close(captures)
    run = dict(run_id=receipt['run_id'] if resume else uuid4().hex, total=len(points), site=request['site'],
               placement=request['placement'], instrument=adapter.key, conditions=request['conditions'],
               environment=request['environment'])
    if grid is not None:run['grid']=grid
    observing.publish(phase='survey_capture', status='Checking mount and Wide Angle camera', error=None,
                      survey_capture={**run, 'state':'running', 'completed':list(existing.values()), 'current':None, 'error':None},
                      hardware_prepared=False, acquired_target=None)
    observing.start(collect, observing, adapter, points, run, request['seconds'], existing)
    return observing.snapshot()


def collect(observing, adapter, points, run, seconds, existing=None):
    completed = list((existing or {}).values())
    current = None
    error = None
    diagnostics = []
    service = observing.telescope
    adapter.abort.clear()

    def progress(state='running'):
        observing.publish(survey_capture={**run, 'state':state, 'completed':deepcopy(completed),
                                          'current':current, 'error':error, 'diagnostics':deepcopy(diagnostics)})

    try:
        pose = verified_pose(adapter)
        if observing.stop.is_set():
            return
        adapter._action('session_wide_camera_connect')
        for index, current in enumerate(points, 1):
            if existing and index in existing:
                continue
            if observing.stop.is_set():
                break
            progress()
            if current is not None:
                for axis, target in enumerate(current):
                    if observing.stop.is_set():
                        break
                    intent = EncoderMove(axis, target, pose)
                    if abs(intent.error(pose)) > .38:
                        observing.publish(phase='nudging', status=f'Moving to survey position {index} of {len(points)}')
                        moved = adapter.steer(intent, preview_camera=1)
                        if not moved:
                            raise RuntimeError('The mount did not report a verified stop.')
                        pose = moved
                        if not observing.stop.is_set() and abs(intent.error(pose)) > TARGET_MARGIN:
                            raise RuntimeError('Mount stopped short of the survey position. Check the encoders before continuing.')
            if observing.stop.is_set():
                break
            observing.publish(phase='survey_capture', status=f'Capturing survey frame {index} of {len(points)}')
            before = verified_pose(adapter)
            for attempt in range(1, 3):
                result = adapter.capture_frame(seconds, camera=1, terrestrial=True, survey_frame=True)
                if result and ('survey_readiness' in result or 'survey_transfer' in result):
                    diagnostics.append(dict(index=index, attempt=attempt,
                        readiness=result.get('survey_readiness'), transfer=result.get('survey_transfer'),
                        acknowledged=result.get('exposure_acknowledged'), state=result.get('state')))
                if (not result or result.get('state') != 'preview_unchanged'
                        or observing.stop.is_set() or attempt == 2):
                    break
                # Only restart a positively acknowledged, verified idle capture.
                # No additional movement or blind retry after ambiguous dispatch.
                if not result.get('exposure_acknowledged') or not result.get('final_state_verified'):
                    break
                again = verified_pose(adapter)
                if (abs(difference(again['azimuth'], before['azimuth'])) > .03
                        or abs(again['altitude'] - before['altitude']) > .03):
                    raise RuntimeError('Mount position changed before the camera retry.')
                observing.publish(status=f'Rechecking the camera at survey position {index}')
            if not result:
                if observing.stop.is_set():
                    break
                raise RuntimeError('The camera did not supply a completed survey frame.')
            if result.get('state') == 'preview_unchanged':
                raise RuntimeError('Camera returned the previous image. Change the view or exposure and start a partial pass.')
            pose = verified_pose(adapter)
            receipt = validate_survey_capture({**run, 'index':index,
                'before':[before['azimuth'], before['altitude']], 'after':[pose['azimuth'], pose['altitude']]})
            quality = result.get('survey_quality')
            if quality is not None:
                receipt['quality'] = quality
            saved = service._acquisition.save_preview(adapter.key, result['capture_id'], survey=receipt)
            completed.append(dict(id=saved['capture_id'], **receipt))
            progress()
    except (OSError, ValueError, RuntimeError) as exc:
        error = str(exc)
    finally:
        try:
            if not adapter.unsafe(terrestrial_camera=1) and service._equipment.owner('camera', 1).owns(adapter.record):
                adapter._action('session_wide_camera_disconnect')
        except (OSError, ValueError, RuntimeError) as exc:
            error = str(exc)
        current = None
        if adapter.unsafe() or service._equipment.owner('camera', 1).owns(adapter.record):
            error = error or 'Wide Angle release or mount position could not be verified. Use Equipment recovery.'
            progress('recovery_required')
            observing.publish(phase='action_required', status=None, error=error, tracking=None)
        else:
            progress('interrupted' if error or observing.stop.is_set() else 'complete')
            observing.publish(phase='ready', status='Survey capture finished', error=error)

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit image-status reads and one supervised qualification in the current owner."""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import time
from uuid import uuid4

from .alpaca import AlpacaDevice, AlpacaEndpoint, ReadPermit, confirmation_token, property_path
from .equipment_inspector import _identity
from .first_light import DRIVER, INTERFACE, ImageTransport, matching_camera
from .first_light_qualification import QualificationRun, plan, request_path
from .preview import (CAMERA_ROLES, FRESH_SECONDS, RETAIN_SECONDS, MAX_PNG_BYTES,
                      PreviewError, PreviewSlot, alpaca_error, display_png)

MEMBERS = ('connected', 'camerastate', 'interfaceversion', 'driverversion', 'imageready')


@dataclass(frozen=True)
class StatusTarget:
    profile_id: str
    number: int
    identity: tuple
    epoch: str
    owner: object = None
    qualification: object = None
    lease: object = None


class FirstLightSession:
    def __init__(self, service, preview, candidates=()):
        if (type(candidates) is not tuple or len(candidates) > 2
                or any(type(n) is not int or n not in CAMERA_ROLES for n in candidates)
                or len(set(candidates)) != len(candidates) or candidates and preview.fixture is not None):
            raise ValueError('Explicit independent First Light camera gates required')
        self.service, self.preview = service, preview
        self.candidates = set(candidates)
        self.used = set()
        self.statuses = [None, None]
        self.pending = [None, None]
        self.reports = [None, None]
        self.clock = time.monotonic

    def target(self, record, number):
        session = self.service._session
        if (type(number) is not int or number not in CAMERA_ROLES or session.safety
                or record['id'] != self.service._store['selected_id'] or record['model_key'] != 's30-pro'
                or record['alpaca']['provenance'] != 'native_http_observation'
                or record['alpaca']['verification_status'] != 'verified'
                or 1 not in record['alpaca']['api_versions']):
            raise PermissionError('A verified advertised S30 Pro camera is required')
        if not any(d['device_type'] == 'camera' and d['number'] == number and matching_camera(d['name'], number)
                   for d in record['alpaca']['interfaces']):
            raise PermissionError('A verified advertised S30 Pro camera is required')
        owner = self.service._equipment.owners.get(('camera', number))
        lease = owner._leases.get(record['id']) if owner and owner.owns(record) else None
        return StatusTarget(record['id'], number, _identity(record), self.service._epoch, lease=lease)

    def current(self, target):
        if self.service._stopped or self.service._resetting:
            return False
        try:
            current = self.target(self.service._record(target.profile_id), target.number)
            return current == target and current.lease is target.lease
        except (ValueError, PermissionError, KeyError):
            return False

    def owned_target(self, record, number):
        return self.preview.context(record, number, self.service._inspector.view(record), allow_unqualified=True)

    def clear(self, profile_id=None):
        for number, status in enumerate(self.statuses):
            if profile_id is None or status and status['target'].profile_id == profile_id:
                self.statuses[number] = None
                self.pending[number] = None
                self.reports[number] = None

    def view(self, record):
        result = []
        for number in CAMERA_ROLES:
            try:
                target = self.target(record, number)
            except PermissionError:
                continue
            cached = self.statuses[number]
            row = dict(number=number, state='unverified', connected=None, camera_state=None,
                       image_ready=None, source='native_alpaca', received_at=None, age_seconds=None)
            matching = bool(cached and cached['target'] == target and cached['target'].lease is target.lease)
            if matching:
                row.update(cached['reading'])
                row['age_seconds'] = max(0, int(self.clock() - cached['at']))
                if row['age_seconds'] >= FRESH_SECONDS and row['state'] != 'checking':
                    row['state'] = 'stale'
            owned = self.owned_target(record, number)
            pending = self.pending[number]
            if pending and (owned is None or not self.preview.matches(owned, pending['owner'])
                            or self.clock() - pending['at'] >= RETAIN_SECONDS):
                self.pending[number] = None
                pending = None
            row.update(owned=owned is not None,
                       qualified=self.preview.qualification(record, number) is not None,
                       qualification_enabled=number in self.candidates and number not in self.used,
                       qualification_pending=pending is not None,
                       can_qualify=bool(owned and number in self.candidates and number not in self.used
                                        and row['state'] == 'ready'
                                        and self.preview.qualification(record, number) is None),
                       qualification_report=self.reports[number] if matching else None)
            if row['qualification_enabled']:
                row['plan'] = [dict(method='GET', path=request_path(path, slot), phase=phase)
                               for slot, (phase, path) in enumerate(plan(number, 'frame'), 1)]
            result.append(row)
        return result

    def prepare(self, record, number):
        target = self.target(record, number)
        status = next(row for row in self.view(record) if row['number'] == number)
        if not status['can_qualify']:
            raise PermissionError('A fresh ready buffer, current camera ownership and unused qualification gate are required')
        owner = self.owned_target(record, number)
        self.used.add(number)
        return StatusTarget(target.profile_id, number, target.identity, target.epoch, owner)

    def accept(self, record, number, confirmed):
        if confirmed is not True or type(number) is not int or number not in CAMERA_ROLES:
            raise PermissionError('Confirm the observed physical behavior for this camera')
        row = next((row for row in self.view(record) if row['number'] == number), None)
        pending = self.pending[number]
        if not row or not row['qualification_pending'] or pending is None:
            raise PermissionError('A current ownership-checked qualification report is required')
        receipt = pending['receipt']
        self.preview.qualifications[receipt.endpoint, number] = receipt
        owner = self.preview.context(record, number, self.service._inspector.view(record))
        if owner is None:
            self.preview.qualifications.pop((receipt.endpoint, number), None)
            raise PermissionError('Camera ownership changed before qualification review')
        self.preview._slots[number] = PreviewSlot(owner, dict(state='available'), pending['frame'])
        self.pending[number] = None

    def run_status(self, record, target, budget):
        number = target.number
        endpoint = AlpacaEndpoint(record['ip'], record['port'])
        paths = tuple(property_path('camera', number, member) for member in MEMBERS)
        permit = ReadPermit(endpoint, paths, True, confirmation_token(endpoint, paths, len(paths)), len(paths))
        advertised = next(d for d in record['alpaca']['interfaces'] if (d['device_type'], d['number']) == ('camera', number))
        device = AlpacaDevice('camera', number, advertised['name'])
        reading = dict(state='checking', connected=None, camera_state=None, image_ready=None,
                       source='native_alpaca', received_at=None)
        acquired = False

        def check():
            if budget.cancel.is_set():
                raise PreviewError('cancelled')
            if time.monotonic() >= budget.deadline:
                raise PreviewError('timeout')
            with self.service.lock:
                if not self.current(target):
                    raise PreviewError('disconnected')

        try:
            with self.service.lock:
                check()
                self.statuses[number] = dict(target=target, reading=dict(reading), at=self.clock())
                self.service._begin_hardware()
                acquired = True
            with self.service._setup.client_factory(endpoint, permit=permit) as client:
                client.use_verified_inventory((device,), tuple(record['alpaca']['api_versions']))
                for member in MEMBERS:
                    check()
                    from .alpaca_connection import read_interface_property
                    response = read_interface_property(self.service, record, client, device, member)
                    check()
                    if response.error_number:
                        raise alpaca_error(response.error_number)
                    if response.outcome != 'success':
                        raise PreviewError(response.outcome)
                    value = response.value
                    reading[{'camerastate':'camera_state', 'imageready':'image_ready'}.get(member, member)] = value
                    if member == 'connected' and value is False:
                        raise PreviewError('disconnected')
                    if member == 'camerastate' and value != 0:
                        raise PreviewError('camera_busy')
                    if member == 'interfaceversion' and value != INTERFACE or member == 'driverversion' and value != DRIVER:
                        raise PreviewError('unsupported_camera_driver')
            reading['state'] = 'ready' if reading['image_ready'] else 'no_frame'
        except Exception as error:
            reason = 'timeout' if isinstance(error, TimeoutError) else str(error) if isinstance(error, PreviewError) else 'read_failed'
            reading.update(state=reason if reason in ('disconnected', 'camera_busy', 'unsupported', 'cancelled') else 'error',
                           error=reason, error_number=error.error_number if isinstance(error, PreviewError) else None)
            reading['image_ready'] = None
        finally:
            with self.service.lock:
                if self.current(target) and not budget.cancel.is_set():
                    reading['received_at'] = datetime.now(timezone.utc).isoformat()
                    self.statuses[number] = dict(target=target, reading=reading, at=self.clock())
                    if reading['state'] == 'disconnected':
                        self.preview._slots[number] = None
                        self.pending[number] = None
                else:
                    self.statuses[number] = None
                if acquired:
                    self.service._end_hardware()

    def run_qualification(self, record, target, budget):
        number = target.number
        endpoint = AlpacaEndpoint(record['ip'], record['port'])
        acquired = False

        def owns():
            if budget.cancel.is_set() or time.monotonic() >= budget.deadline:
                return False
            with self.service.lock:
                current = self.service._record(target.profile_id)
                return (target.identity == _identity(current) and target.epoch == self.service._epoch
                        and self.preview.matches(self.owned_target(current, number), target.owner))

        class BoundedImage(ImageTransport):
            def get_image(self, endpoint, path, timeout, **kw):
                return budget.call(self, 'GET', endpoint, path, timeout,
                                   lambda seconds: super(BoundedImage, self).get_image(endpoint, path, seconds, **kw))

        try:
            with self.service.lock:
                if not owns():
                    raise PreviewError('ownership_required')
                self.service._begin_hardware()
                acquired = True
                self.preview._slots[number] = None
                self.pending[number] = None
            from .alpaca import HTTPTransport
            from .observatory_session import SessionTransport
            raw = HTTPTransport()
            run = QualificationRun(endpoint, number, 'frame', transport=SessionTransport(self.service, raw),
                                   connection_context=(self.service, record),
                                   image=BoundedImage(endpoint, number, cancel=budget.cancel),
                                   cancel=budget.cancel, ownership=owns, camera_name=next(d['name'] for d in record['alpaca']['interfaces']
                                   if (d['device_type'], d['number']) == ('camera', number)))
            report, receipt = run.run(confirmed=True)
            with self.service.lock:
                self.reports[number] = report
                if not receipt or not owns():
                    return
            png = display_png(run.pixels, lambda: self._check_owner(owns))
            if len(png) > MAX_PNG_BYTES:
                raise PreviewError('response_limit')
            frame = dict(digest=hashlib.sha256(run.pixels.data).digest(),
                         layout=(run.pixels.width, run.pixels.height, run.pixels.element.format),
                         png=png, first_seen=self.preview.clock(), metadata=dict(id=uuid4().hex,
                         width=run.pixels.width, height=run.pixels.height, captured_at=None,
                         received_at=datetime.now(timezone.utc).isoformat()))
            with self.service.lock:
                self._check_owner(owns)
                self.pending[number] = dict(owner=target.owner, receipt=receipt, frame=frame, at=self.clock())
        except Exception as error:
            with self.service.lock:
                self.reports[number] = dict(outcome=str(error) if isinstance(error, PreviewError) else 'qualification_failed',
                                            final_state_verified=False, request_count=budget.requests)
        finally:
            with self.service.lock:
                if acquired:
                    self.service._end_hardware()

    @staticmethod
    def _check_owner(owns):
        if owns() is not True:
            raise PreviewError('ownership_required')

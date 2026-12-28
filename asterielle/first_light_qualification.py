# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded read-only qualification shared by the CLI and the current owner session."""
from datetime import datetime, timezone
import http.client
from threading import Event
import time
from urllib.parse import urlencode

from .alpaca import AlpacaEndpoint, AlpacaError, COMMON, PROPERTIES, HTTPTransport, _devices, _envelope, _property
from .first_light import DRIVER, INTERFACE, ImageTransport, Qualification, camera_path, matching_camera
from .preview import CAMERA_ROLES, PreviewError, alpaca_error, display_png

CLIENT_ID = 41015
PER_REQUEST = 5
MANAGEMENT = ('/management/v1/configureddevices', '/management/apiversions')


def plan(number, stage):
    if type(number) is not int or number not in CAMERA_ROLES or stage not in ('status', 'frame'):
        raise ValueError('Choose one camera and one qualification stage')
    mount = tuple('/api/v1/telescope/0/'+name for name in ('connected', 'tracking', 'slewing'))
    peer = tuple('/api/v1/camera/'+str(1-number)+'/'+name for name in ('connected', 'camerastate'))
    before = tuple(camera_path(number, name) for name in
                   ('connected', 'camerastate', 'interfaceversion', 'driverversion', 'imageready'))
    slots = [('before', path) for path in MANAGEMENT + mount + peer + before]
    if stage == 'frame':
        after = tuple(camera_path(number, name) for name in ('connected', 'camerastate', 'imageready'))
        slots += [('image', camera_path(number, 'imagearray'))] + [('after', path) for path in mount + peer + after]
    return slots


def request_path(path, slot):
    return path if path in MANAGEMENT else path + '?' + urlencode(
        dict(ClientID=CLIENT_ID, ClientTransactionID=slot))


class QualificationRun:
    """Ordered slots. Reads may skip disconnected dependents but never repeat."""
    def __init__(self, endpoint, number, stage, *, transport=None, image=None, cancel=None, ownership=None, camera_name=None, connection_context=None):
        self.connection_context = connection_context
        if type(endpoint) is not AlpacaEndpoint:
            raise ValueError('Explicit numeric endpoint required')
        self.endpoint, self.number, self.stage = endpoint, number, stage
        self.ownership = ownership
        self.camera_name = camera_name
        self.pixels = None
        self.slots = plan(number, stage)
        self.cancel = cancel if cancel is not None else Event()
        self.transport = transport if transport is not None else HTTPTransport()
        self.image = image if image is not None else ImageTransport(endpoint, number, cancel=self.cancel)
        self.deadline = time.monotonic() + PER_REQUEST * len(self.slots)
        self.last = 0
        self.rows = []
        self.armed = False
        self.used = False

    def remaining(self):
        if self.cancel.is_set():
            raise PreviewError('cancelled')
        seconds = self.deadline - time.monotonic()
        if seconds <= 0:
            raise PreviewError('timeout')
        return min(PER_REQUEST, seconds)

    def read(self, phase, path):
        if not self.armed or (phase, path) not in self.slots:
            raise PreviewError('scope_refused')
        slot = self.slots.index((phase, path)) + 1
        if slot <= self.last:
            raise PreviewError('scope_refused')
        seconds = self.remaining()
        if self.stage == 'frame' and (self.ownership is None or self.ownership() is not True):
            raise PreviewError('ownership_required')
        self.last = slot
        transaction = 0 if path in MANAGEMENT else slot
        transport = self.image if phase == 'image' else self.transport
        row = dict(slot=slot, phase=phase, method='GET', path=path, outcome='stopped')
        started = time.monotonic()
        try:
            if phase == 'image':
                from .alpaca_connection import observe_interface
                value = observe_interface(self.connection_context, 'camera', self.number, lambda:
                    transport.get_image(self.endpoint, path, seconds, client_id=CLIENT_ID, transaction=transaction))
                row.update(width=value.width, height=value.height, encoding=value.element.format)
            else:
                def read():
                    return _envelope(transport.get(self.endpoint, request_path(path, slot), seconds), transaction)
                if path in MANAGEMENT:
                    response = read()
                else:
                    from .alpaca_connection import read_interface_envelope
                    kind, index, member = path.split('/')[3:]
                    response = read_interface_envelope(self.connection_context, kind, int(index), member, transport, read)
                row['error_number'] = response['ErrorNumber']
                if response['ErrorNumber']:
                    raise alpaca_error(response['ErrorNumber'])
                value = response['Value']
                if path == MANAGEMENT[0]:
                    value = _devices(value)
                elif path == MANAGEMENT[1]:
                    if type(value) is not list or not value or any(type(v) is not int or v <= 0 for v in value) or 1 not in value:
                        raise PreviewError('unsupported_api_version')
                else:
                    value = _property(value, (COMMON | PROPERTIES[kind])[member])
                    # Do not copy camera names, remote messages or arbitrary text to evidence.
                    if type(value) in (int, bool):
                        row['value'] = value
            self.remaining()
            row['outcome'] = 'success'
            return value
        except PreviewError as error:
            if error.error_number is not None:
                row['error_number'] = error.error_number
            row['outcome'] = str(error)
            raise
        except TimeoutError:
            row['outcome'] = 'timeout'
            raise PreviewError('timeout') from None
        except (AlpacaError, OSError, http.client.HTTPException):
            row['outcome'] = 'transport_or_protocol_error'
            raise PreviewError('transport_or_protocol_error') from None
        finally:
            row.update(received_bytes=transport.received, socket_closed=transport.closed,
                       elapsed_seconds=round(time.monotonic()-started, 6))
            self.rows.append(row)

    def states(self, phase):
        def read(kind, number, member):
            return self.read(phase, f'/api/v1/{kind}/{number}/{member}')

        mount = dict(connected=read('telescope', 0, 'connected'))
        if mount['connected']:
            mount['tracking'] = read('telescope', 0, 'tracking')
            mount['slewing'] = read('telescope', 0, 'slewing')
            if mount['tracking'] or mount['slewing']:
                raise PreviewError('mount_not_idle')
        other = 1-self.number
        peer = dict(connected=read('camera', other, 'connected'))
        if peer['connected']:
            peer['camerastate'] = read('camera', other, 'camerastate')
            if peer['camerastate'] != 0:
                raise PreviewError('peer_not_idle')
        camera = dict(connected=read('camera', self.number, 'connected'))
        if not camera['connected']:
            if phase == 'before':
                raise PreviewError('disconnected')
            return dict(mount=mount, peer=peer, camera=camera), None
        camera['camerastate'] = read('camera', self.number, 'camerastate')
        if camera['camerastate'] != 0:
            raise PreviewError('camera_busy')
        version = None
        if phase == 'before':
            version = (read('camera', self.number, 'interfaceversion'),
                       read('camera', self.number, 'driverversion'))
            if version != (INTERFACE, DRIVER):
                raise PreviewError('unsupported_camera_driver')
        camera['imageready'] = read('camera', self.number, 'imageready')
        return dict(mount=mount, peer=peer, camera=camera), version

    def run(self, *, confirmed=False):
        if confirmed is not True or self.used:
            raise PermissionError('Current supervised confirmation required')
        if self.stage == 'frame' and (self.ownership is None or self.ownership() is not True):
            raise PermissionError('Current OpenSeestar camera ownership required')
        self.used = self.armed = True
        report = dict(camera=self.number, role=CAMERA_ROLES[self.number], stage=self.stage,
                      started_at=datetime.now(timezone.utc).isoformat(),
                      outcome='stopped', requests=self.rows, final_state_verified=False)
        receipt = None
        try:
            devices = self.read('before', MANAGEMENT[0])
            self.read('before', MANAGEMENT[1])
            by_key = {(d.device_type, d.number): d for d in devices}
            if (('telescope', 0) not in by_key
                    or not all(('camera', n) in by_key and matching_camera(by_key['camera', n].name, n)
                               for n in CAMERA_ROLES)):
                raise PreviewError('inventory_not_qualified')
            if self.camera_name is not None and by_key['camera', self.number].name != self.camera_name:
                raise PreviewError('camera_identity_changed')
            report['before'], version = self.states('before')
            report.update(interface_version=version[0], driver_version=version[1])
            if not report['before']['camera']['imageready']:
                report['outcome'] = 'no_frame'
            elif self.stage == 'status':
                report['outcome'] = 'ready_buffer_reported'
            else:
                pixels = self.read('image', camera_path(self.number, 'imagearray'))
                # Exercise the same display conversion before declaring qualification.
                display_png(pixels, self.remaining)
                report['after'], _ = self.states('after')
                if report['after'] != report['before']:
                    raise PreviewError('connection_or_readiness_changed')
                if self.ownership() is not True:
                    raise PreviewError('ownership_required')
                self.pixels = pixels
                report.update(outcome='verified_existing_frame', final_state_verified=True)
                receipt = Qualification(self.endpoint, self.number, by_key['camera', self.number].name,
                                        *version, pixels.element.format,pixels.channels)
        except PreviewError as error:
            report['outcome'] = str(error)
        except KeyboardInterrupt:
            self.cancel.set()
            report['outcome'] = 'operator_stop'
        finally:
            self.armed = False
            report['request_count'] = len(self.rows)
        return report, receipt

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent bounded existing-exposure readers with explicit source and camera gates."""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import struct
import time
from urllib.parse import urlencode
from uuid import uuid4
import zlib

from .alpaca import (
    AlpacaDevice, AlpacaEndpoint, AlpacaError, HTTPTransport, ReadPermit, MAX_RESPONSE_BYTES,
    _envelope, confirmation_token, property_path,
)
from .camera_observation import camera_role, qualified_wide_camera
from .equipment_inspector import _identity

IMAGE_BYTES = 32 * 1024 * 1024
MAX_PIXELS = 9_000_000
MAX_SIDE = 16_384
DISPLAY_SIDE = 1024
MAX_PNG_BYTES = 2 * 1024 * 1024
MAX_NATIVE_DISPLAY_BYTES = 32 * 1024 * 1024
FRESH_SECONDS = 30
RETAIN_SECONDS = 120
PREFLIGHT = ('connected', 'camerastate', 'imageready')
CAMERA_ROLES = {0: 'telephoto', 1: 'wide_angle'}
IMAGE_HEADER = struct.Struct('<iiII7i')
PIXEL = {code: struct.Struct(fmt) for code, fmt in
         ((1, '<h'), (2, '<i'), (6, '<B'), (8, '<H'), (9, '<I'))}


class PreviewError(ValueError):
    def __init__(self, reason, error_number=None):
        super().__init__(reason)
        self.error_number = error_number


def alpaca_error(number):
    return PreviewError({1024: 'unsupported', 1031: 'disconnected', 1035: 'no_frame'}
                        .get(number, 'driver_error'), number)


@dataclass(frozen=True)
class Pixels:
    width: int
    height: int
    data: memoryview
    element: struct.Struct
    channels: int = 1


def image_layout(header, transaction, length):
    """Validate binary metadata before reserving any pixel storage."""
    if len(header) < IMAGE_HEADER.size:
        raise PreviewError('malformed_image')
    version, error, client, _, offset, source, encoding, rank, width, height, depth = IMAGE_HEADER.unpack_from(header)
    if client != transaction:
        raise PreviewError('correlation_error')
    if version != 1:
        raise PreviewError('unsupported_format')
    if not IMAGE_HEADER.size <= offset <= MAX_RESPONSE_BYTES or (length is not None and offset > length) or error < 0:
        raise PreviewError('malformed_image')
    if error:
        raise alpaca_error(error)
    if rank not in (2,3) or source not in PIXEL or encoding not in PIXEL:
        raise PreviewError('unsupported_format')
    if rank==3 and depth!=3:raise PreviewError('unsupported_format')
    if width <= 0 or height <= 0 or (rank==2 and depth!=0):
        raise PreviewError('malformed_image')
    if max(width, height) > MAX_SIDE or width * height > MAX_PIXELS:
        raise PreviewError('response_limit')
    element = PIXEL[encoding]
    size = width * height * element.size * (3 if rank==3 else 1)
    if offset + size > IMAGE_BYTES:
        raise PreviewError('response_limit')
    if length is not None and length != offset + size:
        raise PreviewError('malformed_image')
    return offset, size, width, height, element


def decode_image(content_type, body, transaction):
    if type(body) is not bytes or len(body) > IMAGE_BYTES:
        raise PreviewError('response_limit')
    if content_type == 'application/json':
        if len(body) > MAX_RESPONSE_BYTES:
            raise PreviewError('unsupported_format')
        try:
            response = _envelope(body, transaction)
        except AlpacaError as error:
            raise PreviewError(str(error)) from None
        if response['ErrorNumber']:
            raise alpaca_error(response['ErrorNumber'])
        raise PreviewError('unsupported_format')
    if content_type != 'application/imagebytes':
        raise PreviewError('unsupported_format')
    offset, _, width, height, element = image_layout(body, transaction, len(body))
    return Pixels(width, height, memoryview(body)[offset:], element,3 if IMAGE_HEADER.unpack_from(body)[7]==3 else 1)


def display_png(image, check, *, limits=None, colour=None, row_major=False, display_side=None, native=False):
    """Sample a grayscale display from Alpaca X-major or native row-major pixels."""
    # Inspect a Bayer frame at 1:1 using its measured scalar samples. The
    # colour view uses demosaicing and remains bounded for routine preview.
    if image.channels==3 or (not native and colour_ready(colour)):
        if row_major:raise PreviewError('colour_layout_unverified')
        return colour_png(image,check,colour,display_side=display_side,native=native)
    size = max(image.width, image.height)
    if native:
        display_side = size
    bound = display_side or DISPLAY_SIDE
    width = max(1, image.width * bound // size) if size > bound else image.width
    height = max(1, image.height * bound // size) if size > bound else image.height
    stride = image.element.size
    column_stride, row_stride = (stride, image.width * stride) if row_major else (image.height * stride, stride)
    columns = [x * image.width // width * column_stride for x in range(width)]

    def rows():
        for y in range(height):
            check()
            offset = y * image.height // height * row_stride
            yield [image.element.unpack_from(image.data, column + offset)[0] for column in columns]

    if display_side is not None and limits is None and image.element.format == '<H':
        import numpy as np
        check()
        values = np.frombuffer(image.data,dtype='<u2')
        values = values.reshape(image.height,image.width) if row_major else values.reshape(image.width,image.height).T
        rows_index = np.arange(height)*image.height//height
        cols_index = np.arange(width)*image.width//width
        sample = values[np.ix_(rows_index,cols_index)].astype(np.int32)
        low = min(int(sample.min()),int(values[0,0]))
        high = max(int(sample.max()),int(values[0,0]))
        rows_png = np.zeros((height,width+1),dtype=np.uint8)
        rows_png[:,1:] = (sample-low)*255//max(1,high-low)
        raw = rows_png.tobytes()
        check()
    elif limits is None:
        low = high = image.element.unpack_from(image.data)[0]
        for row in rows():
            low, high = min(low, min(row)), max(high, max(row))
        span = max(1, high - low)
        raw = b''.join(b'\0' + bytes((value-low)*255//span for value in row) for row in rows())
    else:
        if type(limits) is not tuple or len(limits)!=2 or any(type(v) is not int for v in limits) or limits[0]>=limits[1]:
            raise ValueError('Fixed integer display limits required')
        low,high=limits
        raw = b''.join(b'\0' + bytes(max(0,min(255,(value-low)*255//(high-low))) for value in row) for row in rows())

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))

    header = struct.pack('>IIBBBBB', width, height, 8, 0, 0, 0, 0)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(raw,1 if display_side else -1)) + chunk(b'IEND', b'')


def colour_ready(meta):
    return (isinstance(meta,dict) and meta.get('bayer_source')=='alpaca_sensor_type_and_offsets'
            and meta.get('bayer_pattern') in ('RGGB','BGGR','GRBG','GBRG')
            and all(type(meta.get(k)) is int and meta[k] in (0,1) for k in ('bayer_offset_x','bayer_offset_y')))

def display_description(image=None,meta=None,*,channels=None):
    if (image.channels if image is not None else channels)==3:return 'RGB preview from driver RGB planes; common-channel linear stretch; original unchanged'
    if colour_ready(meta):return 'Bayer RGB preview from driver pattern/offsets; bilinear interpolation, common-channel linear stretch; original unchanged'
    return 'Contrast-stretched monochrome preview; colour layout unverified; original unchanged'

def colour_png(image,check,meta=None,*,display_side=None,native=False):
    # All colour is measured/interpolated. No WB inference or sensor-name defaults.
    import numpy as np
    from .scientific import reconstruct,cfa_layout
    from .scientific_display import png_rgba
    if image.channels not in (1,3) or len(image.data)!=image.width*image.height*image.element.size*image.channels:raise PreviewError('malformed_image')
    check();values=np.frombuffer(image.data,dtype=image.element.format).reshape(image.width,image.height,image.channels).transpose(1,0,2)
    display_bound=max(image.width,image.height) if native else min(display_side or DISPLAY_SIDE,700)
    stride=max(1,(max(image.width,image.height)+display_bound-1)//display_bound)
    if image.channels==1:
        if not colour_ready(meta):raise PreviewError('colour_layout_unverified')
        # Odd-grid display sampling preserves CFA parity. Original array is untouched.
        if stride%2==0:stride+=1
        raw=values[::stride,::stride,0].astype(float)
        layout=cfa_layout(dict(BAYERPAT=meta['bayer_pattern'],XBAYROFF=meta['bayer_offset_x'],YBAYROFF=meta['bayer_offset_y'],CFAORIG='STORED'),raw.shape)
        rgb,valid,_,_=reconstruct(raw,np.ones(raw.shape,dtype=bool),layout,'rgb')
    else:
        rgb=values[::stride,::stride,:].transpose(2,0,1).astype(float);valid=np.ones(rgb.shape[1:],dtype=bool)
    check();low=float(rgb[:,valid].min());high=float(rgb[:,valid].max());normalized=(rgb-low)/max(1,high-low)
    return png_rgba(normalized,valid,dict(source_sha256=hashlib.sha256(image.data).hexdigest(),representation='driver RGB planes' if image.channels==3 else 'driver-declared Bayer; bilinear interpolated RGB',display_stride=stride,normalization=dict(method='common-channel linear min/max',low=low,high=high),cfa={k:meta[k] for k in ('bayer_pattern','bayer_offset_x','bayer_offset_y','bayer_source')} if image.channels==1 else None,original_modified=False))


@dataclass(frozen=True)
class PreviewTarget:
    profile_id: str
    number: int
    identity: tuple
    lease: dict
    qualification: object = None


@dataclass
class PreviewSlot:
    target: PreviewTarget
    status: dict
    frame: dict | None = None


class ExistingExposure:
    """Two camera slots with one ephemeral display image each, under the service lock."""
    def __init__(self, service, fixture, qualifications=()):
        if fixture is not None and not callable(fixture):
            raise ValueError('Callable preview fixture required')
        self.service = service
        self.fixture = fixture
        from .first_light import Qualification
        if (type(qualifications) is not tuple or len(qualifications) > 2
                or (fixture is not None and qualifications)
                or any(type(item) is not Qualification for item in qualifications)):
            raise ValueError('Explicit native First Light receipts required')
        self.qualifications = {(q.endpoint, q.camera): q for q in qualifications}
        if len(self.qualifications) != len(qualifications):
            raise ValueError('Duplicate First Light receipt')
        self._slots = [None, None]
        self.clock = time.monotonic

    def clear(self, profile_id=None):
        for number, slot in enumerate(self._slots):
            if slot is not None and (profile_id is None or slot.target.profile_id == profile_id):
                self._slots[number] = None

    def context(self, record, number, inspection, *, allow_unqualified=False):
        session = self.service._session
        if record['model_key'] != 's30-pro' or not session.active or session.safety:
            return None
        key = record['id']
        if key != self.service._store['selected_id'] or key != session.profile_id:
            return None
        if type(number) is not int or number not in CAMERA_ROLES or camera_role(record, number) != CAMERA_ROLES[number]:
            return None
        status = getattr(self.service, '_first_light', None)
        cached = status.statuses[number] if status else None
        qualification = self.qualification(record, number)
        if self.fixture is None and qualification is None and not allow_unqualified:
            return None
        owner = self.service._equipment.owners.get(('camera', number))
        if not owner or not owner.owns(record):
            return None
        if (cached and cached['target'].profile_id == key and cached['target'].identity == _identity(record)
                and cached['target'].lease is owner._leases.get(key)
                and cached['reading'].get('connected') is False):
            return None
        if owner.links[key]['phase'] == 'disconnecting':
            return None
        group = next((g for g in inspection['groups'] if g['key'] == f'camera:{number}'), None)
        if not group or group['device_connected'] is False or group['connection_lost']:
            return None
        if number == 1 and not qualified_wide_camera(record, group['properties']):
            return None
        return PreviewTarget(key, number, _identity(record), owner._leases[key], qualification)

    def qualification(self, record, number):
        profile = record['alpaca']
        if (not self.qualifications or profile['provenance'] != 'native_http_observation'
                or profile['model'] != 'Seestar S30 Pro' or profile['verification_status'] != 'verified'
                or 1 not in profile['api_versions']):
            return None
        q = self.qualifications.get((AlpacaEndpoint(record['ip'], record['port']), number))
        if q and any((d['device_type'], d['number'], d['name']) == ('camera', number, q.name)
                     for d in profile['interfaces']):
            return q
        return None

    @staticmethod
    def matches(current, target):
        return (current is not None and target is not None and current == target
                and current.lease is target.lease)

    def view(self, record, inspection):
        contexts = [self.context(record, number, inspection) for number in CAMERA_ROLES]
        readings = [self._reading(slot, self.frame_context(record,slot,inspection)) for number, slot in enumerate(self._slots)
                    if slot is not None and slot.target.profile_id == record['id']]
        result = dict(cameras=[target.number for target in contexts if target is not None], readings=readings)
        if self.fixture is None:
            result.update(source='native_alpaca', interfaces=[
                dict(number=number, qualified=self.qualification(record, number) is not None)
                for number in CAMERA_ROLES if camera_role(record, number) == CAMERA_ROLES[number]
            ])
        if self.fixture is None:
            result['status'] = self.service._first_light.view(record)
        return result

    def frame_context(self,record,slot,inspection):
        context=self.context(record,slot.target.number,inspection,allow_unqualified=slot.status.get('acquired') is True)
        if context is not None and slot.status.get('acquired') is True:
            # Only this owned result can be displayed. Normal read eligibility
            # still requires a separately reviewed reusable qualification.
            context=replace(context,qualification=slot.target.qualification)
        return context

    def _reading(self, slot, context):
        number = slot.target.number
        if not self.matches(context, slot.target):
            self._slots[number] = None
            return dict(number=number, state='disconnected')
        frame = slot.frame
        support = 'unsupported' if slot.status['state'] == 'unsupported' else 'supported' if frame else 'unverified'
        source = slot.status.get('source','native_alpaca' if slot.target.qualification else 'synthetic_fixture')
        reading = dict(slot.status, number=number, source=source,
                       kind='acquisition' if slot.status.get('acquired') is True else 'last_exposure', support=support)
        if frame:
            age = max(0, self.clock() - frame['first_seen'])
            if age >= RETAIN_SECONDS:
                frame['png'] = None
                if reading['state'] == 'available':
                    slot.status = dict(state='expired')
                    reading.update(slot.status)
            elif reading['state'] == 'available':
                reading.update(frame['metadata'], age_seconds=int(age),
                               freshness='stale' if age >= FRESH_SECONDS else 'capture_time_unknown')
        return reading

    def bytes_for(self, identifier):
        for slot in self._slots:
            if slot is not None and slot.frame and slot.frame['metadata']['id'] == identifier:
                record = self.service._record(slot.target.profile_id)
                context = self.frame_context(record,slot,self.service._inspector.view(record))
                reading = self._reading(slot, context)
                return slot.frame['png'] if reading.get('id') == identifier else None
        return None

    def run(self, record, target, budget):
        service = self.service
        key, number = target.profile_id, target.number
        endpoint = AlpacaEndpoint(record['ip'], record['port'])
        q = target.qualification
        members = ('connected', 'camerastate', 'interfaceversion', 'driverversion', 'imageready') if q else PREFLIGHT
        paths = tuple(property_path('camera', number, member) for member in members)
        permit = ReadPermit(endpoint, paths, True, confirmation_token(endpoint, paths, len(paths)), len(paths))
        device = next(AlpacaDevice('camera', number, d['name']) for d in record['alpaca']['interfaces']
                      if (d['device_type'], d['number']) == ('camera', number))
        acquired = False
        slot = None

        def check():
            if budget.cancel.is_set():
                raise PreviewError('cancelled')
            if time.monotonic() >= budget.deadline:
                raise PreviewError('timeout')

        def check_target():
            check()
            with service.lock:
                current = service._record(key)
                actual = self.context(current, number, service._inspector.view(current))
                if self._slots[number] is not slot or not self.matches(actual, target):
                    raise PreviewError('disconnected')

        try:
            with service.lock:
                current = self._slots[number]
                previous = current.frame if current and self.matches(current.target, target) else None
                if previous and self.clock() - previous['first_seen'] >= RETAIN_SECONDS:
                    previous['png'] = None
                slot = PreviewSlot(target, dict(state='checking'), previous)
                self._slots[number] = slot
                check_target()
                service._begin_hardware()
                acquired = True
            with service._setup.client_factory(endpoint, permit=permit) as client:
                marker = getattr(client._transport, 'fixture_only', None)
                if not q and marker is not True:
                    raise PreviewError('fixture_required')
                if q and (marker is not False or type(getattr(client._transport, 'raw', None)) is not HTTPTransport):
                    raise PreviewError('native_transport_required')
                client.use_verified_inventory((device,), tuple(record['alpaca']['api_versions']))
                values = (True, 0, q.interface_version, q.driver_version, True) if q else (True, 0, True)
                reasons = ('disconnected', 'camera_busy', 'qualification_changed', 'qualification_changed', 'no_frame') if q else ('disconnected', 'camera_busy', 'no_frame')
                for member, expected, reason in zip(members, values, reasons):
                    check_target()
                    from .alpaca_connection import observe_interface, read_interface_property
                    result = read_interface_property(service, record, client, device, member)
                    if result.error_number:
                        raise alpaca_error(result.error_number)
                    if result.outcome != 'success':
                        raise PreviewError(result.outcome)
                    if result.value != expected:
                        raise PreviewError(reason)
                check_target()
                path = f'/api/v1/camera/{number}/imagearray'
                transaction = len(paths) + 1
                if q:
                    from .first_light import ImageTransport
                    reply = ImageTransport(endpoint, number, cancel=budget.cancel, encoding=q.encoding,channels=q.channels)
                    pixels = observe_interface((service, record), 'camera', number, lambda:
                        budget.call(reply, 'GET', endpoint, path, 5, lambda limit:
                            reply.get_image(endpoint, path, limit, client_id=client.client_id, transaction=transaction)))
                else:
                    query = urlencode(dict(ClientID=client.client_id, ClientTransactionID=transaction))
                    reply = FixtureTransfer(self.fixture)
                    content_type, body = budget.call(reply, 'GET', endpoint, path, 5,
                                                     lambda limit: reply.get(endpoint, path+'?'+query, limit))
                    pixels = decode_image(content_type, body, transaction)
                check()
                digest = hashlib.sha256(pixels.data).digest()
                layout = pixels.width, pixels.height, pixels.element.format
                duplicate = previous and digest == previous['digest'] and layout == previous['layout']
                png = None if duplicate else display_png(pixels, check)
                if png is not None and len(png) > MAX_PNG_BYTES:
                    raise PreviewError('response_limit')
            with service.lock:
                check_target()
                if png is not None:
                    slot.frame = dict(digest=digest, layout=layout,
                                      png=png, first_seen=self.clock(), metadata=dict(id=uuid4().hex,
                                      width=pixels.width, height=pixels.height, captured_at=None,
                                      received_at=datetime.now(timezone.utc).isoformat(),display_transform=display_description(pixels)))
                slot.status = dict(state='available')
        except Exception as error:
            with service.lock:
                if slot is not None and self._slots[number] is slot:
                    reason = ('cancelled' if budget.cancel.is_set() else 'timeout' if isinstance(error, TimeoutError)
                              else str(error) if isinstance(error, (PreviewError, AlpacaError))
                              else 'read_failed')
                    state = reason if reason in ('disconnected', 'no_frame', 'unsupported', 'cancelled', 'camera_busy') else 'error'
                    slot.status = dict(state=state, error=reason,
                                       error_number=error.error_number if isinstance(error, PreviewError) else None)
                    if state in ('disconnected', 'cancelled'):
                        slot.frame = None
        finally:
            if acquired:
                with service.lock:
                    service._end_hardware()


class FixtureTransfer:
    """The adapter has no socket implementation or production configuration flag."""
    def __init__(self, fixture):
        self.fixture = fixture
        self.closed = None
        self.received = 0

    def get(self, endpoint, path, timeout):
        try:
            content_type, data = self.fixture(endpoint, path, timeout, accept='application/imagebytes')
            self.received = len(data) if type(data) is bytes else 0
            return content_type, data
        finally:
            self.closed = True

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded independent Alpaca GET client. No UI, credentials, PUT or controls.

Observed management schemas and design: docs/native-alpaca.md. Standard property
schemas are candidates until the exact endpoint actually returns them successfully.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import http.client
import io
import ipaddress
import json
from math import isfinite
import re
import socket
from threading import RLock
import time
from urllib.parse import urlencode, parse_qsl

from .alpaca_schedule import RequestCancelled, RequestNotDispatched, device_queue, request_priority
from .pulse_wire import measured_exchange
from .wire_json import _check_depth, _integer, _float, _object, _reject_constant

MAX_RESPONSE_BYTES = 65536
S30_ALPACA_DRIVERS = frozenset(('1.3.1-1', '1.3.4'))
MANAGEMENT = {'configureddevices': '/management/v1/configureddevices',
              'description': '/management/v1/description', 'apiversions': '/management/apiversions'}
DEVICE_TYPES = frozenset(('camera', 'focuser', 'filterwheel', 'telescope', 'switch',
                          'dome', 'rotator', 'covercalibrator', 'observingconditions', 'safetymonitor'))
COMMON = {'name': 'text', 'description': 'text', 'driverinfo': 'text', 'driverversion': 'text',
          'interfaceversion': 'positive', 'connected': 'bool', 'supportedactions': 'texts'}
PROPERTIES = {
    'telescope': {'rightascension': 'ra', 'declination': 'dec', 'altitude': 'alt', 'azimuth': 'az',
                  'tracking': 'bool', 'slewing': 'bool', 'athome': 'bool', 'atpark': 'bool',
                  'equatorialsystem': 'equatorial', 'cansync': 'bool', 'canpark': 'bool', 'canunpark': 'bool',
                  'canslew': 'bool', 'canslewasync': 'bool', 'canslewaltaz': 'bool',
                  'canslewaltazasync': 'bool', 'aperturediameter':'nonnegative', 'focallength':'nonnegative',
                  'alignmentmode':'nonnegative_int','cansettracking':'bool','canfindhome':'bool',
                  'canpulseguide':'bool','ispulseguiding':'bool','guideratedeclination':'nonnegative',
                  'guideraterightascension':'nonnegative',
                  'trackingrate':'tracking_rate','trackingrates':'tracking_rates',
                  'utcdate':'utc_datetime','sitelatitude':'dec','sitelongitude':'finite',
                  'siteelevation':'finite','doesrefraction':'bool'},
    'camera': {'cameraxsize': 'positive', 'cameraysize': 'positive', 'pixelsizex': 'nonnegative',
               'pixelsizey': 'nonnegative', 'sensorname': 'text', 'sensortype': 'nonnegative_int','bayeroffsetx':'nonnegative_int','bayeroffsety':'nonnegative_int',
               'camerastate': 'camera_state', 'ccdtemperature': 'temperature',
               'heatsinktemperature': 'temperature', 'cooleron': 'bool', 'coolerpower': 'percent',
               'exposuremin':'nonnegative','exposuremax':'nonnegative','exposureresolution':'nonnegative',
               'maxbinx':'positive','maxbiny':'positive','binx':'positive','biny':'positive',
               'gain':'integer','gainmin':'integer','gainmax':'integer',
               'gains':'texts','canabortexposure':'bool','canstopexposure':'bool',
               'canasymmetricbin':'bool','offset':'integer','offsetmin':'integer','offsetmax':'integer','offsets':'texts',
               'readoutmode':'nonnegative_int','readoutmodes':'texts',
               'startx':'nonnegative_int','starty':'nonnegative_int','numx':'positive','numy':'positive',
               'cansetccdtemperature':'bool','cangetcoolerpower':'bool','imageready':'bool',
               'lastexposureduration':'nonnegative','lastexposurestarttime':'text'},
    'focuser': {'position': 'nonnegative_int', 'temperature': 'temperature',
                'absolute': 'bool', 'ismoving': 'bool', 'tempcomp': 'bool', 'tempcompavailable': 'bool',
                'maxstep': 'positive', 'maxincrement': 'positive'},
    'filterwheel': {'position': 'filter_position', 'names': 'texts'},
    'switch': {'maxswitch': 'switch_count'},
}

MAX_SWITCH_CHANNELS = 16  # Per-interface inspection ceiling, not a claim about the driver.
SWITCH_READS = {'getswitchname': 'text', 'getswitchdescription': 'text',
                'getswitch': 'bool', 'getswitchvalue': 'finite', 'canwrite': 'bool',
                'minswitchvalue': 'finite', 'maxswitchvalue': 'finite', 'switchstep': 'nonnegative'}


class AlpacaError(ValueError):
    """Fixed local reason only. Never remote error text or credential metadata."""


def _uint(value):
    return type(value) is int and 0 <= value <= 2**32 - 1


def sanitized_text(value):
    if type(value) is not str or len(value) > 256 or not value.isprintable():
        raise AlpacaError('invalid_value')
    value = re.sub(r'(?i)(?:[0-9a-f]{2}:){5}[0-9a-f]{2}', '[redacted]', value)
    value = re.sub(r'(?i)(?<![0-9a-f])[0-9a-f]{8,}(?![0-9a-f])|(?<![0-9])[0-9]{6,}(?![0-9])', '[redacted]', value)
    value = re.sub(r'\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b', '[redacted]', value)
    if re.search(r'(?i)(password|passwd|token|secret|credential|serial)\s*[:=]', value) or '@' in value:
        return '[redacted]'
    return value


@dataclass(frozen=True)
class AlpacaEndpoint:
    host: str
    port: int

    def __post_init__(self):
        if type(self.host) is not str or '%' in self.host:
            raise ValueError('Explicit numeric unicast endpoint required')
        address = ipaddress.ip_address(self.host)
        if (address.is_unspecified or address.is_multicast or str(address) == '255.255.255.255'
                or (address.version == 6 and address.ipv4_mapped is not None)
                or type(self.port) is not int or not 1 <= self.port <= 65535):
            raise ValueError('Explicit numeric unicast endpoint required')
        object.__setattr__(self, 'host', str(address))


def property_path(kind, number, name):
    if (type(kind) is not str or kind not in DEVICE_TYPES or not _uint(number)
            or type(name) is not str or name not in (COMMON | PROPERTIES.get(kind, {}))):
        raise ValueError('Unsupported read-only property')
    return f'/api/v1/{kind}/{number}/{name}'


def switch_path(number, member, index):
    if (not _uint(number) or member not in SWITCH_READS or type(index) is not int
            or not 0 <= index < MAX_SWITCH_CHANNELS):
        raise ValueError('Switch channel exceeds bounded inspection scope')
    return f'/api/v1/switch/{number}/{member}?Id={index}'


def axis_path(number, member, axis):
    if (not _uint(number) or member not in ('canmoveaxis','axisrates')
            or type(axis) is not int or axis not in (0,1,2)):
        raise ValueError('Explicit standard telescope axis required')
    return f'/api/v1/telescope/{number}/{member}?Axis={axis}'


def axis_rates(value):
    if type(value) is not list or len(value)>16:raise AlpacaError('invalid_value')
    for row in value:
        if (type(row) is not dict or set(row)!={'Minimum','Maximum'}
                or any(type(row[k]) not in (int,float) or not isfinite(row[k]) for k in row)
                or not 0<=row['Minimum']<=row['Maximum']):
            raise AlpacaError('invalid_value')
    return value


def _validate_path(path):
    if type(path) is not str:
        raise ValueError('Explicit read-only path required')
    if path in MANAGEMENT.values():
        return
    base, separator, query = path.partition('?')
    parts = base.split('/')
    if separator:
        if (len(parts)==6 and parts[:4]==['','api','v1','telescope']
                and parts[4].isascii() and parts[4].isdecimal()
                and query in ('Axis=0','Axis=1','Axis=2')
                and axis_path(int(parts[4]),parts[5],int(query[-1]))==path):
            return
        if (len(parts) != 6 or parts[3] != 'switch' or not parts[4].isascii()
                or not parts[4].isdecimal() or query not in tuple(f'Id={n}' for n in range(MAX_SWITCH_CHANNELS))
                or switch_path(int(parts[4]), parts[5], int(query[3:])) != path):
            raise ValueError('Canonical indexed switch GET required')
        return
    if len(parts) != 6 or parts[:3] != ['', 'api', 'v1'] or not parts[4].isascii() or not parts[4].isdecimal():
        raise ValueError('Unsupported read-only path')
    if property_path(parts[3], int(parts[4]), parts[5]) != path:
        raise ValueError('Canonical read-only path required')


def confirmation_token(endpoint, paths, max_requests=5):
    if (type(endpoint) is not AlpacaEndpoint or type(paths) is not tuple
            or type(max_requests) is not int or not 1 <= max_requests <= 20
            or not 1 <= len(paths) <= max_requests):
        raise ValueError('Explicit bounded read scope required')
    for path in paths:
        _validate_path(path)
    if len(set(paths)) != len(paths):
        raise ValueError('Repeated scope path')
    digest = hashlib.sha256(json.dumps(sorted(paths)).encode()).hexdigest()
    return f'phase-1z:alpaca-get:{endpoint.host}:{endpoint.port}:paths-{digest}:requests-{max_requests}'


@dataclass(frozen=True)
class ReadPermit:
    endpoint: AlpacaEndpoint
    paths: tuple = ()
    live: bool = False
    token: str | None = field(default=None, repr=False)
    max_requests: int = 5

    def __post_init__(self):
        if type(self.endpoint) is not AlpacaEndpoint or type(self.live) is not bool or type(self.paths) is not tuple:
            raise ValueError('Explicit read permit required')
        if type(self.max_requests) is not int or not 1 <= self.max_requests <= 20:
            raise ValueError('Read ceiling must be 1..20')
        if self.paths:
            confirmation_token(self.endpoint, self.paths, self.max_requests)
        if self.token is not None and (type(self.token) is not str or len(self.token) > 512):
            raise ValueError('Invalid read token')

    def allows(self, path):
        return (self.live and path in self.paths and
                self.token == confirmation_token(self.endpoint, self.paths, self.max_requests))


class _DeadlineReader(io.RawIOBase):
    def __init__(self, transport, raw, deadline):
        self.transport, self.raw, self.deadline = transport, raw, deadline
        super().__init__()

    def readable(self):
        return True

    def readinto(self, buffer):
        self.transport.check_cancel()
        remaining = self.deadline - self.transport.now()
        if remaining <= 0:
            raise TimeoutError()
        capacity = self.transport._wire_limit - self.transport.received
        if capacity <= 0:
            raise AlpacaError('response_limit')
        self.raw.settimeout(remaining)
        count = self.raw.recv_into(buffer, min(len(buffer), capacity))
        self.transport.received += count
        self.transport.check_cancel()
        if self.transport.now() >= self.deadline:
            raise TimeoutError()
        return count


@dataclass
class ExchangeProgress:
    """Transport milestones. A failed send may have written a partial request."""
    queued: bool = False
    admitted: bool = False
    write_started: bool = False
    transmitted: bool = False
    response_started: bool = False
    completed: bool = False


class _DeadlineSocket:
    def __init__(self, transport, raw, deadline, before_send=None):
        self.transport, self.raw, self.deadline = transport, raw, deadline
        self.before_send = before_send
        self.authority = None

    def prepare_write(self):
        self.transport.check_cancel()
        deadline = self.deadline
        if self.authority is not None:
            deadline = min(deadline, self.authority())
        remaining = deadline - self.transport.now()
        if remaining <= 0:
            raise TimeoutError()
        self.raw.settimeout(remaining)
        return remaining

    def sendall(self, data):
        if self.before_send is None:
            self.prepare_write()
        else:
            admit, self.before_send = self.before_send, None
            admit(self.prepare_write)
        self.transport.progress.write_started = True
        self.raw.sendall(data)

    def makefile(self, mode):
        if mode != 'rb':
            raise AlpacaError('transport_contract_error')
        return io.BufferedReader(_DeadlineReader(self.transport, self.raw, self.deadline), buffer_size=4096)

    def close(self):
        # HTTPConnection may close a 'Connection: close' socket before its
        # response file is drained. The transport owns the raw socket and
        # closes it in finally after response processing, like makefile refs.
        pass


class HTTPTransport:
    """Fresh local HTTP connection per GET; total headers+body <=64KiB, <=5s."""
    fixture_only = False
    retain_completed_response = False

    def __init__(self, *, clock=time.monotonic):
        self.clock, self.received = clock, 0
        self._last = None
        self.progress = ExchangeProgress()
        self.closed = None
        self._wire_limit = MAX_RESPONSE_BYTES
        self._cancel = None

    def check_cancel(self):
        if self._cancel is not None and self._cancel.is_set():
            raise AlpacaError('cancelled')

    def now(self):
        value = self.clock()
        if (type(value) not in (int, float) or not isfinite(value) or value < 0
                or (self._last is not None and value < self._last)):
            raise AlpacaError('invalid_clock')
        self._last = value
        return value

    def get(self, endpoint, path, timeout):
        base, separator, query = path.partition('?')
        pairs = parse_qsl(query, strict_parsing=True) if separator else []
        parts=base.split('/')
        index_key=('Id' if len(parts)==6 and parts[3]=='switch' and parts[-1] in SWITCH_READS else
                   'Axis' if len(parts)==6 and parts[3]=='telescope' and parts[-1] in ('canmoveaxis','axisrates') else None)
        keys = ['ClientID', 'ClientTransactionID'] + ([index_key] if index_key else [])
        if index_key:
            limit=MAX_SWITCH_CHANNELS if index_key=='Id' else 3
            if not pairs or pairs[-1] not in [(index_key,str(n)) for n in range(limit)]:
                raise ValueError('Explicit bounded read index required')
            _validate_path(base+'?'+index_key+'='+pairs[-1][1])
        else:_validate_path(base)
        if separator:
            if (base in MANAGEMENT.values() or [key for key, _ in pairs] != keys
                    or any(not value.isascii() or not value.isdecimal() or not 1 <= int(value) <= 2**32-1
                           for key, value in pairs if key != index_key)):
                raise ValueError('Only fixed transaction and bounded read indices allowed')
        return self._exchange(endpoint, 'GET', path, timeout)

    def dispatch(self, operation, args, write_guard, cancel, *, before_send=None):
        """Use the wire guard on native transport and the same admission in peers."""
        if self.fixture_only:
            with write_guard():
                if before_send is not None:
                    before_send(lambda: None)
                return operation(*args)
        return operation(*args, write_guard=write_guard, before_send=before_send, cancel=cancel)

    def _exchange(self, endpoint, method, path, timeout, body=None, *, before_send=None, cancel=None, write_guard=None, before_connect=None):
        """Shared bounded HTTP framing; callers own their exact command allowlists."""
        return self._request(endpoint, method, path, timeout, body,
                             accept='application/json', consume=self._json_response,
                             before_send=before_send, cancel=cancel, write_guard=write_guard,
                             before_connect=before_connect)

    def _timeout_limit(self, method, path):
        return 5

    def _request(self, endpoint, method, path, timeout, body, *, accept, consume, cancel=None, before_send=None, write_guard=None, before_connect=None):
        limit = self._timeout_limit(method, path)
        if type(timeout) not in (int, float) or not isfinite(timeout) or not 0 < timeout <= limit:
            raise ValueError(f'Timeout must be <={limit} seconds')
        self.progress = ExchangeProgress()
        self.received = 0
        self.closed = True
        if path.startswith('/api/v1/'):
            stop, can_start = request_priority(method, path, body)
            queue = device_queue(endpoint)
            self.progress.queued = True
            try:
                with queue.slot(stop=stop, can_start=can_start, timeout=timeout, cancel=cancel) as remaining:
                    if before_connect is not None:
                        deadline = self.now() + remaining

                        def time_left():
                            if cancel is not None and cancel.is_set():
                                raise RequestCancelled()
                            remaining = deadline - self.now()
                            if remaining <= 0:
                                raise RequestNotDispatched('device_preflight_timeout')
                            return remaining

                        before_connect(time_left)
                        remaining = time_left()
                    return self._request_wire(endpoint, method, path, remaining, body, accept, consume, cancel, before_send, write_guard)
            except RequestCancelled:
                raise AlpacaError('cancelled') from None
        return self._request_wire(endpoint, method, path, timeout, body, accept, consume, cancel, before_send, write_guard)

    def _open_socket(self, family, endpoint):
        return socket.socket(family, socket.SOCK_STREAM)

    @measured_exchange('Alpaca HTTP')
    def _request_wire(self, endpoint, method, path, timeout, body, accept, consume, cancel, before_send=None, write_guard=None):
        self.progress.admitted = True
        self.closed = None
        self._wire_limit = MAX_RESPONSE_BYTES
        self._cancel = cancel
        deadline = self.now() + timeout
        transport = self
        owned = []

        class Connection(http.client.HTTPConnection):
            def endheaders(self, message_body=None, *, encode_chunked=False):
                if write_guard is None:
                    return super().endheaders(message_body, encode_chunked=encode_chunked)
                if self.sock is None:
                    self.connect()
                # Cover both header and form body writes. Connecting, queueing
                # and waiting for the reply are outside the caller's guard.
                with write_guard() as validate:
                    self.sock.authority = validate if callable(validate) else lambda: validate
                    try:
                        return super().endheaders(message_body, encode_chunked=encode_chunked)
                    finally:
                        self.sock.authority = None

            def connect(self):
                transport.check_cancel()
                family = socket.AF_INET if ipaddress.ip_address(endpoint.host).version == 4 else socket.AF_INET6
                raw = transport._open_socket(family, endpoint)
                owned.append(raw)
                # Publish before any failing syscall so finally always attempts close.
                self.sock = _DeadlineSocket(transport, raw, deadline, before_send)
                remaining = deadline - transport.now()
                if remaining <= 0:
                    raise TimeoutError()
                raw.settimeout(remaining)
                raw.connect((endpoint.host, endpoint.port) if family == socket.AF_INET
                            else (endpoint.host, endpoint.port, 0, 0))

        connection = Connection(endpoint.host, endpoint.port, timeout=timeout)
        try:
            headers={'Accept': accept, 'Connection': 'close'}
            if body is not None:headers['Content-Type']='application/x-www-form-urlencoded'
            connection.request(method, path, body=body, headers=headers)
            self.progress.transmitted = True
            response = connection.getresponse()
            self.progress.response_started = True
            with response:
                if response.status != 200:
                    raise AlpacaError('redirect_refused' if 300 <= response.status < 400 else 'http_error')
                if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
                    raise AlpacaError('unsupported_content_encoding')
                result = consume(response)
                if not self.retain_completed_response:
                    self.check_cancel()
                    if self.now() >= deadline:
                        raise TimeoutError()
                self.progress.completed = True
                return result
        finally:
            try:
                connection.close()
                for raw in owned:
                    raw.close()
                self.closed = True
            except OSError:
                self.closed = False
                if not (self.retain_completed_response and self.progress.completed):
                    raise AlpacaError('cleanup_failed') from None

    def guarded_get(self, endpoint, path, timeout, cancel):
        """Read inside the current device queue slot, on a separate transport."""
        self.progress = ExchangeProgress()
        self.received = 0
        return self._request_wire(endpoint, 'GET', path, timeout, None,
                                  'application/json', self._json_response, cancel)

    def _json_response(self, response):
        if response.headers.get_content_type() != 'application/json':
            raise AlpacaError('unsupported_content_type')
        lengths = response.headers.get_all('Content-Length', [])
        if lengths and (len(lengths) != 1 or len(lengths[0]) > 10 or not lengths[0].isascii() or not lengths[0].isdecimal()
                        or int(lengths[0]) > MAX_RESPONSE_BYTES):
            raise AlpacaError('response_limit')
        if lengths and response.headers.get('Transfer-Encoding'):
            raise AlpacaError('malformed_http')
        body = response.read(MAX_RESPONSE_BYTES)
        if lengths and len(body) != int(lengths[0]):
            raise AlpacaError('truncated_response')
        if len(body) >= MAX_RESPONSE_BYTES or self.received >= MAX_RESPONSE_BYTES:
            raise AlpacaError('response_limit')
        return body


@dataclass(frozen=True)
class AlpacaResult:
    outcome: str
    source: str
    path: str
    value: object = None
    error_number: int | None = None
    client_transaction_id: int | None = None
    server_transaction_id: int | None = None
    network_attempted: bool = False
    received_http_bytes: int = 0
    socket_closed: bool | None = None
    active_session_ready: bool = False
    received_utc: str | None = None


@dataclass(frozen=True)
class AlpacaDevice:
    device_type: str
    number: int
    name: str


def _envelope(body, transaction):
    try:
        if type(body) is not bytes or not 1 <= len(body) <= MAX_RESPONSE_BYTES:
            raise ValueError()
        text = body.decode('utf-8', errors='strict')
        _check_depth(text, 16)
        data = json.loads(text, object_pairs_hook=_object, parse_int=_integer, parse_float=_float,
                          parse_constant=_reject_constant)
        if (type(data) is not dict or not _uint(data.get('ClientTransactionID'))
                or not _uint(data.get('ServerTransactionID'))
                or type(data.get('ErrorNumber')) is not int or not -(2**31) <= data['ErrorNumber'] <= 2**31-1
                or type(data.get('ErrorMessage')) is not str):
            raise ValueError()
        if data['ClientTransactionID'] != transaction:
            raise AlpacaError('correlation_error')
        if data['ErrorNumber'] == 0 and ('Value' not in data or data['ErrorMessage'] != ''):
            raise ValueError()
        return data
    except AlpacaError:
        raise
    except Exception:
        raise AlpacaError('malformed_response') from None


def _devices(value):
    if type(value) is not list or len(value) > 64:
        raise AlpacaError('invalid_value')
    devices, seen = [], set()
    for item in value:
        if type(item) is not dict or type(item.get('DeviceType')) is not str or not _uint(item.get('DeviceNumber')):
            raise AlpacaError('invalid_value')
        kind, number = item['DeviceType'].lower(), item['DeviceNumber']
        if kind not in DEVICE_TYPES or (kind, number) in seen:
            raise AlpacaError('invalid_value')
        seen.add((kind, number))
        devices.append(AlpacaDevice(kind, number, sanitized_text(item.get('DeviceName'))))
    return tuple(devices)


def _property(value, kind):
    if kind == 'text':
        return sanitized_text(value)
    if kind == 'utc_datetime':
        # Alpaca UTCDate uses an explicit Z suffix. Validate the calendar but
        # preserve the wire precision; Python datetime alone truncates sub-us digits.
        if (type(value) is str and re.fullmatch(
                r'[0-9]{4}-[0-9]{2}-[0-9]{2}T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](?:\.[0-9]{1,9})?Z', value)):
            try:
                datetime.fromisoformat(value[:-1] + '+00:00')
                return value
            except ValueError:
                pass
        raise AlpacaError('invalid_value')
    if kind == 'texts':
        if type(value) is list and len(value) <= 64:
            return tuple(sanitized_text(item) for item in value)
    elif kind == 'bool':
        if type(value) is bool:
            return value
    elif kind in ('positive', 'nonnegative_int'):
        if _uint(value) and (kind != 'positive' or value > 0):
            return value
    elif kind == 'integer':
        if type(value) is int and -2**31 <= value < 2**31:return value
    elif kind == 'switch_count':
        if type(value) is int and 0 <= value <= 256:return value
    elif kind == 'camera_state':
        if type(value) is int and 0 <= value <= 5:
            return value
    elif kind == 'tracking_rate':
        if type(value) is int and 0 <= value <= 3:return value
    elif kind == 'tracking_rates':
        if type(value) is list and len(value)<=4 and all(type(v) is int and 0<=v<=3 for v in value) and len(set(value))==len(value):return tuple(value)
    elif kind == 'equatorial':
        if type(value) is int and 0 <= value <= 4:
            return value
    elif kind == 'filter_position':
        if type(value) is int and -1 <= value <= 2**31 - 1:
            return value
    else:
        ranges = {'ra': (0, 24), 'dec': (-90, 90), 'alt': (-90, 90), 'az': (0, 360),
                  'temperature': (-273.15, 1000), 'nonnegative': (0, 1e12),
                  'percent': (0, 100), 'finite': (-1e100, 1e100)}
        low, high = ranges[kind]
        if type(value) in (int, float) and isfinite(value) and low <= value <= high:
            return value
    raise AlpacaError('invalid_value')


class AlpacaClient:
    """One owner, bounded explicit read experiment. No implicit discovery/polling."""
    def __init__(self, endpoint, *, permit=None, client_id=1, timeout=5, transport=None):
        if type(endpoint) is not AlpacaEndpoint or not _uint(client_id) or client_id == 0:
            raise ValueError('Explicit endpoint and positive client ID required')
        if type(timeout) not in (int, float) or not isfinite(timeout) or not 0 < timeout <= 5:
            raise ValueError('Timeout must be <=5 seconds')
        permit = ReadPermit(endpoint) if permit is None else permit
        if type(permit) is not ReadPermit or permit.endpoint != endpoint:
            raise ValueError('Matching read permit required')
        self.endpoint, self.permit = endpoint, permit
        self.client_id, self.timeout = client_id, timeout
        self._transport = HTTPTransport() if transport is None else transport
        self._source = 'synthetic_fixture' if getattr(self._transport, 'fixture_only', None) is True else 'native_http_observation'
        self._lock = RLock()
        self._closed = False
        self._attempted = set()
        self._next_transaction = 1
        self.devices, self.versions = (), ()
        self._supported = set()

    @property
    def supported_properties(self):
        with self._lock:
            return tuple(sorted(self._supported))

    def _get(self, path, projector):
        with self._lock:
            def result(outcome, **kwargs):
                source = self._source if kwargs.get('network_attempted') else 'not_observed'
                return AlpacaResult(outcome, source, path, **kwargs)
            if self._closed:
                return result('client_closed')
            if not self.permit.live:
                return result('dry_run')
            if not self.permit.allows(path):
                return result('read_approval_required')
            if path in self._attempted:
                return result('already_attempted')
            if len(self._attempted) >= self.permit.max_requests:
                return result('request_limit')
            self._attempted.add(path)
            transaction = 0
            request_path = path
            if path.startswith('/api/'):
                transaction = self._next_transaction
                self._next_transaction += 1
                base, separator, query = path.partition('?')
                request_path = base + '?' + urlencode({'ClientID': self.client_id, 'ClientTransactionID': transaction}) + ('&'+query if separator else '')
            metadata = {}
            try:
                body = self._transport.get(self.endpoint, request_path, self.timeout)
                data = _envelope(body, transaction)
                metadata = dict(client_transaction_id=transaction, server_transaction_id=data['ServerTransactionID'],
                                error_number=data['ErrorNumber'])
                if data['ErrorNumber']:
                    outcome = {1024: 'not_implemented', 1031: 'not_connected'}.get(data['ErrorNumber'], 'alpaca_error')
                    return result(outcome, network_attempted=True, received_http_bytes=self._transport.received,
                                  socket_closed=self._transport.closed, **metadata)
                value = projector(data['Value'])
                return result('success', value=value, received_utc=datetime.now(timezone.utc).isoformat(), network_attempted=True,
                              received_http_bytes=self._transport.received, socket_closed=self._transport.closed, **metadata)
            except AlpacaError as error:
                known = {'response_limit', 'invalid_clock', 'redirect_refused', 'http_error',
                         'unsupported_content_encoding', 'unsupported_content_type', 'malformed_http',
                         'cleanup_failed', 'malformed_response', 'correlation_error', 'invalid_value', 'truncated_response'}
                outcome = str(error) if str(error) in known else 'transport_error'
            except TimeoutError:
                outcome = 'timeout'
            except ConnectionRefusedError:
                outcome = 'connection_refused'
            except PermissionError:
                outcome = 'network_permission_denied'
            except http.client.HTTPException:
                outcome = 'invalid_http_response'
            except OSError as error:
                outcome = 'network_unreachable' if error.errno in (101,113,10051,10065) else 'transport_error'
            except Exception:
                outcome = 'transport_error'
            return result(outcome, network_attempted=True, received_http_bytes=self._transport.received,
                          socket_closed=self._transport.closed, **metadata)

    def use_verified_inventory(self, devices, versions):
        """Reuse the service's validated management inventory; performs no networking.

        This does not grant any path or establish a device connection. The caller
        must separately enforce freshness and provide the exact bounded read permit.
        """
        if (type(devices) is not tuple or not 1 <= len(devices) <= 64
                or any(type(device) is not AlpacaDevice for device in devices)
                or type(versions) is not tuple or 1 not in versions
                or any(not _uint(version) or version == 0 for version in versions)):
            raise ValueError('Validated management inventory and API version 1 required')
        checked = _devices([{'DeviceType': d.device_type, 'DeviceNumber': d.number,
                             'DeviceName': d.name} for d in devices])
        with self._lock:
            if self._closed or self._attempted:
                raise ValueError('Inventory must precede property requests')
            self.devices, self.versions = checked, versions

    def discover(self):
        response = self._get(MANAGEMENT['configureddevices'], _devices)
        if response.outcome == 'success':
            with self._lock:
                self.devices = response.value
        return response

    def description(self):
        def project(value):
            if type(value) is not dict:
                raise AlpacaError('invalid_value')
            return {key: sanitized_text(value[key]) for key in ('ServerName', 'Manufacturer', 'ManufacturerVersion') if key in value}
        return self._get(MANAGEMENT['description'], project)

    def api_versions(self):
        def project(value):
            if (type(value) is not list or len(value) > 32
                    or any(not _uint(item) or item == 0 for item in value)
                    or len(set(value)) != len(value)):
                raise AlpacaError('invalid_value')
            return tuple(value)
        response = self._get(MANAGEMENT['apiversions'], project)
        if response.outcome == 'success':
            with self._lock:
                self.versions = response.value
        return response

    def read_property(self, device, name):
        if type(device) is not AlpacaDevice:
            raise ValueError('Discovered device required')
        path = property_path(device.device_type, device.number, name)
        with self._lock:
            if device not in self.devices or 1 not in self.versions:
                return AlpacaResult('device_or_api_unqualified', 'not_observed', path)
            response = self._get(path, lambda value: _property(value, (COMMON | PROPERTIES.get(device.device_type, {}))[name]))
            if response.outcome == 'success':
                self._supported.add(path)
            return response

    def read_switch(self, device, member, index):
        if type(device) is not AlpacaDevice or device.device_type != 'switch':
            raise ValueError('Discovered switch required')
        path = switch_path(device.number, member, index)
        with self._lock:
            if device not in self.devices or 1 not in self.versions:
                return AlpacaResult('device_or_api_unqualified', 'not_observed', path)
            return self._get(path, lambda value: _property(value, SWITCH_READS[member]))

    def read_axis(self, device, member, axis):
        if type(device) is not AlpacaDevice or device.device_type!='telescope':
            raise ValueError('Discovered telescope required')
        path=axis_path(device.number,member,axis)
        with self._lock:
            if device not in self.devices or 1 not in self.versions:
                return AlpacaResult('device_or_api_unqualified','not_observed',path)
            return self._get(path,axis_rates if member=='axisrates' else lambda value:_property(value,'bool'))

    def close(self):
        with self._lock:
            self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

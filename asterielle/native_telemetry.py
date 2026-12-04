# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""One-shot credential-free telemetry qualification; never application dispatch.

Candidate schemas/provenance: docs/native-telemetry.md. No auth dependency or signer.
"""
from dataclasses import dataclass
import ipaddress
import json
import re
from math import isfinite
import socket
import time

from .native_transport import NativeTarget
from .seestar_protocol import (_check_depth, _integer, _float, _object,
                              _reject_constant, _Rejected)

SUPPORTED_METHODS = frozenset(('pi_get_info', 'get_device_state', 'get_view_state',
                               'scope_get_equ_coord'))
# Prepared experiment scope, not a grant. Application/auth allowlists stay unchanged.
LIVE_EXPERIMENT_METHODS = frozenset(('pi_get_info',))
BENIGN_EVENTS = frozenset(('PiStatus', 'DiskSpace'))


class DiagnosticStop(Exception):
    pass


def request_frame(method):
    if type(method) is not str or method not in SUPPORTED_METHODS:
        raise ValueError('Unsupported telemetry method')
    return json.dumps({'id': 1, 'method': method}, separators=(',', ':')).encode('ascii') + b'\r\n'


def confirmation_token(target, method):
    if type(target) is not NativeTarget:
        raise ValueError('Explicit numeric target required')
    request_frame(method)
    return (f'phase-1w:telemetry:{target.host}:4700:{method}:'
            'idle:app-disconnected:voice-enabled:one-request')


@dataclass(frozen=True)
class TelemetryPermit:
    target: NativeTarget
    method: str
    token: str | None = None
    live: bool = False
    idle: bool = False
    app_disconnected: bool = False
    voice_enabled: bool = False

    def __post_init__(self):
        if type(self.target) is not NativeTarget:
            raise ValueError('Explicit numeric target required')
        request_frame(self.method)
        if (any(type(v) is not bool for v in (self.live, self.idle, self.app_disconnected, self.voice_enabled))
                or (self.token is not None and (type(self.token) is not str or len(self.token) > 512))):
            raise ValueError('Explicit telemetry scope required')

    @property
    def allowed(self):
        return (self.method in LIVE_EXPERIMENT_METHODS and self.live and self.idle
                and self.app_disconnected and self.voice_enabled
                and self.token == confirmation_token(self.target, self.method))


def _project(method, result):
    """Only established candidate paths, never recursive/raw dictionary exposure."""
    values = {}

    def take(section, key, kind, low=None, high=None):
        source = result if section is None else result.get(section)
        if type(source) is not dict:
            return
        value = source.get(key)
        if kind == 'text':
            valid = (type(value) is str and 0 < len(value) <= 64
                     and all(c.isascii() and (c.isalnum() or c in ' ._-') for c in value))
        elif kind == 'number':
            valid = type(value) in (int, float) and isfinite(value) and low <= value <= high
        elif kind == 'integer':
            valid = type(value) is int and low <= value <= high
        else:
            valid = type(value) is bool
        if valid:
            values[f'{section}.{key}' if section else key] = value

    if method == 'get_device_state':
        for key in ('product_model', 'firmware_ver_string'):
            take('device', key, 'text')
        take('device', 'firmware_ver_int', 'integer', 0, 2**31 - 1)
        take('pi_status', 'battery_capacity', 'number', 0, 100)
        for key in ('temp', 'battery_temp'):
            take('pi_status', key, 'number', -1e6, 1e6)
        # Numeric enum/units remain unqualified; no charging/Celsius conversion.
        take('pi_status', 'charger_status', 'integer', 0, 65535)
        take('mount', 'equ_mode', 'bool')
        take('client', 'is_master', 'bool')
    elif method == 'scope_get_equ_coord':
        for key in ('ra', 'dec'):
            take(None, key, 'number', -1e12, 1e12)
    elif method == 'get_view_state':
        for key in ('state', 'mode', 'stage'):
            take('View', key, 'text')
    # pi_get_info has no qualified field paths: deliberately no guessed projection.
    return values


def parse_response(body, method):
    """Return a fixed outcome and projected fields. No peer error text survives."""
    request_frame(method)
    try:
        if type(body) is not bytes or not body or len(body) > 8192:
            raise ValueError()
        text = body.decode('utf-8', errors='strict')
        _check_depth(text, 16)
        data = json.loads(text, parse_int=_integer, parse_float=_float,
                          parse_constant=_reject_constant, object_pairs_hook=_object)
        if type(data) is not dict:
            raise ValueError()
        if 'Event' in data:
            if type(data['Event']) is not str or any(k in data for k in ('id', 'method', 'result', 'error', 'jsonrpc')):
                raise ValueError()
            return ('event' if data['Event'] in BENIGN_EVENTS else 'unexpected_event'), {}
        if (type(data.get('id')) is not int or type(data.get('method')) is not str
                or ('jsonrpc' in data and data['jsonrpc'] != '2.0')):
            raise ValueError()
        if data['id'] != 1 or data['method'] != method:
            return 'correlation_error', {}
        if 'code' in data and type(data['code']) is not int:
            raise ValueError()
        if 'error' in data or ('code' in data and data['code'] != 0):
            return 'remote_rejected', {}
        if type(data.get('code')) is not int or data['code'] != 0 or type(data.get('result')) is not dict:
            raise ValueError()
        values = _project(method, data['result'])
        return ('telemetry_received' if values else 'response_received'), values
    except (ValueError, TypeError, UnicodeError, RecursionError, _Rejected):
        return 'malformed_response', {}



# Only fixed schema labels survive. Unknown keys can themselves contain identifiers.
_SCHEMA_KEYS = frozenset(('jsonrpc', 'id', 'method', 'code', 'result', 'device', 'info',
                          'system', 'model', 'product_model', 'firmware_ver_int',
                          'firmware_ver_string', 'version', 'firmware', 'hardware',
                          'software', 'os', 'arch', 'name', 'sn', 'serial', 'token'))


def sanitized_response_evidence(body, method):
    """Capture validated success structure, never arbitrary keys or string contents.

    Observed fields are path/value claims, not an inferred pi_get_info schema.
    """
    outcome, _ = parse_response(body, method)
    if outcome not in ('response_received', 'telemetry_received'):
        raise ValueError('Successful correlated response required')
    data = json.loads(body)
    observed = {}
    nodes = 0

    def shape(value, path=()):
        nonlocal nodes
        nodes += 1
        if nodes > 256:
            return {'type': 'omitted', 'redacted': True}
        if type(value) is dict:
            fields = {}
            for index, (key, child) in enumerate(value.items()):
                if index >= 64:
                    fields['[remaining_fields]'] = {'type': 'omitted', 'redacted': True}
                    break
                label = key if key in _SCHEMA_KEYS else f'[redacted_field_{index + 1}]'
                fields[label] = shape(child, path + (label,))
            return {'type': 'object', 'fields': fields}
        if type(value) is list:
            return {'type': 'array', 'items': [shape(child, path + ('[]',)) for child in value[:8]],
                    'truncated': len(value) > 8}
        kind = {str: 'string', bool: 'boolean', int: 'integer', float: 'number', type(None): 'null'}[type(value)]
        key = path[-1] if path else None
        # Only known model labels and numeric version syntax, at fixed result paths.
        safe_path = (path and path[0] == 'result' and
                     all(part in ('result', 'device', 'info', 'system') for part in path[:-1]))
        safe = safe_path and (
            (key in ('model', 'product_model') and type(value) is str and
             value in ('Seestar S30', 'Seestar S30 Pro', 'Seestar S50', 'S30', 'S30 Pro', 'S30Pro', 'S50')) or
            (key in ('firmware_ver_string', 'version') and type(value) is str and
             re.fullmatch(r'[0-9]{1,4}(?:\.[0-9]{1,4}){1,3}', value) is not None) or
            (key == 'firmware_ver_int' and type(value) is int and 0 <= value <= 2**31 - 1))
        if safe:
            observed['.'.join(path)] = value
        return {'type': kind, 'redacted': True}

    return {'response_structure': shape(data), 'observed_information': observed}


def telemetry_probe(permit, *, socket_factory=None, clock=time.monotonic):
    if type(permit) is not TelemetryPermit:
        raise ValueError('Explicit telemetry permit required')
    report = dict(outcome='dry_run', target={'ip': permit.target.host, 'port': 4700},
                  request_method=permit.method, request_id=1, network_attempted=False,
                  connected=False, socket_closed=None, writes=0, application_bytes_sent=0,
                  received_bytes=0, frames=0, authenticated=False, authentication='unknown',
                  active_session_ready=False, schema_verified=False, telemetry={},
                  source='unqualified_native_diagnostic', elapsed_seconds=None)
    if not permit.live:
        return report
    if not permit.allowed:
        report['outcome'] = 'operator_approval_required'
        return report
    factory = socket.socket if socket_factory is None else socket_factory
    sock = None
    start = last = response_end = None
    buffer = bytearray()
    phase = 'connect'

    def now():
        nonlocal last
        value = clock()
        if (type(value) not in (int, float) or not isfinite(value) or not 0 <= value <= 2**53
                or (last is not None and value < last)):
            raise DiagnosticStop('invalid_clock')
        last = value
        return value

    def remaining():
        end = start + 4
        if response_end is not None:
            end = min(end, response_end)
        value = end - now()
        if value <= 0:
            raise TimeoutError()
        return value

    try:
        start = now()
        frame = request_frame(permit.method)
        family = socket.AF_INET if ipaddress.ip_address(permit.target.host).version == 4 else socket.AF_INET6
        endpoint = ((permit.target.host, 4700) if family == socket.AF_INET
                    else (permit.target.host, 4700, 0, 0))
        report['network_attempted'] = True
        sock = factory(family, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 0)
        connect_end = min(start + 1, start + 4)
        connect_budget = connect_end - now()
        if connect_budget <= 0:
            raise TimeoutError()
        sock.settimeout(connect_budget)
        sock.connect(endpoint)
        report['connected'] = True
        if now() >= connect_end:
            raise TimeoutError()
        remaining()
        phase = 'response'
        response_end = min(start + 4, now() + 3)
        sock.settimeout(remaining())
        report['writes'] = 1
        report['application_bytes_sent'] = None  # Partial send cannot be inferred on failure.
        sock.sendall(frame)
        report['application_bytes_sent'] = len(frame)
        remaining()
        while True:
            sock.settimeout(remaining())
            size = min(4096, 65536 - report['received_bytes'])
            if not size:
                raise DiagnosticStop('byte_limit')
            chunk = sock.recv(size)
            if type(chunk) is not bytes or len(chunk) > size:
                raise DiagnosticStop('transport_contract_error')
            report['received_bytes'] += len(chunk)
            remaining()
            if not chunk:
                raise DiagnosticStop('malformed_response' if buffer else 'peer_closed')
            found = None
            for byte in chunk:
                buffer.append(byte)
                if buffer[-2:] == b'\r\n':
                    body = bytes(buffer[:-2])
                    buffer.clear()
                    report['frames'] += 1
                    if report['frames'] > 64:
                        raise DiagnosticStop('event_limit')
                    outcome, values = parse_response(body, permit.method)
                    if outcome == 'event':
                        continue
                    if found is not None:
                        raise DiagnosticStop('unexpected_response')
                    if outcome not in ('telemetry_received', 'response_received'):
                        raise DiagnosticStop(outcome)
                    found = outcome, values, sanitized_response_evidence(body, permit.method)
                elif len(buffer) > 8193:
                    raise DiagnosticStop('message_limit')
            remaining()
            if found is not None:
                if buffer:
                    raise DiagnosticStop('unexpected_response')
                report['telemetry'] = found[1]
                report.update(found[2])
                raise DiagnosticStop(found[0])
    except DiagnosticStop as error:
        report['outcome'] = str(error)
    except TimeoutError:
        report['outcome'] = 'connect_timeout' if phase == 'connect' else 'timeout'
    except ConnectionRefusedError:
        report['outcome'] = 'connection_refused'
    except KeyboardInterrupt:
        report['outcome'] = 'cancelled'
    except Exception:
        report['outcome'] = 'transport_error'
    finally:
        buffer.clear()
        if sock is not None:
            try:
                sock.close()
                report['socket_closed'] = True
            except OSError:
                report['socket_closed'] = False
                report['connection_outcome'] = report['outcome']
                report['outcome'] = 'cleanup_failed'
        if start is not None:
            try:
                now()  # Include a blocking timeout and local cleanup in elapsed time.
            except Exception:
                pass  # A broken clock must not hide the original outcome.
        if start is not None and last is not None:
            report['elapsed_seconds'] = round(last - start, 6)
    return report

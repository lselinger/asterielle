# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Original, offline, receive-only candidate-schema decoder. No transport or hooks.

Prior protocol-source inspection occurred; no clean-room provenance is claimed.
See docs/protocol-decoder.md for attribution, limits and unverified assumptions.
"""
from dataclasses import dataclass, field, replace
from enum import Enum
import json
from math import isfinite

MAX_MESSAGE_BYTES = 65536
MAX_BUFFER_BYTES = 65537
MAX_DEPTH = 32
MAX_NUMBER_CHARS = 64


class Issue(str, Enum):
    EMPTY = 'empty_frame'
    UTF8 = 'invalid_utf8'
    JSON = 'malformed_json'
    NUMBER = 'invalid_number'
    DUPLICATE_KEY = 'duplicate_key'
    DEPTH = 'depth_limit'
    MESSAGE_SIZE = 'message_limit'
    BUFFER_SIZE = 'buffer_limit'
    TRUNCATED = 'truncated_frame'


class Envelope(str, Enum):
    RESPONSE = 'response'
    EVENT = 'event'
    UNKNOWN = 'unknown'


class Category(str, Enum):
    RESPONSE = 'response'
    EVENT = 'event'
    DEVICE_STATUS = 'device_status'
    IMAGING_PROGRESS = 'imaging_progress'
    STACK_NOTIFICATION = 'stack_notification'
    UNKNOWN = 'unknown'


class ValueState(str, Enum):
    MISSING = 'missing'
    UNKNOWN = 'unknown'
    OBSERVED = 'observed'
    INFERRED = 'inferred'


class Freshness(str, Enum):
    UNKNOWN = 'unknown'
    FRESH = 'fresh'
    STALE = 'stale'


class Reason(str, Enum):
    ABSENT = 'absent'
    INVALID = 'invalid_or_unrecognized'
    UNIT = 'unit_unverified'
    EXTERNAL = 'transport_state_external'
    VIEW_STAGE = 'inferred_from_view_stage'


@dataclass(frozen=True)
class Reading:
    value: float | int | str | bool | None = None
    state: ValueState = ValueState.MISSING
    unit: str | None = None
    reason: Reason | None = Reason.ABSENT
    freshness: Freshness = Freshness.UNKNOWN

    def with_age(self, age_seconds, ttl_seconds):
        """Receipt freshness only; caller owns time and identity/ordering checks."""
        if (type(age_seconds) not in (float, int) or not 0 <= age_seconds <= 2**53
                or type(ttl_seconds) not in (float, int) or not 0 < ttl_seconds <= 86400
                or not isfinite(age_seconds) or not isfinite(ttl_seconds)):
            raise ValueError('Finite nonnegative age and positive TTL <=86400 required')
        if self.value is None:
            return self
        return replace(self, freshness=Freshness.STALE if age_seconds >= ttl_seconds else Freshness.FRESH)


@dataclass(frozen=True)
class Observations:
    # These records describe claims in one message, never a merged device snapshot.
    connection: Reading = field(default_factory=lambda: Reading(state=ValueState.UNKNOWN, reason=Reason.EXTERNAL))
    battery_percent: Reading = Reading()
    temperature: Reading = Reading()
    battery_temperature: Reading = Reading()
    right_ascension: Reading = Reading()
    declination: Reading = Reading()
    capture_state: Reading = Reading()
    stage: Reading = Reading()
    imaging_active: Reading = Reading()
    exposure_seconds: Reading = Reading()
    accepted_frames: Reading = Reading()
    rejected_frames: Reading = Reading()
    elapsed_seconds: Reading = Reading()
    accumulated_integration_seconds: Reading = Reading()


@dataclass(frozen=True)
class Message:
    envelope: Envelope = Envelope.UNKNOWN
    category: Category = Category.UNKNOWN
    observations: Observations = field(default_factory=Observations)
    method: str | None = None  # Only a fixed known name, never arbitrary wire text.
    event: str | None = None
    request_id: int | None = None
    remote_error: bool = False
    issue: Issue | None = None
    schema_verified: bool = False  # Candidate rules only; no firmware qualification.


class _Rejected(ValueError):
    def __init__(self, issue):
        self.issue = issue
        super().__init__(issue.value)


def _reject_constant(_):
    raise _Rejected(Issue.NUMBER)


def _integer(token):
    if len(token) > MAX_NUMBER_CHARS:
        raise _Rejected(Issue.NUMBER)
    return int(token)


def _float(token):
    if len(token) > MAX_NUMBER_CHARS:
        raise _Rejected(Issue.NUMBER)
    value = float(token)
    mantissa = token.lower().split('e')[0]
    if not isfinite(value) or (value == 0 and any(c in '123456789' for c in mantissa)):
        raise _Rejected(Issue.NUMBER)
    return value


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _Rejected(Issue.DUPLICATE_KEY)
        result[key] = value
    return result


def _check_depth(text, limit):
    depth, quoted, escaped = 0, False, False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '[{':
            depth += 1
            if depth > limit:
                raise _Rejected(Issue.DEPTH)
        elif char in ']}':
            depth -= 1


def _numeric(data, key, low, high, *, integer=False, scale=1, unit=None, unverified=False):
    if key not in data:
        return Reading()
    value = data[key]
    valid_type = type(value) is int if integer else type(value) in (int, float)
    if not valid_type or not low <= value <= high or not isfinite(value):
        return Reading(state=ValueState.UNKNOWN, reason=Reason.INVALID)
    converted = value / scale if scale != 1 else value
    if (not isfinite(converted) or not low / scale <= converted <= high / scale
            or (value != 0 and converted == 0)):
        return Reading(state=ValueState.UNKNOWN, reason=Reason.INVALID)
    return Reading(converted,
                   ValueState.UNKNOWN if unverified else ValueState.OBSERVED,
                   unit, Reason.UNIT if unverified else None)


def _token(data, key, choices):
    if key not in data:
        return Reading()
    value = data[key]
    if type(value) is str and value in choices:
        return Reading(value, ValueState.OBSERVED, reason=None)
    return Reading(state=ValueState.UNKNOWN, reason=Reason.INVALID)


def _status(data):
    return Observations(
        battery_percent=_numeric(data, 'battery_capacity', 0, 100, unit='%'),
        temperature=_numeric(data, 'temp', -10000, 10000, unverified=True),
        battery_temperature=_numeric(data, 'battery_temp', -10000, 10000, unverified=True))


def power_readings(battery_percent, charge_online, charger_status):
    """Keep recognized, explicitly reported native power values only."""
    readings = {}
    if type(battery_percent) in (int, float) and 0 <= battery_percent <= 100:
        readings['battery_percent'] = battery_percent
    if type(charge_online) is bool:
        readings['charge_online'] = charge_online
    if type(charger_status) is str:
        if charger_status == 'Discharging' or (
                charger_status in ('Charging', 'Full') and charge_online is not False):
            readings['charger_status'] = charger_status
    return readings


def _exposure(data):
    if 'Exposure' not in data:
        return Reading()
    exposure = data['Exposure']
    if type(exposure) is not dict:
        return Reading(state=ValueState.UNKNOWN, reason=Reason.INVALID)
    return _numeric(exposure, 'exp_ms', 0, 86400000, scale=1000, unit='s')


def _progress(data, *, view=True):
    if view:
        # View counters belong only to View.Stack, never to the View root.
        stack = data.get('Stack', {})
        source = stack if type(stack) is dict else None
        exposure_reading = _exposure(data)
        if source is not None:
            nested_exposure = _exposure(source)
            if exposure_reading.state is ValueState.MISSING:
                exposure_reading = nested_exposure
            elif (nested_exposure.state is not ValueState.MISSING
                  and nested_exposure != exposure_reading):
                # Both locations are supported; contradictory claims fail closed.
                exposure_reading = Reading(state=ValueState.UNKNOWN, reason=Reason.INVALID)
    else:
        # Stack notifications use only root counters. Nested Stack/Exposure and
        # view state/stage are unsupported in this envelope and are ignored.
        source = data
        exposure_reading = Reading()
    state = _token(data, 'state', ('working', 'idle', 'stopped', 'complete', 'fail')) if view else Reading()
    stage = _token(data, 'stage', ('Stack', 'ContinuousExposure', 'RTSP')) if view else Reading()
    active = Reading()
    if state.value == 'working' and stage.value in ('Stack', 'ContinuousExposure'):
        active = Reading(True, ValueState.INFERRED, reason=Reason.VIEW_STAGE)
    elif state.state is not ValueState.MISSING or stage.state is not ValueState.MISSING:
        active = Reading(state=ValueState.UNKNOWN, reason=Reason.INVALID)
    return Observations(capture_state=state, stage=stage, imaging_active=active,
                        exposure_seconds=exposure_reading,
                        accepted_frames=(_numeric(source, 'stacked_frame', 0, 2**53-1, integer=True)
                                         if source is not None else Reading(state=ValueState.UNKNOWN, reason=Reason.INVALID)),
                        rejected_frames=(_numeric(source, 'dropped_frame', 0, 2**53-1, integer=True)
                                         if source is not None else Reading(state=ValueState.UNKNOWN, reason=Reason.INVALID)),
                        elapsed_seconds=(_numeric(source, 'lapse_ms', 0, 365*86400000, scale=1000, unit='s')
                                         if source is not None else Reading(state=ValueState.UNKNOWN, reason=Reason.INVALID)))


def _classify(data):
    if type(data) is not dict:
        return Message()
    if 'Event' in data:
        if any(key in data for key in ('method', 'result', 'error', 'id')) or type(data['Event']) is not str:
            return Message()
        name = data['Event']
        if name == 'PiStatus':
            return Message(Envelope.EVENT, Category.DEVICE_STATUS, _status(data), event=name)
        if name == 'View':
            return Message(Envelope.EVENT, Category.IMAGING_PROGRESS, _progress(data), event=name)
        if name == 'Stack':
            return Message(Envelope.EVENT, Category.STACK_NOTIFICATION, _progress(data, view=False), event=name)
        if name == 'Client':
            return Message(Envelope.EVENT, Category.EVENT, event=name)
        return Message(envelope=Envelope.EVENT)
    request_id = data.get('id')
    method = data.get('method')
    if (data.get('jsonrpc') != '2.0' or type(request_id) is not int or not 0 <= request_id <= 2**53-1
            or type(method) is not str or not method or not any(key in data for key in ('result', 'error'))):
        return Message()
    if method not in ('get_device_state', 'get_view_state', 'scope_get_equ_coord', 'get_setting'):
        return Message(envelope=Envelope.RESPONSE, request_id=request_id)
    code = data.get('code')
    error = 'error' in data or (type(code) is int and code != 0)
    message = Message(Envelope.RESPONSE, Category.RESPONSE, method=method,
                      request_id=request_id, remote_error=error)
    result = data.get('result')
    if error or type(code) is not int or code != 0 or type(result) is not dict:
        return message
    if method == 'get_device_state':
        status = result.get('pi_status')
        return replace(message, category=Category.DEVICE_STATUS,
                       observations=(_status(status) if type(status) is dict else
                                     _status({key: None for key in ('battery_capacity', 'temp', 'battery_temp')})
                                     if 'pi_status' in result else Observations()))
    if method == 'get_view_state':
        view = result.get('View')
        if type(view) is dict:
            return replace(message, category=Category.IMAGING_PROGRESS, observations=_progress(view))
    if method == 'scope_get_equ_coord':
        return replace(message, observations=Observations(
            right_ascension=_numeric(result, 'ra', -1e12, 1e12, unverified=True),
            declination=_numeric(result, 'dec', -1e12, 1e12, unverified=True)))
    return message


def _decode(body, depth):
    if not body or body.isspace():
        return Message(issue=Issue.EMPTY)
    try:
        text = body.decode('utf-8', errors='strict')
        _check_depth(text, depth)
        data = json.loads(text, parse_constant=_reject_constant, parse_int=_integer,
                          parse_float=_float, object_pairs_hook=_object)
        return _classify(data)
    except UnicodeDecodeError:
        return Message(issue=Issue.UTF8)
    except _Rejected as error:
        return Message(issue=error.issue)
    except (json.JSONDecodeError, RecursionError):
        return Message(issue=Issue.JSON)


class Decoder:
    """Single-owner, bounded CRLF state machine; outputs contain no raw payloads."""
    def __init__(self, *, max_message_bytes=MAX_MESSAGE_BYTES,
                 max_buffer_bytes=MAX_BUFFER_BYTES, max_depth=16):
        for value, ceiling in ((max_message_bytes, MAX_MESSAGE_BYTES),
                               (max_buffer_bytes, MAX_BUFFER_BYTES), (max_depth, MAX_DEPTH)):
            if type(value) is not int or not 1 <= value <= ceiling:
                raise ValueError('Limits must be positive integers within fixed ceilings')
        self._message_limit = max_message_bytes
        self._buffer_limit = max_buffer_bytes
        self._depth = max_depth
        self._buffer = bytearray()
        self._pending_cr = False
        self._discarding = False
        self._active = False

    @property
    def buffered_bytes(self):
        return len(self._buffer) + int(self._pending_cr)

    def reset(self):
        if self._active:
            raise RuntimeError('Finish or close the feed iterator first')
        self._clear()

    def _clear(self):
        self._buffer.clear()
        self._pending_cr = False
        self._discarding = False

    def finish(self):
        if self._active:
            raise RuntimeError('Finish or close the feed iterator first')
        incomplete = self.buffered_bytes and not self._discarding
        self._clear()
        return Message(issue=Issue.TRUNCATED) if incomplete else None

    def feed(self, chunk):
        if type(chunk) is not bytes:
            raise TypeError('Supply bytes only')
        return self._consume(chunk)

    def _append(self, byte):
        size = len(self._buffer) + 1
        issue = (Issue.MESSAGE_SIZE if size > self._message_limit else
                 Issue.BUFFER_SIZE if size > self._buffer_limit else None)
        if issue:
            self._buffer.clear()
            self._discarding = True
        else:
            self._buffer.append(byte)
        return issue

    def _consume(self, chunk):
        if self._active:
            raise RuntimeError('Feed iterators must not overlap')
        self._active = True
        try:
            for byte in chunk:
                if self._discarding:
                    if self._pending_cr and byte == 10:
                        self._clear()
                    else:
                        self._pending_cr = byte == 13
                    continue
                if self._pending_cr:
                    self._pending_cr = False
                    if byte == 10:
                        result = _decode(self._buffer, self._depth)
                        self._buffer.clear()
                        yield result
                        continue
                    issue = self._append(13)
                    if issue:
                        self._pending_cr = byte == 13
                        yield Message(issue=issue)
                        continue
                if byte == 13:
                    if len(self._buffer) + 1 > self._buffer_limit:
                        self._buffer.clear()
                        self._discarding = True
                        # Only delimiter state, no byte content retained in discard mode.
                        self._pending_cr = True
                        yield Message(issue=Issue.BUFFER_SIZE)
                    else:
                        self._pending_cr = True
                else:
                    issue = self._append(byte)
                    if issue:
                        yield Message(issue=issue)
        finally:
            self._active = False

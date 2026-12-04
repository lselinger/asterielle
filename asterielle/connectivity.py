# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline observation contracts. No network transport or application startup hooks.

Fixture lifecycle methods manipulate local records only. This module is deliberately
not imported by the HTTP service or existing simulator; see docs/connectivity.md.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
from math import isfinite
from types import MappingProxyType
from typing import Protocol
from uuid import UUID


class Source(str, Enum):
    SIMULATED = 'simulated'
    REAL_READ_ONLY = 'real_read_only'


class ConnectionState(str, Enum):
    DISCONNECTED = 'disconnected'
    CONNECTING = 'connecting'
    CONNECTED = 'connected'
    DEGRADED = 'degraded'
    UNAVAILABLE = 'unavailable'


class ErrorCode(str, Enum):
    POLICY_DENIED = 'policy_denied'
    MALFORMED = 'malformed_observation'
    IDENTITY = 'identity_mismatch'
    GENERATION = 'obsolete_generation'
    ORDER = 'out_of_order'
    TRANSITION = 'invalid_transition'
    TIMEOUT = 'timeout'
    CLOSED = 'transport_closed'
    AUTH_REQUIRED = 'authentication_required'
    OWNERSHIP = 'ownership_conflict'
    PROTOCOL = 'unsupported_protocol'


class ObservationError(ValueError):
    """Fixed error text: never embed untrusted protocol payloads or credentials."""
    def __init__(self, code):
        self.code = code
        super().__init__(code.value)


def require(condition, code=ErrorCode.MALFORMED):
    if not condition:
        raise ObservationError(code)


def number(value, minimum=0, maximum=2**53 - 1):
    require(type(value) in (int, float) and minimum <= value <= maximum and isfinite(value))
    return value


def integer(value, minimum=0, maximum=2**53 - 1):
    require(type(value) is int and minimum <= value <= maximum)
    return value


def text(value, limit=120):
    require(type(value) is str and 0 < len(value) <= limit and value.isprintable())
    return value


class Operation(str, Enum):
    TELEMETRY = 'telemetry'
    PREVIEW = 'preview_metadata'
    LIVE_STACK = 'live_stack_metadata'


# Semantic operations only. No wire-level commands, including getters, are approved.
REAL_OBSERVATION_ALLOWLIST = frozenset()
SIMULATED_OBSERVATION_ALLOWLIST = frozenset(Operation)


def authorize_observation(source, operation):
    require(type(source) is Source and type(operation) is Operation, ErrorCode.POLICY_DENIED)
    allowed = (SIMULATED_OBSERVATION_ALLOWLIST if source is Source.SIMULATED
               else REAL_OBSERVATION_ALLOWLIST)
    require(operation in allowed, ErrorCode.POLICY_DENIED)


class Support(str, Enum):
    UNKNOWN = 'unknown'
    UNSUPPORTED = 'unsupported'
    VERIFIED = 'verified'


@dataclass(frozen=True)
class Capability:
    support: Support = Support.UNKNOWN
    available: bool = False
    evidence: str | None = None

    def __post_init__(self):
        require(type(self.support) is Support and type(self.available) is bool)
        require(not self.available or self.support is Support.VERIFIED)
        if self.evidence is not None:
            text(self.evidence)
        require(self.support is not Support.VERIFIED or self.evidence is not None)

    def permits_fixture(self):
        require(self.support is Support.VERIFIED and self.available, ErrorCode.POLICY_DENIED)


@dataclass(frozen=True)
class Camera:
    camera_id: str
    preview: Capability = Capability()
    live_stack: Capability = Capability()

    def __post_init__(self):
        text(self.camera_id, 40)
        require(all(c in 'abcdefghijklmnopqrstuvwxyz0123456789_-' for c in self.camera_id))
        require(type(self.preview) is Capability and type(self.live_stack) is Capability)


@dataclass(frozen=True)
class DeviceIdentity:
    device_id: str
    source: Source
    model: str
    cameras: tuple[Camera, ...]
    telemetry: Capability = Capability()

    def __post_init__(self):
        require(type(self.source) is Source)
        text(self.device_id, 50)
        prefix = 'sim:' if self.source is Source.SIMULATED else 'device:'
        require(self.device_id.startswith(prefix), ErrorCode.IDENTITY)
        suffix = self.device_id[len(prefix):]
        try:
            require(str(UUID(suffix)) == suffix, ErrorCode.IDENTITY)
        except (ValueError, AttributeError):
            raise ObservationError(ErrorCode.IDENTITY) from None
        text(self.model, 60)
        require(type(self.cameras) is tuple and 0 < len(self.cameras) <= 8)
        require(all(type(camera) is Camera for camera in self.cameras))
        require(len({c.camera_id for c in self.cameras}) == len(self.cameras))
        require(type(self.telemetry) is Capability)

    def camera(self, camera_id):
        for camera in self.cameras:
            if camera.camera_id == camera_id:
                return camera
        raise ObservationError(ErrorCode.IDENTITY)


@dataclass(frozen=True)
class Telemetry:
    device_id: str
    generation: int
    sequence: int
    received_at: float
    session: str
    battery_percent: float | None = None
    temperature_c: float | None = None
    accepted_frames: int | None = None
    rejected_frames: int | None = None
    elapsed_seconds: float | None = None

    def __post_init__(self):
        text(self.device_id, 50)
        integer(self.generation, 1)
        integer(self.sequence)
        number(self.received_at)
        require(type(self.session) is str and self.session in ('unknown', 'idle', 'imaging'))
        for value, lower, upper in ((self.battery_percent, 0, 100),
                                    (self.temperature_c, -100, 150),
                                    (self.elapsed_seconds, 0, 365 * 86400)):
            if value is not None:
                number(value, lower, upper)
        for value in (self.accepted_frames, self.rejected_frames):
            if value is not None:
                integer(value)

    @classmethod
    def from_mapping(cls, payload):
        require(type(payload) is dict)
        required = {'device_id', 'generation', 'sequence', 'received_at', 'session'}
        require(required <= payload.keys() and payload.keys() <= cls.__dataclass_fields__.keys())
        return cls(**payload)


class FrameKind(str, Enum):
    PREVIEW = 'preview'
    LIVE_STACK = 'live_stack'


@dataclass(frozen=True)
class FrameMetadata:
    device_id: str
    generation: int
    camera_id: str
    kind: FrameKind
    revision: int
    received_at: float
    width: int | None = None
    height: int | None = None
    encoding: str | None = None
    captured_at: datetime | None = None
    stack_count: int | None = None

    def __post_init__(self):
        text(self.device_id, 50)
        integer(self.generation, 1)
        text(self.camera_id, 40)
        require(type(self.kind) is FrameKind)
        integer(self.revision)
        number(self.received_at)
        require((self.width is None) == (self.height is None))
        if self.width is not None:
            integer(self.width, 1, 16384)
            integer(self.height, 1, 16384)
            require(self.width * self.height <= 64_000_000)
        require(self.encoding is None or self.encoding in ('jpeg', 'png', 'raw16', 'fits'))
        if self.captured_at is not None:
            require(type(self.captured_at) is datetime and self.captured_at.tzinfo is not None)
            require(self.captured_at.utcoffset() == timezone.utc.utcoffset(self.captured_at))
        if self.stack_count is not None:
            require(self.kind is FrameKind.LIVE_STACK)
            integer(self.stack_count)


class Freshness(str, Enum):
    MISSING = 'missing'
    FRESH = 'fresh'
    STALE = 'stale'
    DISCONNECTED = 'disconnected'


@dataclass(frozen=True)
class SampleView:
    sample: Telemetry | FrameMetadata | None
    freshness: Freshness
    age_seconds: float | None


@dataclass(frozen=True)
class ObservationView:
    identity: DeviceIdentity
    state: ConnectionState
    generation: int
    error: ErrorCode | None
    telemetry: SampleView
    frames: tuple[SampleView, ...]


class ReadOnlyObserver(Protocol):
    @property
    def identity(self) -> DeviceIdentity: ...

    def snapshot(self, now: float) -> ObservationView: ...


class FixtureObserver:
    """Single-owner offline fixture adapter; ingestion never accepts a real source."""
    def __init__(self, identity, *, telemetry_ttl=15, frame_ttl=30):
        require(type(identity) is DeviceIdentity and identity.source is Source.SIMULATED,
                ErrorCode.POLICY_DENIED)
        number(telemetry_ttl, 0.001, 86400)
        number(frame_ttl, 0.001, 86400)
        self._identity = identity
        self._telemetry_ttl = telemetry_ttl
        self._frame_ttl = frame_ttl
        self._state = ConnectionState.DISCONNECTED
        self._generation = 0
        self._error = None
        self._telemetry = None
        self._frames = {}
        self._clock = 0

    @property
    def identity(self):
        return self._identity

    def _time(self, now):
        number(now)
        require(now >= self._clock, ErrorCode.ORDER)

    def _transition(self, allowed, state, now, error=None):
        self._time(now)
        require(self._state in allowed, ErrorCode.TRANSITION)
        self._state, self._clock, self._error = state, now, error

    def begin_fixture_session(self, now):
        self._transition((ConnectionState.DISCONNECTED, ConnectionState.DEGRADED,
                          ConnectionState.UNAVAILABLE), ConnectionState.CONNECTING, now)
        self._generation += 1
        return self._generation

    def acknowledge_fixture_session(self, now):
        self._transition((ConnectionState.CONNECTING, ConnectionState.DEGRADED),
                         ConnectionState.CONNECTED, now)

    def disconnect_fixture(self, now):
        self._transition(tuple(ConnectionState), ConnectionState.DISCONNECTED, now)

    def fail_fixture(self, error, now):
        require(type(error) is ErrorCode and error in (
            ErrorCode.TIMEOUT, ErrorCode.CLOSED, ErrorCode.AUTH_REQUIRED,
            ErrorCode.OWNERSHIP, ErrorCode.PROTOCOL, ErrorCode.MALFORMED))
        if error in (ErrorCode.AUTH_REQUIRED, ErrorCode.OWNERSHIP, ErrorCode.PROTOCOL):
            state = ConnectionState.UNAVAILABLE
        elif error is ErrorCode.CLOSED:
            state = ConnectionState.DISCONNECTED
        else:
            state = ConnectionState.DEGRADED
        self._transition((ConnectionState.CONNECTING, ConnectionState.CONNECTED,
                          ConnectionState.DEGRADED), state, now, error)

    def _check_sample(self, sample, now, operation):
        authorize_observation(self.identity.source, operation)
        self._time(now)
        require(self._state in (ConnectionState.CONNECTED, ConnectionState.DEGRADED),
                ErrorCode.TRANSITION)
        require(sample.device_id == self.identity.device_id, ErrorCode.IDENTITY)
        require(sample.generation == self._generation, ErrorCode.GENERATION)
        require(self._clock <= sample.received_at <= now, ErrorCode.ORDER)

    def accept_telemetry(self, sample, now):
        require(type(sample) is Telemetry)
        self._check_sample(sample, now, Operation.TELEMETRY)
        self.identity.telemetry.permits_fixture()
        old = self._telemetry
        require(old is None or old.generation != sample.generation or sample.sequence > old.sequence,
                ErrorCode.ORDER)
        self._telemetry, self._clock = sample, now

    def accept_frame(self, sample, now):
        require(type(sample) is FrameMetadata)
        operation = Operation.PREVIEW if sample.kind is FrameKind.PREVIEW else Operation.LIVE_STACK
        self._check_sample(sample, now, operation)
        camera = self.identity.camera(sample.camera_id)
        (camera.preview if sample.kind is FrameKind.PREVIEW else camera.live_stack).permits_fixture()
        key = sample.camera_id, sample.kind
        old = self._frames.get(key)
        if old is not None and old.generation == sample.generation:
            require(sample.revision >= old.revision, ErrorCode.ORDER)
            if sample.revision == old.revision:
                require(replace(sample, received_at=old.received_at) == old)
                self._clock = now
                return  # Cached delivery must not reset first receipt or age.
        self._frames[key], self._clock = sample, now

    def snapshot(self, now):
        self._time(now)
        self._clock = now

        def view(sample, ttl):
            if sample is None:
                return SampleView(None, Freshness.MISSING, None)
            age = now - sample.received_at
            if self._state in (ConnectionState.DISCONNECTED, ConnectionState.UNAVAILABLE):
                status = Freshness.DISCONNECTED
            elif sample.generation != self._generation or self._state is ConnectionState.CONNECTING:
                status = Freshness.STALE
            else:
                status = Freshness.STALE if age >= ttl else Freshness.FRESH
            return SampleView(sample, status, age)

        return ObservationView(self.identity, self._state, self._generation, self._error,
                               view(self._telemetry, self._telemetry_ttl),
                               tuple(view(self._frames[key], self._frame_ttl)
                                     for key in sorted(self._frames)))


class FixtureRegistry:
    def __init__(self, identities):
        observers = [FixtureObserver(identity) for identity in identities]
        require(len({item.identity.device_id for item in observers}) == len(observers),
                ErrorCode.IDENTITY)
        self._observers = MappingProxyType({item.identity.device_id: item for item in observers})

    def device(self, device_id):
        try:
            return self._observers[device_id]
        except (KeyError, TypeError):
            raise ObservationError(ErrorCode.IDENTITY) from None

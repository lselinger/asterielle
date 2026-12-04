# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixture-only bounded coordinator. No real transport, socket, target or live gate.

Injected I/O is trusted test code, not a sandbox. No transport implementation is
provided here. Production device records cannot enter this coordinator.
"""
from dataclasses import dataclass
from math import isfinite
from typing import Protocol
from .device_registry import Device, Onboarding
from .handshake import Handshake, Profile, Reply, Method, State
from .protocol_profiles import candidate, status_frame, introduction_frame
from .seestar_protocol import Decoder, Envelope, Category


class FixtureIO(Protocol):
    fixture_only: bool
    def introduce(self, data: bytes, timeout: float) -> bool: ...
    def open(self, timeout: float) -> None: ...
    def write(self, data: bytes, timeout: float) -> int: ...
    def read(self, size: int, timeout: float) -> bytes: ...
    def close(self) -> None: ...


@dataclass(frozen=True)
class SessionResult:
    outcome: str
    device_id: str | None = None
    generation: int | None = None
    received_bytes: int = 0
    request_completed: bool = False
    closed: bool | None = None
    battery_percent: float | None = None
    schema_verified: bool = False


class _Stop(Exception):
    def __init__(self, outcome):
        self.outcome = outcome


def run_fixture(device, generation, transport, clock, *, approved=False, signer=None,
                auth_introduction=False):
    """One explicitly selected synthetic record/session. No defaults or fallback.

    All I/O calls carry remaining budgets; fake implementations must honor them.
    Real-device permission cannot be supplied to this fixture-only API.
    """
    if type(approved) is not bool or not approved:
        return SessionResult('unapproved')
    if type(device) is not Device:
        return SessionResult('target_required')
    profile = candidate(device.profile)
    if profile.authentication:
        if signer is None:
            return SessionResult('authentication_required')
        from .authenticated_session import run_authenticated_fixture
        return run_authenticated_fixture(device,generation,transport,clock,signer=signer,
                                         introduction=auth_introduction,approved=approved)
    if signer is not None or auth_introduction is not False:
        return SessionResult('unsupported_profile')
    if device.state is not Onboarding.READY:
        return SessionResult('unsupported_profile')
    if getattr(transport, 'fixture_only', False) is not True:
        return SessionResult('fixture_transport_required')
    machine = Handshake(device.id,generation,Profile(known=True,discovery=profile.introduction,
                                                   verify_marker=profile.verify_marker))
    received = 0
    completed = owned = False
    closed = None
    battery = None
    outcome = 'transport_error'
    started = last = None
    step_deadline = None
    decoder = Decoder(max_message_bytes=16384,max_buffer_bytes=16385)

    def now():
        nonlocal started,last
        value = clock()
        if (type(value) not in (int,float) or not 0 <= value <= 2**53
                or not isfinite(value) or (last is not None and value < last)):
            raise _Stop('invalid_clock')
        if started is None:
            started = value
        last = value
        return value - started

    def advance(event, elapsed, **kwargs):
        snapshot = machine.advance(event,elapsed=elapsed,device_id=device.id,
                                   generation=generation,**kwargs)
        if snapshot.state is State.CLEANUP and snapshot.outcome != 'synthetic_status_accepted':
            raise _Stop(snapshot.outcome)
        return snapshot

    def remaining():
        elapsed = now()
        budget = min(10 - elapsed,step_deadline - elapsed)
        if budget <= 0:
            raise _Stop('timeout')
        return budget

    try:
        elapsed = now()
        advance('start',elapsed)
        owned = True  # close even if the first transport call fails mid-creation.
        step_deadline = elapsed + 3
        if profile.introduction:
            if transport.introduce(introduction_frame(device.profile),remaining()) is not True:
                raise _Stop('introduction_rejected')
            elapsed = now()
            advance('discovered',elapsed)
            step_deadline = elapsed + 3
        transport.open(min(1,remaining()))
        elapsed = now()
        advance('connected',elapsed)
        step_deadline = elapsed + 3  # Includes encoding and writing, never reset by reads.
        frame = status_frame(device.profile,1)
        count = transport.write(frame,remaining())
        if type(count) is not int or count != len(frame):
            raise _Stop('send_error')  # May have partially written; never repeat.
        completed = True
        while True:
            chunk = transport.read(min(4096,65536-received),remaining())
            elapsed = now()
            if type(chunk) is not bytes:
                raise _Stop('malformed_response')
            if len(chunk) > min(4096,65536-received):
                raise _Stop('transport_contract_error')
            received += len(chunk)
            advance('tick',elapsed,received_bytes=len(chunk))
            if not chunk:
                outcome = 'malformed_response' if decoder.finish() else 'peer_closed'
                break
            matched = False
            # Always exhaust the decoder iterator before reset/cleanup.
            iterator = decoder.feed(chunk)
            try:
                for message in iterator:
                    if matched:
                        continue
                    advance('tick',elapsed)
                    if message.issue is not None or message.envelope is Envelope.UNKNOWN:
                        raise _Stop('malformed_response')
                    if message.envelope is Envelope.RESPONSE:
                        if message.request_id != 1 or message.method != 'get_device_state':
                            raise _Stop('correlation_error')
                        if message.remote_error:
                            raise _Stop('verification_rejected' if profile.verify_marker else 'rejected')
                        if message.category is not Category.DEVICE_STATUS:
                            raise _Stop('malformed_response')
                        advance('reply',elapsed,reply=Reply(Method.STATUS,1,True))
                        battery = message.observations.battery_percent.value
                        matched = True
            finally:
                iterator.close()
            if matched:
                outcome = 'candidate_response'
                break
            if received >= 65536:
                raise _Stop('byte_limit')
    except _Stop as error:
        outcome = error.outcome
    except TimeoutError:
        outcome = 'timeout'
    except Exception:
        # Trusted injected transport failure, no exception strings or raw data logged.
        outcome = 'transport_error'
    finally:
        decoder.reset()  # Explicit iterator close above permits safe reset.
        # Every accepted session gets exactly one local close.
        if owned:
            try:
                transport.close()
                closed = True
            except Exception:
                closed = False
        if machine.snapshot.state not in (State.CLEANUP,State.CLOSED):
            machine.advance('cancel',elapsed=last-started if started is not None else 0,
                            device_id=device.id,generation=generation)
        machine.advance('closed',elapsed=last-started if started is not None else 0,
                        device_id=device.id,generation=generation)
    return SessionResult(outcome,device.id,generation,received,completed,closed,battery)

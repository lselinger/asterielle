# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure fixture-only handshake model. No wire encoder, transport or credentials.

Actions are descriptive simulation records, never executable commands or grants.
"""
from dataclasses import dataclass
from enum import Enum
from math import isfinite


class State(str, Enum):
    NEW = 'new'
    DISCOVERY = 'discovery'
    CONNECTION = 'connection'
    CHALLENGE = 'challenge'
    AUTHENTICATION = 'authentication'
    VERIFICATION = 'verification'
    STATUS = 'status'
    CLEANUP = 'cleanup'
    CLOSED = 'closed'


class Method(str, Enum):
    CHALLENGE = 'get_verify_str'
    AUTHENTICATION = 'verify_client'
    VERIFICATION = 'pi_is_verified'
    STATUS = 'get_device_state'


@dataclass(frozen=True)
class Profile:
    # Explicit synthetic scenario choices, not inferred firmware requirements.
    known: bool = False
    discovery: bool = False
    authentication: bool = False
    verify_marker: bool = False
    synthetic_signer_available: bool = False

    def __post_init__(self):
        if any(type(value) is not bool for value in self.__dict__.values()):
            raise ValueError('Profile flags must be booleans')


@dataclass(frozen=True)
class Reply:
    """Synthetic semantic claims, not raw protocol or authentication evidence."""
    method: Method
    request_id: int
    accepted: bool
    challenge_available: bool = False
    verified: bool | None = None

    def __post_init__(self):
        if (type(self.method) is not Method or type(self.request_id) is not int
                or not 1 <= self.request_id <= 4 or type(self.accepted) is not bool
                or type(self.challenge_available) is not bool
                or (self.verified is not None and type(self.verified) is not bool)):
            raise ValueError('Invalid synthetic reply')


@dataclass(frozen=True)
class Snapshot:
    device_id: str
    generation: int
    state: State
    outcome: str | None
    # Descriptive next step only. Never contains auth payloads or network addresses.
    action: str | None
    method: Method | None
    request_id: int | None
    verify_marker: bool
    received_bytes: int


class Handshake:
    """Single-owner simulator, caller supplies elapsed time and all events.

    Total 10-second budget, 3 seconds per waiting step, 64 events, 65536 claimed
    received bytes. Limits are model policy, not measured firmware requirements.
    """
    def __init__(self, device_id, generation, profile=Profile()):
        if (type(device_id) is not str or not device_id.startswith('fixture:')
                or not 8 < len(device_id) <= 100 or not device_id.isascii()
                or not all(c.isalnum() or c in ':_-' for c in device_id)
                or type(generation) is not int or not 1 <= generation <= 2**31-1
                or type(profile) is not Profile):
            raise ValueError('Fixture identity, generation and validated profile required')
        self._device_id, self._generation, self._profile = device_id, generation, profile
        self._state = State.NEW
        self._outcome = self._action = self._method = self._request_id = None
        self._last = self._step = 0
        self._events = self._received = self._ids = 0

    @property
    def snapshot(self):
        return Snapshot(self._device_id, self._generation, self._state, self._outcome,
                        self._action, self._method, self._request_id,
                        self._profile.verify_marker if self._state is State.STATUS else False,
                        self._received)

    def _stop(self, outcome):
        self._state, self._outcome, self._action = State.CLEANUP, outcome, 'close_fixture'
        self._method = self._request_id = None

    def _wait(self, state, action, elapsed, method=None):
        self._state, self._action, self._step = state, action, elapsed
        self._method = method
        self._request_id = None
        if method is not None:
            self._ids += 1
            self._request_id = self._ids

    def advance(self, event, *, elapsed, device_id, generation, reply=None, received_bytes=0):
        if device_id != self._device_id or type(generation) is not int or generation != self._generation:
            raise ValueError('Wrong fixture identity or generation')
        if (type(elapsed) not in (int, float) or not 0 <= elapsed <= 2**53
                or not isfinite(elapsed) or elapsed < self._last
                or type(received_bytes) is not int or not 0 <= received_bytes <= 65536
                or type(event) is not str or (reply is not None and type(reply) is not Reply)):
            raise ValueError('Invalid event metadata')
        if self._state is State.CLOSED:
            return self.snapshot
        self._last = elapsed
        if self._state is State.CLEANUP:
            if event == 'closed':
                self._state, self._action = State.CLOSED, None
            return self.snapshot
        if event != 'ingress':self._events += 1
        self._received += received_bytes
        if self._received > 65536:
            self._stop('byte_limit')
        elif elapsed >= 10 or (self._state is not State.NEW and elapsed - self._step >= 3):
            self._stop('timeout')
        elif self._events > 64:
            self._stop('event_limit')
        elif event in ('cancel', 'disconnect', 'malformed', 'warning'):
            self._stop(event)
        elif event in ('tick','ingress'):
            pass
        elif event == 'start' and self._state is State.NEW:
            if not self._profile.known:
                self._stop('unknown_profile')
            elif self._profile.authentication and not self._profile.synthetic_signer_available:
                self._stop('missing_synthetic_signer')
            elif self._profile.discovery:
                self._wait(State.DISCOVERY, 'discover_fixture', elapsed)
            else:
                self._wait(State.CONNECTION, 'connect_fixture', elapsed)
        elif event == 'discovered' and self._state is State.DISCOVERY:
            self._wait(State.CONNECTION, 'connect_fixture', elapsed)
        elif event == 'connected' and self._state is State.CONNECTION:
            if self._profile.authentication:
                self._wait(State.CHALLENGE, 'synthetic_request', elapsed, Method.CHALLENGE)
            else:
                self._wait(State.STATUS, 'synthetic_request', elapsed, Method.STATUS)
        elif event == 'reply' and self._method is not None:
            if reply is None:
                self._stop('malformed')
            elif reply.method is not self._method or reply.request_id != self._request_id:
                self._stop('correlation_error')
            elif not reply.accepted:
                self._stop('rejected')
            elif self._state is State.CHALLENGE:
                if not reply.challenge_available:
                    self._stop('missing_challenge')
                else:
                    self._wait(State.AUTHENTICATION, 'synthetic_request', elapsed, Method.AUTHENTICATION)
            elif self._state is State.AUTHENTICATION:
                if reply.verified is True:
                    # Source-supported envelope ACK; reserve legacy check ID3.
                    self._ids += 1
                    self._wait(State.STATUS, 'synthetic_request', elapsed, Method.STATUS)
                else:
                    self._wait(State.VERIFICATION, 'synthetic_request', elapsed, Method.VERIFICATION)
            elif self._state is State.VERIFICATION:
                if reply.verified is not True:
                    self._stop('unverified')
                else:
                    self._wait(State.STATUS, 'synthetic_request', elapsed, Method.STATUS)
            elif self._state is State.STATUS:
                self._stop('synthetic_status_accepted')
        else:
            self._stop('unexpected_event')
        return self.snapshot

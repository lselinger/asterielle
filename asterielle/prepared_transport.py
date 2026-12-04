# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicitly gated in-memory authentication transport. No live implementation.

All byte responses are caller-supplied synthetic fixtures. Does not accept endpoints,
key paths, socket factories or network flags. Injected clock/signers are trusted code.
"""
import base64
from dataclasses import dataclass, field
import json
from math import isfinite
from .handshake import Method
from .native_authentication import Challenge, Signature, AuthError, request
from .protocol_profiles import ProfileID
from .device_registry import Device
from .connectivity_session import SessionResult, run_fixture

_METHODS=(Method.CHALLENGE,Method.AUTHENTICATION,Method.VERIFICATION,Method.STATUS)


def fixture_marker(device_id,generation):
    return f'phase-1p:offline-auth-only:{device_id}:generation-{generation}'


@dataclass(frozen=True)
class FixturePermit:
    device_id: str
    generation: int
    profile: ProfileID = ProfileID.AUTH
    approved: bool = False
    marker: str | None = None

    def __post_init__(self):
        if (type(self.device_id) is not str or not self.device_id.startswith('fixture:')
                or not 8<len(self.device_id)<=100
                or not all(c.isascii() and (c.isalnum() or c in ':_-') for c in self.device_id)
                or type(self.generation) is not int or not 1<=self.generation<=2**31-1
                or type(self.profile) is not ProfileID or type(self.approved) is not bool
                or (self.marker is not None and (type(self.marker) is not str or len(self.marker)>250))):
            raise ValueError('Invalid offline permit')

    def matches(self,device,generation):
        return (type(device) is Device and type(generation) is int
                and self.approved and self.profile is ProfileID.AUTH
                and device.profile is self.profile and device.id==self.device_id
                and generation==self.generation
                and self.marker==fixture_marker(self.device_id,self.generation))


@dataclass(frozen=True)
class TransportDiagnostics:
    opened: bool
    closed: bool
    writes: int
    sent_bytes: int
    received_bytes: int


class PreparedFixtureTransport:
    """One-shot bounded fake; only run_prepared_fixture can arm the intended flow."""
    fixture_only=True

    def __init__(self,permit,responses,challenge,clock):
        if (type(permit) is not FixturePermit or type(responses) is not tuple or len(responses)!=4
                or any(r is not None and (type(r) is not bytes or len(r)>8194) for r in responses)
                or sum(len(r or b'') for r in responses)>65536 or not callable(clock)):
            raise ValueError('Bounded synthetic responses and explicit permit required')
        self.__challenge=Challenge(challenge,1)
        self.__permit=permit;self.__responses=responses;self.__clock=clock
        self.__armed=self.__opened=self.__closed=False
        self.__pending=False;self.__index=self.__offset=0
        self.__writes=self.__sent=self.__received=0
        self.__last=None;self.__deadline=self.__response_deadline=None

    def __repr__(self):return '<PreparedFixtureTransport synthetic_payloads=redacted>'

    @property
    def diagnostics(self):
        return TransportDiagnostics(self.__opened,self.__closed,self.__writes,self.__sent,self.__received)

    def _arm(self,device,generation):
        if self.__armed or self.__closed or not self.__permit.matches(device,generation):
            raise PermissionError('fixture_permit_required')
        self.__deadline=self.__now()+10
        self.__armed=True

    def __now(self):
        value=self.__clock()
        if (type(value) not in (int,float) or not 0<=value<=2**53 or not isfinite(value)
                or (self.__last is not None and value<self.__last)):
            raise ValueError('invalid_fixture_clock')
        self.__last=value;return value

    def __budget(self,timeout,limit=3):
        if not self.__armed or self.__closed:raise PermissionError('fixture_permit_required')
        if type(timeout) not in (int,float) or not 0<timeout<=limit or not isfinite(timeout):
            raise ValueError('invalid_fixture_budget')
        now=self.__now()
        if now>=self.__deadline:raise TimeoutError('fixture_deadline')
        if timeout>self.__deadline-now:raise ValueError('extended_fixture_budget')
        return now

    def introduce(self,data,timeout):
        raise PermissionError('introduction_disabled')

    def open(self,timeout):
        self.__budget(timeout,1)
        if self.__opened:raise PermissionError('fixture_reconnect_forbidden')
        self.__opened=True

    def write(self,data,timeout):
        now=self.__budget(timeout)
        if not self.__opened or self.__pending or self.__index>=4:
            raise PermissionError('fixture_request_order')
        method=_METHODS[self.__index];request_id=self.__index+1
        if type(data) is not bytes or len(data)>8192:raise ValueError('invalid_fixture_frame')
        if method is Method.AUTHENTICATION:
            try:
                value=json.loads(data)
                raw=base64.b64decode(value['params']['sign'],validate=True)
                expected=request(method,request_id,challenge=self.__challenge,signature=Signature(raw))
            except Exception:
                raise ValueError('invalid_fixture_auth_frame') from None
        else:expected=request(method,request_id)
        if data!=expected:raise PermissionError('fixture_frame_not_permitted')
        self.__writes+=1;self.__sent+=len(data)
        self.__response_deadline=now+timeout
        self.__pending=True
        return len(data)

    def read(self,size,timeout):
        now=self.__budget(timeout)
        if not self.__opened or type(size) is not int or not 1<=size<=min(4096,65536-self.__received):
            raise ValueError('invalid_fixture_read')
        if not self.__pending:
            if self.__index>0:return b''  # Exhausted/truncated fixture acts as peer EOF.
            raise ValueError('invalid_fixture_read')
        if now>=self.__response_deadline:raise TimeoutError('fixture_response_deadline')
        if timeout>self.__response_deadline-now:raise ValueError('extended_response_budget')
        response=self.__responses[self.__index]
        if response is None:raise TimeoutError('synthetic_silent_peer')
        chunk=response[self.__offset:self.__offset+size]
        self.__offset+=len(chunk);self.__received+=len(chunk)
        if self.__offset>=len(response):
            self.__pending=False;self.__index+=1;self.__offset=0
        return chunk

    def close(self):
        self.__closed=True;self.__armed=False;self.__pending=False
        self.__responses=();self.__challenge=None


def run_prepared_fixture(device,generation,transport,clock,*,signer=None,approved=False):
    """No destination or real-mode option; strict bound permit plus existing engine."""
    if type(approved) is not bool or not approved:return SessionResult('unapproved')
    if type(transport) is not PreparedFixtureTransport:return SessionResult('fixture_transport_required')
    try:
        transport._arm(device,generation)
    except Exception:
        return SessionResult('fixture_permit_required')
    try:
        return run_fixture(device,generation,transport,clock,approved=True,signer=signer)
    finally:
        transport.close()  # Idempotent; clears unused fixtures even on admission failure.

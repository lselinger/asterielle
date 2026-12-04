# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded opt-in native TCP adapter. No default target, discovery or auto-connect."""
import base64
from functools import wraps
from dataclasses import dataclass
import hashlib
import ipaddress
import json
from math import isfinite
from pathlib import Path
import socket
from threading import Event, RLock
import time
from .handshake import Method
from .native_authentication import Challenge, Signature, ReplyStream, request, AuthError

def _close_on_error(method):
    @wraps(method)
    def guarded(self,*args,**kwargs):
        try:return method(self,*args,**kwargs)
        except BaseException:
            self.close()
            raise
    return guarded


_METHODS=(Method.CHALLENGE,Method.AUTHENTICATION,Method.VERIFICATION,Method.STATUS)


@dataclass(frozen=True)
class NativeTarget:
    host: str
    port: int

    def __post_init__(self):
        if type(self.host) is not str or '%' in self.host:raise ValueError('Numeric IP required')
        try:address=ipaddress.ip_address(self.host)
        except ValueError:raise ValueError('Numeric IP required; no DNS') from None
        if (address.is_unspecified or address.is_multicast or str(address)=='255.255.255.255'
                or (address.version==6 and address.ipv4_mapped is not None)):
            raise ValueError('Unicast IP required')
        if type(self.port) is not int or self.port!=4700:raise ValueError('Native TCP 4700 required')
        object.__setattr__(self,'host',str(address))


def confirmation_token(target,credential_path):
    if type(target) is not NativeTarget or not isinstance(credential_path,(str,Path)) or not Path(credential_path).is_absolute():
        raise ValueError('Explicit target and absolute credential path required')
    # Hashes the supplied PATH STRING only, never key contents or file metadata.
    path_hash=hashlib.sha256(str(credential_path).encode('utf-8')).hexdigest()
    return (f'phase-1q-auth:{target.host}:4700:path-{path_hash}:'
            'idle:app-disconnected:voice-enabled:one-attempt')


@dataclass(frozen=True)
class OperatorPermit:
    target: NativeTarget
    credential_path: str
    token: str | None = None
    live: bool = False
    idle: bool = False
    app_disconnected: bool = False
    voice_enabled: bool = False
    credential_authorized: bool = False

    def __post_init__(self):
        if (type(self.target) is not NativeTarget or type(self.credential_path) is not str
                or not Path(self.credential_path).is_absolute() or not self.credential_path.isprintable()
                or len(self.credential_path)>4096 or '\0' in self.credential_path
                or any(type(v) is not bool for v in (self.live,self.idle,self.app_disconnected,self.voice_enabled,self.credential_authorized))
                or (self.token is not None and (type(self.token) is not str or len(self.token)>512))):
            raise ValueError('Explicit valid operator scope required')

    @property
    def allowed(self):
        return (type(self.target) is NativeTarget and type(self.credential_path) is str
                and Path(self.credential_path).is_absolute()
                and all(type(x) is bool and x for x in
                        (self.live,self.idle,self.app_disconnected,self.voice_enabled,self.credential_authorized))
                and type(self.token) is str
                and self.token==confirmation_token(self.target,self.credential_path))


def challenge_confirmation_token(target):
    if type(target) is not NativeTarget:raise ValueError('Explicit numeric target required')
    return f'phase-1u:challenge-only:{target.host}:4700:idle:app-disconnected:voice-enabled:one-request'


@dataclass(frozen=True)
class ChallengePermit:
    target: NativeTarget
    token: str | None = None
    live: bool = False
    idle: bool = False
    app_disconnected: bool = False
    voice_enabled: bool = False

    def __post_init__(self):
        if (type(self.target) is not NativeTarget
                or any(type(x) is not bool for x in (self.live,self.idle,self.app_disconnected,self.voice_enabled))
                or (self.token is not None and (type(self.token) is not str or len(self.token)>512))):
            raise ValueError('Explicit bounded challenge scope required')

    @property
    def allowed(self):
        return (self.live and self.idle and self.app_disconnected and self.voice_enabled
                and self.token==challenge_confirmation_token(self.target))


@dataclass(frozen=True)
class TCPDiagnostics:
    connected: bool
    closed: bool
    writes: int
    application_bytes_sent: int | None
    received_bytes: int


class TCPAuthTransport:
    fixture_only=False

    def __init__(self,permit,*,socket_factory=None,clock=time.monotonic):
        if type(permit) not in (OperatorPermit,ChallengePermit):raise ValueError('Explicit operator permit required')
        self.__request_limit=1 if type(permit) is ChallengePermit else 4
        self.__duration=4 if type(permit) is ChallengePermit else 10
        self.__permit=permit;self.__factory=socket.socket if socket_factory is None else socket_factory
        self.__clock=clock;self.__cancel=Event();self.__lock=RLock();self.__socket=None
        self.__started=self.__last=self.__response_deadline=self.__step_deadline=None
        self.__opened=self.__connected=self.__closed=self.__failed=self.__close_ok=False
        self.__index=0;self.__pending=False;self.__challenge=None;self.__stream=ReplyStream()
        self.__writes=self.__sent=self.__received=0

    def __repr__(self):return '<TCPAuthTransport authentication_data=redacted>'

    @property
    def scope(self):return 'challenge_only' if type(self.__permit) is ChallengePermit else 'authentication'

    @property
    def authorized(self):return self.__permit.allowed and not self.__closed

    @property
    def cancelled(self):return self.__cancel.is_set()

    @property
    def diagnostics(self):return TCPDiagnostics(self.__connected,self.__close_ok,self.__writes,self.__sent,self.__received)

    def __now(self):
        value=self.__clock()
        if (type(value) not in (int,float) or not 0<=value<=2**53 or not isfinite(value)
                or (self.__last is not None and value<self.__last)):
            raise ValueError('invalid_clock')
        self.__last=value;return value

    def __budget(self,timeout,maximum=3):
        if not self.authorized or self.__cancel.is_set():raise PermissionError('operator_approval_required_or_cancelled')
        if type(timeout) not in (int,float) or not 0<timeout<=maximum or not isfinite(timeout):raise ValueError('invalid_timeout')
        now=self.__now()
        if self.__started is None:self.__started=now
        end=min(now+timeout,self.__started+self.__duration)
        if self.__step_deadline is not None:end=min(end,self.__step_deadline)
        if now>=end:raise TimeoutError('overall_deadline')
        return end

    def __remaining(self,end):
        if self.__cancel.is_set() or self.__closed:raise PermissionError('cancelled')
        remaining=min(end,self.__started+self.__duration)-self.__now()
        if remaining<=0:raise TimeoutError('deadline')
        return remaining

    def introduce(self,*args):raise PermissionError('introduction_not_permitted')

    def open(self,timeout):
        if self.__opened:raise PermissionError('reconnect_not_permitted')
        end=self.__budget(timeout,1);self.__opened=True
        target=self.__permit.target
        address=ipaddress.ip_address(target.host)
        family=socket.AF_INET if address.version==4 else socket.AF_INET6
        endpoint=(target.host,target.port) if address.version==4 else (target.host,target.port,0,0)
        try:
            self.__socket=self.__factory(family,socket.SOCK_STREAM)
            self.__socket.setsockopt(socket.SOL_SOCKET,socket.SO_KEEPALIVE,0)
            self.__socket.settimeout(self.__remaining(end))
            self.__socket.connect(endpoint)
            self.__remaining(end);self.__connected=True
            self.__step_deadline=self.__last+3
        except BaseException:
            self.close();raise

    @_close_on_error
    def write(self,data,timeout):
        end=self.__budget(timeout)
        if not self.__connected or self.__pending or self.__failed or self.__index>=self.__request_limit:
            raise PermissionError('request_order')
        if type(data) is not bytes or len(data)>8192:raise ValueError('invalid_frame')
        method=_METHODS[self.__index];request_id=self.__index+1
        if method is Method.AUTHENTICATION:
            try:
                value=json.loads(data)
                signature=Signature(base64.b64decode(value['params']['sign'],validate=True))
                expected=request(method,request_id,challenge=self.__challenge,signature=signature)
            except Exception:raise ValueError('invalid_authentication_frame') from None
        else:expected=request(method,request_id)
        if data!=expected:raise PermissionError('frame_not_permitted')
        # Preparation consumes the same budget. Never set a fresh three seconds.
        self.__socket.settimeout(self.__remaining(end))
        self.__stream.expect(method,request_id)
        self.__writes+=1
        try:self.__socket.sendall(data)
        except BaseException:
            self.__sent=None;self.__failed=True;raise
        self.__sent+=len(data);self.__remaining(end)
        self.__response_deadline=end;self.__pending=True
        return len(data)

    @_close_on_error
    def read(self,size,timeout):
        end=self.__budget(timeout)
        if (self.__failed or not self.__pending or type(size) is not int
                or not 1<=size<=min(4096,65536-self.__received)):
            raise ValueError('invalid_read')
        end=min(end,self.__response_deadline)
        self.__socket.settimeout(self.__remaining(end))
        chunk=self.__socket.recv(size)
        if type(chunk) is not bytes or len(chunk)>size:raise ValueError('invalid_transport_reply')
        self.__received+=len(chunk);self.__remaining(end)
        if not chunk:return chunk
        found=False;envelope=False;iterator=self.__stream.feed(chunk)
        try:
            for message in iterator:
                if message.event:continue
                method=_METHODS[self.__index]
                if (found or message.issue or message.method is not method or message.request_id!=self.__index+1
                        or not message.accepted or (method is Method.VERIFICATION and message.verified is not True)):
                    self.__failed=True;continue
                found=True
                if method is Method.CHALLENGE:self.__challenge=message.challenge
                if method is Method.AUTHENTICATION:envelope=message.session_envelope
        except AuthError:
            self.__failed=True  # Return bytes to the coordinator for its fixed classification.
        finally:iterator.close()
        if found:
            if self.__stream.buffered_bytes:self.__failed=True
            self.__index+=2 if envelope else 1;self.__pending=False
            if not self.__failed:self.__step_deadline=self.__last+3
        return chunk

    def cancel(self):
        self.__cancel.set();self.close()

    def close(self):
        with self.__lock:
            if self.__closed:
                if not self.__close_ok:raise OSError('socket_close_failed')
                return
            sock,self.__socket=self.__socket,None
            self.__closed=True;self.__pending=False;self.__challenge=None
            self.__stream.clear()
            if sock is not None:
                try:sock.shutdown(socket.SHUT_RDWR)
                except OSError:pass
                try:sock.close()
                except OSError:
                    self.__close_ok=False;raise
            self.__close_ok=True

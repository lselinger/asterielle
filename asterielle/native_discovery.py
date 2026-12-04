# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded passive UDP prototype. Live allocation is deliberately unavailable.

No active request or sendto operation. Only injected synthetic sockets are accepted.
Unknown native response schemas never become verified telescope identities.
"""
from dataclasses import dataclass, asdict
import ipaddress
import json
from math import isfinite
from .seestar_protocol import _object, _check_depth, _integer, _float, _reject_constant


@dataclass(frozen=True)
class Responder:
    ip: str
    model: str | None = None
    telescope_verified: bool = False
    source: str = 'unqualified_udp_sender'


def parse_response(data,sender):
    if type(data) is not bytes or not 1<=len(data)<=2048:return None
    try:
        if (type(sender) is not tuple or len(sender)<2 or type(sender[0]) is not str
                or type(sender[1]) is not int or not 1<=sender[1]<=65535):return None
        ip=ipaddress.ip_address(sender[0])
        if ip.is_unspecified or ip.is_multicast or ip.is_loopback:return None
        text=data.decode('utf-8');_check_depth(text,8)
        value=json.loads(text,object_pairs_hook=_object,parse_int=_integer,parse_float=_float,parse_constant=_reject_constant)
        if type(value) is not dict:return None
        # No attributed firmware-9.75 schema is established: sender IP only.
        return Responder(str(ip))
    except (ValueError,TypeError,IndexError,UnicodeError):return None


def passive_discovery(*,socket_factory=None,clock=None,fixture_approved=False):
    if (fixture_approved is not True or socket_factory is None
            or getattr(socket_factory,'fixture_only',False) is not True or clock is None):
        return {'state':'blocked','devices':[],'responders':[],'source':'unqualified'}
    sock=None;responders={};total=0;result=None
    try:
        start=last=clock()
        if type(start) not in (int,float) or not isfinite(start) or start<0:raise ValueError
        sock=socket_factory()  # No socket.socket default or live enablement path.
        sock.bind(('127.0.0.1',4720))  # Fixture binding only; not a qualified LAN listener.
        for _ in range(8):
            now=clock()
            if type(now) not in (int,float) or not isfinite(now) or now<last:raise ValueError
            last=now
            if now-start>=2:break
            sock.settimeout(2-(now-start))
            try:data,sender=sock.recvfrom(2049)
            except TimeoutError:break
            total+=len(data)
            if len(data)>2048 or total>8192:break
            now=clock()
            if type(now) not in (int,float) or not isfinite(now) or now<last:raise ValueError
            last=now
            if now-start>=2:break
            item=parse_response(data,sender)
            if item:responders[item.ip]=item
        result={'state':'none_found','devices':[],'responders':[asdict(r) for r in responders.values()],
                'source':'synthetic_transport','reason':'Native response identities are unqualified; IP responders are not telescopes.'}
    except PermissionError:result={'state':'blocked','devices':[],'responders':[],'source':'synthetic_transport'}
    except Exception:result={'state':'error','devices':[],'responders':[],'source':'synthetic_transport'}
    finally:
        if sock is not None:
            try:sock.close()
            except Exception:result={'state':'error','devices':[],'responders':[],'source':'synthetic_transport','reason':'cleanup_failed'}

    return result

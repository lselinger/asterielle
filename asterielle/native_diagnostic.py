# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""One bounded challenge exchange, no signer/credentials or application dispatch.

Transport and clock injection is for deterministic offline tests, not protocol fallback.
"""
from dataclasses import asdict
from math import isfinite
import time
from .native_transport import ChallengePermit,TCPAuthTransport
from .native_authentication import ReplyStream,AuthError,request
from .handshake import Method


class _Done(Exception):
    def __init__(self,outcome):self.outcome=outcome


def challenge_probe(permit,*,socket_factory=None,clock=time.monotonic):
    if type(permit) is not ChallengePermit:raise ValueError('Explicit challenge permit required')
    base={'outcome':'dry_run','network_attempted':False,'native_protocol_responsive':False,
          'challenge_received':False,'authenticated':False,'hardware_verified':False,
          'source':'unqualified_operator_diagnostic','target':{'ip':permit.target.host,'port':permit.target.port},
          'request_method':'get_verify_str','request_id':1}
    if not permit.live:return base
    if not permit.allowed:return dict(base,outcome='operator_approval_required')
    transport=TCPAuthTransport(permit,socket_factory=socket_factory,clock=clock)
    stream=ReplyStream();start=last=None;response_deadline=None;received=events=0
    responsive=challenge=False;outcome='transport_error';phase='connect'
    def now():
        nonlocal start,last
        value=clock()
        if (type(value) not in (int,float) or not 0<=value<=2**53 or not isfinite(value)
                or (last is not None and value<last)):raise _Done('invalid_clock')
        if start is None:start=value
        last=value;return value
    def remaining():
        end=start+4
        if response_deadline is not None:end=min(end,response_deadline)
        budget=end-now()
        if budget<=0:raise _Done('timeout')
        return budget
    try:
        now();base['network_attempted']=True
        transport.open(min(1,remaining()))
        phase='response';response_deadline=now()+3
        transport.write(request(Method.CHALLENGE,1),min(3,remaining()))
        while True:
            chunk=transport.read(min(4096,65536-received),min(3,remaining()))
            remaining();received+=len(chunk)
            if not chunk:raise _Done(stream.finish())
            found=None
            iterator=stream.feed(chunk)
            try:
                for reply in iterator:
                    events+=1
                    if events>64:raise _Done('event_limit')
                    if reply.event:continue
                    if (reply.method is not None and
                            (reply.method is not Method.CHALLENGE or reply.request_id!=1)):
                        raise _Done('correlation_error')
                    if found is not None:raise _Done('unexpected_response')
                    if reply.issue:
                        if reply.method is Method.CHALLENGE and reply.request_id==1:
                            responsive=True
                        raise _Done(reply.issue)
                    if reply.method is not Method.CHALLENGE or reply.request_id!=1:
                        raise _Done('unexpected_response')
                    found=reply
            finally:iterator.close()
            if found is not None:
                if stream.buffered_bytes:raise _Done('unexpected_response')
                if not found.accepted or found.challenge is None:raise _Done('malformed_challenge')
                responsive=challenge=True
                raise _Done('challenge_received')
            if received>=65536:raise _Done('byte_limit')
    except _Done as error:outcome=error.outcome
    except AuthError as error:outcome=error.reason
    except TimeoutError:outcome='connect_timeout' if phase=='connect' else 'timeout'
    except ConnectionRefusedError:outcome='connection_refused'
    except KeyboardInterrupt:outcome='cancelled'
    except Exception:outcome='transport_error'
    finally:
        stream.clear()
        try:transport.close()
        except OSError:pass
    report=dict(base,outcome=outcome,native_protocol_responsive=responsive,challenge_received=challenge,
                transport=asdict(transport.diagnostics),elapsed_seconds=round(last-start,3) if start is not None and last is not None else None)
    if not transport.diagnostics.closed:report.update(outcome='cleanup_failed',connection_outcome=outcome)
    return report

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared authentication coordination with separate fixture and operator admission.

Transport and signing remain injected; the web application never invokes this path.
"""
from dataclasses import dataclass, replace
from math import isfinite
from .connectivity_session import SessionResult, _Stop
from .device_registry import Device, Onboarding
from .handshake import Handshake, Profile, Method, Reply, State
from .protocol_profiles import ProfileID, introduction_frame
from .native_authentication import (AuthenticationResult, AuthError, ReplyStream,
                                    request, sign_challenge, validate_provider)


@dataclass(frozen=True)
class AuthenticatedSessionResult(SessionResult):
    authentication: AuthenticationResult | None = None


def run_authenticated_fixture(device, generation, transport, clock, *, signer=None,
                              introduction=False, approved=False, retain=False, progress=None, cancelled=None):
    """Explicit AUTH fixture and synthetic provider only; no default sender/key.

    Default is a closed one-shot exchange. With retain=True, successful results have
    closed=False and the caller owns transport cleanup. Progress/cancellation hooks
    are trusted offline lifecycle callbacks, never wire-data callbacks.
    """
    if type(approved) is not bool or not approved:
        return AuthenticatedSessionResult('unapproved')
    if type(device) is not Device or device.profile is not ProfileID.AUTH:
        return AuthenticatedSessionResult('unsupported_profile')
    if (type(introduction) is not bool or
            replace(device,profile=ProfileID.VERIFY).state is not Onboarding.READY):
        return AuthenticatedSessionResult('unsupported_profile')
    try:
        validate_provider(signer)
    except AuthError as error:
        return AuthenticatedSessionResult(error.reason)
    try:
        if signer.fixture_only is not True or transport.fixture_only is not True:
            return AuthenticatedSessionResult('fixture_context_required')
    except Exception:
        return AuthenticatedSessionResult('fixture_context_required')
    if type(retain) is not bool or (progress is not None and not callable(progress)) or (cancelled is not None and not callable(cancelled)):
        return AuthenticatedSessionResult('fixture_context_required')
    return _coordinate(device,generation,transport,clock,signer,introduction,fixture=True,
                       retain=retain,progress=progress,cancelled=cancelled)


def _coordinate(device,generation,transport,clock,signer,introduction,*,fixture,
                retain=False,progress=None,cancelled=None):
    # The handshake state machine tracks control flow. Observation evidence comes from replies.
    model_id=device.id if fixture else 'fixture:operator-session-model'
    machine = Handshake(model_id,generation,Profile(known=True,discovery=introduction,
                          authentication=True,synthetic_signer_available=True,verify_marker=True))
    stream = ReplyStream()
    start = last = None
    step_deadline = None
    owned = completed = verified = status_received = False
    closed = None
    received = 0
    current_method = None
    verification_basis = None
    battery = None
    ignored_setting_duplicates = 0
    outcome = 'transport_error'
    challenge = signature = frame = reply = None

    def now():
        nonlocal start,last
        try:
            value = clock()
        except Exception:
            raise _Stop('invalid_clock') from None
        if (type(value) not in (int,float) or not 0 <= value <= 2**53
                or not isfinite(value) or (last is not None and value < last)):
            raise _Stop('invalid_clock')
        if start is None:
            start = value
        last = value
        return value-start

    def remaining():
        budget = min(10-(elapsed:=now()),step_deadline-elapsed)
        if budget <= 0:
            raise _Stop('timeout')
        return budget

    def advance(event,elapsed,**kwargs):
        state = machine.advance(event,elapsed=elapsed,device_id=model_id,generation=generation,**kwargs)
        if state.state is State.CLEANUP and state.outcome != 'synthetic_status_accepted':
            raise _Stop(state.outcome)
        return state

    def check_cancelled():
        if cancelled is None:return
        try:
            value=cancelled()
        except Exception:
            raise _Stop('callback_error') from None
        if type(value) is not bool:raise _Stop('callback_error')
        if value:raise _Stop('cancelled')

    def notify(state):
        check_cancelled()
        if progress is not None:
            try:progress(state)
            except Exception:raise _Stop('callback_error') from None
        check_cancelled()

    def io(operation,*args):
        check_cancelled()
        try:
            value=getattr(transport,operation)(*args)
            check_cancelled()
            return value
        except (TimeoutError,_Stop):
            raise
        except Exception:
            raise _Stop('transport_error') from None

    def receive(method,request_id):
        nonlocal received
        while True:
            chunk = io('read',min(4096,65536-received),remaining())
            elapsed = now()
            if type(chunk) is not bytes or len(chunk)>min(4096,65536-received):
                raise _Stop('transport_contract_error')
            received += len(chunk)
            advance('ingress',elapsed,received_bytes=len(chunk))
            if not chunk:
                raise _Stop(stream.finish())
            found = None
            iterator = stream.feed(chunk)
            try:
                for message in iterator:
                    advance('tick',elapsed)
                    if message.event:
                        continue
                    # Validate correlation before using a challenge or success flag.
                    if message.method is not None and (message.method is not method or message.request_id != request_id):
                        raise _Stop('correlation_error')
                    if message.issue:
                        raise _Stop(message.issue)
                    if found is not None or message.method is not method or message.request_id != request_id:
                        raise _Stop('unexpected_response')
                    found = message
            finally:
                iterator.close()
            # Never carry unsolicited partial/future replies across a request boundary.
            if found is not None:
                if stream.buffered_bytes:
                    raise _Stop('unexpected_response')
                return found,elapsed
            if received >= 65536:
                raise _Stop('byte_limit')

    try:
        elapsed = now();advance('start',elapsed)
        owned = True;step_deadline=elapsed+3
        if introduction:
            if io('introduce',introduction_frame(ProfileID.INTRO),remaining()) is not True:
                raise _Stop('introduction_rejected')
            elapsed=now();advance('discovered',elapsed);step_deadline=elapsed+3
        io('open',min(1,remaining()))
        elapsed=now();advance('connected',elapsed);step_deadline=elapsed+3
        notify('authenticating')
        # Pending challenge state exists before first write/read; synchronous replies
        # cannot arrive before a receiver has been initialized.
        for method in (Method.CHALLENGE,Method.AUTHENTICATION,Method.VERIFICATION,Method.STATUS):
            if method is Method.VERIFICATION and verification_basis == 'verify_client_envelope':
                continue
            current_method=method
            pending=machine.snapshot
            if pending.method is not method:
                raise _Stop('state_error')
            if method is Method.AUTHENTICATION:
                check_cancelled()
                signature=sign_challenge(challenge,signer)
                check_cancelled()
                frame=request(method,pending.request_id,challenge=challenge,signature=signature)
            else:
                frame=request(method,pending.request_id)
            expected_size=len(frame)
            stream.expect(method,pending.request_id)
            written=io('write',frame,remaining())
            challenge=signature=frame=None  # Drop references, not secure erasure.
            if type(written) is not int or written!=expected_size:
                raise _Stop('send_error')
            if method is Method.STATUS:
                completed=True
            reply,elapsed=receive(method,pending.request_id)
            if not reply.accepted:
                raise _Stop('remote_rejected')
            if method is Method.CHALLENGE:
                if reply.challenge is None:
                    raise _Stop('malformed_challenge')
                challenge=reply.challenge
                advance('reply',elapsed,reply=Reply(method,pending.request_id,True,challenge_available=True))
            elif method is Method.AUTHENTICATION:
                if reply.session_envelope:
                    verified=True
                    verification_basis='verify_client_envelope'
                    notify('verified')
                advance('reply',elapsed,reply=Reply(method,pending.request_id,True,
                        verified=True if reply.session_envelope else None))
            elif method is Method.VERIFICATION:
                if reply.verified is not True:
                    raise _Stop('unverified')
                verified=True
                verification_basis='pi_is_verified'
                notify('verified')
                advance('reply',elapsed,reply=Reply(method,pending.request_id,True,verified=True))
            else:
                advance('reply',elapsed,reply=Reply(method,pending.request_id,True))
                battery=reply.status.observations.battery_percent.value
                ignored_setting_duplicates=reply.ignored_setting_duplicates
                status_received=True
            reply=None
            step_deadline=elapsed+3
        check_cancelled()
        outcome='authenticated_fixture_response' if fixture else 'authenticated_status_response'
    except (_Stop,AuthError) as error:
        outcome=error.outcome if isinstance(error,_Stop) else error.reason
    except TimeoutError:
        outcome='timeout'
    except Exception:
        outcome='transport_error'
    finally:
        challenge=signature=frame=reply=None
        stream.clear()
        keep=retain and fixture and outcome=='authenticated_fixture_response'
        if keep:
            try:check_cancelled()
            except _Stop as error:
                outcome=error.outcome;keep=False
        if owned and not keep:
            try:transport.close();closed=True
            except Exception:
                closed=False;outcome='cleanup_failed'
        if keep:closed=False
        elapsed=last-start if start is not None else 0
        if machine.snapshot.state not in (State.CLEANUP,State.CLOSED):
            machine.advance('cancel',elapsed=elapsed,device_id=model_id,generation=generation)
        machine.advance('closed',elapsed=elapsed,device_id=model_id,generation=generation)
    success=outcome in ('authenticated_fixture_response','authenticated_status_response')
    auth=AuthenticationResult(verified,status_received,None if success else outcome,
                              failed_method=None if status_received else current_method,verification_basis=verification_basis,
                              ignored_setting_duplicates=ignored_setting_duplicates)
    return AuthenticatedSessionResult(outcome,device.id,generation,received,completed,closed,battery,
                                      authentication=auth)


def run_operator_auth(transport,signer,clock):
    """Standalone operator path only; never called by the application server."""
    from .native_transport import TCPAuthTransport
    from .rsa_signer import RSASigner
    from .device_registry import Provenance
    if type(transport) is not TCPAuthTransport or not transport.authorized or transport.scope!='authentication':
        return SessionResult('operator_approval_required')
    from .onboarding import crypto_readiness
    readiness=crypto_readiness()
    if not readiness['ready']:
        return SessionResult(readiness['status'])
    if type(signer) is not RSASigner or signer.fixture_only:
        return SessionResult('authorized_rsa_provider_required')
    try:
        validate_provider(signer)
    except AuthError as error:
        return SessionResult(error.reason)
    device=Device('device:operator-selected','Seestar S30 Pro',Provenance.OPERATOR,
                  profile=ProfileID.AUTH,selection_evidence='explicit standalone operator grant')
    result=_coordinate(device,1,transport,clock,signer,False,fixture=False)
    if transport.cancelled:
        auth=replace(result.authentication,failure='cancelled') if result.authentication else None
        return replace(result,outcome='cancelled',authentication=auth)
    return result

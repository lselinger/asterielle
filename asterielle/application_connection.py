# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline application session ownership. No socket, endpoint, key path or worker.

Trusted fixture factories only; the service may expose simulated sessions, never live transports.
"""
from dataclasses import dataclass
from enum import Enum
from threading import Event, RLock
from .authenticated_session import run_authenticated_fixture
from .device_registry import Device
from .protocol_profiles import ProfileID


class ConnectionState(str,Enum):
    DISCONNECTED='disconnected'
    CONNECTING='connecting'
    AUTHENTICATING='authenticating'
    VERIFIED='verified'
    READY='ready'
    DISCONNECTING='disconnecting'
    FAILED='failed'


@dataclass(frozen=True)
class ConnectionSnapshot:
    device_id: str
    generation: int = 0
    state: ConnectionState = ConnectionState.DISCONNECTED
    failure: str | None = None
    source: str = 'synthetic'


class FixtureApplicationConnection:
    """One selected synthetic device. Caller owns execution; no automatic retries.

    connect(transport_factory, signer_factory) creates fresh attempt-owned resources.
    disconnect/shutdown may be called from another caller while authentication runs.
    Snapshots expose neither credentials nor transport/provider reprs.
    """
    def __init__(self,device,clock):
        if (type(device) is not Device or not device.id.startswith('fixture:')
                or device.profile is not ProfileID.AUTH or not callable(clock)):
            raise ValueError('Explicit authenticated fixture device and clock required')
        self._device=device;self._clock=clock;self._lock=RLock();self._cancel=Event()
        self._snapshot=ConnectionSnapshot(device.id)
        self._busy=False;self._stopped=False;self._transport=None;self._quarantined=False
        self._cancel_failure=None
        self._history=(ConnectionState.DISCONNECTED,)

    @property
    def snapshot(self):
        with self._lock:return self._snapshot

    @property
    def history(self):
        with self._lock:return self._history

    def view(self):
        """Atomic immutable state/event view for service/UI snapshots."""
        with self._lock:return self._snapshot,self._history

    def _state(self,state,failure=None):
        self._snapshot=ConnectionSnapshot(self._device.id,self._snapshot.generation,state,failure)
        self._history=(*self._history[-11:],state)

    def connect(self,transport_factory,signer_factory,*,approved=False):
        with self._lock:
            if approved is not True:raise PermissionError('Explicit offline attempt approval required')
            if self._stopped or self._quarantined:raise RuntimeError('Session owner unavailable')
            if self._busy or self._transport is not None:raise RuntimeError('Connection already owned')
            if not callable(transport_factory) or not callable(signer_factory):raise ValueError('Fresh fixture factories required')
            self._busy=True;self._cancel=Event();self._cancel_failure=None
            self._snapshot=ConnectionSnapshot(self._device.id,self._snapshot.generation+1)
            generation=self._snapshot.generation
            self._history=(ConnectionState.DISCONNECTED,)
            self._state(ConnectionState.CONNECTING)
        signer=transport=result=None;retained=False;closed=False;cleanup_ok=True;finished=False
        failure='authentication_failed'
        def progress(state):
            with self._lock:
                if not self._cancel.is_set():self._state(ConnectionState(state))
        try:
            transport=transport_factory()
            # No default/live factory or endpoint is accepted by this fixture API.
            if getattr(transport,'fixture_only',False) is not True:
                raise PermissionError('Fixture transport required')
            with self._lock:self._transport=transport
            if not self._cancel.is_set():
                signer=signer_factory()
                if getattr(signer,'fixture_only',False) is not True or not callable(getattr(signer,'close',None)):
                    raise PermissionError('Owned fixture signer required')
                result=run_authenticated_fixture(self._device,generation,transport,self._clock,
                    signer=signer,approved=True,retain=True,progress=progress,cancelled=self._cancel.is_set)
                closed=result.closed is True
                failure={'remote_rejected':'authentication_rejected','unverified':'verification_failed',
                         'timeout':'timeout','correlation_error':'invalid_response',
                         'peer_closed':'connection_lost','cancelled':'cancelled','transport_error':'transport_failure',
                         'transport_contract_error':'transport_failure'}.get(result.outcome,'authentication_failed')
            if signer is not None:
                signer.close();signer=None
            finished=True
        except Exception:
            failure='authentication_failed'  # No exception text or foreign provider repr.
        finally:
            if signer is not None:
                try:signer.close()
                except Exception:cleanup_ok=False
            with self._lock:
                retained=(finished and cleanup_ok and not self._quarantined and not self._cancel.is_set() and result is not None
                          and result.outcome=='authenticated_fixture_response' and result.closed is False
                          and result.authentication.remote_verified_claim and result.authentication.status_received)
                if retained:
                    self._state(ConnectionState.READY)
                    self._busy=False
                    final=self._snapshot
            if not retained:
                # Preserve any earlier close failure even if another close succeeds.
                if result is not None and result.closed is False and result.outcome!='authenticated_fixture_response':
                    cleanup_ok=False
                if transport is not None and not closed:
                    try:transport.close()
                    except Exception:cleanup_ok=False
                with self._lock:
                    if not cleanup_ok or self._quarantined:
                        self._quarantined=True;self._state(ConnectionState.FAILED,'cleanup_failed')
                    else:
                        self._transport=None
                        if self._cancel.is_set():
                            self._state(ConnectionState.DISCONNECTING)
                            if self._cancel_failure:self._state(ConnectionState.FAILED,self._cancel_failure)
                            else:self._state(ConnectionState.DISCONNECTED)
                        else:self._state(ConnectionState.FAILED,failure)
                    self._busy=False
                    final=self._snapshot
        return final

    def disconnect(self):
        return self._disconnect()

    def _disconnect(self,loss_generation=None):
        with self._lock:
            if loss_generation is not None:
                if (type(loss_generation) is not int or loss_generation!=self._snapshot.generation
                        or self._snapshot.state in (ConnectionState.DISCONNECTED,ConnectionState.FAILED)):
                    return self._snapshot
                self._cancel_failure='connection_lost'
            self._cancel.set()
            auth_busy=self._busy
            generation=self._snapshot.generation
            transport=self._transport
            if not auth_busy and transport is None:
                if not self._quarantined:self._state(ConnectionState.DISCONNECTED)
                return self._snapshot
            if not auth_busy:self._busy=True
            self._state(ConnectionState.DISCONNECTING)
        # No close while holding the state lock. Trusted fixture transports must
        # provide bounded, idempotent and thread-safe local closure/cancellation.
        cleanup_ok=True
        if transport is not None:
            try:transport.close()
            except Exception:cleanup_ok=False
        with self._lock:
            if generation!=self._snapshot.generation:return self._snapshot
            if not cleanup_ok:self._quarantined=True
            if not auth_busy:
                if self._quarantined:self._state(ConnectionState.FAILED,'cleanup_failed')
                else:
                    self._transport=None
                    if self._cancel_failure:self._state(ConnectionState.FAILED,self._cancel_failure)
                    else:self._state(ConnectionState.DISCONNECTED)
                self._busy=False
            return self._snapshot

    def connection_lost(self,generation):
        if type(generation) is not int:return self.snapshot
        return self._disconnect(loss_generation=generation)

    def shutdown(self):
        with self._lock:self._stopped=True
        return self.disconnect()

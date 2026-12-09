# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""In-memory Telescope Setup simulation, independent of device protocols."""
from dataclasses import dataclass
from enum import Enum
from threading import RLock


class ConnectionState(str, Enum):
    DISCONNECTED = 'disconnected'
    CONNECTING = 'connecting'
    READY = 'ready'
    FAILED = 'failed'


OUTCOMES = ('success', 'transport_failure', 'cleanup_failure')


@dataclass(frozen=True)
class ConnectionSnapshot:
    device_id: str
    generation: int = 0
    state: ConnectionState = ConnectionState.DISCONNECTED
    failure: str | None = None
    source: str = 'synthetic'


class FixtureApplicationConnection:
    def __init__(self, device_id):
        if not device_id.startswith('fixture:'):
            raise ValueError('A simulated device is required.')
        self.lock = RLock()
        self.snapshot = ConnectionSnapshot(device_id)
        self.history = (ConnectionState.DISCONNECTED,)

    def view(self):
        with self.lock:
            return self.snapshot, self.history

    def connect(self, outcome):
        with self.lock:
            if self.snapshot.state not in (ConnectionState.DISCONNECTED, ConnectionState.FAILED):
                raise RuntimeError('The simulated device is already connected.')
            if outcome not in OUTCOMES:
                raise ValueError('Unknown simulation outcome.')
            state = ConnectionState.READY if outcome=='success' else ConnectionState.FAILED
            failure = 'cleanup_failed' if outcome=='cleanup_failure' else outcome if outcome!='success' else None
            self.snapshot = ConnectionSnapshot(self.snapshot.device_id,self.snapshot.generation+1,state,failure)
            self.history = (ConnectionState.DISCONNECTED, ConnectionState.CONNECTING, state)

    def disconnect(self):
        with self.lock:
            self.snapshot = ConnectionSnapshot(self.snapshot.device_id,self.snapshot.generation)
            self.history = (*self.history[-11:],ConnectionState.DISCONNECTED)

    def shutdown(self):
        self.disconnect()

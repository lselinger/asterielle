# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Sanitized qualification facts, separate from live session/Ready state.

Only a trusted future qualification adapter may construct/attach these records. No
HTTP importer, device sender, credential payload or hardware identity attestation.
"""
from dataclasses import dataclass,asdict
from .native_transport import NativeTarget


@dataclass(frozen=True)
class ConnectionEvidence:
    ip: str
    source: str
    reference: str
    network_reachable: bool = False
    native_responsive: bool = False
    authentication: str = 'unknown'
    status_received: bool = False
    connection_lost: bool = False

    def __post_init__(self):
        if (NativeTarget(self.ip,4700).host!=self.ip or self.source not in ('qualified_native','operator_reported','synthetic_fixture')
                or type(self.reference) is not str or not 1<=len(self.reference)<=100
                or not all(c.isascii() and (c.isalnum() or c in ':_-') for c in self.reference)
                or any(type(v) is not bool for v in (self.network_reachable,self.native_responsive,self.status_received,self.connection_lost))
                or self.authentication not in ('unknown','required','rejected','verified')):
            raise ValueError('Invalid sanitized qualification evidence')
        if self.native_responsive and not self.network_reachable:raise ValueError('Responsive native peer requires reachability evidence')
        if self.authentication!='unknown' and not self.native_responsive:raise ValueError('Authentication state requires protocol evidence')
        if self.status_received and self.authentication!='verified':raise ValueError('Status qualification requires verification')
        if self.connection_lost and not self.network_reachable:raise ValueError('Connection loss requires prior reachability')

    def public(self):
        # Closed one-shot results never become an active Ready session.
        return dict(asdict(self),active_session_ready=False,
                    hardware_verified=self.source=='qualified_native' and self.native_responsive,
                    status_hardware_verified=self.source=='qualified_native' and self.status_received)

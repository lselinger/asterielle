# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicitly invoked bounded standard IPv4 Alpaca discovery; never an IP sweep."""
import json
import socket
import time
from .alpaca import AlpacaEndpoint
from .seestar_protocol import _object


def discover(*, cancel, socket_factory=None, clock=time.monotonic):
    endpoints = []
    seen = set()
    sock = None
    received = packets = 0
    outcome = 'discovery_timeout'
    start = clock()
    try:
        if cancel.is_set():
            return {'outcome': 'cancelled', 'endpoints': []}
        factory = socket.socket if socket_factory is None else socket_factory
        sock = factory(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(('0.0.0.0', 0))
        sock.settimeout(0.1)
        sock.sendto(b'alpacadiscovery1', ('255.255.255.255', 32227))
        while not cancel.is_set() and packets < 32 and received < 65536 and len(endpoints) < 4:
            remaining = start + 2 - clock()
            if remaining <= 0:
                break
            sock.settimeout(min(0.1, remaining))
            try:
                data, address = sock.recvfrom(min(2048, 65536 - received))
            except TimeoutError:
                continue
            packets += 1
            received += len(data)
            try:
                value = json.loads(data.decode('utf-8'), object_pairs_hook=_object)
                if type(value) is not dict or type(value.get('AlpacaPort')) is not int:
                    continue
                endpoint = AlpacaEndpoint(address[0], value['AlpacaPort'])
                if (endpoint.host, endpoint.port) in seen:
                    continue
                seen.add((endpoint.host, endpoint.port))
                endpoints.append(endpoint)
            except (ValueError, UnicodeError, TypeError, RecursionError):
                continue
        outcome = 'cancelled' if cancel.is_set() else 'discovered' if endpoints else 'discovery_timeout'
    except (OSError, NotImplementedError):
        outcome = 'discovery_unavailable'
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                outcome = 'cleanup_failed'
    return {'outcome': outcome, 'endpoints': endpoints, 'datagrams': packets}

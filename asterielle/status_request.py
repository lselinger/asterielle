# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline-only construction/correlation; no transport, clock or dispatch hooks.

Original implementation from attributed behavioral research; see first-status-request.md.
"""
from dataclasses import dataclass
import json
from math import isfinite

from .seestar_protocol import Category, Decoder, Envelope, Message

OFFLINE_METHOD_ALLOWLIST = frozenset({'get_device_state'})
MAX_RESPONSE_BYTES = 65536


def encode_status_request(request_id=1):
    """Construct the sole reviewed candidate, without auth/params/JSON-RPC additions."""
    if type(request_id) is not int or not 1 <= request_id <= 2**31-1:
        raise ValueError('Positive 31-bit integer request ID required')
    return json.dumps({'id': request_id, 'method': 'get_device_state'},
                      separators=(',', ':'), allow_nan=False).encode('ascii') + b'\r\n'


@dataclass(frozen=True)
class Result:
    state: str
    message: Message | None = None


class StatusReply:
    """One caller-timed offline exchange, no retries, no retained raw payloads.

    Supply elapsed monotonic seconds on every call. This does not enforce a real
    transport deadline: a future separately authorized transport must do that.
    """
    def __init__(self, request_id=1):
        encode_status_request(request_id)
        self.request_id = request_id
        self._decoder = Decoder()
        self._received = 0
        self._elapsed = 0
        self.result = Result('pending')

    def _time(self, elapsed):
        if (type(elapsed) not in (int, float) or not 0 <= elapsed <= 2**53
                or not isfinite(elapsed)
                or elapsed < self._elapsed):
            raise ValueError('Finite nonnegative monotonic elapsed seconds required')
        self._elapsed = elapsed
        if self.result.state == 'pending' and elapsed >= 3:
            self.result = Result('timeout')
        return self.result.state == 'pending'

    def feed(self, chunk, *, elapsed):
        if type(chunk) is not bytes:
            raise TypeError('Bytes required')
        if not self._time(elapsed):
            return self.result
        self._received += len(chunk)
        if self._received > MAX_RESPONSE_BYTES:
            self._decoder.reset()
            self.result = Result('byte_limit')
            return self.result
        # Fully consume each iterator, even after terminal output; bounded by cap.
        for message in self._decoder.feed(chunk):
            if self.result.state != 'pending':
                continue
            if message.issue is not None or message.envelope is Envelope.UNKNOWN:
                self.result = Result('malformed')
            elif message.envelope is Envelope.RESPONSE and message.request_id == self.request_id:
                if message.method != 'get_device_state':
                    self.result = Result('correlation_error')
                elif message.remote_error:
                    self.result = Result('remote_error')
                elif message.category is not Category.DEVICE_STATUS:
                    self.result = Result('invalid_response')
                else:
                    self.result = Result('candidate_response', message)
        return self.result

    def finish(self, *, elapsed):
        if self._time(elapsed):
            incomplete = self._decoder.finish()
            self.result = Result('malformed' if incomplete else 'peer_closed')
        return self.result

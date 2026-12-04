# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in, payload-free transport measurements for existing device exchanges."""

from collections import deque
from functools import wraps
from threading import Lock
from time import monotonic, time


class WireCounters:
    def __init__(self):
        self.enabled = False
        self.lock = Lock()
        self.rows = {}

    def record(self, protocol, started, outcome):
        took = (monotonic()-started)*1000
        with self.lock:
            row = self.rows.setdefault(protocol, {'exchanges':0, 'completed':0, 'failures':0,
                                                   'timeouts':0, 'rtts':deque(maxlen=32)})
            row['exchanges'] += 1
            if outcome == 'completed':
                row['completed'] += 1
                row['last_success'] = time()
                row['rtts'].append(took)
            else:
                row['failures'] += 1
                row['timeouts'] += outcome == 'timeout'

    def snapshot(self):
        with self.lock:
            result = {}
            for protocol, row in self.rows.items():
                values = row['rtts']
                data = {key:value for key, value in row.items() if key != 'rtts'}
                if values:
                    data.update(rtt_last_ms=round(values[-1], 2),
                                rtt_mean_ms=round(sum(values)/len(values), 2))
                result[protocol] = data
            return result


WIRE = WireCounters()


def measured_exchange(protocol):
    def decorate(call):
        @wraps(call)
        def measured(*args, **kwargs):
            if not WIRE.enabled:
                return call(*args, **kwargs)
            start = monotonic()
            try:
                result = call(*args, **kwargs)
            except Exception as exc:
                timeout = isinstance(exc, TimeoutError) or str(exc) in ('timeout', 'read_timeout')
                WIRE.record(protocol, start, 'timeout' if timeout else 'failure')
                raise
            WIRE.record(protocol, start, 'completed')
            return result
        return measured
    return decorate

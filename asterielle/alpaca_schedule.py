# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded single-flight device exchanges within one Asterielle backend."""
from collections import deque
from contextlib import contextmanager
from threading import Condition, Lock
from time import monotonic
from urllib.parse import parse_qsl
from weakref import WeakValueDictionary


class RequestNotDispatched(TimeoutError):
    """The scheduler expired or superseded a request before opening a socket."""


class RequestCancelled(RequestNotDispatched):
    """An existing cancellation was observed before sending the request."""


def request_priority(method, path, body):
    if method != 'PUT':
        return False, False
    _, _, _, kind, _, action = path.partition('?')[0].split('/')
    stop = (kind == 'telescope' and action == 'abortslew'
            or kind == 'camera' and action in ('abortexposure', 'stopexposure'))
    if kind == 'telescope' and action == 'moveaxis':
        rates = [value for key, value in parse_qsl(body or '') if key == 'Rate']
        try:
            stop = len(rates) == 1 and float(rates[0]) == 0
        except ValueError:
            stop = False
    can_start = not stop and (kind == 'telescope' and action != 'connected'
                              or kind == 'camera' and action == 'startexposure')
    return stop, can_start


class DeviceQueue:
    def __init__(self):
        self.condition = Condition()
        self.stops = deque()
        self.requests = deque()
        self.active = False
        self.stopping = False
        self.stop_generation = 0

    @contextmanager
    def slot(self, *, stop, can_start, timeout, cancel):
        # A stop gets its existing wire budget once an active exchange closes.
        # Ordinary traffic shares the caller's original queue + wire budget.
        deadline = monotonic() + (max(1.25, timeout) if stop else timeout)
        line = self.stops if stop else self.requests
        ticket = object()
        with self.condition:
            generation = self.stop_generation
            if stop:
                self.stop_generation += 1
            if can_start and (self.stopping or self.stops):
                raise RequestNotDispatched('superseded_by_stop')
            line.append(ticket)
            try:
                while True:
                    if can_start and generation != self.stop_generation:
                        raise RequestNotDispatched('superseded_by_stop')
                    if cancel is not None and cancel.is_set():
                        raise RequestCancelled()
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise RequestNotDispatched('device_queue_timeout')
                    next_line = self.stops or self.requests
                    if not self.active and next_line[0] is ticket:
                        break
                    self.condition.wait(min(remaining, .05) if cancel is not None else remaining)
            except BaseException:
                line.remove(ticket)
                self.condition.notify_all()
                raise
            line.popleft()
            self.active = True
            self.stopping = stop
        try:
            yield timeout if stop else remaining
        finally:
            with self.condition:
                self.active = self.stopping = False
                self.condition.notify_all()


_registry = WeakValueDictionary()
_guard = Lock()


def device_queue(endpoint):
    with _guard:
        queue = _registry.get(endpoint)
        if queue is None:
            queue = DeviceQueue()
            _registry[endpoint] = queue
        return queue

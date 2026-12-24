# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Paced playback of read-only FITS descriptors with a bounded handoff."""

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
from threading import Condition
from time import monotonic

from astropy.io import fits

from .observatory_storage import FinalizationSpaceError


SPEEDS = (1, 2, 5, 10, 30)
CAPACITY = 2
FITS_SUFFIXES = ('.fit', '.fits', '.fts')
WAKE = object()


@dataclass(frozen=True)
class Exposure:
    path: Path
    observed: str | None = None
    seconds: float | None = None
    filter: str | None = None
    invalid: str | None = None
    requested_seconds: float | None = None
    commanded_at: str | None = None
    verified_field: dict | None = None
    filter_error: str | None = None


def exposure_at(path):
    try:
        header = fits.getheader(path)
        observed = datetime.fromisoformat(header['DATE-OBS'])
        if observed.tzinfo is None:
            observed = observed.replace(tzinfo=timezone.utc)
        seconds = float(header.get('EXPTIME', header.get('EXPOSURE')))
        if not isfinite(seconds) or seconds <= 0:
            raise ValueError()
        return Exposure(path, observed.astimezone(timezone.utc).isoformat(timespec='microseconds'),
                        seconds, str(header.get('FILTER', '')).strip() or None)
    except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError):
        return Exposure(path, invalid='Unreadable FITS header, acquisition time or exposure duration.')


class ExposureSource:
    drain_on_stop = False

    def __init__(self, stop):
        self.stop = stop
        self.lock = Condition()
        self.queue = deque()
        self.discovered = None
        self.delivered = 0
        self.cadence = None
        self.done = False
        self.error = None
        self.queue_peak = 0
        self.backpressure_seconds = 0.
        self.last_arrival = None
        self.arrival_interval = None
        self.queue_wait = None

    def snapshot(self):
        with self.lock:
            return dict(discovered=self.discovered, delivered=self.delivered, cadence_seconds=self.cadence,
                        queue_depth=len(self.queue), queue_limit=CAPACITY, queue_peak=self.queue_peak,
                        backpressure_seconds=round(self.backpressure_seconds, 3),
                        arrival_interval_ms=self.arrival_interval)

    def produce(self):
        try:
            iterator = iter(self.frames())
            while not self.stop.is_set():
                with self.lock:
                    if len(self.queue) == CAPACITY:
                        start = monotonic()
                        while len(self.queue) == CAPACITY and not self.stop.is_set():
                            self.lock.wait(.15)
                        self.backpressure_seconds += monotonic() - start
                if self.stop.is_set():
                    break
                frame = next(iterator, None)
                if frame is None:
                    break
                with self.lock:
                    now = monotonic()
                    if self.last_arrival is not None:
                        self.arrival_interval = round((now-self.last_arrival)*1000, 2)
                    self.last_arrival = now
                    self.queue.append((frame, now))
                    self.delivered += 1
                    self.queue_peak = max(self.queue_peak, len(self.queue))
                    self.lock.notify_all()
        except (OSError, RuntimeError, ValueError) as error:
            with self.lock:
                self.error = str(error) if isinstance(error, (RuntimeError, ValueError, FinalizationSpaceError)) else 'Could not read or preserve an exposure.'
        finally:
            with self.lock:
                self.done = True
                self.lock.notify_all()

    def wake(self):
        with self.lock:
            self.lock.notify_all()

    def receive(self, *, wake_when=None):
        with self.lock:
            while not self.queue and not self.done and (self.drain_on_stop or not self.stop.is_set()):
                if wake_when is not None and wake_when():
                    return WAKE
                self.lock.wait(.15)
            if self.stop.is_set() and not self.drain_on_stop:
                return None
            if self.queue:
                frame, arrived = self.queue.popleft()
                self.queue_wait = round((monotonic()-arrived)*1000, 2)
                self.lock.notify_all()
                return frame
            if self.error:
                raise RuntimeError(self.error)
            return None


class RecordedSource(ExposureSource):
    def __init__(self, folder, speed, stop):
        super().__init__(stop)
        self.folder = folder
        self.speed = speed

    def frames(self):
        files = sorted(path for path in self.folder.iterdir()
                       if path.suffix.lower() in FITS_SUFFIXES and not path.is_symlink() and path.is_file())
        self.discovered = len(files)
        frames = []
        for path in files:
            if self.stop.is_set():
                return
            frames.append(exposure_at(path))
        frames.sort(key=lambda frame: (frame.observed is None, frame.observed, frame.path.name))
        if not frames:
            raise ValueError('No FITS exposures were found in the recorded dataset.')
        self.cadence = next((frame.seconds for frame in frames if frame.seconds), None)
        for index, frame in enumerate(frames):
            if index and self.stop.wait((frames[index-1].seconds or self.cadence or 0) / self.speed):
                return
            yield frame

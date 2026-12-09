# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared, read-only storage measurements and independent capture budgeting."""

from datetime import datetime, timezone
from math import isfinite
import os
from threading import Lock
from time import monotonic

from .config_paths import directory_fd
from .storage import Paths, mount_identity

MIB = 1024 ** 2
MINIMUM_FREE = 80 * MIB
TELESCOPE_MINIMUM_FREE = 256 * MIB
HOST_LIFETIME = 10
TELESCOPE_LIFETIME = 120


def telescope_capacity(observation, now):
    if not observation:
        return {'state': 'unavailable'}
    try:
        stamp = datetime.fromisoformat(observation['observed_at'])
        age = (now - stamp).total_seconds()
    except (KeyError, TypeError, ValueError):
        return {'state': 'unavailable'}
    if not 0 <= age < TELESCOPE_LIFETIME:
        return {'state': 'stale', 'observed_at': observation['observed_at']}
    total, available = observation.get('total_bytes'), observation.get('available_bytes')
    if type(total) is not int or type(available) is not int or not 0 <= available <= total or total <= 0:
        return {'state': 'unavailable'}
    return dict(state='available', source='telescope_image_share', total_bytes=total, available_bytes=available, used_bytes=total-available,
                observed_at=stamp.isoformat(), fresh_for_seconds=TELESCOPE_LIFETIME,
                low=available < TELESCOPE_MINIMUM_FREE)


def volume(path, *, identify=False):
    """Measure the actual directory. A missing destination has no capacity."""
    fd = directory_fd(path)
    try:
        stats = os.fstatvfs(fd)
        unit = stats.f_frsize
        capacity = dict(total_bytes=stats.f_blocks*unit,
                        available_bytes=stats.f_bavail*unit,
                        used_bytes=(stats.f_blocks-stats.f_bfree)*unit,
                        reserved_bytes=max(0, stats.f_bfree-stats.f_bavail)*unit)
        if identify:
            try:
                mount_point, filesystem, device = mount_identity(fd)
            except (OSError, ValueError, KeyError, StopIteration):
                # Capacity is still authoritative when mount identity is unavailable.
                pass
            else:
                capacity.update(device=device, mount_point=mount_point, filesystem=filesystem)
        return os.fstat(fd).st_dev, capacity
    finally:
        os.close(fd)


def remaining_frames(captures, products, size):
    raw, fits = size
    # Two writes land on a single physical allocation pool on a typical installation.
    if captures[0] == products[0]:
        return max(0, (min(captures[1]['available_bytes'], products[1]['available_bytes'])
                       - MINIMUM_FREE) // (raw + fits))
    return max(0, min((captures[1]['available_bytes']-MINIMUM_FREE)//raw,
                      (products[1]['available_bytes']-MINIMUM_FREE)//fits))


class ObservatoryStorage:
    def __init__(self, directory, products):
        self.directory = directory
        self.products = products
        self.lock = Lock()
        self.sample = None
        self.frame_cost = {}

    def note_frame(self, profile, camera, seconds, capture_bytes, fits_bytes):
        if capture_bytes <= 0 or fits_bytes <= 0:
            return
        with self.lock:
            self.frame_cost[profile, camera] = seconds, (capture_bytes, fits_bytes)
            self.sample = None

    def _volumes(self):
        # The normal product root is created by the product writer. Before its
        # creation, the already-configured data directory is the allocation pool.
        paths = Paths.read(self.directory)
        try:
            captures = volume(paths.images, identify=True)
        except FileNotFoundError:
            if paths.images != paths.data / 'captures':
                raise
            # A new portable profile creates its default directory on first
            # capture. An explicitly relocated destination must exist itself.
            captures = volume(paths.data, identify=True)
        try:
            products = volume(self.products, identify=True)
        except FileNotFoundError:
            products = volume(self.products.parent, identify=True)
        captures[1]['observation_directory'] = str(paths.images)
        products[1]['observation_directory'] = str(self.products)
        return captures, products

    def require_products_space(self, path):
        if volume(path)[1]['available_bytes'] < MINIMUM_FREE:
            raise OSError('Observatory storage is low. Free space for scientific products before acquiring again.')

    def snapshot(self, observation, profile, settings):
        now = datetime.now(timezone.utc)
        with self.lock:
            tick = monotonic()
            if self.sample is None or tick-self.sample[0] >= HOST_LIFETIME:
                try:
                    captures, products = self._volumes()
                except (OSError, ValueError):
                    captures = products = None
                self.sample = tick, now.isoformat(), captures, products
            _, stamp, captures, products = self.sample
            measurement = self.frame_cost.get((profile, 0))
        result = dict(telescope=telescope_capacity(observation, now), observatory={'state': 'unavailable'})
        if captures is None:
            return result
        host = dict(state='available', **captures[1], hostname=os.uname().nodename,
                    observed_at=stamp, fresh_for_seconds=2*HOST_LIFETIME,
                    low=min(captures[1]['available_bytes'], products[1]['available_bytes']) < MINIMUM_FREE)
        if captures[0] != products[0]:
            host['products'] = products[1]
        seconds = settings.get('seconds')
        if measurement and type(seconds) in (int, float) and isfinite(seconds) and seconds == measurement[0]:
            host['remaining_frames'] = remaining_frames(captures, products, measurement[1])
            host['exposure_seconds'] = seconds
        result['observatory'] = host
        return result

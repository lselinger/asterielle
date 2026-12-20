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
                        reserved_bytes=max(0, stats.f_bfree-stats.f_bavail)*unit,
                        free_inodes=stats.f_favail if stats.f_files else None)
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


class FinalizationSpaceError(OSError):
    """Expected capacity failure at the destination volume."""


def fits_bytes(data_bytes, header_blocks=1):
    return 2880 * (header_blocks + (data_bytes + 2879) // 2880)


def integration_budget(width, height, *, rejection_map, preview_bytes=None, receipt_bytes=65536):
    """One staged FITS (rename/link allocates no second raster), previews and receipt."""
    pixels = width * height
    size = fits_bytes(pixels * 3 * 4, 3) + fits_bytes(pixels * 4)
    if rejection_map:
        size += fits_bytes(pixels)
    if preview_bytes is None:
        # DisplayRenderer fits each preview inside 1024 x 1024. Allow four
        # bytes per output pixel and a header for each of the two JPEGs.
        scale = min(1., 1024 / max(width, height))
        preview_bytes = 2 * (round(width * scale) * round(height * scale) * 4 + 65536)
    return size + preview_bytes + receipt_bytes


def capacity_shortfall(*writes):
    """Evaluate bytes and file slots against sampled destination pools."""
    pools = {}
    for (device, usage), size, count in writes:
        available, inodes, reserved, files = pools.get(
            device, (usage['available_bytes'], usage.get('free_inodes'), 0, 0))
        slots = usage.get('free_inodes')
        if slots is not None:
            inodes = slots if inodes is None else min(inodes, slots)
        pools[device] = (min(available, usage['available_bytes']), inodes,
                         reserved + size + count * 4096, files + count)
    for available, inodes, reserved, files in pools.values():
        if available < reserved or inodes is not None and inodes < files:
            return available, inodes, reserved, files
    return None


def require_measured_capacity(*writes):
    failure = capacity_shortfall(*writes)
    if failure:
        available, inodes, reserved, files = failure
        slots = 'unknown' if inodes is None else str(inodes)
        raise FinalizationSpaceError(
            f'Observation storage needs {reserved / MIB:.1f} MiB and {files} free file slots '
            f'on one destination volume. It has {available / MIB:.1f} MiB free and {slots} available file slots. '
            'Free space or select a larger destination. Process retained FITS again after space is available.')


def require_capacity(*writes):
    require_measured_capacity(*((volume(path), size, count) for path, size, count in writes))


def camera_finalization_budget():
    from .preview import MAX_PIXELS

    # Before opening a frame the exact ROI is unknown. Budget against the
    # reader's pixel limit and the maximum square display.
    return integration_budget(3000, MAX_PIXELS // 3000, rejection_map=True)


def camera_reservation(captures, products):
    from .preview import IMAGE_BYTES, MAX_PNG_BYTES

    return ((captures, IMAGE_BYTES + MAX_PNG_BYTES + 16384, 3),
            (products, camera_finalization_budget() + fits_bytes(IMAGE_BYTES, 3) + 65536, 6))


def remaining_frames(captures, products, size):
    reservation = camera_reservation(captures, products)
    if capacity_shortfall(*reservation):
        return 0
    raw, fits = size
    _, capture_first, capture_slots = reservation[0]
    _, product_first, product_slots = reservation[1]
    # After allowing one maximum-size acquisition, estimate later retained
    # captures and their FITS copies. The final integration is reserved once.
    retained_product_slots = 1
    if captures[0] == products[0]:
        free = min(captures[1]['available_bytes'], products[1]['available_bytes'])
        slots = [v[1]['free_inodes'] for v in (captures, products) if v[1].get('free_inodes') is not None]
        reserved_slots = capture_slots + product_slots
        frames_slots = capture_slots + retained_product_slots
        additional = (free - capture_first - product_first - reserved_slots * 4096) // (raw + fits + frames_slots * 4096)
        if slots:
            additional = min(additional, (min(slots) - reserved_slots) // frames_slots)
        return 1 + additional
    counts = []
    for (_, usage), reserved, slots, frame, frame_slots in (
            (captures, capture_first, capture_slots, raw, capture_slots),
            (products, product_first, product_slots, fits, retained_product_slots)):
        counts.append((usage['available_bytes'] - reserved - slots * 4096) // (frame + frame_slots * 4096))
        if usage.get('free_inodes') is not None:
            counts.append((usage['free_inodes'] - slots) // frame_slots)
    return 1 + min(counts)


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

    def require_camera_integration_space(self, path):
        paths = Paths.read(self.directory)
        capture_root = paths.images
        if capture_root == paths.data / 'captures' and not capture_root.exists():
            capture_root = paths.data
        require_measured_capacity(*camera_reservation(volume(capture_root), volume(path)))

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
                    finalization_allowance_bytes=camera_finalization_budget(),
                    observed_at=stamp, fresh_for_seconds=2*HOST_LIFETIME,
                    low=capacity_shortfall(*camera_reservation(captures, products)) is not None)
        if captures[0] != products[0]:
            host['products'] = products[1]
        seconds = settings.get('seconds')
        if measurement and type(seconds) in (int, float) and isfinite(seconds) and seconds == measurement[0]:
            host['remaining_frames'] = remaining_frames(captures, products, measurement[1])
            host['exposure_seconds'] = seconds
        result['observatory'] = host
        return result

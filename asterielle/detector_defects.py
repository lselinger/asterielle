# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Evidence-based, same-colour correction of isolated hot photosites during final integration."""

from dataclasses import dataclass
from hashlib import sha256

import cv2
import numpy as np

METHOD = 'same-cfa-persistent-hot-v1'
MAX_SITES = 4096
NEIGHBORS = ((-2, -2), (-2, 0), (-2, 2), (0, -2), (0, 2), (2, -2), (2, 0), (2, 2))
KERNEL = np.zeros((5, 5), np.uint8)
for dy, dx in NEIGHBORS:
    KERNEL[2 + dy, 2 + dx] = 1


def noise_floor(raw):
    # The sampled pairs share a CFA colour. The floor covers quantized, nearly
    # flat frames and scales up on noisy or highly structured exposures.
    left, right = raw[2:-2:8, 2:-4:8], raw[2:-2:8, 4:-2:8]
    differences = left.astype(np.float32) - right
    sigma = 1.4826 * np.median(np.abs(differences - np.median(differences))) / np.sqrt(2)
    return max(24, 7 * sigma)


def samples(raw, xy):
    x, y = xy.T
    neighbors = np.stack([raw[y + dy, x + dx] for dy, dx in NEIGHBORS])
    center = raw[y, x].astype(np.float32)
    sky = np.median(neighbors, axis=0)
    excess = center - sky
    spread = neighbors.max(axis=0) - sky
    isolated = (excess >= noise_floor(raw)) & (spread <= np.maximum(12, excess * 0.42))
    return sky, excess, isolated


def scan(raw):
    # Screen with the highest same-phase neighbor before allocating sparse
    # coordinates. A broad bright source is not a single-site impulse.
    above = raw.astype(np.int32) - cv2.dilate(raw, KERNEL)
    above[:2] = above[-2:] = 0
    above[:, :2] = above[:, -2:] = 0
    y, x = np.nonzero(above > max(12, noise_floor(raw) * 0.58))
    if len(x) > MAX_SITES:
        return None
    xy = np.column_stack((x, y))
    _, _, hit = samples(raw, xy)
    return xy[hit]


def three_positions(xy, transforms):
    """Require recurrence on at least three separated locations in the registered sky."""
    first = xy if transforms[0] is None else transforms[0][:, :2] @ xy + transforms[0][:, 2]
    second = None
    for transform in transforms[1:]:
        point = xy if transform is None else transform[:, :2] @ xy + transform[:, 2]
        if np.linalg.norm(point - first) >= 2.25:
            if second is None:
                second = point
            elif np.linalg.norm(point - second) >= 2.25:
                return True
    return False


@dataclass
class HotSites:
    xy: np.ndarray
    excess: np.ndarray
    changed: int = 0

    def correct(self, raw):
        sky, excess, isolated = samples(raw, self.xy)
        # Recheck each site on the current exposure. Preserve a source crossing
        # the site when its profile or excess differs from the repeated impulse.
        tolerance = np.maximum(noise_floor(raw), 0.27 * self.excess)
        keep = isolated & (np.abs(excess - self.excess) <= tolerance)
        x, y = self.xy[keep].T
        raw[y, x] = np.rint(sky[keep]).astype(np.uint16)
        self.changed += int(keep.sum())
        return raw

    def provenance(self):
        # Make the chosen detector sites identifiable without embedding a
        # detector-sized map or changing any individual exposure.
        payload = self.xy.astype('<i4', copy=False).tobytes()
        return dict(method=METHOD, sites=len(self.xy), corrected_samples=self.changed,
                    sites_sha256=sha256(payload).hexdigest())


def identify(registrations, read_raw, stopped):
    """Discover on one subset, then require held-out detector and sky-coordinate evidence."""
    if len(registrations) < 8:
        return None
    indices = np.linspace(0, len(registrations) - 1, min(12, len(registrations)), dtype=int)
    discovery, verification = indices[::2], indices[1::2]
    votes = {}
    for index in discovery:
        if stopped():
            return None
        path, identity, _, _ = registrations[index]
        candidates = scan(read_raw(path, identity))
        if candidates is None:
            return None
        for xy in map(tuple, candidates.tolist()):
            votes[xy] = votes.get(xy, 0) + 1
    required = len(discovery) - 1
    xy = np.asarray(sorted(point for point, count in votes.items() if count >= required), dtype=np.int32)
    if not len(xy):
        return None
    estimates, hits, transforms = [], [], []
    for index in verification:
        if stopped():
            return None
        path, identity, transform, _ = registrations[index]
        _, excess, isolated = samples(read_raw(path, identity), xy)
        estimates.append(excess)
        hits.append(isolated)
        transforms.append(transform)
    measurements = np.asarray(estimates)
    masks = np.asarray(hits)
    accepted, amplitudes = [], []
    for i, point in enumerate(xy):
        good = masks[:, i]
        if good.sum() < len(verification) - 1:
            continue
        if not three_positions(point, [m for m, valid in zip(transforms, good) if valid]):
            continue
        signal = measurements[good, i]
        median = np.median(signal)
        if np.max(np.abs(signal - median)) > max(32, 0.25 * median):
            continue
        accepted.append(point)
        amplitudes.append(median)
    return HotSites(np.array(accepted), np.array(amplitudes)) if accepted else None

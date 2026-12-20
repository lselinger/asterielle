# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Final, coverage-aware rejection of bright transients in registered RGB light frames."""

from dataclasses import dataclass
from time import monotonic

import cv2
import numpy as np


MAX_PIXELS = 10_000_000
MIN_SAMPLES = 8
TWO_OUTLIERS_AT = 10
SIGMA = 6.
MIN_SCALE_ADU = 8.
PSF_MARGIN = .25
MIN_SKY_PAIRS = 128
REFERENCE_GRID = 13
TILE_ROWS = 128
ALGORITHM = 'Matched additive RGB sky normalization and equal-weight high-tail rejection'
LUMA = np.array([.25, .5, .25], dtype=np.float32)


def luminance(rgb):
    """Use a shared rejection mask so retained R, G and B have identical coverage."""
    return cv2.transform(rgb, LUMA.reshape(1, 3))


def sky_offset(reference, pixels, valid):
    """Measure one scalar per plane from paired samples in smooth common sky."""
    paired = np.subtract(pixels[::REFERENCE_GRID, ::REFERENCE_GRID], reference.pixels,
                         dtype=np.float32)[valid[::REFERENCE_GRID, ::REFERENCE_GRID] & reference.smooth]
    if len(paired) < MIN_SKY_PAIRS:
        return np.zeros(3, np.float32), False
    return np.median(paired, axis=0), True


@dataclass
class SkyReference:
    pixels: np.ndarray
    smooth: np.ndarray

    @classmethod
    def from_frame(cls, pixels):
        green = cv2.extractChannel(pixels, 1).astype(np.float32)
        detail = np.abs(green - cv2.GaussianBlur(green, (9, 9), 2))
        grid = detail[::REFERENCE_GRID, ::REFERENCE_GRID]
        return cls(pixels[::REFERENCE_GRID, ::REFERENCE_GRID].copy(),
                   grid <= np.percentile(grid, 60))


def high_tail(count, total, squares, highest, second, structure):
    """Test the upper two samples against the remaining population.

    All moments are measured around the same per-pixel origin. Preserve sparsely
    covered pixels and increase the rejection floor around structured signal.
    """
    trim_second = count >= TWO_OUTLIERS_AT
    size = np.maximum(count - 1 - trim_second, 2)
    below = total - np.where(count > 0, highest, 0) - np.where(trim_second, second, 0)
    below_sq = (squares - np.square(np.where(count > 0, highest, 0))
                - np.square(np.where(trim_second, second, 0)))
    mean = below / size
    variance = np.maximum(0, (below_sq - below * mean) / (size - 1))
    limit = mean + np.maximum(SIGMA * np.sqrt(np.maximum(variance, MIN_SCALE_ADU**2)),
                              structure * PSF_MARGIN)
    return (count >= MIN_SAMPLES) & (highest > limit), trim_second & (second > limit)


class BrightTail:
    """Keep moments and the top two measured RGB samples, never a frame cube."""

    def __init__(self, baseline, coverage, frame_count):
        self.coverage = coverage.copy()
        self.shape = coverage.shape
        self.center = luminance(baseline)
        self.structure = np.abs(self.center - cv2.GaussianBlur(self.center, (9, 9), 2))
        self.total = np.zeros((*self.shape, 3), np.float64)
        self.squares = np.zeros(self.shape, np.float32)
        self.moments = np.zeros(self.shape, np.float32)
        self.level = np.full((2, *self.shape), -np.inf, np.float32)
        self.samples = np.empty((2, *self.shape, 3), np.float32)
        self.ids = np.zeros((2, *self.shape), np.min_scalar_type(frame_count - 1))

    def tiles(self):
        for start in range(0, self.shape[0], TILE_ROWS):
            yield slice(start, start + TILE_ROWS)

    def add(self, pixels, valid, offset, index):
        for tile in self.tiles():
            color = np.subtract(pixels[tile], offset, dtype=np.float32)
            present = valid[tile]
            # The validity mask is shared across RGB. View the boolean bytes
            # as OpenCV's native masks and keep the existing summation order.
            mask = present.view(np.uint8)
            cv2.accumulate(color, self.total[tile], mask=mask)
            relative = luminance(color) - self.center[tile]
            # Keep the float32 square rounded before adding to its moment.
            cv2.accumulate(relative * relative, self.squares[tile], mask=mask)
            cv2.accumulate(relative, self.moments[tile], mask=mask)
            best, next_best = self.level[:, tile]
            best_rgb, next_rgb = self.samples[:, tile]
            best_id, next_id = self.ids[:, tile]
            higher = present & (relative > best)
            runner = present & ~higher & (relative > next_best)
            first, second = higher.view(np.uint8), runner.view(np.uint8)
            cv2.copyTo(best, first, next_best)
            cv2.copyTo(best_rgb, first, next_rgb)
            np.copyto(next_id, best_id, where=higher)
            for level, rgb, ids, mask, selected in ((best, best_rgb, best_id, first, higher),
                                                   (next_best, next_rgb, next_id, second, runner)):
                cv2.copyTo(relative, mask, level)
                cv2.copyTo(color, mask, rgb)
                np.copyto(ids, index, where=selected)

    def finish(self, count):
        rejected = np.zeros(self.shape, np.uint8)
        frames = np.zeros(count, np.int64)
        for tile in self.tiles():
            masks = high_tail(self.coverage[tile], self.moments[tile].astype(np.float64),
                              self.squares[tile].astype(np.float64), *self.level[:, tile],
                              self.structure[tile])
            for mask, colors, ids in zip(masks, self.samples[:, tile], self.ids[:, tile]):
                np.subtract(self.total[tile], colors, out=self.total[tile], where=mask[..., None])
                self.coverage[tile] -= mask
                rejected[tile] += mask
                frames += np.bincount(ids[mask].astype(np.intp), minlength=count)
        return rejected, frames


def refine(stack, stopped, progress):
    """Reread each accepted exposure once. Commit only a complete refinement."""
    start = monotonic()
    before = int(stack.coverage.sum())
    baseline = np.zeros(stack.total.shape, np.float32)
    np.divide(stack.total, stack.coverage[..., None], out=baseline, where=stack.coverage[..., None] > 0)
    accumulator = BrightTail(baseline, stack.coverage, stack.accepted)
    del baseline
    for index, (path, identity, transform, offset) in enumerate(stack.registrations):
        if stopped():
            return {'state': 'cancelled'}
        progress(f'Final integration: checking {index + 1} / {stack.accepted} accepted exposures')
        pixels, valid = stack.registered_pixels(path, identity, transform)
        accumulator.add(pixels, valid, offset, index)
        del pixels, valid
    if stopped():
        return {'state': 'cancelled'}
    rejected, counts = accumulator.finish(stack.accepted)
    if stopped():
        return {'state': 'cancelled'}
    stack.total = accumulator.total
    stack.coverage = accumulator.coverage
    stack.pixel_rejection = rejected
    stack.pixel_rejection_counts = counts.tolist()
    amount = int(counts.sum())
    return dict(state='complete', rejected_pixel_samples=amount, eligible_pixel_samples=before,
                rejection_fraction=amount / before, integration_processing_seconds=monotonic() - start)

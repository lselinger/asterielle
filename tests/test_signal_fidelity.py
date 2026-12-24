# SPDX-License-Identifier: GPL-3.0-or-later
"""Detector decoding, measured frame health and rejection provenance."""
from types import SimpleNamespace
from unittest import TestCase

import cv2
import numpy as np

from asterielle.exposure_quality import Transparency
from asterielle.recorded_stack import BAYER, _unsigned_image, bayer_pattern, stars
from asterielle.robust_integration import BrightTail


class SignalFidelity(TestCase):
    def test_measured_attenuation_remains_relative_to_the_first_frame(self):
        y, x = np.mgrid[:350, :350]
        centers = np.array([(a, b) for a in range(30, 321, 55) for b in range(30, 321, 55)],
                           dtype=np.float32)
        signal = np.zeros(x.shape)
        for cx, cy in centers:
            signal += 4000 * np.exp(-((x-cx)**2 + (y-cy)**2)/5.)
        original = np.uint16(1000 + signal)
        newer = np.uint16(1800 + .4*signal)
        photometry = Transparency(original, centers)
        finding, excluded = photometry.assess(newer, centers, centers, 1800.)
        self.assertAlmostEqual(.4, finding['relative_stellar_flux'], places=2)
        self.assertEqual(len(centers), finding['photometry_stars'])
        self.assertFalse(excluded)
        self.assertNotIn('transparency_vs_recent', finding)
        normal, _ = photometry.assess(original, centers, centers, 1000.)
        for _ in range(6):
            photometry.record(normal, 1000.)
        flagged, excluded = photometry.assess(newer, centers, centers, 1800.)
        self.assertTrue(excluded)
        self.assertAlmostEqual(.4, flagged['transparency_vs_recent'], places=2)
        _, metrics = stars(original)
        self.assertLess(metrics['stellar_eccentricity'], .01)

    def test_unsigned_decode_preserves_every_16_bit_code(self):
        signed = np.arange(-32768, 32768, dtype='>i2').reshape(256, 256)
        hdu = SimpleNamespace(header=dict(NAXIS=2, NAXIS1=256, NAXIS2=256, BITPIX=16, BZERO=32768),
                              data=signed, size=signed.size)
        np.testing.assert_array_equal(_unsigned_image(hdu).ravel(), np.arange(65536, dtype=np.uint16))
        self.assertEqual(-32768, signed[0, 0])

    def test_cfa_planes_keep_the_declared_colour_order(self):
        levels = dict(R=1800, G=1000, B=520)
        for pattern in BAYER:
            header = dict(BAYERPAT=pattern, ORIGSRC='ARCHIVED', XBAYROFF=1, YBAYROFF=0)
            effective = bayer_pattern(header)
            self.assertEqual(pattern[1]+pattern[0]+pattern[3]+pattern[2], effective)
            tile = np.array([levels[c] for c in effective], dtype=np.uint16).reshape(2, 2)
            color = cv2.demosaicing(np.tile(tile, (8, 8)), BAYER[effective])
            np.testing.assert_array_equal(color[7, 7], [1800, 1000, 520])

    def test_rejection_tracks_exposure_indices_beyond_one_byte(self):
        baseline = np.full((5, 6, 3), 500, np.float32)
        support = np.full((5, 6), 258, np.int32)
        accumulator = BrightTail(baseline, support, 258)
        for index in range(258):
            image = baseline.copy()
            if index == 257:
                image[2, 3] = 4500
            accumulator.add(image, support > 0, np.zeros(3, np.float32), index)
        rejected, frames = accumulator.finish(258)
        self.assertEqual(1, frames[-1])
        self.assertEqual(1, frames.sum())
        self.assertEqual(1, rejected[2, 3])
        self.assertEqual(257, accumulator.coverage[2, 3])

    def test_native_mask_updates_match_the_sequential_float32_reference(self):
        from asterielle.robust_integration import high_tail, luminance

        rng = np.random.default_rng(73)
        shape = (135, 33)
        count = 15
        baseline = rng.uniform(200, 600, (*shape, 3)).astype(np.float32)
        inputs = np.stack([baseline + rng.normal(0, 3, baseline.shape).astype(np.float32)
                           for _ in range(count)])
        inputs[3, 21:27, 6:20] += 1600
        inputs[8, 127:132, 13:17] += 800
        inputs[10, 127:132, 13:17] = inputs[8, 127:132, 13:17]
        valid = rng.random((count, *shape)) > .12
        valid[:, :3, :3] = False
        offsets = rng.normal(0, .35, (count, 3)).astype(np.float32)
        offsets[10] = offsets[8]
        coverage = valid.sum(axis=0, dtype=np.int32)
        accumulator = BrightTail(baseline, coverage, count)
        center = luminance(baseline)
        totals = np.zeros(baseline.shape, np.float64)
        moments = np.zeros(shape, np.float32)
        squares = np.zeros(shape, np.float32)
        scores = []
        colors = []
        for i, (pixels, support, offset) in enumerate(zip(inputs, valid, offsets, strict=True)):
            accumulator.add(pixels, support, offset, i)
            color = np.subtract(pixels, offset, dtype=np.float32)
            residual = luminance(color) - center
            np.add(totals, color, where=support[..., None], out=totals)
            np.add(moments, residual, where=support, out=moments)
            np.add(squares, residual * residual, where=support, out=squares)
            scores.append(np.where(support, residual, -np.inf))
            colors.append(color)
        scores = np.stack(scores)
        by_index = np.argsort(-scores, axis=0, kind='stable')[:2]
        ordered = np.take_along_axis(scores, by_index, axis=0)
        np.testing.assert_array_equal(accumulator.moments, moments)
        np.testing.assert_array_equal(accumulator.squares, squares)
        np.testing.assert_array_equal(accumulator.level, ordered)
        keep = np.isfinite(ordered)
        np.testing.assert_array_equal(accumulator.ids[keep], by_index[keep])
        masks = high_tail(coverage, moments.astype(np.float64), squares.astype(np.float64),
                          *ordered, accumulator.structure)
        per_frame = np.zeros(count, np.int64)
        yy, xx = np.indices(shape)
        for ids, mask in zip(by_index, masks, strict=True):
            totals[mask] -= np.array(colors)[ids[mask], yy[mask], xx[mask]]
            per_frame += np.bincount(ids[mask], minlength=count)
        discarded, counts = accumulator.finish(count)
        matches = masks[0].astype(np.uint8) + masks[1]
        np.testing.assert_array_equal(discarded, matches)
        np.testing.assert_array_equal(counts, per_frame)
        np.testing.assert_array_equal(accumulator.coverage, coverage - matches)
        np.testing.assert_array_equal(accumulator.total, totals)


    def test_live_image_stacks_frames_without_measured_shutter_credit(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from astropy.io import fits
        from asterielle.recorded_acquisition import Exposure
        from asterielle.recorded_stack import Stack, UnusableFrame

        y, x = np.mgrid[:512, :512]
        signal = np.zeros(x.shape)
        rng = np.random.default_rng(31)
        for px, py in rng.uniform(25, 487, (64, 2)):
            signal += 4000 * np.exp(-((x-px)**2 + (y-py)**2)/5.)
        pixels = np.uint16(1000 + signal)
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            frames = []
            for index, duration in enumerate((None, 10, 5, None)):
                path = folder/f'{index}.fits'
                header = fits.Header({'BAYERPAT':'RGGB','ORIGSRC':'ALPACA','XBAYROFF':0,'YBAYROFF':0})
                fits.PrimaryHDU(pixels+(0 if index==3 else index), header).writeto(path)
                frames.append(Exposure(path, seconds=duration, filter='LP', requested_seconds=10))
            stack = Stack(live_camera=True)
            for frame in frames[:2]:
                stack.add(frame, lambda _: None, {})
            with self.assertRaisesRegex(UnusableFrame, 'exposure differs'):
                stack.add(frames[2], lambda _: None, {})
            stack.add(frames[3], lambda _: None, {})
            self.assertEqual(stack.accepted, 3)
            self.assertIsNone(stack.integration)
            self.assertEqual(stack.requested_integration, 30)
            self.assertEqual(list(stack.nominal_samples.values()), [10, 10])
            self.assertGreaterEqual(stack.coverage.max(), 3)
            output = folder/'integration.fits'
            stack.save(output, 'Controlled field', source='alpaca')
            header = fits.getheader(output)
            self.assertNotIn('EXPTIME', header)
            self.assertEqual(header['REQTOTAL'], 30)
            self.assertEqual(header['NCOMBINE'], 3)
            replay = Stack()
            replay.add(frames[0], lambda _: None, {})
            with self.assertRaisesRegex(UnusableFrame, 'exposure differs'):
                replay.add(frames[1], lambda _: None, {})

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded local optical identification. This worker has no equipment authority."""
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic


ROOT = Path(__file__).resolve().parents[1]


def resolve(path, identity, stop):
    """Run the optional local resolver with a hard deadline and cancellable wait."""
    return run_worker(stop, 'solve', str(path), json.dumps(identity))


def probe():
    """Check verified offline inputs without an exposure, writes or equipment."""
    from threading import Event
    if run_worker(Event(), 'check').get('ready') is not True:
        raise ValueError('Offline pointing readiness could not be established.')


def run_worker(stop, *args):
    if stop.is_set():
        raise InterruptedError('Pointing check stopped.')
    index = Path(os.environ.get('ASTERIELLE_POINTING_INDEX', ROOT / 'data/pointing-index'))
    command = [sys.executable, '-B', '-m', 'asterielle.blind_astrometry', str(index.resolve()), *args]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as worker:
        deadline = monotonic() + 18
        try:
            while not stop.is_set() and monotonic() < deadline:
                try:
                    output, _ = worker.communicate(timeout=.2)
                except subprocess.TimeoutExpired:
                    continue
                if stop.is_set():
                    raise InterruptedError('Pointing check stopped.')
                if worker.returncode or len(output) > 4096:
                    raise ValueError('Offline pointing solver failed. Check the pointing support installation.')
                answer = json.loads(output)
                if answer.get('error'):
                    raise ValueError(answer['error'])
                return answer
            if stop.is_set():
                raise InterruptedError('Pointing check stopped.')
            raise ValueError('Offline pointing solver exceeded its time budget.')
        finally:
            if worker.poll() is None:
                worker.kill()
                worker.communicate()


def verified_solver(index):
    """Only pass the exact reviewed files to the native engine."""
    pins = json.loads((ROOT / 'data/installation/pointing-support.json').read_text())
    expected = {pin['file'] for pin in pins['indexes']}
    if not index.is_dir():
        raise ValueError('Offline pointing indexes are unavailable. See Offline pointing support in Quick Start.')
    if {path.name for path in index.iterdir()} != expected:
        raise ValueError('Use a dedicated directory containing only index-4108.fits, index-4109.fits and index-4110.fits.')
    for pin in pins['indexes']:
        path = index / pin['file']
        if path.is_symlink() or not path.is_file() or path.stat().st_size != pin['bytes']:
            raise ValueError(f"Offline pointing index missing or invalid: {pin['file']}")
        with path.open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != pin['sha256']:
                raise ValueError(f"Offline pointing index checksum mismatch: {pin['file']}")
    try:
        from astrometry_net_engine import Solver, __version__
    except ImportError as error:
        raise ValueError('The offline pointing engine could not load. Extract a bundle with pointing support for this architecture.') from error
    if __version__ != pins['version']:
        raise ValueError('The offline pointing engine version differs from the pinned version.')
    return Solver(index)


def identify(path, index, identity):
    import math
    import numpy as np
    from astropy.io import fits
    from astropy.coordinates import SkyCoord
    from astropy import units as u
    from .field_astrometry import file_identity, image_points, verify
    from .recorded_sky import open_registered
    from .recorded_stack import _unsigned_image, bayer_pattern

    with open_registered(path) as stream, fits.open(
            stream, mode='readonly', do_not_scale_image_data=True, memmap=False) as hdus:
        if file_identity(os.fstat(stream.fileno())) != tuple(identity) or identity[2] > 64 * 1024**2:
            raise ValueError('The original pointing exposure changed.')
        image = hdus[0]
        if image.shape != (3840, 2160):
            raise ValueError('Blind pointing verification needs a full S30 Pro telephoto exposure.')
        height, width = image.shape
        points = image_points(_unsigned_image(image), bayer_pattern(image.header))
        if len(points) < 18 or np.any(np.ptp(points, axis=0) < [.35 * width, .35 * height]):
            raise ValueError('Too few distributed stars for blind pointing verification.')
    with verified_solver(index) as solver:
        result = solver.solve(points + 1, width=width, height=height, min_scale=3.5, max_scale=4.0)
        if not result.solved or result.wcs is None:
            raise ValueError('The local blind solver could not identify the field.')
        match = result.attempts[-1].best_match
        if match is None or match.nmatch < 18 or match.logodds < math.log(1e12):
            raise ValueError('The blind solution has insufficient stellar support.')
        center = [(width + 1) / 2, (height + 1) / 2]
        sky = result.wcs.all_pix2world([center, [center[0]+10, center[1]], [center[0], center[1]+10]], 1)
        if not np.isfinite(sky).all():
            raise ValueError('The blind solution has invalid geometry.')
        measured = SkyCoord(*sky[0] * u.deg)
        tangent = sky[1:] - sky[0]
        tangent[:, 0] = (tangent[:, 0] + 180) % 360 - 180
        parity = int(np.sign(np.linalg.det(tangent)))
    local = verify(path, dict(name='Blind optical position', ra_hours=float(measured.ra.hour),
                             dec_degrees=float(measured.dec.deg)), identity=identity, fingerprint=True)
    checked = SkyCoord(local['ra_degrees'] * u.deg, local['dec_degrees'] * u.deg)
    agreement = float(checked.separation(measured).arcsec)
    if local['parity'] != parity or agreement > 10:
        raise ValueError('The blind and local catalogue solutions disagree.')
    return dict(local, method='blind_then_local', blind_stars=match.nmatch,
                blind_logodds=match.logodds, catalogue_agreement_arcsec=round(agreement, 3))


if __name__ == '__main__':
    try:
        index = Path(sys.argv[1])
        if sys.argv[2] == 'check':
            with verified_solver(index):
                print(json.dumps(dict(ready=True)))
        else:
            print(json.dumps(identify(Path(sys.argv[3]), index, json.loads(sys.argv[4])),
                             allow_nan=False))
    except (ValueError, OSError) as error:
        print(json.dumps(dict(error=str(error))))

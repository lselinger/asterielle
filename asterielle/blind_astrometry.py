# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded local optical identification. This worker has no equipment authority."""
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic


def resolve(path, identity, stop):
    """Run the optional local resolver with a hard deadline and cancellable wait."""
    index = Path(os.environ.get('ASTERIELLE_POINTING_INDEX',
                               Path(__file__).resolve().parents[1] / 'data' / 'pointing-index'))
    # Provide only the optical scales qualified for this telephoto field.
    if not all((index / f'index-{number}.fits').is_file() for number in (4108, 4109, 4110)):
        raise ValueError('Offline pointing indexes are unavailable. Check the pointing support installation.')
    if stop.is_set():
        raise InterruptedError('Pointing check stopped.')
    command = [sys.executable, '-B', '-m', 'asterielle.blind_astrometry', str(path), str(index), json.dumps(identity)]
    # Run as a module in normal Observe, including when the launch directory differs.
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as worker:
        deadline = monotonic() + 18
        try:
            while not stop.is_set() and monotonic() < deadline:
                try:
                    output, _ = worker.communicate(timeout=.2)
                except subprocess.TimeoutExpired:
                    continue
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


def identify(path, index, identity):
    import math
    import numpy as np
    from astropy.io import fits
    from astropy.coordinates import SkyCoord
    from astropy import units as u
    from .field_astrometry import file_identity, image_points, verify
    from .recorded_sky import open_registered
    from .recorded_stack import _unsigned_image, bayer_pattern
    try:
        from astrometry_net_engine import Solver
    except ImportError as error:
        raise ValueError('The offline pointing engine is unavailable. Check the pointing support installation.') from error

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
    with Solver(index) as solver:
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
        print(json.dumps(identify(Path(sys.argv[1]), Path(sys.argv[2]), json.loads(sys.argv[3])),
                         allow_nan=False))
    except (ValueError, OSError) as error:
        print(json.dumps(dict(error=str(error))))

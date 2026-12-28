# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Recover a linear product from the committed accepted-frame journal."""

import hashlib
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .captures import ID
from .device_registry import _unique
from .recorded_sky import _replace, interrupted_session, open_registered, save_integration, session_originals


SOURCES = ('alpaca', 'synthetic_fixture')
MAX_LEDGER_BYTES = 16 * 1024 * 1024
METHOD = 'retained-integration-v1'
FRAME = re.compile(r'[0-9a-f]{32}\.fits')


def read_receipt(folder):
    with open_registered(folder/'session.json') as stream:
        data = stream.read(262145)
    if len(data) > 262144:
        raise ValueError('The session receipt is too large.')
    row = json.loads(data, object_pairs_hook=_unique)
    if not isinstance(row, dict) or row.get('id') != folder.name:
        raise ValueError('The session receipt does not identify this acquisition.')
    return row


def accepted_journal(folder):
    with open_registered(folder/'frames.jsonl') as stream:
        data = stream.read(MAX_LEDGER_BYTES + 1)
    if len(data) > MAX_LEDGER_BYTES:
        raise ValueError('The accepted-frame journal exceeds its read limit.')
    # A killed writer can leave a trailing record without its final newline.
    # Only complete accepted records establish membership in this integration.
    records = data.split(b'\n')[:-1]
    seen, accepted = set(), []
    for line in records:
        item = json.loads(line, object_pairs_hook=_unique)
        if not isinstance(item, dict) or type(item.get('accepted')) is not bool:
            raise ValueError('The accepted-frame journal has an invalid record.')
        if not item['accepted']:
            continue
        key = item.get('file')
        if not isinstance(key, str) or not FRAME.fullmatch(key) or key in seen:
            raise ValueError('The accepted-frame journal has a missing or repeated exposure identity.')
        seen.add(key)
        accepted.append(item)
    if not accepted:
        raise ValueError('The session has no committed accepted exposures to refine.')
    if len(accepted) > 65535:
        raise ValueError('The accepted count exceeds the integration coverage representation.')
    return accepted


def original_digest(path):
    with open_registered(path) as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def transform_for(row, index, width, height, np):
    if index == 0:
        return None
    if 'registration_matrix' in row:
        transform = np.asarray(row['registration_matrix'], dtype=np.float32)
    else:
        theta = math.radians(row['rotation_deg'])
        c, s = math.cos(theta), math.sin(theta)
        x, y = row['offset_px']
        transform = np.array(((c, -s, x), (s, c, y)), dtype=np.float32)
    if (transform.shape != (2, 3) or not np.isfinite(transform).all()
            or not np.allclose(transform[:, :2].T @ transform[:, :2], np.eye(2), atol=0.001)
            or np.linalg.det(transform[:, :2]) < 0.999
            or np.linalg.norm(transform[:, 2]) > 2 * math.hypot(width, height)):
        raise ValueError('The retained registration geometry is invalid.')
    return transform


def make_stack(folder, report, samples, check):
    from . import robust_integration as robust
    from .recorded_stack import BAYER, Stack, _unsigned_image, bayer_pattern, cv2, fits, np

    stack = Stack(refine_final=True, live_camera=True)
    exposures = session_originals(folder, virtual=report['source'] == 'synthetic_fixture')
    legacy = 0
    for index, row in enumerate(samples):
        check()
        path = exposures/row['file']
        identity = stack.identity(path)
        digest = original_digest(path)
        if 'fits_sha256' in row:
            if row['fits_sha256'] != digest:
                raise ValueError('A retained exposure differs from its accepted journal identity.')
        else:
            legacy += 1
        with open_registered(path) as stream, fits.open(stream, mode='readonly', do_not_scale_image_data=True) as hdus:
            pattern = bayer_pattern(hdus[0].header)
            raw = _unsigned_image(hdus[0])
        if stack.identity(path) != identity:
            raise ValueError('A retained exposure changed during recovery.')
        signature = (raw.shape, pattern, row.get('filter'), None, row.get('requested_seconds'))
        height, width = raw.shape
        if stack.signature is None:
            if raw.size > robust.MAX_PIXELS:
                raise ValueError('The retained raster exceeds the final-integration size limit.')
            stack.signature = signature
            stack.footprint = np.ones(raw.shape, np.float32)
            stack.footprint[[0, -1], :] = stack.footprint[:, [0, -1]] = 0
            stack.total = np.zeros((*raw.shape, 3), np.float32)
            stack.coverage = np.zeros(raw.shape, np.uint16)
            stack.reference_time = row.get('observed_at')
            stack.first_command = row.get('commanded_at')
        elif stack.signature != signature:
            raise ValueError('Retained exposures disagree on CFA geometry, filter or requested exposure.')
        transform = transform_for(row, index, width, height, np)
        rgb, valid = stack.warp(cv2.demosaicing(raw, BAYER[pattern]), transform)
        if not valid.any() or valid.mean() < .65:
            raise ValueError('A retained exposure has insufficient registration support.')
        cv2.accumulate(rgb, stack.total, mask=valid.view(np.uint8))
        stack.coverage += valid
        if stack.sky_reference is None:
            stack.sky_reference = robust.SkyReference.from_frame(rgb)
        offset, measured = robust.sky_offset(stack.sky_reference, rgb, valid)
        stack.normalized_frames += measured
        stack.registrations.append((path, identity, transform, offset))
        stack.accepted += 1
        measured_seconds, requested_seconds = row.get('exposure_seconds'), row.get('requested_seconds')
        stack.integration = None if stack.integration is None or measured_seconds is None else stack.integration + measured_seconds
        stack.requested_integration += requested_seconds or 0
        row['fits_sha256'] = digest
        row['integration_sky_offset_adu'] = offset.tolist()
    return stack, legacy


def recovery_id(session):
    return hashlib.sha256((METHOD + ':' + session).encode('ascii')).hexdigest()[:32]


def recover(root, session, *, virtual, check=lambda: None):
    """Publish a new derivative atomically, retaining both the source and fallback mean."""
    from .recorded_stack import DisplayRenderer

    if not isinstance(session, str) or not ID.fullmatch(session):
        raise ValueError('Choose a saved acquisition.')
    folder = Path(root)/session
    if folder.is_symlink() or not folder.is_dir():
        raise FileNotFoundError()
    try:
        original = read_receipt(folder)
    except FileNotFoundError:
        original = interrupted_session(folder, 'synthetic_fixture' if virtual else 'alpaca', None)
    if (not original or original.get('derived_from') or original.get('source') not in SOURCES
            or original['source'] != ('synthetic_fixture' if virtual else 'alpaca')):
        raise ValueError('Choose a retained camera acquisition in the current observing mode.')

    ident = recovery_id(session)
    destination = folder.parent/ident
    if destination.is_symlink():
        raise FileExistsError('A conflicting derived session already exists.')
    if destination.exists():
        existing = read_receipt(destination)
        if (existing.get('derived_from') != session
                or existing.get('fits_sha256') != original_digest(destination/'integrated.fits')):
            raise FileExistsError('A conflicting derived session already exists.')
        return existing

    check()
    rows = accepted_journal(folder)
    expected = original.get('stats', {}).get('accepted')
    if type(expected) is int and expected != len(rows):
        # An interrupted append may have reached disk despite a failed flush.
        # Require the exact pending record, including its original digest and
        # registration. Never reconstruct a missing row from the receipt.
        if not (original['outcome'] == 'failed' and len(rows) == expected + 1
                and rows[-1] == original.get('pending_acceptance')
                and 'fits_sha256' in rows[-1] and 'registration_matrix' in rows[-1]):
            raise ValueError('The saved accepted count disagrees with the committed journal.')
    stack, legacy = make_stack(folder, original, rows, check)

    def stopping():
        check()
        return False

    stack.refine(stopping)
    if stack.refinement['state'] not in ('complete', 'insufficient-exposures'):
        raise ValueError('The retained frames could not complete offline integration.')
    check()
    renderer = DisplayRenderer()
    previews = renderer.render(*stack.display_snapshot())
    label = original['dataset'].get('name') or 'Retained camera exposures'
    stats = dict(accepted=stack.accepted, processed=stack.accepted, rejected=0,
                 integration_seconds=stack.integration, requested_integration_seconds=stack.requested_integration,
                 final_integration=stack.refinement['state'])
    receipt = dict(id=ident, source=original['source'], derived_from=session, acquisition_outcome=original['outcome'],
                   outcome='completed', dataset=original['dataset'], ended_at=datetime.now(timezone.utc).isoformat(),
                   stats=stats, products=['fits','actual','preview'], algorithm=METHOD,
                   original_frames_without_prior_digest=legacy, detector_correction=stack.detector_correction,
                   refinement=stack.refinement, normalizable_exposures=stack.normalized_frames,
                   rejected_pixel_samples_by_exposure=[dict(file=row['file'], count=count)
                     for row,count in zip(rows, stack.pixel_rejection_counts or [])])
    with TemporaryDirectory(prefix='.finalize-', dir=folder.parent) as staging:
        directory = Path(staging)
        save_integration(stack, directory, label, previews, source=original['source'])
        _replace(directory/'stack.jpg', previews['artistic'])
        _replace(directory/'stack-actual.jpg', previews['actual'])
        journal = ''.join(json.dumps(row, allow_nan=False)+'\n' for row in rows)
        _replace(directory/'frames.jsonl', journal.encode())
        receipt['fits_sha256'] = original_digest(directory/'integrated.fits')
        _replace(directory/'session.json', (json.dumps(receipt, allow_nan=False)+'\n').encode())
        check()
        os.rename(directory, destination)
        fd = os.open(folder.parent, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return receipt

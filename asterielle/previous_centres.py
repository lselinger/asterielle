# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Retain affected pre-upgrade pointings in one private, immutable profile receipt."""
from contextlib import closing
import fcntl
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import stat
from uuid import uuid4

from . import catalogue
from .config_paths import directory_fd

RECEIPT = 'previous-catalogue-centres.json'
MAX_BYTES = 64 * 1024
SOURCES = {
    # Each source file hash pins the digest of its complete canonical centre map.
    '2521f5f973314f99a233122ffcb04f7bf6bac5c2538f0de0eb73977546980a08':
        ('Alpha 1.2 through 1.2.2', 'objects',
         'cafef9f7c661fbf598387a667e84cde9af5adb4efba836856fe29813de134c7a'),
    '7f18c7bea13ba61be784d4d7e8547993a1b20543dd8543b3e81d2d1dd8ac9530':
        ('Convergence 7d3c425ac89f', 'objects',
         '07f81c336caee0d6edec19012781e4771d9c922467453be96822defabade4493'),
    '708e23698f55193fc31b31c1b0e8273ba20eb11af404543ce5cee684d67f7e18':
        ('Open Skies review 75d3de2bbeb9', 'previous_centres',
         '07f81c336caee0d6edec19012781e4771d9c922467453be96822defabade4493'),
}
MISSING = ('Original acquisition centre unavailable. Run the catalogue preservation step '
           'using the release that created this plan, or choose a new centre explicitly.')


def affected_ids():
    return frozenset(catalogue.manifest()['previous_centre_ids'])


def _validate(value, known):
    if (not isinstance(value, dict) or set(value) != {'version', 'source_sha256', 'centres'}
            or type(value['version']) is not int or value['version'] != 1 or not isinstance(value['source_sha256'], str)
            or value['source_sha256'] not in SOURCES
            or not isinstance(value['centres'], dict) or not value['centres']
            or not value['centres'].keys() <= known):
        raise ValueError('Unsafe or unsupported historical acquisition receipt')
    for key, pair in value['centres'].items():
        if (not isinstance(pair, list) or len(pair) != 2 or not catalogue.actionable(
                dict(frame='J2000', ra_hours=pair[0], dec_degrees=pair[1]))):
            raise ValueError(f'Invalid historical acquisition centre for {key}')
    encoded = json.dumps(value['centres'], sort_keys=True, allow_nan=False, separators=(',', ':')).encode('utf-8')
    if sha256(encoded).hexdigest() != SOURCES[value['source_sha256']][2]:
        raise ValueError('Historical acquisition receipt does not match the complete original centre map')
    return value


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate key in historical acquisition receipt')
        result[key] = value
    return result


def _read(anchor, known):
    try:
        fd = os.open(RECEIPT, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=anchor)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, 'rb') as source:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or info.st_mode & 0o077 or info.st_size > MAX_BYTES):
            raise ValueError('Unsafe historical acquisition receipt')
        raw = source.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('Historical acquisition receipt exceeds the supported size')
    return _validate(json.loads(raw, object_pairs_hook=_unique_object), known)


def read(profile, known=None):
    if known is None:
        known = affected_ids()
    try:
        anchor = directory_fd(profile)
    except FileNotFoundError:
        return None
    try:
        return _read(anchor, known)
    finally:
        os.close(anchor)


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def collect(old_release, known):
    """Read only a qualified original release catalogue, with no rounding."""
    data = Path(old_release).absolute() / 'data'
    try:
        anchor = directory_fd(data)
    except OSError as error:
        raise ValueError('Choose the intact previous Asterielle release directory') from error
    try:
        for filename in ('library.sqlite', 'open-skies.sqlite'):
            try:
                fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=anchor)
            except FileNotFoundError:
                continue
            with os.fdopen(fd, 'rb') as source:
                info = os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > 256 * 1024 * 1024:
                    raise ValueError('Previous catalogue is not a supported regular file')
                digest = file_digest(source, 'sha256').hexdigest()
                if digest not in SOURCES:
                    continue
                edition, table, _ = SOURCES[digest]
                with closing(catalogue.connect(data / filename)) as db:
                    if table == 'objects':
                        ids = sorted(known)
                        rows = db.execute('SELECT id,record FROM objects WHERE id IN (' +
                                          ','.join('?' for _ in ids) + ')', ids)
                        centres = {}
                        for key, raw in rows:
                            record = json.loads(raw)
                            if not catalogue.actionable(record) or record['id'] != key:
                                raise ValueError('Invalid previous catalogue pointing')
                            centres[key] = [record['ra_hours'], record['dec_degrees']]
                    else:
                        centres = {key: [ra, dec] for key, ra, dec in db.execute(
                            'SELECT object_id,ra_hours,dec_degrees FROM previous_centres')}
                if (_stamp(info) != _stamp(os.fstat(source.fileno())) or
                        _stamp(info) != _stamp(os.stat(filename, dir_fd=anchor, follow_symlinks=False))):
                    raise ValueError('Previous catalogue changed while reading it')
            return _validate(dict(version=1, source_sha256=digest, centres=centres), known), edition
    finally:
        os.close(anchor)
    raise ValueError('Cannot verify this previous release catalogue. Keep it and recover from a supported original')


def preserve(profile, old_release):
    """Atomically publish a new receipt. Repeated identical imports are harmless."""
    known = affected_ids()
    payload, edition = collect(old_release, known)
    anchor = directory_fd(profile)
    try:
        fcntl.flock(anchor, fcntl.LOCK_EX)
        existing = _read(anchor, known)
        if existing is None:
            temporary = '.previous-centres-' + uuid4().hex
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=anchor)
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as target:
                    json.dump(payload, target, sort_keys=True, allow_nan=False, separators=(',', ':'))
                    target.write('\n')
                    target.flush()
                    os.fsync(target.fileno())
                try:
                    os.link(temporary, RECEIPT, src_dir_fd=anchor, dst_dir_fd=anchor, follow_symlinks=False)
                except FileExistsError:
                    pass
            finally:
                os.unlink(temporary, dir_fd=anchor)
                os.fsync(anchor)
            existing = _read(anchor, known)
        if existing != payload:
            raise ValueError('Historical centres already belong to a different source. Existing receipt preserved')
    finally:
        os.close(anchor)
    return edition, len(payload['centres'])

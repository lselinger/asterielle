# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Append-only personal catalogue, separate from the immutable bundled library."""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import math
import os
import stat
import uuid

from . import catalogue, previous_centres
from .compositions import Compositions, as_target
from .config_paths import directory_fd
from .storage import Paths

LIMIT = 500
MAX_BYTES = 2_000_000


def text(value, limit=100):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise ValueError('Use nonempty plain text within the field length limit')
    return value.strip()


def coordinates(ra, dec, frame):
    if (frame != 'J2000' or type(ra) not in (int, float) or type(dec) not in (int, float)
            or not math.isfinite(ra) or not math.isfinite(dec) or not 0 <= ra < 24 or not -90 <= dec <= 90):
        raise ValueError('Explicit J2000 coordinates required: RA 0–<24 hours; Dec −90–90 degrees')


def manual(value):
    if type(value) is not dict or set(value) != {'name', 'ra_hours', 'dec_degrees', 'frame', 'type', 'source_note'}:
        raise ValueError('Exact manual target fields required')
    coordinates(value['ra_hours'], value['dec_degrees'], value['frame'])
    name = text(value['name'])
    if value['type'] not in catalogue.TAXONOMY:
        raise ValueError('Choose a supported object type, or Unknown')
    note = text(value['source_note'], 500)
    return dict(id='CUSTOM:' + uuid.uuid4().hex, name=name, identifiers=[name], aliases=[],
                type=value['type'], frame='J2000', ra_hours=value['ra_hours'], dec_degrees=value['dec_degrees'],
                dimensions=None, provenance=[dict(dataset='User entry', source_id=name, licence='User-provided; not bundled for redistribution',
                version=datetime.now(timezone.utc).isoformat(), note=note)], identity_note='Manually entered position; not independently verified.')


class LocalLibrary:
    def __init__(self, directory):
        paths = Paths.read(directory)
        self.profile = paths.config
        self.root = paths.data
        self.compositions = Compositions(self.root)

    @contextmanager
    def anchor(self):
        fd = directory_fd(self.root)
        try:
            yield fd
        finally:
            os.close(fd)

    def _read(self, directory):
        try:
            fd = os.open('personal-targets.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        except FileNotFoundError:
            return []
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > MAX_BYTES or info.st_mode & 0o077:
                raise ValueError('Personal target storage is unsafe; original preserved')
            raw = bytearray()
            while len(raw) <= MAX_BYTES:
                part = os.read(fd, min(65536, MAX_BYTES + 1 - len(raw)))
                if not part: break
                raw.extend(part)
            value = json.loads(raw)
        finally:
            os.close(fd)
        if type(value) is not dict or set(value) != {'schema_version', 'targets'} or value['schema_version'] != 1:
            raise ValueError('Unsupported personal target storage; original preserved')
        rows = value['targets']
        if not isinstance(rows, list) or len(rows) > LIMIT:
            raise ValueError('Personal target storage exceeds supported limits')
        seen = set()
        for row in rows:
            coordinates(row['ra_hours'], row['dec_degrees'], row['frame'])
            if (not isinstance(row['id'], str) or not row['id'].startswith(('CUSTOM:', 'WD:Q')) or row['id'] in seen
                    or row['type'] not in catalogue.TAXONOMY or not isinstance(row['provenance'], list)):
                raise ValueError('Invalid personal target record; original preserved')
            text(row['name']); seen.add(row['id'])
            for key in ('identifiers', 'aliases'):
                if not isinstance(row[key], list) or len(row[key]) > 100: raise ValueError('Invalid target names')
                for name in row[key]: text(name)
        return rows

    def personal(self):
        try:
            with self.anchor() as fd: return self._read(fd)
        except FileNotFoundError:
            return []
        except (KeyError, TypeError, AttributeError) as error:
            raise ValueError('Invalid personal target storage; original preserved') from error

    def lookup(self, ids):
        catalogue.validate_lookup_ids(ids)
        prefix = catalogue.PREVIOUS_CENTRE_PREFIX
        original = {i: i.removeprefix(prefix) for i in ids if i.startswith(prefix)}
        keys = list(dict.fromkeys(original.get(i, i) for i in ids))
        targets = {t['id']: t for t in catalogue.lookup(keys)}
        personal = {t['id']: t for t in self.personal()}
        targets.update(personal)
        targets.update((row['field_id'], as_target(row)) for row in self.compositions.fields(keys))
        if original:
            known = previous_centres.affected_ids()
            try:
                receipt = previous_centres.read(self.profile, known)
            except (ValueError, OSError) as error:
                raise ValueError(previous_centres.MISSING + ' The local receipt could not be read.') from error
            centres = receipt['centres'] if receipt else {}
            for alias, key in original.items():
                if key not in known or key not in targets or (key not in personal and key not in centres):
                    raise ValueError(previous_centres.MISSING)
                record = targets[key]
                if key in personal:
                    targets[alias] = dict(record, id=alias, canonical_id=key)
                    continue
                ra, dec = centres[key]
                targets[alias] = dict(record, id=alias, canonical_id=key, ra_hours=ra, dec_degrees=dec,
                                      acquisition_centre='pre-open-skies', provenance=[
                                          dict(dataset=previous_centres.SOURCES[receipt['source_sha256']][0],
                                               fields='locally retained acquisition centre')
                                      ] + [source for source in record['provenance']
                                           if source.get('fields') != 'acquisition centre'])
        return [targets[i] for i in ids if i in targets]

    def manifest(self):
        value = catalogue.manifest()
        rows = self.personal()
        existing = set(value['target_ids'])
        new = [t for t in rows if t['id'] not in existing]
        value['target_ids'] += [t['id'] for t in new]
        value['total'] += len(new)
        value['personal_count'] = len(new)
        value['field_ids'] = self.compositions.ids()
        value['personal_ids'] = [target['id'] for target in rows]
        known = set(value['previous_centre_ids'])
        try:
            receipt = previous_centres.read(self.profile, known)
        except (ValueError, OSError):
            receipt = None
        value['preserved_centre_ids'] = sorted(
            set(receipt['centres'] if receipt else ()) | {t['id'] for t in rows if t['id'] in known})
        for kind in value['types']:
            kind['count'] += sum(t['type'] == kind['id'] for t in new)
        return value

    def search(self, query='', types=(), page=0, page_size=20, ids=None):
        key = catalogue.normalize_identifier(query) if isinstance(query, str) and len(query) <= 100 else ''
        rows = self.personal()
        exact = bool(key and (any(key in catalogue.identifiers(t) for t in rows) or catalogue.exact_search(key)))
        exclude = [t['id'] for t in rows]
        base = catalogue.search(query, types, page, page_size, ids, exact=exact, exclude=exclude)
        if query.strip() and (not key or key in catalogue.MOVING_NAMES):
            return base
        extra = [t for t in rows if catalogue.actionable(t) and (not types or t['type'] in types)
                 and (ids is None or t['id'] in ids) and
                 (not key or (key in catalogue.identifiers(t) if exact else
                              any(key in term for term in catalogue.identifiers(t))))]
        # Personal matches lead, followed by the unchanged bundled ordering.
        offset = page * page_size
        if extra:
            start = max(0, offset - len(extra)); stop = max(0, offset + page_size - len(extra))
            base_rows = []
            if stop > start:
                for p in range(start // page_size, (stop - 1) // page_size + 1):
                    base_rows.extend(catalogue.search(query, types, p, page_size, ids, exact=exact, exclude=exclude)['targets'])
                base_rows = base_rows[start % page_size:start % page_size + stop - start]
            base['targets'] = extra[offset:offset + page_size] + base_rows
            base['total'] += len(extra)
        return base

    def discover(self, query, limit=8):
        # Resolve direct matches through the same local catalogue query as the
        # gallery. Discovery may additionally describe separate related fields.
        return catalogue.discover(query, limit, searcher=self.search)

    def add_framing(self, parent_id, value):
        if isinstance(parent_id,str) and parent_id.startswith(catalogue.PREVIOUS_CENTRE_PREFIX):
            raise ValueError('Choose the canonical catalogue identity for this framing')
        parents = self.lookup([parent_id])
        if not parents:
            raise ValueError('Choose a known target for this framing')
        parent, = parents
        target = manual(value)
        target['type'] = parent['type']
        target['framing_for'] = parent['id']
        target['position_role'] = 'user_framing_centre'
        target['identity_note'] = f"Personal acquisition centre for {parent['name']}. Original target retained."
        return self.add(target)

    def add(self, target):
        # Callers provide a server-created manual record or a reviewed online receipt.
        coordinates(target['ra_hours'], target['dec_degrees'], target['frame'])
        existing = catalogue.lookup([target['id']])
        if existing: return existing[0]
        for name in dict.fromkeys([target['name'], target['identifiers'][0]]):
            key = catalogue.normalize_identifier(name)
            matches = catalogue.discover(name)['matches']
            for match in matches:
                t = match['target']
                if match['match_kind'] in ('designation', 'common_name') and key in [catalogue.normalize_identifier(n) for n in [t['id'], t['name'], *t['identifiers'], *t['aliases']]]:
                    raise ValueError('This name already matches bundled identity ' + t['id'] + '; review it in the local catalogue first. No automatic merge was made.')
        with self.anchor() as directory:
            lock = os.open('personal-targets.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600, dir_fd=directory)
            try:
                if not stat.S_ISREG(os.fstat(lock).st_mode): raise ValueError('Unsafe target lock')
                fcntl.flock(lock, fcntl.LOCK_EX)
                rows = self._read(directory)
                for old in rows:
                    if old['id'] == target['id']: return old
                    if catalogue.normalize_identifier(old['name']) == catalogue.normalize_identifier(target['name']):
                        raise ValueError('A personal target with this name already exists; search and review it first')
                if len(rows) >= LIMIT: raise ValueError('Personal collection limit is 500 targets')
                data = json.dumps(dict(schema_version=1, targets=[*rows, target]), allow_nan=False).encode()
                if len(data) > MAX_BYTES: raise ValueError('Personal collection storage limit reached')
                temporary = 'personal-targets-' + uuid.uuid4().hex + '.tmp'
                fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
                try:
                    with os.fdopen(fd, 'wb') as stream: stream.write(data); stream.flush(); os.fsync(stream.fileno())
                    os.replace(temporary, 'personal-targets.json', src_dir_fd=directory, dst_dir_fd=directory)
                    os.fsync(directory)
                finally:
                    try: os.unlink(temporary, dir_fd=directory)
                    except FileNotFoundError: pass
                return target
            finally:
                os.close(lock)

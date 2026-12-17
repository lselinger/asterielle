# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Private immutable composition geometry and offline chart data."""
from contextlib import closing, contextmanager
from functools import lru_cache
import hashlib
import json
import math
import os
import re
import sqlite3
import stat
from uuid import uuid4

from . import catalogue, mosaic
from .https_certificates import private_directory

FIELD = re.compile(r'FIELD:[a-f0-9]{32}')
MAX_REVISIONS = 2000
OPTICS = {
    'id': 's30-pro-tele-tan-v1',
    'label': 'S30 Pro telephoto',
    'camera': 0, 'width_px': 2160, 'height_px': 3840, 'binning': [1, 1],
    'reference_pixel_origin': 0, 'reference_pixel': [1079.5, 1919.5],
    'projection': 'TAN', 'arcsec_per_px': 3.6701, 'parity': None,
    'quality': 'estimate', 'provenance': 'Scale from one archived Cat’s Eye solve; ideal centred square pixels. Edges and camera roll remain uncalibrated.',
}
CONVENTION = 'fk5-j2000-tan-raster-up-east-of-north-v1'


def number(value, low, high):
    if type(value) not in (float, int) or not low <= value < high:
        raise ValueError('A finite angle within the supported range is required.')
    return float(value)


def centre(value, *, pole=False):
    if type(value) is not dict or set(value) != {'ra_hours', 'dec_degrees'}:
        raise ValueError('Right ascension and declination are required.')
    ra = number(value['ra_hours'], 0, 24)
    dec = float(value['dec_degrees']) if type(value['dec_degrees']) in (int, float) else math.nan
    if not abs(dec) <= 90 or (not pole and abs(dec) >= 90 - 1e-9):
        raise ValueError('Choose a declination between the poles for a field with a position angle.')
    return dict(ra_hours=ra, dec_degrees=dec)


def j2000(target):
    value = centre({k: target[k] for k in ('ra_hours', 'dec_degrees')}, pole=True)
    if target['frame'] == 'J2000':
        return value
    if target['frame'] not in ('ICRS', 'FK5'):
        raise ValueError('This target has no supported fixed celestial frame.')
    if target['frame'] == 'FK5':
        return value
    from astropy import units as u
    from astropy.coordinates import SkyCoord, FK5
    point = SkyCoord(value['ra_hours']*u.hourangle, value['dec_degrees']*u.deg, frame='icrs')
    p = point.transform_to(FK5(equinox='J2000'))
    return dict(ra_hours=float(p.ra.hour) % 24, dec_degrees=float(p.dec.deg))


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


class Conflict(RuntimeError):
    pass


class Compositions:
    def __init__(self, root):
        self.folder = root / 'picture-perfect'

    @contextmanager
    def database(self, write=False):
        if not write and not self.folder.exists():
            yield None
            return
        folder = private_directory(self.folder)
        try:
            flags = os.O_RDONLY if not write else os.O_CREAT | os.O_RDWR
            try:
                fd = os.open('fields.sqlite', flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=folder)
            except FileNotFoundError:
                if write:
                    raise
                yield None
                return
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode & 0o077:
                    raise OSError('Unsafe composition storage.')
                mode = 'rw' if write else 'ro'
                with closing(sqlite3.connect(f'file:/proc/self/fd/{folder}/fields.sqlite?mode={mode}', uri=True, timeout=3)) as db, db:
                    if write:
                        db.execute('BEGIN IMMEDIATE')
                        db.execute('''CREATE TABLE IF NOT EXISTS fields (
                            id TEXT PRIMARY KEY, composition TEXT NOT NULL, subject TEXT NOT NULL,
                            document TEXT NOT NULL, digest TEXT NOT NULL)''')
                        db.execute('''CREATE TABLE IF NOT EXISTS mosaic_panels (
                            id TEXT PRIMARY KEY, root TEXT NOT NULL, ordinal INTEGER NOT NULL,
                            UNIQUE(root, ordinal))''')
                    yield db
            finally:
                os.close(fd)
        finally:
            os.close(folder)

    @staticmethod
    def decode(row):
        if not row:
            return None
        id_, composition, subject, document, digest = row
        value = json.loads(document)
        if (hashlib.sha256(document.encode()).hexdigest() != digest or
                (value['field_id'], value['composition_id'], value['subject_id']) != (id_, composition, subject) or
                value.get('schema_version') != 1):
            raise ValueError('Saved field geometry could not be verified.')
        return dict(value, digest=digest)

    @staticmethod
    def has_panels(db):
        return db.execute("SELECT 1 FROM sqlite_master WHERE name='mosaic_panels'").fetchone() is not None

    def ids(self):
        with self.database() as db:
            if db is None:
                return []
            if self.has_panels(db):
                return [r[0] for r in db.execute('''SELECT id FROM fields
                    WHERE json_type(document,'$.mosaic') IS NULL UNION ALL SELECT id FROM mosaic_panels''')]
            return [r[0] for r in db.execute('SELECT id FROM fields ORDER BY rowid')]

    def resolve(self, ids):
        keys = list(dict.fromkeys(key for key in ids if FIELD.fullmatch(key)))
        if not keys:
            return {}
        with self.database() as db:
            if db is None:
                return {}
            places = ','.join('?' for _ in keys)
            panels = {key:(root,ordinal) for key,root,ordinal in db.execute(
                'SELECT id,root,ordinal FROM mosaic_panels WHERE id IN ('+places+')', keys
            )} if self.has_panels(db) else {}
            roots = list(dict.fromkeys(panels.get(key,(key,None))[0] for key in keys))
            records = {row[0]:self.decode(row) for row in db.execute(
                'SELECT * FROM fields WHERE id IN ('+','.join('?' for _ in roots)+')', roots)}
            result = {}
            for key in keys:
                root,ordinal = panels.get(key,(key,None))
                if root not in records:
                    if ordinal is not None:
                        raise ValueError('The saved mosaic revision is missing.')
                    continue
                record = records[root]
                panel = None
                if ordinal is not None:
                    members = record.get('mosaic',{}).get('panels',[])
                    if not 0 <= ordinal < len(members) or members[ordinal]['field_id'] != key:
                        raise ValueError('The saved mosaic panel could not be verified.')
                    panel = members[ordinal]
                result[key] = (record,panel)
            return result

    def fields(self, ids):
        result = []
        for record,panel in self.resolve(ids).values():
            if panel:
                result.append(dict(record, field_id=panel['field_id'], centre=panel['centre'],
                                   pa_deg=panel['pa_deg'], panel_number=panel['number'],
                                   mosaic_root=record['field_id'], panel_count=len(record['mosaic']['panels'])))
            elif 'mosaic' not in record:
                result.append(record)
        return result

    def latest(self, subject):
        with self.database() as db:
            return [self.decode(row) for row in db.execute('''SELECT * FROM fields WHERE subject=?
                AND rowid IN (SELECT MAX(rowid) FROM fields WHERE subject=? GROUP BY composition)
                ORDER BY rowid DESC''', (subject, subject))] if db else []

    def catalogue(self):
        with self.database() as db:
            if db is None:
                return []
            fields = db.execute("""SELECT * FROM fields WHERE rowid IN
                (SELECT MAX(rowid) FROM fields GROUP BY composition) ORDER BY rowid DESC""")
            return [{key: record[key] for key in ('field_id', 'name', 'revision', 'subject_id')}
                    for record in map(self.decode, fields)]

    def save(self, value, source):
        from .personal_targets import text
        keys = {'action', 'base_field', 'name', 'subject_id', 'centre', 'pa_deg'}
        if type(value) is not dict or set(value)-{'mosaic'} != keys:
            raise ValueError('Invalid composition request.')
        action, base = value['action'], value['base_field']
        if action not in ('create', 'revise', 'duplicate') or (
                action == 'create' and base is not None or action != 'create' and
                (not isinstance(base, str) or not FIELD.fullmatch(base))):
            raise ValueError('Choose a saved field or start a new composition.')
        if source['id'] != value['subject_id'] or FIELD.fullmatch(source['id']) or source['id'].startswith('previous:'):
            raise ValueError('Choose a catalogue or personal target as this field’s reference.')
        name = text(value['name'])
        pointing = centre(value['centre'])
        angle = number(value['pa_deg'], 0, 360)
        region = mosaic.region(value['mosaic']) if 'mosaic' in value else None
        with self.database(write=True) as db:
            old = self.decode(db.execute('SELECT * FROM fields WHERE id=?', (base,)).fetchone()) if base else None
            if base and (old is None or old['subject_id'] != source['id']):
                raise Conflict('That saved field is unavailable. Your draft has been kept.')
            optics = old['optics'] if old else OPTICS
            old_mosaic = old.get('mosaic') if old else None
            same_region = region == ({k:old_mosaic[k] for k in region} if region and old_mosaic else None)
            same_region = same_region and bool(region) == bool(old_mosaic)
            same_geometry = old and same_region and (old['centre'],old['pa_deg']) == (pointing,angle)
            if action == 'revise':
                head = db.execute('SELECT id FROM fields WHERE composition=? ORDER BY rowid DESC LIMIT 1',
                                  (old['composition_id'],)).fetchone()[0]
                if head != base:
                    raise Conflict('A newer revision was saved. Open it or save your draft as a copy.')
                if same_geometry and old['name'] == name:
                    return old
            layout = None
            if region:
                layout = old_mosaic if same_geometry else mosaic.ideal_grid(pointing,angle,region,optics)
            total, = db.execute('SELECT (SELECT count(*) FROM fields)+(SELECT count(*) FROM mosaic_panels)').fetchone()
            if total+1+(len(layout['panels']) if layout else 0) > MAX_REVISIONS:
                raise Conflict('The saved field revision limit has been reached. Existing fields remain available.')
            record = dict(schema_version=1, composition_id=old['composition_id'] if action == 'revise' else uuid4().hex,
                          revision_id=uuid4().hex, field_id='FIELD:'+uuid4().hex, name=name,
                          revision=old['revision']+1 if action == 'revise' else 1,
                          parent_field=base if action == 'revise' else None,
                          subject_id=source['id'], subject_type=source['type'],
                          catalogue_subject_id=source.get('framing_for', source['id']),
                          source_position={k: source[k] for k in ('ra_hours', 'dec_degrees', 'frame')},
                          centre=pointing, frame='J2000', pa_deg=angle,
                          optics=optics, convention=CONVENTION)
            if layout:
                members = [dict(panel,field_id='FIELD:'+uuid4().hex) for panel in layout['panels']]
                record['mosaic'] = dict(layout,panels=members)
                db.executemany('INSERT INTO mosaic_panels VALUES (?,?,?)',
                               ((panel['field_id'],record['field_id'],index)
                                for index,panel in enumerate(members)))
            document = encoded(record)
            digest = hashlib.sha256(document.encode()).hexdigest()
            db.execute('INSERT INTO fields VALUES (?,?,?,?,?)',
                       (record['field_id'], record['composition_id'], source['id'], document, digest))
            return dict(record, digest=digest)


def as_target(record):
    name = record['name']
    extra = {}
    if 'mosaic_root' in record:
        name += f" · Panel {record['panel_number']}"
        extra = dict(mosaic_root=record['mosaic_root'], mosaic_name=record['name'],
                     panel_number=record['panel_number'], panel_count=record['panel_count'])
    return dict(id=record['field_id'], name=name, identifiers=[name], aliases=[], **extra,
                type=record['subject_type'], frame=record['frame'], **record['centre'],
                composition_revision=record['revision'], composition_digest=record['digest'],
                framing_for=record['catalogue_subject_id'], picture_target_id=record['catalogue_subject_id'],
                position_role='saved_composition_centre', dimensions=None,
                provenance=[dict(dataset='Picture Perfect', source_id=record['revision_id'])])


@lru_cache(maxsize=1)
def star_vectors():
    import numpy as np
    with closing(catalogue.connect()) as db:
        rows = db.execute("""SELECT json_extract(record,'$.ra_hours')*15,
                            json_extract(record,'$.dec_degrees')
                            FROM objects WHERE type='star' AND id GLOB 'HYG:*'
                            AND json_extract(record,'$.frame')='J2000'
                            ORDER BY id""").fetchall()
    angles = np.asarray(rows, dtype=float)
    return angles, unit_vectors(angles)


def stars(position, radius):
    import numpy as np
    a, d = map(math.radians, (position['ra_hours']*15, position['dec_degrees']))
    angles, vectors = star_vectors()
    center_vector = np.array([math.cos(d)*math.cos(a), math.cos(d)*math.sin(a), math.sin(d)])
    dot = np.einsum('ij,j->i', vectors, center_vector)
    ids = np.flatnonzero(dot >= math.cos(math.radians(radius)))
    clipped = len(ids) > 2400
    if clipped:
        ids = ids[np.argsort(-dot[ids], kind='stable')[:2400]]
    return dict(stars=angles[ids].tolist(), limited=clipped, source='HYG v4.1 · FK5 J2000')


def unit_vectors(angles):
    import numpy as np
    a, d = np.deg2rad(angles.T)
    return np.column_stack((np.cos(d)*np.cos(a), np.cos(d)*np.sin(a), np.sin(d)))


@lru_cache(maxsize=1)
def object_vectors():
    """The installed catalogue's fixed non-stellar objects. HYG is a separate layer."""
    import numpy as np
    records = {}
    with closing(catalogue.open_catalogues()) as db:
        for schema in catalogue.catalogue_schemas():
            for (raw,) in db.execute(f"SELECT record FROM {schema}.objects WHERE id NOT GLOB 'HYG:*'"):
                row = json.loads(raw)
                if catalogue.actionable(row):
                    records[row['id']] = row
    objects, angles, radii = [], [], []
    for key, row in sorted(records.items()):
        d = row.get('dimensions') or {}
        major, minor, pa = (d.get(k) for k in ('major_arcmin', 'minor_arcmin', 'position_angle_degrees'))
        ellipse = (d.get('definition') == 'source major/minor axis'
                   and all(type(v) in (int, float) and math.isfinite(v) for v in (major, minor, pa))
                   and 0 < minor <= major <= 600)
        objects.append(dict(id=key, name=row['name'], designation=row['identifiers'][0],
                            type=row['type'], centre=[row['ra_hours'], row['dec_degrees']],
                            named=bool(row.get('aliases')) or row['name'] != row['identifiers'][0],
                            axes=[major, minor, pa] if ellipse else None,
                            size=major, source=d.get('source')))
        angles.append((row['ra_hours']*15,row['dec_degrees']))
        radii.append(major/120 if ellipse else 0)
    return objects, unit_vectors(np.asarray(angles)), np.radians(radii)


def nearby_objects(position, radius):
    import numpy as np
    records, vectors, radii = object_vectors()
    direction = unit_vectors(np.array([[position['ra_hours']*15, position['dec_degrees']]]))[0]
    dot = np.einsum('ij,j->i', vectors, direction)
    visible = np.flatnonzero(dot >= np.cos(math.radians(radius) + radii))
    limited = len(visible) > 5000
    if limited:
        visible = visible[np.argsort(-dot[visible], kind='stable')[:5000]]
    return dict(objects=[records[i] for i in visible], limited=limited)

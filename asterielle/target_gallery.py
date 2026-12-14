# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Private target photographs. Scientific image files are never edited here."""
from contextlib import contextmanager, closing
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import sqlite3
import stat
import struct
from threading import BoundedSemaphore
from uuid import uuid4

from .config_paths import directory_fd
from .storage import Paths

DEFAULT_LIMIT = 5
MAX_LIMIT = 50
MAX_ENTRIES = 1500
MAX_BYTES = 512 * 1024**2
MAX_ORIGINAL = 40 * 1024**2
MAX_RENDER = 18 * 1024**2
MAX_PIXELS = 40_000_000
MAX_EDGE = 2048
THUMBNAIL_EDGE = 420
DECODE_SLOTS = BoundedSemaphore(2)
# Target keys are bound SQLite values. Files and media URLs use generated photo IDs.
TARGET = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9:._ -]{0,98}[A-Za-z0-9:._-])?\Z')
ID = re.compile(r'[0-9a-f]{32}\Z')
DIGEST = re.compile(r'[0-9a-f]{64}\Z')
FIELDS = {'title':120,'description':1000,'photographer':140,'equipment':240,
          'integration':140,'attribution':300}


class GalleryChanged(ValueError):
    pass


def metadata(value):
    if not isinstance(value, dict) or value.keys()-FIELDS.keys():
        raise ValueError('Invalid photograph details.')
    result = {}
    for key, text in value.items():
        if (not isinstance(text, str) or len(text)>FIELDS[key] or
                any(ord(c)<32 and c!='\n' or ord(c)==127 for c in text)):
            raise ValueError('Photograph details must be bounded plain text.')
        if text.strip():
            result[key] = text.strip()
    return result


def identifier(value):
    if not isinstance(value,str) or not ID.fullmatch(value):
        raise ValueError('Invalid photograph identity.')
    return value


def saved_receipt(value):
    fields = {'kind','id','sha256','synthetic'}
    if not isinstance(value,dict) or value.get('kind') not in ('capture','stack'):
        raise ValueError('Choose a saved capture or stack.')
    if value['kind']=='stack':
        fields.add('product')
    if set(value)!=fields or not isinstance(value['sha256'],str) or not DIGEST.fullmatch(value['sha256']) or type(value['synthetic']) is not bool:
        raise ValueError('The saved image needs its original integrity receipt.')
    identifier(value['id'])
    if 'product' in value:
        identifier(value['product'])
    return value


def image_header(raw):
    """Bound dimensions before asking the native decoder to allocate pixels."""
    if raw.startswith(b'\x89PNG\r\n\x1a\n'):
        if len(raw)<33 or raw[8:16]!=b'\x00\x00\x00\x0dIHDR':
            raise ValueError('Invalid PNG header.')
        w,h=struct.unpack_from('>II',raw,16)
        # An animation is outside the single-photo import workflow.
        pos=8
        while pos+12<=len(raw):
            length,kind=struct.unpack_from('>I4s',raw,pos)
            pos+=length+12
            if pos>len(raw) or kind==b'acTL':
                raise ValueError('Choose a complete, still PNG photograph.')
            if kind==b'IEND' and length==0 and pos==len(raw):
                return 'image/png',w,h
        raise ValueError('PNG is incomplete or includes trailing data.')
    if raw.startswith(b'\xff\xd8') and raw.endswith(b'\xff\xd9'):
        pos=2
        for _ in range(4096):
            if pos+4>len(raw) or raw[pos]!=255:
                break
            while pos<len(raw) and raw[pos]==255:
                pos+=1
            if pos+3>len(raw):
                break
            tag=raw[pos]
            size=struct.unpack_from('>H',raw,pos+1)[0]
            if size<2 or pos+1+size>len(raw):
                break
            if tag in (0xc0,0xc1,0xc2,0xc3,0xc5,0xc6,0xc7,0xc9,0xca,0xcb,0xcd,0xce,0xcf):
                if size<8:
                    break
                h,w=struct.unpack_from('>HH',raw,pos+4)
                return 'image/jpeg',w,h
            if tag in (0xda,0xd9,0):
                break
            pos+=1+size
    raise ValueError('Choose a complete JPEG or still PNG photograph.')


def decode(raw, *, prepared=False):
    kind,w,h=image_header(raw)
    if not 0<w<=16000 or not 0<h<=16000 or w*h>MAX_PIXELS:
        raise ValueError('Photographs may contain up to 40 megapixels and a 16,000-pixel edge.')
    if prepared and (kind!='image/png' or max(w,h)>MAX_EDGE):
        raise ValueError('Prepare a PNG with a maximum 2048-pixel edge.')
    import cv2
    import numpy as np

    try:
        pixels=cv2.imdecode(np.frombuffer(raw,dtype=np.uint8),cv2.IMREAD_COLOR|cv2.IMREAD_IGNORE_ORIENTATION)
    except cv2.error as error:
        raise ValueError('The image could not be decoded completely.') from error
    if pixels is None or pixels.shape!=(h,w,3):
        raise ValueError('The image could not be decoded completely.')
    return kind,pixels


def render(prepared, original, quality):
    if type(quality) is not int or not 60<=quality<=97:
        raise ValueError('JPEG quality must be from 60 to 97.')
    if not 0<len(prepared)<=MAX_RENDER or len(original)>MAX_ORIGINAL:
        raise ValueError('Photo upload exceeds the size limit.')
    if not DECODE_SLOTS.acquire(blocking=False):
        raise GalleryChanged('Picture Studio is preparing other photos. Try again shortly.')
    try:
        _,pixels=decode(prepared,prepared=True)
        original_kind=decode(original)[0] if original else None
        import cv2

        def jpeg(array, q):
            ok, encoded=cv2.imencode('.jpg',array,[cv2.IMWRITE_JPEG_QUALITY,q])
            if not ok:
                raise ValueError('JPEG preparation failed.')
            return encoded.tobytes()

        h,w=pixels.shape[:2]
        factor=min(1,THUMBNAIL_EDGE/max(w,h))
        thumb=cv2.resize(pixels,(max(1,round(w*factor)),max(1,round(h*factor))),
                         interpolation=cv2.INTER_AREA) if factor<1 else pixels
        rendition=jpeg(pixels,quality)
        return rendition,jpeg(thumb,88),original,original_kind,w,h,hashlib.sha256(rendition).hexdigest()
    finally:
        DECODE_SLOTS.release()


class TargetGallery:
    def __init__(self, config):
        self.root=Paths.read(config).data

    @contextmanager
    def database(self, *, write=False):
        try:
            anchor=directory_fd(self.root)
        except FileNotFoundError:
            if not write:
                yield None
                return
            self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
            anchor=directory_fd(self.root)
        try:
            if write:
                try:
                    os.mkdir('target-gallery',mode=0o700,dir_fd=anchor)
                except FileExistsError:
                    pass
            try:
                folder=os.open('target-gallery',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=anchor)
            except FileNotFoundError:
                if write:
                    raise
                yield None
                return
            try:
                info=os.fstat(folder)
                if info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)!=0o700:
                    raise ValueError('The gallery directory must be private and owned by the observatory user.')
                flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
                if write:
                    flags|=os.O_CREAT
                try:
                    db_file=os.open('photos.sqlite3',flags,0o600,dir_fd=folder)
                except FileNotFoundError:
                    if write:
                        raise
                    yield None
                    return
                try:
                    info=os.fstat(db_file)
                    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077 or info.st_nlink!=1:
                        raise ValueError('Gallery storage is unsafe. Existing files were preserved.')
                    mode='rw' if write else 'ro'
                    uri=f'file:/proc/self/fd/{folder}/photos.sqlite3?mode={mode}'
                    with closing(sqlite3.connect(uri, uri=True,timeout=5)) as db:
                        db.row_factory=sqlite3.Row
                        if write:
                            db.executescript("""
                                CREATE TABLE IF NOT EXISTS choices (
                                    target TEXT PRIMARY KEY, revision INTEGER NOT NULL,
                                    mode TEXT NOT NULL, preferred TEXT, photo_limit INTEGER NOT NULL
                                );
                                CREATE TABLE IF NOT EXISTS photos (
                                    id TEXT PRIMARY KEY, target TEXT NOT NULL, created TEXT NOT NULL,
                                    fields TEXT NOT NULL, receipt TEXT, prepared BLOB, thumb BLOB,
                                    original BLOB, original_kind TEXT, width INTEGER, height INTEGER,
                                    sha256 TEXT
                                );
                                CREATE INDEX IF NOT EXISTS photos_target ON photos(target);
                            """)
                        yield db
                finally:
                    os.close(db_file)
            finally:
                os.close(folder)
        finally:
            os.close(anchor)

    @staticmethod
    def _choice(db,target):
        row=db.execute('SELECT * FROM choices WHERE target=?',(target,)).fetchone() if db else None
        return dict(row) if row else dict(target=target,revision=0,mode='inherit',preferred=None,photo_limit=DEFAULT_LIMIT)

    @staticmethod
    def _photo(row):
        value=dict(row)
        value['fields']=json.loads(value['fields'])
        value['receipt']=json.loads(value['receipt']) if value['receipt'] else None
        value['has_original']=bool(value['has_original'])
        return value

    PHOTO_INFO = """id, target, created, fields, receipt, length(original)>0 AS has_original,
                    width, height, sha256"""

    def _gallery(self,db,target):
        rows=db.execute(f'SELECT {self.PHOTO_INFO} FROM photos WHERE target=? ORDER BY created,id',(target,)) if db else []
        return {**self._choice(db,target),'photos':[self._photo(row) for row in rows]}

    def gallery(self,target):
        with self.database() as db:
            return self._gallery(db,target)

    def selections(self):
        with self.database() as db:
            if db is None:
                return {}
            # Pin both SELECTs to the same snapshot until this connection closes.
            db.execute('BEGIN')
            rows=db.execute("""SELECT target, mode, preferred FROM choices
                               WHERE mode!='inherit' OR target IN (SELECT target FROM photos)""").fetchall()
            result={r['target']:dict(mode=r['mode'],preferred=r['preferred'],photos=[]) for r in rows}
            if not rows:
                return result
            query=f"""SELECT {self.PHOTO_INFO} FROM photos JOIN choices USING(target)
                     WHERE mode!='none'
                     ORDER BY created,id"""
            for row in db.execute(query):
                result[row['target']]['photos'].append(self._photo(row))
            return result

    def download(self,photo,variant):
        match={'thumb':('thumb',"'image/jpeg'"),'image':('prepared',"'image/jpeg'"),'original':('original','original_kind')}
        column,media=match[variant]
        with self.database() as db:
            row=db.execute(f'SELECT {column},{media} FROM photos WHERE id=?',(identifier(photo),)).fetchone() if db else None
            return (row[0],row[1]) if row and row[0] else None

    def mutate(self,target,request,rendition=None):
        if not isinstance(target,str) or not TARGET.fullmatch(target):
            raise ValueError('Choose a valid astronomical identity.')
        action=request.get('action')
        revision=request.get('revision')
        if type(revision) is not int or revision<0:
            raise ValueError('Reload this gallery before editing it.')
        with self.database(write=True) as db, db:
            db.execute('BEGIN IMMEDIATE')
            state=self._choice(db,target)
            count=db.execute('SELECT count(*) FROM photos WHERE target=?',(target,)).fetchone()[0]
            if revision!=state['revision']:
                raise GalleryChanged('This gallery changed in another browser. Review the latest gallery before editing.')
            photo=identifier(request['id']) if 'id' in request else None
            row=db.execute('SELECT id FROM photos WHERE id=? AND target=?',(photo,target)).fetchone() if photo else None
            mode,preferred,limit=(state[key] for key in ('mode','preferred','photo_limit'))
            if action in ('import','associate','replace'):
                if action=='replace' and (not row or rendition is None):
                    raise ValueError('Choose an existing photograph to replace.')
                if action!='replace' and (count>=limit or db.execute('SELECT count(*) FROM photos').fetchone()[0]>=MAX_ENTRIES):
                    raise ValueError('The gallery has reached its photo limit.')
                fields=json.dumps(metadata(request.get('fields',{})),ensure_ascii=False)
                receipt=json.dumps(saved_receipt(request['receipt'])) if action=='associate' else None
                if receipt is None and rendition is None:
                    raise ValueError('A prepared image is required.')
                payload=rendition or (None,)*7
                if rendition:
                    consumed=db.execute('''SELECT coalesce(sum(coalesce(length(prepared),0)+coalesce(length(thumb),0)
                                         +coalesce(length(original),0)),0) FROM photos WHERE id!=?''',(photo or '',)).fetchone()[0]
                    if consumed+sum(len(raw) for raw in payload[:3])>MAX_BYTES:
                        raise ValueError('The private gallery has reached its storage budget.')
                if action=='replace':
                    db.execute('''UPDATE photos SET fields=?,receipt=?,prepared=?,thumb=?,original=?,
                               original_kind=?,width=?,height=?,sha256=? WHERE id=?''',(fields,receipt,*payload,photo))
                else:
                    photo=uuid4().hex
                    db.execute('INSERT INTO photos VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                               (photo,target,datetime.now(timezone.utc).isoformat(),fields,receipt,*payload))
                if request.get('select') is True:
                    mode,preferred='photo',photo
            elif action=='details' and row:
                db.execute('UPDATE photos SET fields=? WHERE id=?',(json.dumps(metadata(request.get('fields',{}))),photo))
            elif action=='delete' and row:
                db.execute('DELETE FROM photos WHERE id=?',(photo,))
                if mode=='photo' and preferred==photo or mode=='random' and count==1:
                    mode,preferred='none',None
            elif action=='choose':
                mode=request.get('mode')
                if mode not in ('none','reference','photo','random') or mode=='photo' and not row or mode=='random' and not count:
                    raise ValueError('Choose a photograph, reference, random selection or no image.')
                preferred=photo if mode=='photo' else None
            elif action=='limit' and type(request.get('limit')) is int and max(1,count)<=request['limit']<=MAX_LIMIT:
                limit=request['limit']
            else:
                raise ValueError('This gallery change could not be applied.')
            db.execute('''INSERT INTO choices VALUES(?,?,?,?,?) ON CONFLICT(target) DO UPDATE SET
                       revision=excluded.revision,mode=excluded.mode,preferred=excluded.preferred,
                       photo_limit=excluded.photo_limit''',(target,revision+1,mode,preferred,limit))
            return self._gallery(db,target)

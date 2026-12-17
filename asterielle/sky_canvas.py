# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Private working cache for viewport HiPS tiles from two fixed CDS surveys."""
from contextlib import closing, contextmanager
from datetime import timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
import json
import math
import os
import re
import sqlite3
from threading import Lock
from time import monotonic, time

from .https_certificates import CertificateProblem, private_directory
from .target_gallery import image_header

HOST = 'alasky.cds.unistra.fr'
SURVEYS = {
    'dss': ('DSS/DSSColor', '2019-05-07', 9),
    'wise': ('AllWISE/RGB-W4-W2-W1', '2019-05-20', 8),
}
MAX_TILE = 512 * 1024
MIB = 1024 * 1024
DEFAULT_MIB = 256
RETRY = 15
TILE = re.compile(r'/api/framing/v1/sky/(dss|wise)/([0-9])/([0-9]{1,8})')


def expiry(headers, now):
    """Return an explicit freshness deadline or zero for a working-cache item."""
    directives = dict(part.strip().lower().partition('=')[::2]
                      for part in headers.get('Cache-Control', '').split(','))
    if {'no-store', 'no-cache', 'private'} & directives.keys() or headers.get('Vary'):
        raise ValueError('The survey does not allow this response in the working cache.')
    if 'max-age' in directives:
        age = int(headers.get('Age', '0'))
        deadline = now + int(directives['max-age'].strip('"')) - max(0, age)
    elif headers.get('Expires'):
        parsed = parsedate_to_datetime(headers['Expires'])
        deadline = parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).timestamp()
    elif 'must-revalidate' in directives:
        raise ValueError('The survey requires revalidation.')
    else:
        return 0
    if not math.isfinite(deadline) or deadline <= now:
        raise ValueError('The survey response has expired.')
    return deadline


def retrieve(source, order, index):
    path, _, _ = SURVEYS[source]
    url = f'/{path}/Norder{order}/Dir{index // 10000 * 10000}/Npix{index}.jpg'
    conn = HTTPSConnection(HOST, timeout=5)
    end = monotonic() + 8
    try:
        conn.request('GET', url, headers={'Accept': 'image/jpeg', 'User-Agent': 'Asterielle/SkyCanvas'})
        response = conn.getresponse()
        if response.status != 200 or response.headers.get_content_type() != 'image/jpeg':
            if response.status in (429, 503):
                retry = response.headers.get('Retry-After', '')
                try:
                    seconds = int(retry) if retry.isdecimal() else parsedate_to_datetime(retry).timestamp() - time()
                except (ValueError, TypeError, OverflowError):
                    seconds = RETRY
                raise Busy(max(RETRY, min(3600, seconds)))
            raise OSError('Survey tile unavailable.')
        if int(response.getheader('Content-Length', '0')) > MAX_TILE:
            raise ValueError('Oversized survey tile.')
        expires = expiry(response.headers, time())
        payload = bytearray()
        while block := response.read1(32768):
            payload.extend(block)
            if len(payload) > MAX_TILE or monotonic() > end:
                raise OSError('Survey response exceeded its download budget.')
        if image_header(payload) != ('image/jpeg', 512, 512) or not payload.endswith(b'\xff\xd9'):
            raise ValueError('Unexpected survey raster.')
        return bytes(payload), expires
    finally:
        conn.close()


class Busy(Exception):
    def __init__(self, seconds):
        self.seconds = math.ceil(seconds)


class SkyCache:
    def __init__(self, directory):
        self.directory = directory / 'sky-canvas'
        self.lock = Lock()
        self.active = set()
        self.retry = {}
        self.generation = 0

    @contextmanager
    def opened(self):
        os.close(private_directory(self.directory))
        with closing(sqlite3.connect(self.directory / 'tiles.sqlite')) as db, db:
            db.execute('PRAGMA auto_vacuum=FULL')
            db.execute('CREATE TABLE IF NOT EXISTS prefs (id INTEGER PRIMARY KEY CHECK(id=1), mib INTEGER)')
            db.execute('''CREATE TABLE IF NOT EXISTS tile (key TEXT PRIMARY KEY, seen REAL, expires REAL,
                          digest TEXT, data BLOB)''')
            yield db

    @staticmethod
    def limit(db):
        return db.execute('SELECT mib FROM prefs WHERE id=1').fetchone() or (DEFAULT_MIB,)

    @classmethod
    def trim(cls, db):
        db.execute('DELETE FROM tile WHERE expires > 0 AND expires <= ?', (time(),))
        db.execute('''DELETE FROM tile WHERE key IN (
            SELECT key FROM (SELECT key, sum(length(data)) OVER (ORDER BY seen DESC, key) AS bytes FROM tile)
            WHERE bytes > ?)''', (cls.limit(db)[0] * MIB,))

    def settings(self, action=None, mib=None):
        with self.lock, self.opened() as db:
            if action == 'limit':
                if type(mib) is not int or not 0 <= mib <= 4096:
                    raise ValueError('Enter a cache limit from 0 to 4096 MiB.')
                db.execute('INSERT OR REPLACE INTO prefs VALUES (1, ?)', (mib,))
                self.trim(db)
            elif action == 'clear':
                self.generation += 1
                db.execute('DELETE FROM tile')
            used, = db.execute('SELECT coalesce(sum(length(data)),0) FROM tile').fetchone()
            return dict(mib=self.limit(db)[0], used=used)

    def tile(self, source, order, index, online):
        release = SURVEYS[source][1]
        key = f'{source}:{release}:icrs:jpg:{order}:{index}'
        with self.lock, self.opened() as db:
            row = db.execute('SELECT expires,digest,data FROM tile WHERE key=?', (key,)).fetchone()
            if row:
                expires, digest, data = row
                if (not expires or expires > time()) and sha256(data).hexdigest() == digest:
                    db.execute('UPDATE tile SET seen=? WHERE key=?', (time(),key))
                    return data, expires, 'disk'
                db.execute('DELETE FROM tile WHERE key=?', (key,))
        if not online:
            raise FileNotFoundError()
        with self.lock:
            now = monotonic()
            wait = self.retry.get(source, 0) - now
            if wait > 0:
                raise Busy(wait)
            if key in self.active or len(self.active) >= 2:
                raise Busy(1)
            self.active.add(key)
            generation = self.generation
        try:
            data, expires = retrieve(source, order, index)
            with self.lock, self.opened() as db:
                if generation == self.generation and self.limit(db)[0]:
                    db.execute('INSERT OR REPLACE INTO tile VALUES (?,?,?,?,?)',
                               (key, time(), expires, sha256(data).hexdigest(), data))
                    self.trim(db)
            return data, expires, 'survey'
        except Busy as error:
            with self.lock:
                self.retry[source] = monotonic() + error.seconds
            raise
        finally:
            with self.lock:
                self.active.discard(key)


_CACHE_LOCK = Lock()
def cache(handler):
    with _CACHE_LOCK:
        if not hasattr(handler.server, 'framing_sky_cache'):
            handler.server.framing_sky_cache = SkyCache(handler.settings().directory)
        return handler.server.framing_sky_cache


def get(handler, url):
    match = TILE.fullmatch(url.path)
    try:
        if url.path == '/api/framing/v1/sky' and not url.query:
            handler.reply(200, cache(handler).settings())
            return
        mode = handler.headers.get('X-Asterielle-Survey')
        if not match or url.query or mode not in ('cache', 'online'):
            raise ValueError('Choose a supported survey tile.')
        source, order, index = match.groups()
        order, index = int(order), int(index)
        if order > SURVEYS[source][2] or index >= 12 * 4**order:
            raise ValueError('Survey tile is outside the supported hierarchy.')
        data, expires, origin = cache(handler).tile(source, order, index, mode == 'online')
        handler.response_headers = {
            'X-Sky-Origin': origin, 'X-Sky-Expires': str(expires),
        }
        handler.reply(200, data, 'image/jpeg')
    except FileNotFoundError:
        handler.reply(404, {'error': 'This tile is outside the local cache.'})
    except Busy as error:
        handler.response_headers = {'Retry-After': str(error.seconds)}
        handler.reply(429, {'error': 'Survey requests are temporarily limited.'})
    except (OSError, HTTPException, ValueError, OverflowError, sqlite3.Error, CertificateProblem):
        handler.reply(503 if match else 400, {'error': 'Survey imagery is unavailable.'})


def post(handler):
    if not handler.post_authorized():
        handler.reject_operation_csrf('Sign in before changing the Sky Canvas cache.')
        return
    try:
        size = int(handler.headers.get('Content-Length', '0'))
        if handler.headers.get('Content-Type') != 'application/json' or not 0 < size <= 512:
            raise ValueError('A bounded cache request is required.')
        value = json.loads(handler.rfile.read(size))
        if not isinstance(value, dict) or not (value == {'action': 'clear'} or
                set(value) == {'action', 'mib'} and value['action'] == 'limit'):
            raise ValueError('Choose a cache limit or clear the cache.')
        handler.reply(200, cache(handler).settings(**value))
    except (ValueError, UnicodeError) as error:
        handler.reply(400, {'error': str(error)[:180]})
    except (OSError, sqlite3.Error, CertificateProblem):
        handler.reply(503, {'error': 'The local imagery cache is unavailable.'})

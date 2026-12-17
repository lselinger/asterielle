# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Review archived exposure evidence in the existing photographic project ledger."""
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import os
import re
import stat
from struct import pack
from threading import Lock

from .compositions import Conflict, encoded
from .config_paths import directory_fd
from .projects import digest, exact, integer, require, uuid
from .recorded_sky import original_name

BLOCK = 2880
FILE_LIMIT = 40 * 1024 * 1024
BATCH_LIMIT = 40
CHUNK = 512 * 1024
HASH = re.compile(r'[0-9a-f]{64}')
SCAN = Lock()
POLICY = 'historical-u16-v1'
FIELDS = ('ORIGIN ORIGSRC CREATOR IMAGETYP ASTRROLE EXPTIME EXPOSURE REQEXPT EXPSRC FILTER '
          'INSTRUME SENSORID CAMNUM CAMDRVR OPTICID GAIN GAINSRC OFFSET READMODE '
          'XBINNING YBINNING XORGSUBF YORGSUBF BAYERPAT XBAYROFF YBAYROFF CFAORIG ROWORDER '
          'BUNIT CCD-TEMP CALSTAT DATE-OBS DATE-REC TIMESYS').split()


@contextmanager
def archive_file(folder, name, limit):
    directory = directory_fd(folder)
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, 'rb') as stream:
            def identity(info):
                return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
            info = os.fstat(fd)
            require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit,
                    'Archive item exceeds the supported size or is not a regular file.')
            yield stream, info.st_size
            require(identity(os.fstat(fd)) == identity(info) ==
                    identity(os.stat(name, dir_fd=directory, follow_symlinks=False)),
                    'An archive file changed during inspection. Review it again.')
    finally:
        os.close(directory)


def read_receipt(folder, name, limit):
    with archive_file(folder, name, limit) as (stream, size):
        data = stream.read(size+1)
        require(len(data) == size)
    return data


def acquisition(folder):
    """An operator-registered archive can carry a checksummed original session."""
    if folder.name != 'exposures':
        return {}, None
    session = folder.parent
    try:
        manifest = read_receipt(session, 'SHA256SUMS', 2**20)
        journal = read_receipt(session, 'frames.jsonl', 4*2**20)
        report = read_receipt(session, 'session.json', 2**20)
    except FileNotFoundError:
        return {}, None
    entries = {}
    for line in manifest.decode('utf-8').splitlines():
        checksum, path = line.split('  ',1)
        require(HASH.fullmatch(checksum) and path not in entries, 'Invalid acquisition manifest.')
        entries[path] = checksum
    require(entries.get('session.json') == sha256(report).hexdigest() and
            entries.get('frames.jsonl') == sha256(journal).hexdigest(),
            'Acquisition report or frame journal failed its archive checksum.')
    summary = json.loads(report)
    kind = summary.get('source')
    if kind != 'alpaca':
        return {}, kind
    session_id = uuid(summary['id'])
    require(session.name == session_id, 'Acquisition report does not match its session.')
    frames = {}
    for entry in map(json.loads, journal.splitlines()):
        name = entry['file']
        checksum = entries.get('exposures/'+name)
        require(original_name(name) and name not in frames, 'Invalid or duplicate frame journal entry.')
        if checksum:
            frames[name] = (session_id, checksum, entry, {
                'report_sha256': entries['session.json'], 'journal_sha256': entries['frames.jsonl'],
                'session': session_id, 'source':kind, 'frame':name})
    return frames, kind


def microseconds(value):
    if type(value) not in (int, float, str) or len(str(value)) > 40:
        return None
    try:
        duration = Decimal(str(value))
        if not duration.is_finite() or not 0 < duration <= 86400:
            return None
        whole = duration*1000000
        return int(whole) if whole >= 1 and whole == whole.to_integral_value() else None
    except InvalidOperation:
        return None


def inspect(folder, filename):
    from astropy.io import fits
    import numpy as np
    with archive_file(folder, filename, FILE_LIMIT) as (stream, size):
        require(size % BLOCK == 0, 'Truncated or unsupported FITS data.')
        file_hash = sha256()
        header_bytes = bytearray()
        while len(header_bytes) < 64*BLOCK:
            block = stream.read(BLOCK)
            require(len(block) == BLOCK, 'FITS header is incomplete.')
            header_bytes.extend(block)
            if any(block[index:index+8] == b'END     ' for index in range(0, BLOCK, 80)):
                break
        else:
            raise ValueError('FITS header exceeds the supported size.')
        require(header_bytes.startswith(b'SIMPLE  '), 'A primary FITS image is required.')
        header = fits.Header.fromstring(header_bytes.decode('ascii'))
        watched = set(FIELDS) | {'NAXIS','NAXIS1','NAXIS2','BITPIX','BZERO','BSCALE','BLANK','SIMPLE',
                                'GROUPS','PCOUNT','GCOUNT','NCOMBINE','STACKCNT','NSTACK','MASTER','CHECKSUM','DATASUM'}
        keys = [card.keyword for card in header.cards if card.keyword in watched]
        require(len(set(keys)) == len(keys) and header.get('SIMPLE') is True, 'Conflicting FITS header cards.')
        metadata = {key:header.get(key) for key in FIELDS}
        metadata = {k:v if isinstance(v,(str,bool,int,float)) else None for k,v in metadata.items()}
        # Keep conflicting or non-JSON numeric claims explicit.
        for key, value in metadata.items():
            if isinstance(value, float) and not np.isfinite(value):
                metadata[key] = str(value)
        role = str(header.get('IMAGETYP','')).lower()
        source = str(header.get('ORIGSRC','')).upper()
        producer = str(header.get('CREATOR','')).lower()
        if source in ('SYNTHETIC','SIMULATOR','HOLODECK','ARCHIVED') or header.get('EXPSRC') == 'SIMULATED':
            raise ValueError('Simulated or replay-derived data is excluded from physical projects.')
        if (any(key in header for key in ('NCOMBINE','STACKCNT','NSTACK','MASTER'))
                or any(label in role for label in ('stack','master','dark','bias','flat'))
                or str(header.get('ASTRROLE','light')).lower() != 'light'
                or header.get('NAXIS') == 3 or header.get('CALSTAT') or 'siril' in producer or 'pixinsight' in producer):
            raise ValueError('Processed, stacked or calibration data. Use a registered photograph as a framing reference.')
        width,height = header.get('NAXIS1'),header.get('NAXIS2')
        require(header.get('NAXIS') == 2 and header.get('BITPIX') == 16 and header.get('BSCALE',1) == 1
                and header.get('BZERO') == 32768 and 'BLANK' not in header and not header.get('GROUPS')
                and header.get('PCOUNT',0) == 0 and header.get('GCOUNT',1) == 1
                and all(type(n) is int and 1 <= n <= 8192 for n in (width,height)),
                'Only uncompressed unsigned-16 primary sensor planes can be compared in this increment.')
        remaining = width*height*2
        require(size == len(header_bytes)+remaining+(-remaining % BLOCK),
                'FITS plane size is inconsistent or contains additional data units.')
        file_hash.update(header_bytes)
        samples = sha256(b'u16be-stored-xy-v1\0'+pack('>II',width,height))
        while remaining:
            count = min(remaining,CHUNK)
            pixels = stream.read(count)
            require(len(pixels) == count,'FITS sensor plane is incomplete.')
            file_hash.update(pixels)
            canonical = np.frombuffer(pixels,dtype=np.uint8).copy()
            canonical[::2] ^= 128  # Remove the unsigned FITS encoding offset without changing samples.
            samples.update(canonical)
            remaining -= count
        file_hash.update(stream.read(BLOCK))
        if 'CHECKSUM' in header or 'DATASUM' in header:
            stream.seek(0)
            with os.fdopen(os.dup(stream.fileno()),'rb') as checksum_stream, fits.open(
                    checksum_stream,do_not_scale_image_data=True,memmap=False) as hdus:
                require(('CHECKSUM' not in header or hdus[0].verify_checksum()==1)
                        and ('DATASUM' not in header or hdus[0].verify_datasum()==1),'FITS checksum failed.')
        return dict(file_hash=file_hash.hexdigest(),fingerprint=samples.hexdigest(),
                    dimensions=[width,height],hdu=0,metadata=metadata,
                    timing_cards={k:header.cards[k].image.rstrip() for k in
                                  ('EXPTIME','EXPOSURE','REQEXPT','EXPSRC') if k in header})


def assess(folder, filename, goal, frames, kind):
    from astropy.io.fits.verify import VerifyError
    try:
        if kind in ('synthetic_fixture','recorded'):
            raise ValueError('Simulation and replay sessions cannot enter a physical project.')
        result = inspect(folder,filename)
    except OSError:
        return dict(file=filename,status='excluded',reason='Archive file is unavailable or unsafe to open.')
    except (ValueError, VerifyError) as error:
        return dict(file=filename,status='excluded',reason=str(error)[:180])
    row = dict(file=filename, **result)
    meta = row['metadata']
    source = None
    accepted = None
    actual = None
    requested = microseconds(meta['REQEXPT'])
    band = str(meta['FILTER'] or '').strip().upper()
    if filename in frames:
        session, checksum, journal, source = frames[filename]
        if checksum != row['file_hash'] or meta['ORIGSRC'] != 'ALPACA':
            return dict(row,status='excluded',reason='Original does not match the physical acquisition receipt.')
        accepted = journal.get('accepted')
        accepted = accepted if type(accepted) is bool else None
        frame_band = str(journal.get('filter') or '').strip().upper()
        journal_request = microseconds(journal.get('requested_seconds'))
        journal_actual = microseconds(journal.get('exposure_seconds'))
        row.update(origin_key=f'alpaca/{session}/{filename.rsplit(".",1)[0]}',
                   source=dict(source, requested=journal.get('requested_seconds'),
                               reported_actual=journal.get('exposure_seconds'), reported_filter=frame_band),
                   accepted=accepted)
        source = row['source']
        if band and frame_band and band != frame_band and (not normalize_band(band) or normalize_band(band) != normalize_band(frame_band)):
            return dict(row,status='excluded',reason='Filter metadata conflicts with the acquisition receipt.')
        band = frame_band or band
        if requested is not None and journal_request is not None and requested != journal_request:
            return dict(row,status='excluded',reason='Requested duration conflicts with the acquisition receipt.')
        requested = journal_request or requested
        reported = [microseconds(meta[key]) for key in ('EXPTIME','EXPOSURE') if meta[key] is not None]
        if (journal_actual is not None and meta['EXPSRC'] in (None,'DRIVER') and
                all(value == journal_actual for value in reported)):
            actual = journal_actual
    if requested is None and meta['EXPSRC']=='REQUESTED':
        requested = microseconds(meta['EXPTIME'])
    row.update(source=source,accepted=accepted,actual_us=actual,requested_us=requested,band=normalize_band(band))
    if (row['band'] and row['band'] != goal['filter']) or (actual is not None and actual != goal['seconds']*1000000):
        return dict(row,status='incompatible',reason='Reported filter or verified exposure length differs from the selected objective.')
    if not source:
        return dict(row,status='unassessed',reason='Original acquisition and acceptance are not verified by an archive receipt.')
    if accepted is False:
        return dict(row,status='rejected',reason='The acquisition journal rejected this frame.')
    if actual is None:
        return dict(row,status='unassessed',reason='Actual exposure duration is unknown or unverified.')
    return dict(row,status='unassessed',reason='Measured coverage and scientific compatibility have not been assessed.')


def normalize_band(value):
    return {'IR':'ircut','IR/CUT':'ircut','IRCUT':'ircut','LP':'lp'}.get(value)


class History:
    def __init__(self, projects, archives, products=None):
        self.projects = projects
        self.archives = archives
        self.products = products or {}

    def names(self, archive):
        require(isinstance(archive,str) and archive in self.archives,'Choose a registered archive.')
        from .recorded_sky import original_names
        names = original_names(self.archives[archive][1])
        if 'fits' in self.products.get(archive,{}):
            names.insert(0,'native-stack')
        return names

    def list_files(self, archive, offset):
        try:
            names = self.names(archive)
        except OSError:
            return dict(files=[],total=0,more=False,unavailable=True)
        return dict(files=names[offset:offset+200],total=len(names),more=len(names)>offset+200,
                    listing=digest(names),unavailable=False)

    def project_goal(self, db, value):
        project = self.projects.project(db, uuid(value['project']))
        self.projects.assert_version(project,value,True)
        require(project['mode']=='physical' and not project['archived'],
                'Historical exposures require an active physical project.')
        document = self.projects.previous(db,project)
        self.projects.geometry(document['root'],document['digest'])
        goal = next((g for g in document['goals'] if g['id']==value['goal']),None)
        require(goal,'The selected project objective is unavailable.')
        return project, dict(id=goal['id'],field=goal['field'],panel=goal['panel'],filter=goal['filter'],
                             seconds=goal['seconds'],root=document['root'],digest=document['digest'])

    def scan(self, selection, goal):
        archive = selection['archive']
        require(isinstance(archive,str) and archive in self.archives,'Choose a registered archive.')
        files = selection['files']
        require(type(files) is list and 1 <= len(files) <= BATCH_LIMIT and
                all(original_name(f) or (f=='native-stack' and 'fits' in self.products.get(archive,{})) for f in files)
                and len(set(files)) == len(files), 'Choose up to 40 distinct FITS exposures.')
        if not SCAN.acquire(blocking=False):
            raise Conflict('Another archive inspection is running. Retry shortly.')
        try:
            folder = self.archives[archive][1]
            frames,kind = acquisition(folder)
            rows = [assess(folder,f,goal,frames,kind) if f!='native-stack' else
                    dict(file=f,status='excluded',reason='Registered stack. Use Personal FITS for a framing reference.')
                    for f in files]
            return rows
        finally:
            SCAN.release()

    @staticmethod
    def receipt_disagrees(db, fingerprint, row):
        def claims(evidence):
            source = evidence['source']
            return (evidence.get('accepted'), microseconds(source.get('reported_actual')),
                    normalize_band(source.get('reported_filter') or '') or evidence.get('band'))

        received = claims(row)
        for (document,) in db.execute('SELECT evidence FROM project_exposure_files WHERE fingerprint=?',
                                      (fingerprint,)):
            previous = json.loads(document)
            if previous.get('origin_key') != row['origin_key'] or not previous.get('source'):
                continue
            if any(a is not None and b is not None and a != b for a,b in zip(received,claims(previous))):
                return True
        return False

    def compared(self, db, rows, project, goal):
        seen = set()
        seen_origins = {}
        for row in rows:
            row = dict(row)
            fp = row.get('fingerprint')
            key = row.get('origin_key')
            # Reconcile the original receipt before classifying the selected goal.
            if key and row.get('source'):
                origin = db.execute('SELECT fingerprint FROM project_original_sources WHERE origin_key=?',(key,)).fetchone()
                prior = origin[0] if origin else seen_origins.get(key)
                if prior and prior != fp:
                    row.update(status='conflict',reason='The acquisition frame identity has different sensor samples.',disputes=prior)
                elif origin and self.receipt_disagrees(db,fp,row):
                    row.update(status='conflict',reason='Verified receipts disagree about this original exposure.',
                               disputes=fp,receipt_conflict=True)
                if row['status'] not in ('excluded','incompatible','conflict'):
                    seen_origins.setdefault(key,fp)
            if fp and row['status'] not in ('excluded','conflict'):
                known = db.execute('SELECT project,goal,disputed FROM project_originals WHERE fingerprint=?',(fp,)).fetchone()
                if known and (known['project'] != project or known['goal'] != goal or known['disputed']):
                    row.update(status='conflict',reason='These samples are already attributed elsewhere or are disputed.')
                elif row['status'] != 'incompatible' and (known or fp in seen):
                    row.update(status='duplicate',reason='Matching sensor samples. This file does not add an exposure.')
                if row['status'] not in ('incompatible','conflict'):
                    seen.add(fp)
            yield row

    def compare(self, db, rows, project, goal):
        return list(self.compared(db,rows,project,goal))

    def prepare(self, request, selection):
        uuid(request)
        exact(selection,'project version generation goal archive files')
        # A scan may take seconds on an archive disk. Keep the write transaction short.
        with self.projects.db() as db:
            _,goal = self.project_goal(db,selection)
        rows = self.scan(selection,goal)
        with self.projects.db(True) as db:
            project,goal = self.project_goal(db,selection)
            reviewed = self.compare(db,rows,project['id'],goal['id'])
            current = db.execute('SELECT id, document FROM project_import_reviews WHERE project=?',(project['id'],)).fetchone()
            if current and current['id']==request:
                previous=json.loads(current['document'])
                require(previous['selection']==selection,'Review ID already belongs to another selection.')
                return previous
            active=db.execute("SELECT id FROM project_import_jobs WHERE project=? AND phase!='saved'",(project['id'],)).fetchone()
            require(not active,'Finish or discard the current archive review first.')
            document = dict(id=request,selection=selection,goal=goal,rows=reviewed,scan=digest(rows))
            db.execute('INSERT OR REPLACE INTO project_import_reviews VALUES (?,?,?)',
                       (project['id'],request,encoded(document)))
            return document

    def pending(self, project):
        with self.projects.db() as db:
            self.projects.project(db,uuid(project))
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='project_import_reviews'").fetchone():
                return None
            row = db.execute('SELECT document FROM project_import_reviews WHERE project=?',(project,)).fetchone()
            return json.loads(row[0]) if row else None

    def evidence(self, key, offset):
        with self.projects.db() as db:
            self.projects.project(db,uuid(key))
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='project_originals'").fetchone():
                return {'exposures':[], 'more':False}
            rows=db.execute("""SELECT o.attribution,o.version,o.disputed,f.archive,f.file,f.file_hash,f.evidence
                               FROM project_originals o JOIN project_exposure_files f USING(fingerprint)
                               WHERE o.project=? ORDER BY o.rowid DESC,f.rowid DESC LIMIT 21 OFFSET ?""",
                            (key,offset)).fetchall()
        return dict(exposures=[dict(attribution=json.loads(row['attribution']), version=row['version'],
                                    disputed=bool(row['disputed']), archive=row['archive'], file=row['file'],
                                    evidence=json.loads(row['evidence'])) for row in rows[:20]],more=len(rows)>20)

    def commit(self, key, value):
        uuid(key)
        exact(value,'project review')
        signature = digest(['history-commit',value])
        with self.projects.db() as db:
            project = self.projects.project(db,uuid(value['project']))
            replay = self.receipt(db,key,signature)
            if replay is not None:
                return replay
        prepared = self.pending(project['id'])
        if prepared is None or prepared['id'] != uuid(value['review']):
            raise Conflict('This review has been replaced. Inspect the archive again.')
        selection = prepared['selection']
        with self.projects.db() as db:
            self.project_goal(db,selection)
        rows = self.scan(selection,prepared['goal'])
        if digest(rows) != prepared['scan']:
            raise Conflict('Archive evidence changed. Inspect the archive again.')
        with self.projects.db(True) as db:
            replay = self.receipt(db,key,signature)
            if replay is not None:
                return replay
            project,goal = self.project_goal(db,selection)
            current = db.execute('SELECT id FROM project_import_reviews WHERE project=?',(project['id'],)).fetchone()
            if not current or current[0] != prepared['id']:
                raise Conflict('This review has been replaced. Inspect the archive again.')
            result = self.compare(db,rows,project['id'],goal['id'])
            if result != prepared['rows']:
                raise Conflict('Archive attribution changed. Inspect the archive again.')
            saved, aliases = self.apply(db, project, goal, selection['archive'], result)
            output = dict(saved=saved,aliases=aliases,rows=result)
            db.execute('INSERT INTO project_requests VALUES (?,?,?)',(key,signature,encoded(output)))
            db.execute('DELETE FROM project_import_reviews WHERE project=?',(project['id'],))
            if saved or aliases:
                db.execute('UPDATE projects SET generation=generation+1 WHERE id=?',(project['id'],))
            return output

    @staticmethod
    def receipt(db,key,signature):
        row = db.execute('SELECT digest,receipt FROM project_requests WHERE key=?',(key,)).fetchone()
        if row:
            if row['digest'] != signature:
                raise Conflict('This request ID already has a different receipt.')
            return json.loads(row['receipt'])
        return None

    @staticmethod
    def apply(db, project, goal, archive, rows):
        saved = aliases = 0
        for row in rows:
            if row['status']=='conflict' and row.get('disputes'):
                prior = row['disputes']
                owner = db.execute('SELECT project,disputed FROM project_originals WHERE fingerprint=?',(prior,)).fetchone()
                if owner and not owner['disputed']:
                    db.execute('UPDATE project_originals SET disputed=1 WHERE fingerprint=?',(prior,))
                    db.execute('UPDATE projects SET generation=generation+1 WHERE id=?',(owner['project'],))
            if row['status']=='conflict' and row.get('disputes') and owner:
                # Keep both verified claims on the original, without adding an exposure
                # or treating the newly inspected file as an eligible alias.
                evidence = dict(row,policy=POLICY)
                db.execute('INSERT OR IGNORE INTO project_exposure_files VALUES (?,?,?,?,?,?)',
                           (archive,row['file'],row['file_hash'],prior,digest(evidence),encoded(evidence)))
            if row['status'] in ('conflict','incompatible','excluded'):
                continue
            fp = row['fingerprint']
            saved += db.execute('INSERT OR IGNORE INTO project_originals VALUES (?,?,?,?,?,0)',
                                (fp,project['id'],project['version'],goal['id'],encoded(goal))).rowcount
            evidence = dict({k:v for k,v in row.items() if k not in ('status','reason')},policy=POLICY)
            aliases += db.execute('INSERT OR IGNORE INTO project_exposure_files VALUES (?,?,?,?,?,?)',
                                  (archive,row['file'],row['file_hash'],fp,digest(evidence),encoded(evidence))).rowcount
            if row.get('origin_key'):
                db.execute('INSERT OR IGNORE INTO project_original_sources VALUES (?,?)',(row['origin_key'],fp))
        return saved,aliases


def history_summary(db, project):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='project_originals'").fetchone():
        return {}
    result = {}
    for row in db.execute("""
        WITH samples AS (
            SELECT o.fingerprint,o.goal,o.disputed,
                   max(json_type(f.evidence,'$.source')='object') AS confirmed,
                   min(json_extract(f.evidence,'$.accepted')) AS accepted_min,
                   max(json_extract(f.evidence,'$.accepted')) AS accepted_max,
                   min(json_extract(f.evidence,'$.actual_us')) AS actual_min,
                   max(json_extract(f.evidence,'$.actual_us')) AS actual_max
            FROM project_originals o JOIN project_exposure_files f USING(fingerprint)
            WHERE o.project=? GROUP BY o.fingerprint
        ), sound AS (
            SELECT *, (disputed OR coalesce(accepted_min!=accepted_max,0)
                                OR coalesce(actual_min!=actual_max,0)) AS conflict FROM samples
        )
        SELECT goal,count(*) AS samples,sum(conflict) AS disputed,
               sum(CASE WHEN confirmed AND NOT conflict THEN 1 ELSE 0 END) AS verified,
               sum(CASE WHEN confirmed AND NOT conflict AND accepted_min=1 THEN 1 ELSE 0 END) AS accepted,
               sum(CASE WHEN confirmed AND NOT conflict AND accepted_min=0 THEN 1 ELSE 0 END) AS rejected,
               sum(CASE WHEN confirmed AND NOT conflict AND actual_min IS NULL THEN 1 ELSE 0 END) AS unknown_time,
               sum(CASE WHEN confirmed AND NOT conflict AND accepted_min=1 AND actual_min IS NULL THEN 1 ELSE 0 END) AS accepted_unknown_time,
               sum(CASE WHEN confirmed AND NOT conflict THEN coalesce(actual_min,0) ELSE 0 END) AS captured_us,
               sum(CASE WHEN confirmed AND NOT conflict AND accepted_min=1 THEN coalesce(actual_min,0) ELSE 0 END) AS accepted_us
        FROM sound GROUP BY goal""",(project,)):
        result[row['goal']] = {k:row[k] for k in row.keys() if k!='goal'}
    return result

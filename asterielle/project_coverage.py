# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only FITS evidence and revision-scoped photographic coverage products."""
from hashlib import sha256
import json
from threading import Lock

import numpy as np

from . import coverage_geometry as geo
from .compositions import Conflict, encoded
from .mosaic import basis
from .projects import digest, exact, integer, require, uuid
from .project_history import archive_file, FILE_LIMIT, HASH

BUSY=Lock()
BATCH=6
SCHEMA='project-coverage-v1:'+geo.MODEL
# Ingested sensor originals are single primary planes without BLANK or a
# coverage extension. Their previous products never used the affected mask.
EXPOSURE_SCHEMA='project-coverage-v1:tan-sip-whole-cell-v1'


def unpack(value):
    return [geo.unpack_mask(part,(geo.GRID,geo.GRID)) for part in value]


def packed_support(source,frame,area):
    target,_=geo.cells(frame,area)
    return [geo.pack_mask(mask) for mask in geo.inside(source,target)]


def region_grid(record):
    frame=basis(**record['centre'],pa_deg=record['pa_deg'])
    region=geo.bounds(record)
    return frame,region,geo.panel_bounds(record,frame,region)


def supported_geometry(data, registration=None):
    from astropy.io.fits.verify import VerifyError
    try:
        return geo.source_geometry(data,registration)
    except (VerifyError, IndexError, np.linalg.LinAlgError) as error:
        raise ValueError('The FITS registration or valid raster could not be verified.') from error


def details_handler(handler,projects,value,action):
    from .personal_sky import store
    if action in ('coverage-status','coverage-reference'):
        require(set(value) in ({'project'}, {'project','version'}))
        version = integer(value['version'],1,2**53-1) if 'version' in value else None
    else:
        exact(value,'project version generation after')
    service=Coverage(projects,store(handler),getattr(handler.server,'recorded_datasets',{}))
    if action=='coverage-status':
        return service.status(value['project'],version)
    if action=='coverage-reference':
        return service.reference(value['project'],version)
    if action=='coverage-scan':
        return service.scan(value)
    raise ValueError('Unknown coverage action.')


class Coverage:
    def __init__(self, projects, personal, archives):
        self.projects=projects
        self.personal=personal
        self.archives=archives

    def scope(self, db, key, version=None):
        project=self.projects.project(db,uuid(key))
        require(project['mode']=='physical','Measured coverage requires a physical project.')
        viewed = version if version is not None else project['version']
        doc=self.projects.version(db,project['id'],viewed)
        record=self.projects.geometry(doc['root'],doc['digest'])
        # Historical products can be used while their evidence snapshot still
        # matches. A later receipt change must not resurrect stale coverage.
        token=digest([EXPOSURE_SCHEMA,viewed,project['generation'],doc['digest']])
        project=dict(project,coverage_version=viewed)
        return project,doc,record,token

    @staticmethod
    def tables(db):
        return db.execute("SELECT 1 FROM sqlite_master WHERE name='project_coverage_products'").fetchone()

    def total(self, db, key, doc):
        ids=[g['id'] for g in doc['goals']]
        return db.execute('SELECT count(*) FROM project_originals WHERE project=? AND goal IN ('+
                          ','.join('?' for _ in ids)+')',(key,*ids)).fetchone()[0]

    def status(self,key,version=None):
        with self.projects.db() as db:
            project,doc,record,token=self.scope(db,key,version)
            return self.read(db,project,doc,record,token)

    def read(self,db,project,doc,record,token,*,overlay=True):
        key=project['id']
        if self.tables(db):
            row=db.execute('SELECT document FROM project_coverage_summary WHERE project=? AND token=?',
                           (key,digest([SCHEMA,token]))).fetchone()
            if row:
                return json.loads(row[0])
        legacy=db.execute("SELECT 1 FROM sqlite_master WHERE name='project_originals'").fetchone()
        return self.summary(db,project,doc,record,token,self.total(db,key,doc) if legacy else 0,overlay=overlay)

    def widget_summary(self,db,project,doc,record):
        if project['mode']!='physical' or not self.tables(db):
            return None
        token=digest([EXPOSURE_SCHEMA,project['version'],project['generation'],doc['digest']])
        # Do not generate a grid when the project has no saved coverage evidence.
        evidence=db.execute("""SELECT 1 FROM project_coverage_products WHERE project=? AND geometry=?
                              AND (token=? OR (goal='' AND sample=? AND evidence=?)) LIMIT 1""",
                            (project['id'],doc['digest'],token,project['reference'],SCHEMA)).fetchone()
        if not evidence:
            return None
        data=self.read(db,project,doc,record,token,overlay=False)
        return dict(scanned=data['scanned'],total=data['total'],reference=data['reference']['acquired'],
                    reference_panels=data['reference_panels'],
                    filters={band:dict(acquired=item['acquired'],common=item['common'],seam=item['seam'],
                                       sources=item['sources']) for band,item in data['filters'].items()},
                    panels=[{k:row[k] for k in ('field','filter','acquired')} for row in data['panels']])

    def build(self, source, frame, region, panel=None):
        result=dict(region=packed_support(source,frame,region),geometry=source['measured'])
        if panel is not None:
            result['panel']=packed_support(source,frame,panel)
        return result

    def reference(self,key,version=None):
        """Materialize a registered project reference independently of filter credit."""
        if not BUSY.acquire(blocking=False):
            raise Conflict('Coverage is being assessed. Retry shortly.')
        try:
            with self.projects.db() as db:
                project,doc,record,token=self.scope(db,key,version)
                ref=project['reference']
                require(ref,'Save a project with a registered photograph reference first.')
                if self.tables(db) and db.execute("""SELECT 1 FROM project_coverage_products
                        WHERE project=? AND goal='' AND geometry=? AND sample=? AND evidence=?""",
                        (key,doc['digest'],ref,SCHEMA)).fetchone():
                    return self.status(key,version)
            with self.personal.db() as db:
                photo=db.execute('SELECT name,registration,source FROM image WHERE digest=?',(ref,)).fetchone()
            require(photo,'The registered photographic reference is unavailable.')
            frame,region,panels=region_grid(record)
            original=self.personal.read_archive(json.loads(photo[2]))[0] if photo[2] else self.personal.original(ref)
            require(sha256(original).hexdigest()==ref,'The original no longer matches this registration.')
            source=supported_geometry(original,json.loads(photo[1]))
            result=self.build(source,frame,region)
            result.update(reference_name=photo[0],file_hash=ref,
                          registration_hash=digest(photo[1]),
                          fields={field:packed_support(source,frame,panel) for field,panel in panels.items()})
            with self.projects.db(True) as db:
                if self.scope(db,key,version)[3]!=token:
                    raise Conflict('The project changed while assessing coverage. Reopen it and retry.')
                db.execute('INSERT OR REPLACE INTO project_coverage_products VALUES (?,?,?,?,?,?,?)',
                           (key,'',doc['digest'],ref,SCHEMA,'',encoded(result)))
                db.execute('DELETE FROM project_coverage_summary WHERE project=?',(key,))
            return self.status(key,version)
        finally:
            BUSY.release()

    def sources(self,db,fingerprint):
        # The verified frame establishes filter and acceptance. Compatible
        # re-exports may supply WCS only after exact sample identity was indexed.
        rows=[dict(json.loads(r[3]),archive=r[0],file=r[1],hash=r[2])
              for r in db.execute("""SELECT archive,file,file_hash,evidence FROM project_exposure_files
                                     WHERE fingerprint=? ORDER BY rowid""",(fingerprint,))]
        return rows

    def archive_geometry(self,sources,goal):
        accepted=[s for s in sources if s.get('source') and s.get('accepted') is True and s.get('band')==goal['filter']]
        durations={s['actual_us'] for s in accepted if s.get('actual_us') is not None}
        if not accepted or len(durations)>1 or any(s.get('source') and (s.get('accepted') is False or
                       s.get('band') not in (None,goal['filter'])) for s in sources):
            return {'reason':'No consistent accepted acquisition receipt for this filter.'}
        available={}
        for item in accepted:
            available.setdefault(item['hash'],item)
        aliases={}
        for item in sources:
            if item['hash'] not in available:
                aliases.setdefault(item['hash'],item)
        for candidates,kind in ((available,'Verified acquisition original'),(aliases,'Sensor-identical archive copy')):
            resolved=[]
            for item in candidates.values():
                try:
                    source=self.read_source(item)
                except (OSError,ValueError,TypeError,KeyError):
                    continue
                resolved.append((item,source))
                if len(resolved)>1:
                    return {'reason':'Multiple registered file variants need independent review.'}
            if resolved:
                item,source=resolved[0]
                return dict(source=source, filename=item['file'],file_hash=item['hash'],provenance=kind,
                            registration_hash=digest(item['registration']) if item.get('registration') else None,
                            exposure_duration_known=any(s.get('actual_us') is not None for s in accepted))
        return {'reason':'No supported WCS on an available verified original or sensor-identical copy.'}

    def read_source(self,item):
        from astropy.io import fits
        if item['archive'] not in self.archives:
            raise ValueError('The exposure archive is unavailable.')
        registration=item.get('registration')
        with archive_file(self.archives[item['archive']][1],item['file'],FILE_LIMIT) as (stream,size):
            header=fits.Header.fromfile(stream)
            if not registration and ('CTYPE1' not in header or 'CTYPE2' not in header):
                raise ValueError('Exposure has no embedded WCS or matching verified registration.')
            stream.seek(0)
            data=stream.read(size+1)
            if len(data)!=size or sha256(data).hexdigest()!=item['hash']:
                raise ValueError('Archive FITS no longer matches its reviewed hash.')
        return supported_geometry(data,registration)

    def registrations(self,sources):
        if not (sources and self.personal and self.personal.directory.exists()):
            return
        with self.personal.db() as db:
            for item in sources:
                row=db.execute('SELECT registration FROM image WHERE digest=?',(item['hash'],)).fetchone()
                if row:
                    item['registration']=json.loads(row[0])

    def scan(self,value):
        key=uuid(value['project'])
        after=value['after']
        require(isinstance(after,str) and (not after or HASH.fullmatch(after)))
        if not BUSY.acquire(blocking=False):
            raise Conflict('Coverage is being assessed. Retry shortly.')
        try:
            with self.projects.db() as db:
                project,doc,record,token=self.scope(db,key)
                self.projects.assert_version(project,value,True)
                goals={g['id']:g for g in doc['goals']}
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='project_originals'").fetchone():
                    return dict(after=after,more=False,processed=0)
                original_rows=db.execute("""SELECT fingerprint,goal,disputed FROM project_originals
                               WHERE project=? AND goal IN ("""+','.join('?' for _ in goals)+""")
                               AND fingerprint>? ORDER BY fingerprint LIMIT ?""",
                            (key,*goals,after,BATCH+1)).fetchall()
                batch=[]
                for row in original_rows[:BATCH]:
                    sources=self.sources(db,row['fingerprint'])
                    self.registrations(sources)
                    evidence=digest([EXPOSURE_SCHEMA,sources,bool(row['disputed'])])
                    cached=db.execute("""SELECT result FROM project_coverage_products
                           WHERE project=? AND goal=? AND geometry=? AND sample=? AND evidence=?""",
                           (key,row['goal'],doc['digest'],row['fingerprint'],evidence)).fetchone() if self.tables(db) else None
                    result=json.loads(cached[0]) if cached else None
                    batch.append((row,sources,evidence,result if result and 'reason' not in result else None))
            frame,region,panels=region_grid(record)
            outcomes=[]
            for row,sources,evidence,result in batch:
                goal=goals[row['goal']]
                if result is None:
                    result={'reason':'The exposure identity is disputed.'} if row['disputed'] else self.archive_geometry(sources,goal)
                    if 'source' in result:
                        result.update(self.build(result.pop('source'),frame,region,panels[goal['field']]))
                outcomes.append((key,goal['id'],doc['digest'],row['fingerprint'],evidence,token,encoded(result)))
            if outcomes or len(original_rows)<=BATCH:
                with self.projects.db(True) as db:
                    p,current_plan,current_record,current_token=self.scope(db,key)
                    if current_token!=token:
                        raise Conflict('Project evidence changed. Reopen coverage and retry.')
                    db.executemany('INSERT OR REPLACE INTO project_coverage_products VALUES (?,?,?,?,?,?,?)',outcomes)
                    if len(original_rows)<=BATCH:
                        summary=self.summary(db,p,current_plan,current_record,token,self.total(db,key,current_plan))
                        db.execute('INSERT OR REPLACE INTO project_coverage_summary VALUES (?,?,?)',
                                   (key,digest([SCHEMA,token]),encoded(summary)))
                    else:
                        db.execute('DELETE FROM project_coverage_summary WHERE project=?',(key,))
            return dict(after=original_rows[min(len(original_rows),BATCH)-1]['fingerprint'] if original_rows else after,
                        more=len(original_rows)>BATCH,processed=min(len(original_rows),BATCH))
        finally:
            BUSY.release()

    def summary(self,db,project,doc,record,token,total,*,overlay=True):
        frame,region,panels=region_grid(record)
        _,weight=geo.cells(frame,region)
        goals={g['id']:g for g in doc['goals']}
        per_goal={key:Group() for key in goals}
        per_band={g['filter']:Group() for g in doc['goals']}
        refs=Group()
        reference_fields={}
        scanned=0
        meta=[]
        reasons={}
        if self.tables(db):
            for row in db.execute("""SELECT c.goal,c.sample,c.result,o.disputed FROM project_coverage_products c
                    LEFT JOIN project_originals o ON o.fingerprint=c.sample AND o.project=c.project AND o.goal=c.goal
                    WHERE c.project=? AND c.geometry=? AND ((c.goal='' AND c.evidence=?) OR
                        (o.fingerprint IS NOT NULL AND c.token=?))
                    ORDER BY c.goal,c.sample""",(project['id'],doc['digest'],SCHEMA,token)):
                result=json.loads(row['result'])
                goal=goals.get(row['goal'])
                if goal:
                    scanned+=1
                    if row['disputed'] or 'reason' in result:
                        why='The exposure identity is disputed.' if row['disputed'] else result['reason']
                        reasons[why]=reasons.get(why,0)+1
                        continue
                    per_goal[goal['id']].add(result['panel'])
                    per_band[goal['filter']].add(result['region'])
                    if len(meta)<16:
                        meta.append({k:v for k,v in result.items() if k not in ('panel','region')})
                elif row['goal']=='' and row['sample']==project['reference'] and 'region' in result:
                    refs.add(result['region'])
                    reference_fields=result['fields']
                    meta.insert(0,{k:v for k,v in result.items() if k not in ('region','fields')})
        seams=self.seams(region,panels) if record.get('mosaic') else None
        panel_weights={field:geo.cells(frame,panel)[1] for field,panel in panels.items()}
        numbers={p['field_id']:p['number'] for p in record.get('mosaic',{}).get('panels',[])}
        return dict(root=doc['root'],version=project.get('coverage_version',project['version']),generation=project['generation'],policy=SCHEMA,
                    frame=frame,bounds=region,grid=geo.GRID,total=total,scanned=scanned,
                    reference=refs.output(weight,seams,overlay=overlay),reference_available=bool(project['reference']),measurements=meta,
                    reference_panels=[dict(panel=numbers.get(field),
                                           acquired=geo.fraction(unpack(reference_fields[field]),weight))
                                      for field,weight in panel_weights.items() if field in reference_fields],
                    reasons=reasons,filters={band:group.output(weight,seams,overlay=overlay) for band,group in per_band.items()},
                    panels=[dict(field=g['field'],panel=g['panel'],filter=g['filter'],
                                 **per_goal[g['id']].output(panel_weights[g['field']],overlay=False))
                            for g in doc['goals']])

    @staticmethod
    def seams(region,panels):
        # A seam is any cell fully inside a required overlap of two strips.
        # Partially intersected seam cells are outside this diagnostic denominator.
        x,y=np.meshgrid(np.linspace(region[0],region[2],geo.GRID+1),
                        np.linspace(region[1],region[3],geo.GRID+1))
        count=np.zeros((geo.GRID,geo.GRID),dtype=np.uint8)
        for x0,y0,x1,y1 in panels.values():
            count+=((x[:-1,:-1]>=x0)&(y[:-1,:-1]>=y0)&(x[1:,1:]<=x1)&(y[1:,1:]<=y1))
        return count>1


class Group:
    def __init__(self):
        self.any=[np.zeros((geo.GRID,geo.GRID),dtype=bool) for _ in range(2)]
        self.common=[np.ones_like(a) for a in self.any]
        self.count=0

    def add(self,support):
        for i,mask in enumerate(unpack(support)):
            self.any[i]|=mask
            self.common[i]&=mask
        self.count+=1

    def output(self,weight,seams=None,overlay=True):
        if not self.count:
            return dict(sources=0,acquired=None,common=None,seam=None)
        result=dict(sources=self.count,acquired=geo.fraction(self.any,weight),
                    common=geo.fraction(self.common,weight),
                    seam=geo.fraction(self.any,weight*seams) if seams is not None else None)
        if overlay:
            result['layers']={name:dict(covered=geo.runs(pair[0]),uncertain=geo.runs(pair[1]&~pair[0]),
                                        gap=geo.runs(~pair[1])) for name,pair in
                              (('acquired',self.any),('common',self.common))}
        return result

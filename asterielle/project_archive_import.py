# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Resumable bulk inspection over the historical project evidence ledger."""
from base64 import b64decode
from binascii import Error as Base64Error
import json
import os
import stat

from .compositions import Conflict, encoded
from .config_paths import directory_fd
from .projects import digest, exact, integer, require, uuid
from .project_history import HASH, History
from .recorded_sky import original_name

# Bound persisted review size and archive work per HTTP request. A single
# project review and confirmation can span hundreds of these batches.
CHUNK = 12
PAGE = 50
MAX_FILES = 20000


class ArchiveImport:
    def __init__(self, history: History):
        self.history = history
        self.projects = history.projects

    def start(self, key, selection):
        uuid(key)
        indexed = 'positions' in selection
        controls = 'positions listing' if indexed else 'files'
        exact(selection,'project version generation goal archive scope '+controls)
        require(selection['scope'] in ('selected','archive'))
        if indexed:
            packed = selection['positions']
            require(isinstance(packed,str) and len(packed)<=MAX_FILES*4 and
                    isinstance(selection['listing'],str) and HASH.fullmatch(selection['listing']),
                    'The archive selection is invalid.')
            try:
                positions = b64decode(packed,validate=True)
            except (Base64Error, ValueError) as error:
                raise ValueError('The archive selection is invalid.') from error
            require(len(positions)%3==0, 'The archive selection is invalid.')
        else:
            files = selection['files']
            require(isinstance(files,list) and len(files)<=MAX_FILES and all(
                original_name(name) or name=='native-stack' for name in files
            ) and len(set(files))==len(files), 'The archive selection is invalid.')
        with self.projects.db() as db:
            project,goal=self.history.project_goal(db,selection)
            old=self.lookup(db,project['id'])
            if old is not None and old['id']==key:
                require(json.loads(old['selection'])==selection,'This review ID belongs to another selection.')
                return self.output(db,old)
        try:
            names=self.history.names(selection['archive'])
        except OSError:
            raise Conflict('Archive storage is unavailable. Reconnect it and retry.') from None
        if indexed:
            require(selection['listing']==digest(names),
                    'The archive file list changed. Refresh the list and review your selection.')
            indices = [int.from_bytes(positions[i:i+3],'big') for i in range(0,len(positions),3)]
            require(all(index<len(names) for index in indices) and len(set(indices))==len(indices),
                    'The archive selection is invalid.')
            requested = {names[index] for index in indices}
        else:
            requested = set(files)
            if not requested <= set(names):
                raise Conflict('The archive file list changed. Refresh the list and review your selection.')
        names=[name for name in names if (name in requested)==(selection['scope']=='selected')]
        require(0<len(names)<=MAX_FILES,f'Choose between 1 and {MAX_FILES:,} files per review.')
        with self.projects.db(True) as db:
            project,goal=self.history.project_goal(db,selection)
            old=self.lookup(db,project['id'])
            if old is not None and old['id']==key:
                require(json.loads(old['selection'])==selection,'This review ID belongs to another selection.')
                return self.output(db,old)
            if old is not None and old['phase']!='saved':
                raise Conflict('A review already exists. Resume or discard it before choosing new files.')
            legacy=db.execute('SELECT id FROM project_import_reviews WHERE project=?',(project['id'],)).fetchone()
            require(not legacy,'Finish or discard the earlier archive review first.')
            if old:
                self.remove(db,old)
            db.execute('INSERT INTO project_import_jobs VALUES (?,?,?,?,?,?,?,NULL)',
                       (project['id'],key,encoded(selection),encoded(goal),'inspect',0,len(names)))
            db.executemany('INSERT INTO project_import_items(job,ordinal,file) VALUES (?,?,?)',
                           ((key,n,name) for n,name in enumerate(names)))
            return self.output(db,self.lookup(db,project['id']))

    @staticmethod
    def lookup(db, project):
        if db is not None and db.execute("SELECT 1 FROM sqlite_master WHERE name='project_import_jobs'").fetchone():
            return db.execute('SELECT * FROM project_import_jobs WHERE project=?',(project,)).fetchone()

    @staticmethod
    def remove(db, job):
        db.execute('DELETE FROM project_import_items WHERE job=?',(job['id'],))
        db.execute('DELETE FROM project_import_jobs WHERE id=?',(job['id'],))

    def current(self, db, project, key=None):
        self.projects.project(db,uuid(project))
        job=self.lookup(db,project)
        if key is not None and (job is None or job['id']!=uuid(key)):
            raise Conflict('This review is no longer open. Reopen the archive import.')
        return job

    def status(self, project, key=None, offset=0):
        integer(offset,0,MAX_FILES)
        with self.projects.db() as db:
            job=self.current(db,project,key)
            return self.output(db,job,offset) if job is not None else None

    def output(self, db, job, offset=0):
        output={k:job[k] for k in ('id','phase','cursor','total')}
        selection=json.loads(job['selection'])
        selection.pop('files',None)
        selection.pop('positions',None)
        selection.pop('listing',None)
        output.update(selection=selection,goal=json.loads(job['goal']))
        if job['phase'] in ('review','saved'):
            output['counts']=dict(db.execute("""SELECT json_extract(reviewed,'$.status'),count(*)
                                                FROM project_import_items WHERE job=? GROUP BY 1""",(job['id'],)))
            output['rows']=[json.loads(r[0]) for r in db.execute("""SELECT reviewed FROM project_import_items
                            WHERE job=? AND ordinal>=? ORDER BY ordinal LIMIT ?""",(job['id'],offset,PAGE))]
            output['more']=offset+PAGE<job['total']
        if job['receipt']:
            output['receipt']=json.loads(job['receipt'])
        return output

    def begin_commit(self, project, key):
        with self.projects.db(True) as db:
            job=self.current(db,project,key)
            if job['phase'] in ('verify','saved'):
                return self.output(db,job)
            require(job['phase']=='review','Finish inspection before confirming this review.')
            self.history.project_goal(db,json.loads(job['selection']))
            db.execute("UPDATE project_import_jobs SET phase='verify',cursor=0 WHERE id=?",(key,))
            return self.output(db,self.lookup(db,project))

    def discard(self, project, key):
        with self.projects.db(True) as db:
            job=self.current(db,project,key)
            self.remove(db,job)
        return {'discarded':True}

    def next(self, project, key, phase, cursor):
        integer(cursor,0,MAX_FILES)
        with self.projects.db() as db:
            job=self.current(db,project,key)
            if (job['phase'],job['cursor'])!=(phase,cursor) or phase not in ('inspect','verify'):
                return self.output(db,job)
            selection=json.loads(job['selection'])
            self.history.project_goal(db,selection)
            rows=db.execute("""SELECT ordinal,file,raw FROM project_import_items WHERE job=? AND ordinal>=?
                               ORDER BY ordinal LIMIT ?""",(key,cursor,CHUNK)).fetchall()
        scanned=self.inspect_chunk(selection,json.loads(job['goal']),[row['file'] for row in rows])
        if phase=='verify' and any(row['raw']!=encoded(record) for row,record in zip(rows,scanned)):
            raise Conflict('Archive evidence changed since inspection. Discard the review and inspect again.')
        end=cursor+len(rows)
        if phase=='verify' and end==job['total']:
            self.check_storage(selection,key)
        with self.projects.db(True) as db:
            current=self.current(db,project,key)
            if (current['phase'],current['cursor'])!=(phase,cursor):
                return self.output(db,current)
            project_record,goal=self.history.project_goal(db,selection)
            if phase=='inspect':
                db.executemany('UPDATE project_import_items SET raw=? WHERE job=? AND ordinal=?',
                               ((encoded(record),key,row['ordinal']) for row,record in zip(rows,scanned)))
                if end==job['total']:
                    self.review(db,key,project,goal)
                    db.execute("UPDATE project_import_jobs SET phase='review' WHERE id=?",(key,))
            elif end==job['total']:
                self.commit(db,key,selection['archive'],project_record,goal)
            db.execute('UPDATE project_import_jobs SET cursor=? WHERE id=?',(end,key))
            return self.output(db,self.lookup(db,project))

    def inspect_chunk(self, selection, goal, files):
        folder=self.history.archives[selection['archive']][1]
        try:
            directory=directory_fd(folder)
        except OSError:
            raise Conflict('Archive storage is unavailable. Reconnect it and retry.') from None
        try:
            before=[location_stamp(directory,name) for name in files]
            provenance=receipt_stamps(folder)
            found=self.history.scan(dict(selection,files=files),goal)
            if provenance!=receipt_stamps(folder) or before!=[location_stamp(directory,name) for name in files]:
                raise Conflict('An archive file changed during inspection. Retry this batch.')
            for row,stamp in zip(found,before):
                row['archive_stamp']=[stamp,provenance]
            return found
        finally:
            os.close(directory)

    def check_storage(self, selection, key):
        """Catch ordinary edits to earlier batches before the final transaction."""
        folder=self.history.archives[selection['archive']][1]
        try:
            directory=directory_fd(folder)
        except OSError:
            raise Conflict('Archive storage went offline. Reconnect it and retry.') from None
        try:
            provenance=receipt_stamps(folder)
            with self.projects.db() as db:
                for row in db.execute('SELECT file,raw FROM project_import_items WHERE job=?',(key,)):
                    if json.loads(row['raw'])['archive_stamp']!=[location_stamp(directory,row['file']),provenance]:
                        raise Conflict('An archive file changed during recheck. Inspect the archive again.')
        finally:
            os.close(directory)

    def findings(self, db, key, project, goal):
        records=db.execute('SELECT ordinal,raw,reviewed FROM project_import_items WHERE job=? ORDER BY ordinal',(key,))
        outcomes=self.history.compared(db,(json.loads(r[1]) for r in records),project,goal)
        metadata=db.execute('SELECT ordinal,reviewed FROM project_import_items WHERE job=? ORDER BY ordinal',(key,))
        for row,outcome in zip(metadata,outcomes):
            # Verification-only file identity stays out of the evidence record.
            outcome.pop('archive_stamp')
            yield row['ordinal'],row['reviewed'],outcome

    def review(self, db, key, project, goal):
        db.executemany('UPDATE project_import_items SET reviewed=? WHERE job=? AND ordinal=?',
                       ((encoded(row),key,n) for n,_,row in self.findings(db,key,project,goal['id'])))

    def commit(self, db, key, archive, project, goal):
        # Compare the whole archive against one database snapshot before changing it.
        for _,reviewed,row in self.findings(db,key,project['id'],goal['id']):
            if reviewed!=encoded(row):
                raise Conflict('Exposure attribution changed during review. Inspect the archive again.')
        rows=(json.loads(row[0]) for row in db.execute('SELECT reviewed FROM project_import_items WHERE job=? ORDER BY ordinal',(key,)))
        saved, aliases=self.history.apply(db,project,goal,archive,rows)
        if saved or aliases:
            db.execute('UPDATE projects SET generation=generation+1 WHERE id=?',(project['id'],))
        db.execute("UPDATE project_import_jobs SET phase='saved',receipt=? WHERE id=?",
                   (encoded(dict(saved=saved,aliases=aliases)),key))


def location_stamp(directory, name):
    if name=='native-stack':
        return None  # An explicitly registered stack is excluded from exposure evidence.
    try:
        info=os.stat(name,dir_fd=directory,follow_symlinks=False)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return [info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns]


def receipt_stamps(folder):
    if folder.name!='exposures':
        return None
    directory=directory_fd(folder.parent)
    try:
        return [location_stamp(directory,name) for name in ('session.json','frames.jsonl','SHA256SUMS')]
    finally:
        os.close(directory)

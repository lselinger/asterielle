# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Persistent project intent and finalized Holodeck receipts."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import logging
import re
import sqlite3
from time import time_ns
from uuid import uuid4

from .compositions import Compositions, Conflict, FIELD, encoded
from .personal_targets import text
from . import visit_revisions

LOG = logging.getLogger(__name__)
FILTERS = {'lp', 'ircut'}
SUBS = (10, 20, 30, 60)
MAX_PROJECTS = 200
MAX_MINUTES = 600000
UUID = re.compile(r'[0-9a-f]{32}')

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS projects (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, mode TEXT NOT NULL, reference TEXT,
        version INTEGER NOT NULL, generation INTEGER NOT NULL DEFAULT 0,
        archived INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS project_goals (
        project TEXT NOT NULL, version INTEGER NOT NULL, document TEXT NOT NULL,
        PRIMARY KEY(project, version))""",
    """CREATE TABLE IF NOT EXISTS project_checkpoints (
        project TEXT NOT NULL, version INTEGER NOT NULL, totals TEXT NOT NULL,
        PRIMARY KEY(project,version))""",
    """CREATE TABLE IF NOT EXISTS project_requests (
        key TEXT PRIMARY KEY, digest TEXT NOT NULL, receipt TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS project_batches (
        id TEXT PRIMARY KEY, project TEXT NOT NULL, plan TEXT NOT NULL,
        version INTEGER NOT NULL, generation INTEGER NOT NULL, confirmed INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS project_links (
        plan TEXT NOT NULL, entry TEXT NOT NULL, revision TEXT NOT NULL, batch TEXT NOT NULL,
        document TEXT NOT NULL, PRIMARY KEY(plan, entry, revision))""",
    """CREATE INDEX IF NOT EXISTS project_links_batch ON project_links(batch)""",
    """CREATE TABLE IF NOT EXISTS project_sessions (
        id TEXT PRIMARY KEY, project TEXT NOT NULL, goal TEXT NOT NULL,
        binding TEXT NOT NULL, digest TEXT, credit INTEGER, document TEXT,
        status TEXT NOT NULL DEFAULT 'pending', checked INTEGER NOT NULL DEFAULT 0)""",
    """CREATE INDEX IF NOT EXISTS project_sessions_goal ON project_sessions(project, goal, status)""",
    """CREATE INDEX IF NOT EXISTS project_sessions_recovery ON project_sessions(status, checked)""",
    """CREATE TABLE IF NOT EXISTS project_import_reviews (
        project TEXT PRIMARY KEY, id TEXT NOT NULL UNIQUE, document TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS project_coverage_products (
        project TEXT NOT NULL, goal TEXT NOT NULL, geometry TEXT NOT NULL,
        sample TEXT NOT NULL, evidence TEXT NOT NULL, token TEXT NOT NULL, result TEXT NOT NULL,
        PRIMARY KEY(project,goal,geometry,sample))""",
    """CREATE TABLE IF NOT EXISTS project_coverage_summary (
        project TEXT PRIMARY KEY, token TEXT NOT NULL, document TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS project_import_jobs (
        project TEXT PRIMARY KEY, id TEXT NOT NULL UNIQUE, selection TEXT NOT NULL,
        goal TEXT NOT NULL, phase TEXT NOT NULL, cursor INTEGER NOT NULL,
        total INTEGER NOT NULL, receipt TEXT)""",
    """CREATE TABLE IF NOT EXISTS project_import_items (
        job TEXT NOT NULL, ordinal INTEGER NOT NULL, file TEXT NOT NULL, raw TEXT, reviewed TEXT,
        PRIMARY KEY(job,ordinal))""",
    """CREATE TABLE IF NOT EXISTS project_originals (
        fingerprint TEXT PRIMARY KEY, project TEXT NOT NULL, version INTEGER NOT NULL, goal TEXT NOT NULL,
        attribution TEXT NOT NULL, disputed INTEGER NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS project_originals_goal ON project_originals(project,goal)""",
    """CREATE TABLE IF NOT EXISTS project_original_sources (
        origin_key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS project_exposure_files (
        archive TEXT NOT NULL, file TEXT NOT NULL, file_hash TEXT NOT NULL,
        fingerprint TEXT NOT NULL, evidence_hash TEXT NOT NULL, evidence TEXT NOT NULL,
        PRIMARY KEY(archive,file,file_hash,evidence_hash))""",
    """CREATE INDEX IF NOT EXISTS project_exposure_samples ON project_exposure_files(fingerprint)""",
)


def require(condition, message='Invalid project request.'):
    if not condition:
        raise ValueError(message)


def uuid(value):
    require(isinstance(value, str) and UUID.fullmatch(value))
    return value


def identifier(value):
    require(isinstance(value, str) and visit_revisions.UUID.fullmatch(value))
    return value.lower()


def integer(value, low, high):
    require(type(value) is int and low <= value <= high)
    return value


def exact(value, keys):
    require(type(value) is dict and value.keys() == set(keys.split()))


def digest(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


class Projects:
    def __init__(self, compositions, virtual_root):
        self.compositions = compositions
        self.virtual_root = virtual_root

    @contextmanager
    def db(self, write=False):
        with self.compositions.database(write) as db:
            if write:
                for statement in SCHEMA:
                    db.execute(statement)
            elif db is not None:
                db.execute('BEGIN')
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='projects'").fetchone():
                    db = None
            if db is not None:
                db.row_factory = sqlite3.Row
            yield db

    def project(self, db, key):
        row = db.execute('SELECT * FROM projects WHERE id=?', (key,)).fetchone() if db else None
        require(row is not None, 'Project unavailable in this profile.')
        return dict(row)

    def version(self, db, key, version):
        row = db.execute('SELECT document FROM project_goals WHERE project=? AND version=?', (key, version)).fetchone()
        require(row is not None, 'Project objective version unavailable.')
        return json.loads(row[0])

    def root(self, field):
        require(isinstance(field, str) and FIELD.fullmatch(field))
        record, panel = self.compositions.resolve([field]).get(field, (None, None))
        require(record and panel is None, 'Choose a saved composition revision, including the mosaic root.')
        return record

    def geometry(self, field, expected):
        record = self.root(field)
        require(record['digest'] == expected, 'The pinned composition cannot be verified.')
        return record

    def previous(self, db, project):
        return self.version(db, project['id'], project['version'])

    def assert_version(self, project, value, evidence=False):
        if (project['version'] != integer(value.get('version'), 1, 2**53-1) or evidence and
                project['generation'] != integer(value.get('generation'), 0, 2**53-1)):
            raise Conflict('The project or its progress changed. Refresh and review your selections.')

    def goals(self, record, rows, old):
        require(type(rows) is list and 1 <= len(rows) <= 200, 'Select at least one panel and filter objective.')
        members = {p['field_id']: p for p in record.get('mosaic', {}).get('panels', [record])}
        existing = {(g['field'], g['filter'], g['seconds']): g['id'] for g in old}
        chosen = set()
        goals = []
        for row in rows:
            exact(row, 'field filter seconds minutes')
            field, band = row['field'], row['filter']
            seconds = integer(row['seconds'], min(SUBS), max(SUBS))
            minutes = integer(row['minutes'], 1, MAX_MINUTES)
            require(isinstance(field,str) and field in members and isinstance(band,str)
                    and band in FILTERS and seconds in SUBS)
            require((field, band) not in chosen, 'Choose one exposure recipe per field and filter.')
            chosen.add((field, band))
            member = members[field]
            centre = member['centre']
            goals.append(dict(id=existing.get((field, band, seconds)) or uuid4().hex,
                              field=field, filter=band, seconds=seconds, requested=minutes*60,
                              centre=[field, centre['ra_hours'], centre['dec_degrees'], record['frame']],
                              panel=member.get('number')))
        return sorted(goals, key=lambda g: (g['panel'] or 0, g['filter']))

    def create_or_edit(self, db, action, value, record):
        editing = action != 'create'
        exact(value, ('project version ' if editing else 'mode reference ') +
              ('field name goals' if action in ('create','adopt') else
               'name goals' if action == 'edit' else 'archived'))
        if editing:
            project = self.project(db, uuid(value['project']))
            self.assert_version(project, value)
            old = self.previous(db, project)
            key, version = project['id'], project['version']+1
            checkpoints = self.totals(db,key)
            db.execute('INSERT INTO project_checkpoints VALUES (?,?,?)',
                       (key,project['version'],encoded(checkpoints)))
            if action == 'archive':
                require(type(value['archived']) is bool)
                db.execute('UPDATE projects SET archived=?, version=? WHERE id=?', (value['archived'], version, key))
                db.execute('INSERT INTO project_goals VALUES (?,?,?)', (key, version, encoded(dict(old,
                           changed_at=datetime.now(timezone.utc).isoformat(), reason='archive' if value['archived'] else 'restore',
                           evidence_generation=project['generation']))))
                return dict(id=key, version=version)
            require(not project['archived'], 'Restore this project before editing.')
            if action == 'adopt':
                require(record['composition_id'] == old['composition'] and record['field_id'] != old['root'],
                        'Choose a different saved revision of this composition.')
                existing = []
            else:
                record = self.geometry(old['root'], old['digest'])
                # An unchanged recipe can be restored within the same immutable field.
                member_ids = {p['field_id'] for p in record.get('mosaic', {}).get('panels', [record])}
                existing = [g for row in db.execute('SELECT document FROM project_goals WHERE project=? ORDER BY version', (key,))
                            for g in json.loads(row[0])['goals'] if g['field'] in member_ids]
        else:
            mode, reference = value['mode'], value['reference']
            require(mode in ('physical', 'simulator') and (reference is None or
                    isinstance(reference,str) and re.fullmatch(r'[a-f0-9]{64}', reference)))
            require(db.execute('SELECT count(*) FROM projects').fetchone()[0] < MAX_PROJECTS, 'Project limit reached.')
            key, version, existing = uuid4().hex, 1, []
        name = text(value['name'])
        goals = self.goals(record, value['goals'], existing)
        document = dict(root=record['field_id'], revision=record['revision_id'], digest=record['digest'],
                        composition=record['composition_id'], number=record['revision'],
                        name=record['name'], goals=goals, changed_at=datetime.now(timezone.utc).isoformat(),
                        reason=action, evidence_generation=project['generation'] if editing else 0)
        if editing:
            db.execute('UPDATE projects SET name=?, version=? WHERE id=?', (name, version, key))
        else:
            db.execute('INSERT INTO projects(id,name,mode,reference,version) VALUES (?,?,?,?,?)',
                       (key, name, mode, reference, version))
        db.execute('INSERT INTO project_goals VALUES (?,?,?)', (key, version, encoded(document)))
        return dict(id=key, version=version)

    def totals(self, db, key):
        return {row[0]: row[1] for row in db.execute(
            """SELECT goal, sum(credit) FROM project_sessions WHERE project=? AND status='final' GROUP BY goal""", (key,))}

    def summary(self, db, project, document):
        totals = self.totals(db, project['id'])
        goals = [dict(g, simulated=totals.get(g['id'], 0),
                      remaining=max(0,g['requested']-totals.get(g['id'],0)),
                      surplus=max(0,totals.get(g['id'],0)-g['requested'])) for g in document['goals']]
        from .project_history import history_summary
        historical = history_summary(db,project['id']) if project['mode']=='physical' else {}
        return dict(**project, **{k:v for k,v in document.items() if k not in ('name','goals')},
                    composition_name=document['name'], goals=goals, historical_exposures=historical)

    def detail(self, key, offset=0, version=None):
        with self.db() as db:
            project = self.project(db, uuid(key))
            version = version or project['version']
            document = self.version(db,key,version)
            self.geometry(document['root'], document['digest'])
            result = self.summary(db, project, document)
            checkpoint = db.execute('SELECT totals FROM project_checkpoints WHERE project=? AND version=?',(key,version)).fetchone()
            closing = json.loads(checkpoint[0]) if checkpoint else None
            for goal in result['goals']:
                goal['at_close'] = closing.get(goal['id'],0) if closing is not None else None
            sessions = [dict(id=row['id'], status=row['status'], **json.loads(row['document'] or '{}'))
                        for row in db.execute('SELECT * FROM project_sessions WHERE project=? ORDER BY rowid DESC LIMIT 20 OFFSET ?',
                                              (key, offset))]
            return dict(result, sessions=sessions, viewed_version=version,
                        previous_versions=db.execute('SELECT count(*) FROM project_goals WHERE project=?',(key,)).fetchone()[0]-1)

    def list_in(self, db):
        return [dict(row) for row in db.execute(
            """SELECT p.id,p.name,p.mode,p.archived,
                    json_extract(g.document,'$.name') AS composition_name,
                    json_extract(g.document,'$.number') AS revision,
                    (SELECT MAX(json_extract(document,'$.ended_at')) FROM project_sessions
                      WHERE project=p.id AND status='final') AS last_session
                FROM projects p JOIN project_goals g ON g.project=p.id AND g.version=p.version
                ORDER BY p.archived,p.name COLLATE NOCASE,p.id""")] if db else []

    def list(self):
        with self.db() as db:
            return self.list_in(db)

    def linked_session(self, db, session):
        if not db or not session:
            return None
        row = db.execute("""SELECT p.id,p.name,s.binding FROM project_sessions s
                            JOIN projects p ON p.id=s.project WHERE s.id=?""",(uuid(session),)).fetchone()
        if row:
            binding = json.loads(row['binding'])
            return dict(id=row['id'],name=row['name'],session=session,
                        panel=binding['panel'],filter=binding['filter'],version=binding['version'])

    def mutate(self, action, request_id, value):
        uuid(request_id)
        signature = digest([action, value])
        # Geometry reads use their own snapshot. Composition rows are immutable.
        record = self.root(value.get('field')) if action in ('create','adopt') else None
        split = None
        if action == 'split':
            exact(value, 'plan entry revision visits')
            anchor = visit_revisions.visit_key(value['plan'],value['entry'],value['revision'])
            split = visit_revisions.split_history(self.virtual_root,anchor[0]),anchor
        with self.db(True) as db:
            old = db.execute('SELECT digest,receipt FROM project_requests WHERE key=?', (request_id,)).fetchone()
            if old:
                if old['digest'] != signature:
                    raise Conflict('This request ID already has a different receipt.')
                return json.loads(old['receipt'])
            if action in ('create','edit','adopt','archive'):
                result = self.create_or_edit(db, action, value, record)
            elif action == 'prepare':
                result = self.prepare(db, request_id, value)
            elif action == 'resume':
                result = self.resume(db,value)
            elif action == 'confirm':
                result = self.confirm(db, value)
            elif action == 'split':
                result = self.confirm_split(db, value, split)
            else:
                raise ValueError('Unknown project action.')
            db.execute('INSERT INTO project_requests VALUES (?,?,?)', (request_id, signature, encoded(result)))
            return result

    def prepare(self, db, key, value):
        exact(value, 'project version generation plan rows mode')
        project = self.project(db, uuid(value['project']))
        self.assert_version(project, value, True)
        require(not project['archived'] and project['mode'] == value['mode'],
                'Choose a project for the current observing mode.')
        plan = identifier(value['plan'])
        doc = self.previous(db, project)
        self.geometry(doc['root'], doc['digest'])
        goals = {g['id']:g for g in doc['goals']}
        totals = self.totals(db, project['id'])
        seen, visits = set(), []
        require(type(value['rows']) is list and 1 <= len(value['rows']) <= 100, 'Choose up to 100 visits.')
        db.execute('INSERT INTO project_batches VALUES (?,?,?,?,?,0)',
                   (key, project['id'], plan, project['version'], project['generation']))
        for row in value['rows']:
            exact(row, 'goal minutes excess')
            goal_id = uuid(row['goal'])
            require(goal_id in goals and goal_id not in seen)
            seen.add(goal_id)
            goal = goals[goal_id]
            minutes = integer(row['minutes'],1,720)
            remaining = goal['requested']-totals.get(goal_id,0)
            require(type(row['excess']) is bool and remaining>0 and
                    (minutes*60<=remaining or remaining<60 and minutes==1 and row['excess']),
                    'Review the current remaining time and whole-minute request.')
            entry = str(uuid4())
            visit = dict(id=entry, target_id=goal['field'], duration_minutes=minutes, notes='', assignment=None,
                         capture=dict(filter=goal['filter'], seconds=goal['seconds']))
            binding = dict(goal=goal_id, field=goal['centre'], filter=goal['filter'], seconds=goal['seconds'],
                           digest=doc['digest'], root=doc['root'], visit=visit, panel=goal['panel'])
            db.execute('INSERT INTO project_links VALUES (?,?,?,?,?)', (plan,entry,'',key,encoded(binding)))
            visits.append(visit)
        return dict(batch=key, visits=visits)

    def resume(self, db, value):
        exact(value, 'batch plan version generation mode excess')
        batch = db.execute('SELECT * FROM project_batches WHERE id=? AND plan=? AND confirmed=0',
                           (uuid(value['batch']),identifier(value['plan']))).fetchone()
        require(batch is not None, 'This handoff is no longer pending.')
        project = self.project(db,batch['project'])
        self.assert_version(project,value,True)
        require(not project['archived'] and project['mode']==value['mode'] and type(value['excess']) is bool)
        current = {g['id']:g for g in self.previous(db,project)['goals']}
        totals = self.totals(db,project['id'])
        for row in db.execute('SELECT document FROM project_links WHERE batch=?',(batch['id'],)):
            link = json.loads(row[0])
            goal = current.get(link['goal'])
            left = goal['requested']-totals.get(goal['id'],0) if goal else 0
            seconds = link['visit']['duration_minutes']*60
            require(left>0 and (seconds<=left or left<60 and seconds==60 and value['excess']),
                    'The earlier handoff exceeds current goals. Review a new request.')
        return dict(batch=batch['id'],visits=self.batch_visits(db,batch['id']))

    def confirm(self, db, value):
        exact(value, 'batch plan visits version generation')
        batch = db.execute('SELECT * FROM project_batches WHERE id=? AND plan=?',
                           (uuid(value['batch']), identifier(value['plan']))).fetchone()
        require(batch is not None)
        project = self.project(db, batch['project'])
        rows = self.batch_visits(db, batch['id'])
        require(value['visits'] == rows, 'The saved plan does not match this project handoff.')
        require(not project['archived'], 'This project has been archived.')
        self.assert_version(project, value, True)
        current = {g['id']: g for g in self.previous(db,project)['goals']}
        if not batch['confirmed']:
            bindings = (json.loads(row[0]) for row in db.execute(
                "SELECT document FROM project_links WHERE batch=?", (batch['id'],)))
            require(all(b['goal'] in current for b in bindings),
                    'The original objectives changed. These visits remain ordinary plan visits.')
        # Confirmation can be retried after fresh review. The original goal version stays pinned.
        db.execute('UPDATE project_batches SET confirmed=1 WHERE id=?', (batch['id'],))
        return dict(batch=batch['id'], visits=rows)

    def batch_visits(self, db, batch):
        return [json.loads(row[0])['visit'] for row in db.execute(
            "SELECT document FROM project_links WHERE batch=? AND revision='' AND json_extract(document,'$.split_child') IS NULL ORDER BY rowid", (batch,))]

    def handoff(self, key, plan):
        """Recover unconfirmed writes even if this browser lost its request state."""
        with self.db() as db:
            self.project(db, uuid(key))
            return [dict(batch=r[0], visits=self.batch_visits(db,r[0])) for r in db.execute(
                'SELECT id FROM project_batches WHERE project=? AND plan=? AND confirmed=0 ORDER BY rowid DESC LIMIT 20',
                (key,identifier(plan)))]

    def binding(self, db, key, allow_pending=False):
        row = db.execute("""SELECT b.project,b.version,b.confirmed,l.document,p.mode,p.name
                            FROM project_links l JOIN project_batches b ON b.id=l.batch
                            JOIN projects p ON p.id=b.project
                            WHERE l.plan=? AND l.entry=? AND l.revision=?""",key).fetchone()
        if row and (allow_pending or row['confirmed']):
            return dict(**{k:row[k] for k in ('project','version','confirmed','mode','name')},
                        **json.loads(row['document']))

    def split_binding(self, db, key, parents, allow_pending=False):
        while key in parents:
            key = parents[key]
            found = self.binding(db,key,allow_pending)
            if found:
                return key,found
        return None,None

    def links(self, plan, items):
        identifier(plan)
        require(type(items) is list and len(items)<=100)
        history = visit_revisions.split_history(self.virtual_root,plan.lower())
        parents = visit_revisions.split_parents(history)
        with self.db() as db:
            result = {}
            for item in items:
                exact(item, 'id revision')
                key = visit_revisions.visit_key(plan,item['id'],item['revision'])
                found = self.binding(db,key,True) if db else None
                parent = None
                if not found and db:
                    parent,found = self.split_binding(db,key,parents,True)
                if found:
                    badge = {k:found[k] for k in ('project','name','confirmed','version','filter','seconds','field','goal')}
                    if parent:
                        badge.update(confirmed=False,split_pending=True,split_parent=list(parent[1:]))
                    else:
                        badge['split_pending'] = False
                    result[item['id']] = badge
            return result

    def confirm_split(self, db, value, split):
        history,anchor = split
        parents = visit_revisions.split_parents(history)
        previous,original = self.split_binding(db,anchor,parents)
        require(original, 'The original visit had no confirmed project association.')
        visits = value['visits']
        require(type(visits) is list and 1<=len(visits)<=100)
        submitted = {}
        for visit in visits:
            require(type(visit) is dict, 'Invalid split visit.')
            key = visit_revisions.visit_key(anchor[0],visit.get('id'),visit.get('visit_revision') or None)
            require(key not in submitted and visit_matches(visit,original),
                    'The saved visits no longer match the project field and settings.')
            submitted[key] = visit

        def leaf_minutes(branch):
            work = [(branch,history[branch][1])]
            leaves = {}
            while work:
                key,minutes = work.pop()
                if key not in history:
                    leaves[key] = minutes
                    continue
                child,total,first = history[key]
                require(total==minutes, 'A later split changed the original duration. Review a new project handoff.')
                work.extend([((key[0],key[1],child),first),((key[0],child,''),total-first)])
            return leaves

        # A previously reviewed branch can leave only one sibling pending.
        # Check each selected visit against the current leaves of the proved tree.
        matched = leaf_minutes(previous)
        require(anchor in submitted and submitted.keys()<=matched.keys(),
                'The saved visits no longer match the split tree. Reload and review its current visits.')
        batch = db.execute('SELECT batch FROM project_links WHERE plan=? AND entry=? AND revision=?', previous).fetchone()[0]
        binding = {k:original[k] for k in ('goal','field','filter','seconds','digest','root','panel')}
        for key,visit in submitted.items():
            require(visit.get('duration_minutes')==matched[key], 'The saved visit duration no longer matches the split receipt.')
            if self.binding(db,key,True):
                saved = self.binding(db,key)
                require(saved and saved['goal']==original['goal'] and saved['project']==original['project'],
                        'This visit has another binding.')
            else:
                db.execute('INSERT INTO project_links VALUES (?,?,?,?,?)',(*key,batch,encoded(dict(binding,visit=visit,split_child=True))))
        return dict(linked=True)

    def pin_session(self, key, link, target):
        with self.db() as db:
            found = self.binding(db,key) if db else None
        if found is None or found['mode'] != 'simulator':
            return
        if any(found[k]!=link[k] for k in ('field','filter','seconds')):
            return
        record = self.geometry(found['root'], found['digest'])
        require(target['id'] in {p['field_id'] for p in record.get('mosaic',{}).get('panels',[record])},
                'The acquisition is outside the pinned composition.')
        with self.db(True) as db:
            db.execute('INSERT INTO project_sessions(id,project,goal,binding) VALUES (?,?,?,?)',
                       (uuid(link['session']),found['project'],found['goal'],encoded(dict(found,link=link))))

    def index(self, session):
        """Index only a pinned server-side simulated session, by exact ID."""
        with self.db() as db:
            row = db.execute('SELECT * FROM project_sessions WHERE id=?',(uuid(session),)).fetchone() if db else None
        if row is None:
            return
        root = self.virtual_root/'recorded-sky'
        from .recorded_sky import open_registered
        try:
            with open_registered(root/session/'session.json') as stream:
                body = stream.read(65537)
            require(len(body)<=65536)
            signature = hashlib.sha256(body).hexdigest()
            qualification = root/'qualification-sessions.json'
            try:
                with open_registered(qualification) as stream:
                    entries = json.loads(stream.read(65537))
                require(type(entries) is list)
            except FileNotFoundError:
                entries = []
            report, binding = json.loads(body), json.loads(row['binding'])
            link, stats = binding['link'], report['stats']
            require(session not in entries and report['id']==session and report['source']=='synthetic_fixture'
                    and report.get('plan_visit')==link and report['outcome'] in ('completed','stopped','incomplete'))
            require([report['dataset'][k] for k in ('id','ra_hours','dec_degrees','frame')]==link['field'])
            accepted, rejected = (integer(stats[k],0,10**7) for k in ('accepted','rejected'))
            captured = integer(stats.get('captured',accepted+rejected),accepted+rejected,10**7)
            seconds = accepted*binding['seconds']
            require(type(stats['integration_seconds']) in (int,float) and stats['integration_seconds']==seconds)
            ended = datetime.fromisoformat(report['ended_at'])
            require(ended.tzinfo is not None)
            site = report.get('project_site')
            details = dict(accepted=accepted,rejected=rejected,simulated=seconds,
                           frames=captured,captured=captured*binding['seconds'], outcome=report['outcome'],
                           ended_at=ended.isoformat(), panel=binding['panel'], filter=binding['filter'],
                           version=binding['version'], source='Holodeck',
                           site=site if isinstance(site,str) and len(site)<=80 else None)
            status = 'final'
        except FileNotFoundError:
            if row['status']=='pending':
                with self.db(True) as db:
                    db.execute("UPDATE project_sessions SET checked=? WHERE id=? AND status='pending'",(time_ns(),session))
                return
            signature, details, seconds, status = None, {}, None, 'review'
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            signature, details, seconds, status = None, {}, None, 'review'
        with self.db(True) as db:
            current = db.execute('SELECT digest,status FROM project_sessions WHERE id=?',(session,)).fetchone()
            if current is None or current['status']=='review':
                return
            if current['status']=='final':
                if current['digest']==signature and status=='final':
                    db.execute('UPDATE project_sessions SET checked=? WHERE id=?',(time_ns(),session))
                    return
                # Keep the original indexed digest and details for audit.
                db.execute("UPDATE project_sessions SET credit=NULL,status='review',checked=? WHERE id=?",
                           (time_ns(),session))
                db.execute('UPDATE projects SET generation=generation+1 WHERE id=?',(row['project'],))
                return
            db.execute('UPDATE project_sessions SET digest=?,credit=?,document=?,status=?,checked=? WHERE id=?',
                       (signature,seconds,encoded(details),status,time_ns(),session))
            db.execute('UPDATE projects SET generation=generation+1 WHERE id=?',(row['project'],))

    def recover(self, project):
        with self.db() as db:
            key = uuid(project)
            rows = [row for status in ('pending', 'final') for row in (db.execute(
                'SELECT id FROM project_sessions WHERE status=? AND project=? ORDER BY checked,id LIMIT 12',
                (status,key)).fetchall() if db else [])]
        for row in rows:
            self.index(row[0])


def visit_matches(visit, binding):
    return visit.get('target_id')==binding['field'][0] and visit.get('capture')=={
        'filter':binding['filter'],'seconds':binding['seconds']}


def observing_projects(observation):
    from .storage import Paths
    return Projects(Compositions(Paths.read(observation.telescope.directory).data), observation.virtual_root)

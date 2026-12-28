# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Persistent project intent and finalized acquisition receipts."""
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import hashlib
import json
import logging
import re
import sqlite3
from time import monotonic, time_ns
from uuid import uuid4

from .compositions import Compositions, Conflict, FIELD, encoded
from .evidence_revision import EvidenceRevision
from .personal_targets import text
from . import visit_revisions, outlook_review

LOG = logging.getLogger(__name__)
FILTERS = {'lp', 'ircut'}
SUBS = (10, 20, 30, 60)
MAX_PROJECTS = 200
MAX_MINUTES = 600000
UUID = re.compile(r'[0-9a-f]{32}')
NOMINAL_REVIEW_LIMIT = 64
NOMINAL_REVIEW_SECONDS = 8
NOMINAL_CHANGED = ('Nominal project progress changed. Reopen Continue project and review the estimate. '
                   'Any saved visits remain in the plan.')
NOMINAL_INCOMPLETE = ('The relevant project receipts could not all be checked. '
                      'Retry with the receipts available, or review a request without the nominal estimate.')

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
    """CREATE TABLE IF NOT EXISTS project_handoff_reviews (
        batch TEXT PRIMARY KEY, nominal TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS project_outlook_reviews (
        batch TEXT PRIMARY KEY, review TEXT NOT NULL)""",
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
    """CREATE TABLE IF NOT EXISTS physical_exposure_claims (
        raster TEXT PRIMARY KEY, session TEXT NOT NULL, evidence TEXT NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS physical_exposure_claims_session ON physical_exposure_claims(session)""",
    """CREATE TABLE IF NOT EXISTS physical_exposure_times (
        raster TEXT PRIMARY KEY, starts INTEGER NOT NULL, ends INTEGER NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS physical_exposure_times_end ON physical_exposure_times(ends)""",
    """CREATE TABLE IF NOT EXISTS physical_nominal_receipts (
        session TEXT PRIMARY KEY, digest TEXT NOT NULL, active INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS physical_nominal_samples (
        raster TEXT PRIMARY KEY, session TEXT NOT NULL, seconds INTEGER NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS physical_nominal_samples_session ON physical_nominal_samples(session)""",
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
    def __init__(self, compositions, virtual_root, physical_root=None):
        self.compositions = compositions
        self.evidence_revision = EvidenceRevision.for_path(compositions.folder)
        self.physical_root = physical_root
        self.virtual_root = virtual_root

    @contextmanager
    def db(self, write=False):
        publication = self.evidence_revision.changing() if write else nullcontext()
        with publication, self.compositions.database(write) as db:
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

    def nominal_totals(self, db, key):
        if db.execute("""SELECT count(*) FROM sqlite_master WHERE name IN
                         ('physical_nominal_receipts','physical_nominal_samples','physical_exposure_claims')
                      """).fetchone()[0] != 3:
            return {}
        # Verified claims have precedence. The advisory ledger cannot reserve
        # a raster against verified credit or count it in two projects.
        return dict(db.execute("""
            SELECT s.goal, sum(n.seconds) FROM project_sessions s
            JOIN physical_nominal_receipts r ON r.session=s.id AND r.active=1
            JOIN physical_nominal_samples n ON n.session=s.id
            LEFT JOIN physical_exposure_claims c ON c.raster=n.raster
            WHERE s.project=? AND c.raster IS NULL GROUP BY s.goal
        """, (key,)))

    def summary(self, db, project, document):
        totals = self.totals(db, project['id'])
        credit = 'simulated' if project['mode']=='simulator' else 'physical'
        goals = [dict(g, simulated=totals.get(g['id'], 0) if credit=='simulated' else 0,
                      physical=totals.get(g['id'], 0) if credit=='physical' else 0,
                      remaining=max(0,g['requested']-totals.get(g['id'],0)),
                      surplus=max(0,totals.get(g['id'],0)-g['requested'])) for g in document['goals']]
        if credit == 'physical':
            advisory = self.nominal_totals(db, project['id'])
            for goal in goals:
                goal['nominal'] = goal['physical'] + advisory.get(goal['id'], 0)
                goal['nominal_remaining'] = max(0, goal['requested'] - goal['nominal'])
        from .project_history import history_summary
        historical = history_summary(db,project['id']) if project['mode']=='physical' else {}
        return dict(**project, **{k:v for k,v in document.items() if k not in ('name','goals')},
                    composition_name=document['name'], goals=goals, historical_exposures=historical)

    @staticmethod
    def withdrawn_count(db, project):
        # Reindexing retains the old digest when it withdraws finalized credit.
        # A receipt sent directly to review has never contributed to this count.
        return db.execute(
            "SELECT count(*) FROM project_sessions WHERE project=? AND status='review' AND digest IS NOT NULL",
            (project,)).fetchone()[0]

    def physical_evidence(self, projects, sessions):
        """Read the authorization counters and exact credited receipts in one snapshot."""
        with self.db() as db:
            if db is None:
                raise ValueError('Physical project evidence is unavailable.')
            withdrawn = {key:self.withdrawn_count(db, key) for key in projects}
            receipts = {}
            for session in sessions:
                row = db.execute(
                    "SELECT project,goal,credit FROM project_sessions WHERE id=? AND status='final'",
                    (session,)).fetchone()
                if row:
                    receipts[session] = tuple(row)
            return withdrawn, receipts

    def detail(self, key, offset=0, version=None):
        with self.db() as db:
            project = self.project(db, uuid(key))
            version = version or project['version']
            document = self.version(db,key,version)
            self.geometry(document['root'], document['digest'])
            result = self.summary(db, project, document)
            if project['mode']=='physical':
                result['withdrawn_receipts'] = self.withdrawn_count(db, key)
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

    def nominal_handoff(self, db, action, request_id, value):
        """Find the assumptions for a new request or a pending handoff."""
        if action == 'prepare':
            batch_id = request_id
        elif action in ('resume', 'confirm'):
            batch_id = uuid(value['batch'])
        else:
            return None, {}
        batch = db.execute(
            """SELECT b.project,b.confirmed,p.mode FROM project_batches b
            JOIN projects p ON p.id=b.project WHERE b.id=? AND b.plan=?""",
            (batch_id, identifier(value['plan']))).fetchone()
        if batch:
            if batch['confirmed'] or batch['mode'] != 'physical':
                return None, {}
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='project_handoff_reviews'").fetchone():
                record = db.execute('SELECT nominal FROM project_handoff_reviews WHERE batch=?',
                                    (batch_id,)).fetchone()
                if record:
                    return batch['project'], json.loads(record[0])
            raise Conflict('This earlier handoff has no saved nominal review. '
                           'Review a new request. Any saved visits remain in the plan.')
        if action == 'prepare' and 'nominal_review' in value:
            reviewed = value['nominal_review']
            require(type(reviewed) is dict and 0 < len(reviewed) <= 100)
            for goal, seconds in reviewed.items():
                uuid(goal)
                require(type(seconds) is int and seconds >= 0)
            return uuid(value['project']), reviewed
        return None, {}

    @staticmethod
    def nominal_review_sessions(db, project, reviewed):
        # Limit by the reviewed goals, including omissions, independently of
        # the rotating maintenance queue. Pending receipts can change the
        # balance if finalization completed before its index update.
        has_nominal = db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='physical_nominal_receipts'").fetchone()
        active = ('OR EXISTS (SELECT 1 FROM physical_nominal_receipts n WHERE n.session=s.id AND n.active=1)'
                  if has_nominal else '')
        params = ','.join('?' for _ in reviewed)
        return {row[0] for row in db.execute(f"""
            SELECT s.id FROM project_sessions s WHERE s.project=? AND s.goal IN ({params})
            AND (s.status='pending' OR (s.status='final' AND s.credit>0) {active}) LIMIT ?
            """, (project, *reviewed, NOMINAL_REVIEW_LIMIT + 1))}

    def refresh_nominal_handoff(self, action, request_id, value, signature):
        if action not in ('prepare', 'confirm', 'resume'):
            return set()
        with self.db() as db:
            if db is None:
                return set()
            old = db.execute('SELECT digest FROM project_requests WHERE key=?', (request_id,)).fetchone()
            if old and old['digest'] != signature:
                raise Conflict('This request ID already has a different receipt.')
            project, reviewed = self.nominal_handoff(db, action, request_id, value)
            if not reviewed:
                return set()
            sessions = self.nominal_review_sessions(db, project, reviewed)
        if len(sessions) > NOMINAL_REVIEW_LIMIT:
            raise Conflict('Too many relevant receipts to verify the nominal estimate in one request. '
                           'Review the request using the verified balance.')
        deadline = monotonic() + NOMINAL_REVIEW_SECONDS

        def check_budget():
            if monotonic() >= deadline:
                raise Conflict(NOMINAL_INCOMPLETE)

        for session in sorted(sessions):
            check_budget()
            if not self.index(session, backfill=False, check_budget=check_budget):
                raise Conflict(NOMINAL_INCOMPLETE)
        check_budget()
        return sessions

    def check_nominal_handoff(self, db, action, request_id, value, checked):
        project, reviewed = self.nominal_handoff(db, action, request_id, value)
        if not reviewed:
            return
        if not self.nominal_review_sessions(db, project, reviewed) <= checked:
            raise Conflict(NOMINAL_INCOMPLETE)
        record = self.project(db, project)
        require(record['mode'] == 'physical' and not record['archived'])
        goals = {g['id'] for g in self.previous(db, record)['goals']}
        batch_id = request_id if action == 'prepare' else value['batch']
        batch = db.execute('SELECT version FROM project_batches WHERE id=?', (batch_id,)).fetchone()
        if batch and record['version'] != batch['version']:
            raise Conflict(NOMINAL_CHANGED)
        totals = self.totals(db, project)
        nominal = self.nominal_totals(db, project)
        if any(goal not in goals or seconds != totals.get(goal, 0) + nominal.get(goal, 0)
               for goal, seconds in reviewed.items()):
            raise Conflict(NOMINAL_CHANGED)

    def mutate(self, action, request_id, value, *, settings=None):
        uuid(request_id)
        signature = digest([action, value])
        review = None
        if 'outlook' in value:
            require(action in ('prepare', 'resume', 'confirm') and settings is not None)
            review = outlook_review.validate_review(value['outlook'])
            value = {key: item for key, item in value.items() if key != 'outlook'}
        # Geometry reads use their own snapshot. Composition rows are immutable.
        record = self.root(value.get('field')) if action in ('create','adopt') else None
        split = None
        if action == 'split':
            exact(value, 'plan entry revision visits')
            anchor = visit_revisions.visit_key(value['plan'],value['entry'],value['revision'])
            split = visit_revisions.split_history(self.virtual_root,anchor[0]),anchor
        checked = self.refresh_nominal_handoff(action, request_id, value, signature)
        # Settings and survey writes use the same directory lock. Hold it
        # until the project transaction commits, after nominal preflight.
        with (settings.writer() if review is not None else nullcontext()), self.db(True) as db:
            old = db.execute('SELECT digest,receipt FROM project_requests WHERE key=?', (request_id,)).fetchone()
            if old:
                if old['digest'] != signature:
                    raise Conflict('This request ID already has a different receipt.')
            if action in ('prepare', 'confirm', 'resume'):
                self.check_nominal_handoff(db, action, request_id, value, checked)
            if old:
                return json.loads(old['receipt'])
            pending = True
            if action in ('resume', 'confirm'):
                binding = db.execute(
                    'SELECT r.review,b.confirmed FROM project_outlook_reviews r '
                    'JOIN project_batches b ON b.id=r.batch WHERE b.id=? AND b.plan=?',
                    (uuid(value['batch']), identifier(value['plan']))).fetchone()
                if binding is not None:
                    if json.loads(binding['review']) != review:
                        raise outlook_review.OutlookChanged()
                    pending = not binding['confirmed']
            if review is not None and pending:
                outlook_review.check_current(settings, review)
            if action in ('create','edit','adopt','archive'):
                result = self.create_or_edit(db, action, value, record)
            elif action == 'prepare':
                result = self.prepare(db, request_id, value)
                if review is not None:
                    db.execute('INSERT INTO project_outlook_reviews VALUES (?,?)', (result['batch'], encoded(review)))
            elif action == 'bind-programme':
                result = self.bind_programme(db, value)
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

    def prepare(self, db, key, value, *, programme=False):
        fields = 'project version generation plan rows mode'
        exact(value, fields + ' nominal_review' if not programme and 'nominal_review' in value else fields)
        project = self.project(db, uuid(value['project']))
        self.assert_version(project, value, True)
        require(not project['archived'] and project['mode'] == value['mode'],
                'Choose a project for the current observing mode.')
        plan = identifier(value['plan'])
        doc = self.previous(db, project)
        self.geometry(doc['root'], doc['digest'])
        goals = {g['id']:g for g in doc['goals']}
        totals = self.totals(db, project['id'])
        used, visits = {}, []
        require(type(value['rows']) is list and 1 <= len(value['rows']) <= 100, 'Choose up to 100 visits.')
        db.execute('INSERT INTO project_batches VALUES (?,?,?,?,?,0)',
                   (key, project['id'], plan, project['version'], project['generation']))
        if project['mode'] == 'physical':
            db.execute('INSERT INTO project_handoff_reviews VALUES (?,?)',
                       (key, encoded(value.get('nominal_review', {}))))
        for row in value['rows']:
            fields = 'goal minutes excess'
            if programme:
                fields += ' entry wall_budget'
                if 'integration_goal_seconds' in row:
                    fields += ' integration_goal_seconds'
            exact(row, fields)
            goal_id = uuid(row['goal'])
            require(goal_id in goals and (programme or goal_id not in used))
            goal = goals[goal_id]
            minutes = integer(row['minutes'],1,720)
            remaining = goal['requested']-totals.get(goal_id,0)-used.get(goal_id,0)
            wall_budgeted = programme and row['wall_budget']
            if wall_budgeted:
                from .acquisition_budget import integration_capacity, wall_budget
                sub = goal['seconds']
                available = (remaining//sub)*sub
                capacity = min(available, integration_capacity(minutes*60, sub))
                amount = row.get('integration_goal_seconds', capacity)
                require(type(amount) is int and 0<amount<=capacity and amount%sub==0,
                        'The reviewed integration goal does not fit this visit or remaining objective.')
                require(row['wall_budget'] is True and project['mode']=='physical' and
                        amount>0 and minutes*60<=wall_budget(available, sub),
                        'Review the physical objective and its estimated frame cadence.')
            else:
                require('integration_goal_seconds' not in row)
                amount = minutes*60
                require(type(row['excess']) is bool and remaining>0 and
                        (amount<=remaining or not programme and remaining<60 and minutes==1 and row['excess']),
                        'Review the current remaining time and whole-minute request.')
            used[goal_id] = used.get(goal_id,0)+amount
            entry = identifier(row['entry']) if programme else str(uuid4())
            visit = dict(id=entry, target_id=goal['field'], duration_minutes=minutes, notes='', assignment=None,
                         capture=dict(filter=goal['filter'], seconds=goal['seconds']))
            if wall_budgeted:
                visit['wall_budget'] = True
                if 'integration_goal_seconds' in row:
                    visit['integration_goal_seconds'] = amount
            binding = dict(goal=goal_id, field=goal['centre'], filter=goal['filter'], seconds=goal['seconds'],
                           digest=doc['digest'], root=doc['root'], visit=visit, panel=goal['panel'])
            db.execute('INSERT INTO project_links VALUES (?,?,?,?,?)', (plan,entry,'',key,encoded(binding)))
            visits.append(visit)
        return dict(batch=key, visits=visits)

    def bind_programme(self, db, value):
        # The planner saves this reviewed night first. Reuse the existing pinned
        # binding and confirmation rules in one transaction across its projects.
        exact(value, 'plan mode groups')
        plan = identifier(value['plan'])
        require(type(value['groups']) is list and 1 <= len(value['groups']) <= 12)
        projects, entries = set(), set()
        linked = []
        for group in value['groups']:
            exact(group, 'project version generation rows')
            project = uuid(group['project'])
            require(project not in projects, 'Combine visits for each project in a single handoff.')
            projects.add(project)
            require(type(group['rows']) is list and 1 <= len(group['rows']) <= 96)
            rows, expected = [], []
            for row in group['rows']:
                exact(row, 'goal visit')
                visit = row['visit']
                entry = identifier(visit['id'])
                require(entry not in entries and len(entries) < 96, 'Repeated or excessive programme visits.')
                entries.add(entry)
                rows.append(dict(goal=row['goal'], minutes=visit['duration_minutes'], excess=False, entry=entry,
                                 wall_budget=visit.get('wall_budget', False)))
                if 'integration_goal_seconds' in visit:
                    rows[-1]['integration_goal_seconds'] = visit['integration_goal_seconds']
                expected.append(visit)
            revision = {k:group[k] for k in ('version', 'generation')}
            batch = self.prepare(db, uuid4().hex,
                dict(project=project, **revision, plan=plan, mode=value['mode'], rows=rows), programme=True)
            require(batch['visits'] == expected,
                    'The stored programme visits differ from the pinned project fields or capture settings.')
            self.confirm(db, dict(batch=batch['batch'], plan=plan, visits=expected, **revision))
            linked.extend(row['id'] for row in expected)
        return dict(plan=plan, linked=linked)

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
            pending = [dict(batch=r[0], visits=self.batch_visits(db, r[0])) for r in db.execute(
                'SELECT id FROM project_batches WHERE project=? AND plan=? AND confirmed=0 ORDER BY rowid DESC LIMIT 20',
                (key, identifier(plan)))]
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='project_outlook_reviews'").fetchone():
                for batch in pending:
                    if db.execute('SELECT 1 FROM project_outlook_reviews WHERE batch=?', (batch['batch'],)).fetchone():
                        batch['outlook'] = True
            return pending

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

    def pin_session(self, key, link, target, *, physical=False):
        with self.db() as db:
            found = self.binding(db,key) if db else None
        mode = 'physical' if physical else 'simulator'
        if (found is None or found['mode'] != mode
                or any(found[k]!=link[k] for k in ('field','filter','seconds'))):
            require(not physical, 'Physical project visit association could not be verified.')
            return
        record = self.geometry(found['root'], found['digest'])
        require(target['id'] in {p['field_id'] for p in record.get('mosaic',{}).get('panels',[record])},
                'The acquisition is outside the pinned composition.')
        with self.db(True) as db:
            db.execute('INSERT INTO project_sessions(id,project,goal,binding) VALUES (?,?,?,?)',
                       (uuid(link['session']),found['project'],found['goal'],encoded(dict(found,link=link))))

    @staticmethod
    def unclaimed_physical_sessions(db, limit):
        if db is None:
            return []
        has_times = db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='physical_exposure_times'"
        ).fetchone()
        claimed = ("""AND NOT EXISTS (
            SELECT 1 FROM physical_exposure_claims c JOIN physical_exposure_times t USING (raster)
            WHERE c.session=s.id)""" if has_times else "")
        return [row[0] for row in db.execute(f"""
            SELECT s.id FROM project_sessions s
            WHERE s.status='final' AND s.credit>0 AND json_extract(s.binding,'$.mode')='physical'
            {claimed} ORDER BY s.rowid LIMIT ?""", (limit,))]

    def recheck_unclaimed_physical(self):
        # Give pre-upgrade credited receipts priority in pin order. Validation
        # runs outside the ledger transaction, with order rechecked at commit.
        with self.db() as db:
            sessions = self.unclaimed_physical_sessions(db, 12)
        for session in sessions:
            self.index(session, backfill=False)

    @staticmethod
    def claim_physical(db, session, evidence, exposures):
        """Claim the pixels and time of each accepted Camera 0 shutter together."""
        current = {raster:(proof, starts, ends) for raster, proof, starts, ends in db.execute(
            """SELECT c.raster,c.evidence,t.starts,t.ends FROM physical_exposure_claims c
               LEFT JOIN physical_exposure_times t USING (raster) WHERE c.session=?""", (session,)
        )}
        if current:
            if current == {raster:(evidence, *interval) for raster, interval in exposures.items()}:
                return None
            if current != dict.fromkeys(exposures, (evidence, None, None)):
                return 'The authorized exposure claim differs from the retained evidence.'
        elif any(db.execute('SELECT 1 FROM physical_exposure_claims WHERE raster=?', (raster,)).fetchone()
                 for raster in exposures):
            return 'These detector samples already have a physical exposure claim.'

        # The physical ledger serves the single active Observe camera stream
        # for the profile. Bound the search by the maximum supported shutter
        # plus the width of a whole-second start reading.
        max_span = (max(SUBS) + 1) * 1_000_000
        for starts, ends in exposures.values():
            if db.execute("""SELECT 1 FROM physical_exposure_times
                             WHERE ends > ? AND ends < ? AND starts < ? LIMIT 1""",
                          (starts, ends + max_span, ends)).fetchone():
                return 'Possible shutter overlap with another physical exposure claim.'
        if not current:
            db.executemany('INSERT INTO physical_exposure_claims VALUES (?,?,?)',
                           ((raster, session, evidence) for raster in exposures))
        db.executemany('INSERT INTO physical_exposure_times VALUES (?,?,?)',
                       ((raster, *interval) for raster, interval in exposures.items()))
        return None

    def claim_unlinked_physical(self, session, evidence, exposures):
        """MAGIC-only progress shares the profile's physical exposure claims."""
        uuid(session)
        self.recheck_unclaimed_physical()
        with self.db(True) as db:
            if (self.unclaimed_physical_sessions(db, 1)
                    or db.execute('SELECT 1 FROM project_sessions WHERE id=?', (session,)).fetchone()):
                return False
            return self.claim_physical(db, session, evidence, exposures) is None

    @staticmethod
    def index_nominal(db, session, proof):
        existing = db.execute('SELECT digest FROM physical_nominal_receipts WHERE session=?',
                              (session,)).fetchone()
        if existing:
            if proof is None or proof[0] != existing['digest']:
                db.execute('UPDATE physical_nominal_receipts SET active=0 WHERE session=?', (session,))
            return
        if proof is None:
            return
        signature, exposures = proof
        db.execute('INSERT INTO physical_nominal_receipts VALUES (?,?,1)', (session, signature))
        db.executemany('INSERT OR IGNORE INTO physical_nominal_samples VALUES (?,?,?)',
                       ((raster, session, seconds) for raster, seconds in exposures.items()))

    def index(self, session, *, backfill=True, check_budget=None):
        """Index a pinned server-side session in its own evidence domain, by exact ID."""
        with self.db() as db:
            row = db.execute('SELECT * FROM project_sessions WHERE id=?',(uuid(session),)).fetchone() if db else None
        if row is None:
            return
        binding = json.loads(row['binding'])
        link = binding['link']
        physical = binding['mode']=='physical'
        root = self.physical_root if physical else self.virtual_root/'recorded-sky'
        if root is None or row['status']=='review' and not physical:
            return
        nominal = None
        from .recorded_sky import open_registered
        try:
            with open_registered(root/session/'session.json') as stream:
                limit = 262144 if physical else 65536
                body = stream.read(limit + 1)
            require(len(body)<=limit)
            signature = hashlib.sha256(body).hexdigest()
            report = json.loads(body)
            stats = report['stats']
            accepted, rejected = (integer(stats[k],0,10**7) for k in ('accepted','rejected'))
            captured = integer(stats.get('captured',accepted+rejected),accepted+rejected,10**7)
            if physical:
                from .physical_visit import accepted_exposures
                try:
                    seconds, evidence, exposures = accepted_exposures(root/session, report, link, check_budget=check_budget)
                except (OSError, ValueError, TypeError, KeyError, AttributeError):
                    _, evidence, samples = accepted_exposures(root/session, report, link, nominal=True, check_budget=check_budget)
                    if samples:
                        nominal = (digest([signature, evidence]), samples)
                    raise
                signature = digest([signature, evidence])
                nominal = (signature, dict.fromkeys(exposures, link['seconds']))
            else:
                try:
                    with open_registered(root/'qualification-sessions.json') as stream:
                        entries = json.loads(stream.read(65537))
                    require(type(entries) is list)
                except FileNotFoundError:
                    entries = []
                require(session not in entries and report['id']==session and report['source']=='synthetic_fixture'
                        and report.get('plan_visit')==link and report['outcome'] in ('completed','stopped','incomplete'))
                require([report['dataset'][k] for k in ('id','ra_hours','dec_degrees','frame')]==link['field'])
                seconds = accepted*binding['seconds']
                require(type(stats['integration_seconds']) in (int,float) and stats['integration_seconds']==seconds)
            ended = datetime.fromisoformat(report['ended_at'])
            require(ended.tzinfo is not None)
            site = report.get('project_site')
            details = dict(accepted=accepted,rejected=rejected,
                           simulated=0 if physical else seconds, physical=seconds if physical else 0,
                           frames=captured,captured=captured*binding['seconds'], outcome=report['outcome'],
                           ended_at=ended.isoformat(), panel=binding['panel'], filter=binding['filter'],
                           version=binding['version'], source='Live Observatory' if physical else 'Holodeck',
                           site=site if isinstance(site,str) and len(site)<=80 else None)
            status = 'final'
        except FileNotFoundError:
            if row['status']=='pending':
                with self.db(True) as db:
                    advanced = db.execute("UPDATE project_sessions SET checked=? WHERE id=? AND status='pending'",
                                          (time_ns(),session)).rowcount
                return advanced == 1
            signature, details, seconds, status = None, {}, None, 'review'
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            signature, details, seconds, status = None, {}, None, 'review'
        if physical and nominal is not None and backfill:
            # Backfill bounded batches before letting a new claim take precedence.
            self.recheck_unclaimed_physical()
        if check_budget is not None:
            check_budget()
        with self.db(True) as db:
            current = db.execute('SELECT digest,status FROM project_sessions WHERE id=?',(session,)).fetchone()
            if current is None:
                return
            if physical:
                if (nominal is not None and current['status']!='final'
                        and self.unclaimed_physical_sessions(db, 1)):
                    return
                if current['digest'] is not None and (nominal is None or current['digest']!=nominal[0]):
                    nominal = None
                self.index_nominal(db, session, nominal)
            if current['status']=='review':
                db.execute('UPDATE project_sessions SET checked=? WHERE id=?', (time_ns(),session))
                return True
            if current['status']=='final':
                reason = None
                if current['digest']==signature and status=='final':
                    if physical:
                        if not db.execute("""SELECT 1 FROM physical_exposure_claims c
                                             JOIN physical_exposure_times t USING (raster)
                                             WHERE c.session=? LIMIT 1""", (session,)).fetchone():
                            if self.unclaimed_physical_sessions(db, 1) != [session]:
                                return
                        reason = self.claim_physical(db, session, signature, exposures)
                    if reason is None:
                        db.execute('UPDATE project_sessions SET checked=? WHERE id=?',(time_ns(),session))
                        return True
                # Keep the original indexed digest and details for audit.
                db.execute("UPDATE project_sessions SET credit=NULL,status='review',checked=? WHERE id=?",
                           (time_ns(),session))
                if reason:
                    db.execute("UPDATE project_sessions SET document=json_set(document,'$.review_reason',?) WHERE id=?",
                               (reason,session))
                db.execute('UPDATE projects SET generation=generation+1 WHERE id=?',(row['project'],))
                return True
            if physical and status == 'final':
                if self.unclaimed_physical_sessions(db, 1):
                    # Let regular recovery complete the bounded legacy recheck
                    # before adjudicating a new claim against old receipts.
                    return
                reason = self.claim_physical(db, session, signature, exposures)
                if reason:
                    signature, seconds, status = None, None, 'review'
                    details = {'review_reason': reason}
            db.execute('UPDATE project_sessions SET digest=?,credit=?,document=?,status=?,checked=? WHERE id=?',
                       (signature,seconds,encoded(details),status,time_ns(),session))
            db.execute('UPDATE projects SET generation=generation+1 WHERE id=?',(row['project'],))
            return True

    def recover_pending_physical(self, project):
        # Rebuild the derived balance if publication survived but the
        # coordinator did not get to index it. Keep normal reads bounded.
        key = uuid(project)
        if self.physical_root is None:
            return
        with self.db() as db:
            sessions = db.execute(
                'SELECT s.id FROM project_sessions s JOIN projects p ON p.id=s.project '
                "WHERE s.project=? AND p.mode='physical' AND s.status='pending' ORDER BY s.checked,s.id LIMIT 12",
                (key,)).fetchall() if db else ()
        for (session,) in sessions:
            # index() advances the check position for an unfinished receipt.
            # Older missing publications cannot starve later finalized ones.
            self.index(session)

    def recover(self, project):
        with self.db() as db:
            key = uuid(project)
            mode = db.execute('SELECT mode FROM projects WHERE id=?', (key,)).fetchone() if db else None
            rows = [row for status in ('pending', 'final') for row in (db.execute(
                'SELECT id FROM project_sessions WHERE status=? AND project=? ORDER BY checked,id LIMIT 12',
                (status,key)).fetchall() if db else [])]
            if mode is not None and mode[0]=='physical' and db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='physical_nominal_receipts'").fetchone():
                rows += db.execute("""SELECT s.id FROM project_sessions s JOIN physical_nominal_receipts n
                                      ON s.id=n.session AND n.active=1 WHERE s.status='review' AND s.project=?
                                      ORDER BY s.checked,s.id LIMIT 12""", (key,)).fetchall()
        if mode is not None and mode[0] == 'physical':
            self.recheck_unclaimed_physical()
        for row in rows:
            self.index(row[0], backfill=False)


def visit_matches(visit, binding):
    return visit.get('target_id')==binding['field'][0] and visit.get('capture')=={
        'filter':binding['filter'],'seconds':binding['seconds']}


def observing_projects(observation):
    from .storage import Paths
    return Projects(Compositions(Paths.read(observation.telescope.directory).data), observation.virtual_root,
                    observation.recorded_root)

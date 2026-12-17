# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Durable arbitration of linked starts and splits for browser-local plans."""

from contextlib import closing, contextmanager
import os
import re
import sqlite3
import stat
from uuid import uuid4

from .https_certificates import private_directory

UUID = re.compile(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}')


def visit_key(plan, entry, revision=None):
    if (not all(isinstance(key, str) and UUID.fullmatch(key) for key in (plan, entry))
            or revision is not None and (not isinstance(revision, str) or not UUID.fullmatch(revision))):
        raise ValueError('Invalid plan, visit or visit revision.')
    return plan.lower(), entry.lower(), revision.lower() if revision else ''


@contextmanager
def transaction(root, *, write=True):
    folder = private_directory(root)
    try:
        name = 'visit-revisions.sqlite3'
        flags = os.O_CREAT | os.O_RDWR if write else os.O_RDONLY
        fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=folder)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise OSError('Unsafe visit revision storage.')
            mode = 'rw' if write else 'ro'
            with closing(sqlite3.connect(f'file:/proc/self/fd/{folder}/{name}?mode={mode}', uri=True, timeout=3)) as db, db:
                if not write:
                    yield db
                    return
                db.execute('BEGIN IMMEDIATE')
                db.execute('''CREATE TABLE IF NOT EXISTS visit_events (
                    plan TEXT NOT NULL, entry TEXT NOT NULL, revision TEXT NOT NULL,
                    next_revision TEXT, total INTEGER, first INTEGER,
                    PRIMARY KEY(plan, entry, revision))''')
                yield db
        finally:
            os.close(fd)
    finally:
        os.close(folder)


def current_revision(db, plan, entry):
    row = db.execute('''SELECT next_revision FROM visit_events
                        WHERE plan=? AND entry=? AND next_revision IS NOT NULL
                        ORDER BY rowid DESC LIMIT 1''', (plan, entry)).fetchone()
    return row[0] if row else ''


def admit_start(root, key):
    with transaction(root) as db:
        if current_revision(db, *key[:2]) != key[2]:
            raise RuntimeError('This visit revision changed. Use the updated plan in Mission Control.')
        # An admitted start permanently marks its revision as started. The
        # session still needs its usual evidence to earn exposure credit.
        db.execute('INSERT OR IGNORE INTO visit_events (plan, entry, revision) VALUES (?, ?, ?)', key)


def commit_split(root, key, total, first, legacy_started):
    if not (type(total) is int and type(first) is int and 1 <= first < total <= 720):
        raise ValueError('Both visits must retain at least one whole minute.')
    with transaction(root) as db:
        event = db.execute('''SELECT next_revision, total, first FROM visit_events
                              WHERE plan=? AND entry=? AND revision=?''', key).fetchone()
        if event:
            revision, saved_total, saved_first = event
            if revision is None:
                raise RuntimeError('This visit has already started. Add another visit instead.')
            if (total, first) != (saved_total, saved_first):
                raise RuntimeError(f'A split already committed at {saved_first} of {saved_total} minutes. '
                                   'Confirm those values to recover the committed split.')
        else:
            if current_revision(db, *key[:2]) != key[2]:
                raise RuntimeError('This visit revision changed. Use the updated plan in Mission Control.')
            if legacy_started():
                raise RuntimeError('This visit has already started. Add another visit instead.')
            revision = str(uuid4())
            db.execute('INSERT INTO visit_events VALUES (?, ?, ?, ?, ?, ?)', (*key, revision, total, first))
        # The new visit ID also serves as the revision of the retained visit.
        return dict(revision=revision, first=first, total=total)


def split_receipt(root, key):
    """Recover the exact committed split without holding a project transaction."""
    with transaction(root) as db:
        return db.execute("""SELECT next_revision,total,first FROM visit_events
                             WHERE plan=? AND entry=? AND revision=? AND next_revision IS NOT NULL""", key).fetchone()


def split_origin(root, plan, entry, revision):
    with transaction(root) as db:
        row = db.execute("""SELECT revision FROM visit_events
                           WHERE plan=? AND entry=? AND next_revision=?""", (plan,entry,revision)).fetchone()
        return row[0] if row else None


def split_history(root, plan):
    """Read committed splits before opening a project transaction."""
    if not (root/'visit-revisions.sqlite3').exists():
        return {}
    with transaction(root,write=False) as db:
        return {(plan,entry,revision):(child,total,first) for entry,revision,child,total,first in
                db.execute("""SELECT entry,revision,next_revision,total,first FROM visit_events
                              WHERE plan=? AND next_revision IS NOT NULL""",(plan,))}


def split_parents(history):
    return {key:parent for parent,(child,_,_) in history.items()
            for key in ((parent[0],parent[1],child),(parent[0],child,''))}

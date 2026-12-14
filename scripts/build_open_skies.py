# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the split offline catalogues from the pinned Convergence input and Route A."""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / 'data/sources'


def sha256(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def check(db):
    db.execute("INSERT INTO search_index(search_index) VALUES('integrity-check')")
    if db.execute('PRAGMA integrity_check').fetchone() != ('ok',):
        raise ValueError('Catalogue SQLite integrity check failed')


def build(directory, baseline=None):
    directory.mkdir(parents=True, exist_ok=True)
    inventory = json.loads((SOURCES / 'open-skies.json').read_text())
    records = json.loads((SOURCES / 'open-skies-records.json').read_text())
    if any('previous_centre' in row for row in records):
        raise ValueError('Historical compatibility coordinates belong in the local profile')
    ids = {row['record']['id'] for row in records}
    if len(ids) != len(records) or len(ids) != inventory['counts']['open_skies']:
        raise ValueError('Unexpected number of selected identities')
    path = directory / 'open-skies.sqlite'
    if path.exists():
        raise FileExistsError(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE objects(id TEXT PRIMARY KEY,type TEXT NOT NULL,sort_order INTEGER NOT NULL,
                                 search_text TEXT NOT NULL,record TEXT NOT NULL);
            CREATE TABLE identifiers(object_id TEXT NOT NULL,identifier TEXT NOT NULL,normalized TEXT NOT NULL);
            CREATE TABLE provenance(name TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE INDEX object_types ON objects(type);
            CREATE INDEX object_order ON objects(sort_order,id);
            CREATE INDEX identifier_lookup ON identifiers(normalized,object_id);
            CREATE VIRTUAL TABLE search_index USING fts5(text,tokenize='trigram',detail='none');
        """)
        db.executemany('INSERT INTO provenance VALUES(?,?)', (
            ('licence', 'ODbL-1.0 https://opendatacommons.org/licenses/odbl/1-0/'),
            ('credit', 'CDS/SIMBAD, Strasbourg; Wenger et al. 2000, A&AS 143, 9, doi:10.1051/aas:2000332'),
            ('inventory', json.dumps(inventory, sort_keys=True)),
        ))
        for row in records:
            record = row['record']
            key = record['id']
            terms = row['search']
            search_text = ' '.join(sorted({normalized for _, normalized in terms}))
            cursor = db.execute('INSERT INTO objects VALUES(?,?,?,?,?)', (
                key, record['type'], row['sort_order'], search_text,
                json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(',', ':')),
            ))
            db.execute('INSERT INTO search_index(rowid,text) VALUES(?,?)', (cursor.lastrowid, search_text))
            db.executemany('INSERT INTO identifiers VALUES(?,?,?)', ((key, *term) for term in terms))
        check(db)

    if baseline is None:
        return
    if sha256(baseline) != inventory['baseline_sha256']:
        raise ValueError('Unexpected Convergence database SHA-256')
    base_path = directory / 'library.sqlite'
    if base_path.exists():
        raise FileExistsError(base_path)
    with closing(sqlite3.connect(baseline.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)) as origin:
        with closing(sqlite3.connect(base_path)) as db:
            origin.backup(db)
            db.execute('PRAGMA secure_delete=ON')
            with db:
                for key in sorted(ids):
                    rowid, = db.execute('SELECT rowid FROM objects WHERE id=?', (key,)).fetchone()
                    db.execute('DELETE FROM search_index WHERE rowid=?', (rowid,))
                    db.execute('DELETE FROM identifiers WHERE object_id=?', (key,))
                    db.execute('DELETE FROM identity_nodes WHERE id=?', (key,))
                    db.execute('DELETE FROM objects WHERE rowid=?', (rowid,))
                db.execute("INSERT INTO search_index(search_index) VALUES('optimize')")
                check(db)
            db.execute('VACUUM')
            if db.execute('SELECT count(*) FROM objects').fetchone()[0] != inventory['counts']['base']:
                raise ValueError('Unexpected base catalogue count')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='New output directory or one containing neither database')
    parser.add_argument('--baseline', type=Path, help='Also rebuild the split BY-SA database from this pinned original')
    options = parser.parse_args()
    build(options.output, options.baseline)

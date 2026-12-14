"""Reproduce the reviewed integration from Atlas II.1 ZIPs in a development checkout."""
import argparse
from collections import Counter
from hashlib import file_digest
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
ARCHIVES = {
    'catalogue': '1fd1f0f05db0b95d3246b7df2ebccc1c7e11fa53df07e6730da1a9c9289e7da2',
    'reference': 'e9b869387e30a6f829882ed4121f1793252de77761af9e81aac601f07e31d4a2',
    'fields': '426d14d36d7284a7934aed064593ced06b95ca3c58536e80adffe6de1c96a825',
}
SHARPLESS = 'https://articles.adsabs.harvard.edu/pdf/1959ApJS....4..257S'
QUESTION = 'https://apod.nasa.gov/rjn/apod/ap211013.html'
M102 = 'https://science.nasa.gov/mission/hubble/science/explore-the-night-sky/hubble-messier-catalog/messier-102/'
M101 = 'https://heasarc.gsfc.nasa.gov/W3Browse/catalog/messier.html'


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2) + '\n')


def digest(path):
    with path.open('rb') as file:
        return file_digest(file, 'sha256').hexdigest()


def add_sources(db, manifest, cautions):
    from asterielle.catalogue import normalize_identifier

    def revise(id, *, aliases=(), note, source, **fields):
        old = db.execute('select rowid,record from objects where id=?', (id,)).fetchone()
        if old:
            rowid, raw = old
            record = json.loads(raw)
        else:
            record = dict(id=id, frame='J2000', planning_available=True, dimensions=None,
                          aliases=[], identifiers=[], related_objects=[], provenance=[])
        record.update(fields, identity_note=note)
        record['aliases'] = list(dict.fromkeys([*record['aliases'], *aliases]))
        record['provenance'].append(dict(dataset=source[0], source_id=source[1], url=source[2],
                                        version=source[3], licence='Individual facts only'))
        terms = list(dict.fromkeys([id, record['name'], *record['aliases'], *record['identifiers']]))
        tokens = [(id, t, normalize_identifier(t)) for t in terms]
        text = ' '.join(row[2] for row in tokens)
        raw = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        if old:
            db.execute('update objects set search_text=?,record=? where id=?', (text, raw, id))
            db.execute('delete from identifiers where object_id=?', (id,))
            db.execute('delete from search_index where rowid=?', (rowid,))
        else:
            rowid = db.execute('insert into objects values(?,?,?,?,?)',
                                (id, record['type'], 100, text, raw)).lastrowid
            manifest['target_ids'].append(id)
            db.execute('insert into identity_nodes values(?,?,?)', (id, text, raw))
        db.execute('insert into search_index(rowid,text) values(?,?)', (rowid, text))
        db.executemany('insert into identifiers values(?,?,?)', tokens)

    # Direct transcription of individual printed Table 1 measurements. Reduction
    # reproduced by the qualification test using Astropy FK4 B1900 to FK5 J2000.
    revise('WD:Q932017', name='Sadr Region · Sh2-108', identifiers=['Sh2-108'],
           aliases=['Sadr Region', 'Gamma Cygni Nebula', 'IC 1318', 'Butterfly Nebula'],
           ra_hours=20.376521863763806, dec_degrees=40.25429743931859,
           type='emission_nebula', position_role='catalogue_region_centre',
           note='Sharpless’s extended emission reference. The existing IC 1318 entry identifies the Gamma Cygni stellar field separately.',
           source=('Sharpless Table 1 and note, FK4 B1900 → FK5 J2000', '108', SHARPLESS+'#page=4', '1959'))
    revise('OSS:QUESTION-MARK', name='Cosmic Question Mark · Cepheus framing',
           identifiers=['Sh2-170 + Sh2-171 field'], aliases=['Cosmic Question Mark', 'Question Mark Nebula'],
           ra_hours=0.0519223424334628, dec_degrees=65.890538966838,
           type='emission_nebula', position_role='curated_framing_centre',
           note='Great-circle midpoint of the two printed Sharpless fields. Broad photographic framing; does not change either region’s coordinates.',
           source=('Sharpless Table 1, spherical midpoint and FK5 J2000 reduction', '170, 171', SHARPLESS+'#page=5', '1959'))
    record = json.loads(db.execute("select record from objects where id='OSS:QUESTION-MARK'").fetchone()[0])
    record['provenance'].append(dict(dataset='Astronomy Picture of the Day framing identification',
        source_id='Cosmic Question Mark', url=QUESTION, version='2021', licence='Individual facts only'))
    raw = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    for table in ('objects','identity_nodes'):
        db.execute(f"update {table} set record=? where id='OSS:QUESTION-MARK'", (raw,))
    for id, name, source in [('NGC5866', 'Spindle Galaxy', M102), ('NGC5457', 'Pinwheel Galaxy', M101)]:
        revise(id, aliases=['M102', 'Messier 102'],
               note=f'{name}. One documented interpretation of the disputed historical Messier 102 entry. Select the intended galaxy.',
               source=('Historical attribution', id, source, 'reviewed'))
    manifest['catalogue_counts']['Sh2'] += 1
    for token, values in list(cautions.items()):
        remaining = [v for v in values if 'Messier 102' in v]
        if remaining:
            cautions[token] = remaining
        else:
            del cautions[token]


def build(archives, root):
    import sys
    sys.path.insert(0, str(root))
    for family, expected in ARCHIVES.items():
        path = archives / f'celestial-atlas-ii-{family}.zip'
        if digest(path) != expected:
            raise ValueError(f'Atlas input checksum mismatch for {family}')
    with TemporaryDirectory(dir=root.parent) as staging:
        stage = Path(staging)
        for family in ARCHIVES:
            with ZipFile(archives / f'celestial-atlas-ii-{family}.zip') as archive:
                archive.extractall(stage)  # exact pinned archives above
        manifest = read(stage/'data/library-manifest.json')
        cautions = read(stage/'data/discovery-cautions.json')
        rights = read(stage/'data/sources/atlas.json')
        path = stage/'data/library.sqlite'
        with sqlite3.connect(path) as db:
            db.execute('pragma secure_delete=ON')
            holding = db.execute("""select rowid,id from objects where id like 'ATLAS:%'
                and exists(select 1 from json_each(record,'$.provenance[0].coordinate_references')
                where value='Q53998137') order by id""").fetchall()
            if len(holding) != 1177:
                raise ValueError('Unexpected Atlas II Lynds holdings')
            for rowid, key in holding:
                db.execute('delete from objects where rowid=?',(rowid,))
                db.execute('delete from identifiers where object_id=?',(key,))
                db.execute('delete from search_index where rowid=?',(rowid,))
            held_ids = {key for _, key in holding}
            manifest['target_ids'] = [key for key in manifest['target_ids'] if key not in held_ids]
            manifest['catalogue_counts']['LDN'] -= len(holding)
            add_sources(db, manifest, cautions)
            manifest['target_ids'].sort()
            manifest['identity_inventory']['withheld_positions'] = ['OSS:M102']
            manifest['identity_inventory']['nodes'] = db.execute('select count(*) from identity_nodes').fetchone()[0]
            counts = Counter(dict(db.execute('select type,count(*) from objects group by type')))
            manifest['total'] = counts.total()
            manifest['build_sqlite_version'] = sqlite3.sqlite_version
            for kind in manifest['types']:
                kind['count'] = counts[kind['id']]
            db.execute("insert into search_index(search_index) values('optimize')")
            db.execute("insert into search_index(search_index) values('integrity-check')")
        db.execute('vacuum')
        if db.execute('pragma integrity_check').fetchone() != ('ok',):
            raise ValueError('Invalid integrated catalogue')
        db.close()
        manifest['sources']['atlas']['edition'] = 'Atlas III.1'
        rights['edition'] = 'Atlas III.1'
        rights['changes'] = ('Preserve all published coordinates and identifiers. Integrate the reviewed Atlas II subset, '
                             'omit 1177 concentrated Lynds positions, add two reviewed field centres and historical '
                             'Messier 102 alternatives. See docs/catalogue.md.')
        rights['withheld'] = {'Q53998137': {'count': 1177, 'reason': 'Bulk lineage to the Lynds catalogue without an established compatible grant'},
                              'OSS:M102': {'count': 1, 'reason': 'Historical identity disputed. Two actionable interpretations remain indexed.'}}
        rights['changed_ids'] = sorted((set(rights['changed_ids']) - held_ids) | {
            'WD:Q932017','OSS:QUESTION-MARK','NGC5866','NGC5457'})
        rights['output_sha256'] = digest(path)
        rights['reviewed_archives'] = ARCHIVES
        (stage/'data/library-manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, separators=(',', ':'))+'\n')
        write(stage/'data/discovery-cautions.json', cautions)
        write(stage/'data/sources/atlas.json', rights)
        pictures = read(stage/'web/target-image-references.json')
        pictures['images'] += read(stage/'offline/collection.json')['images']
        if len({p['target_id'] for p in pictures['images']}) != 145:
            raise ValueError('Unexpected primary image count')
        write(stage/'web/target-image-references.json', pictures)
        for photo in pictures['images'] + pictures['alternates']:
            for record in (photo, photo.get('detail')):
                if record is None:
                    continue
                path = record['path'].lstrip('/')
                file = stage/'web'/path
                if not file.is_file():
                    file = stage/'offline'/path
                if digest(file) != record['sha256']:
                    raise ValueError(f'Invalid photograph {path}')
                with sqlite3.connect(stage/'data/library.sqlite') as conn:
                    if not conn.execute('select 1 from objects where id=?',(photo['target_id'],)).fetchone():
                        raise ValueError(f'Image subject withheld {path}')
                shutil.copyfile(file, root/'web'/path)
        for path in ('data/library.sqlite','data/library-manifest.json','data/discovery-cautions.json',
                     'data/sources/atlas.json','web/target-image-references.json'):
            shutil.copyfile(stage/path, root/path)
        credits = (stage/'CATALOGUE-CREDITS.md').read_text().replace('Atlas II.1','Atlas III.1')
        credits = credits.replace('promoting six regions, adding 1,513 independent targets and rebuilding indexes',
                                  'promoting eight regions, adding 336 independent targets and rebuilding indexes')
        (root/'CATALOGUE-CREDITS.md').write_text(credits)
        print(f"{manifest['total']} actionable targets, 145 photo subjects, database {rights['output_sha256']}")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('atlas_archives', type=Path)
    args = parser.parse_args()
    build(args.atlas_archives.resolve(), ROOT)

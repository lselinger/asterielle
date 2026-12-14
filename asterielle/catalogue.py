# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only offline target library. No telescope or network code."""
from contextlib import closing
import json
from functools import lru_cache
import math
import re
import sqlite3
import unicodedata
from pathlib import Path

DATABASE = Path(__file__).resolve().parent.parent / "data/library.sqlite"
MANIFEST = DATABASE.with_name("library-manifest.json")
OPEN_SKIES = DATABASE.with_name("open-skies.sqlite")
PREVIOUS_CENTRE_PREFIX = "previous:"
NORMALIZATION_VERSION = 3
MOVING_NAMES = frozenset(("mercury", "venus", "mars", "jupiter", "saturn", "uranus", "neptune", "pluto", "moon", "sun"))
TAXONOMY = {
    "emission_nebula": "Emission nebulae", "reflection_nebula": "Reflection nebulae",
    "planetary_nebula": "Planetary nebulae", "dark_nebula": "Dark nebulae",
    "supernova_remnant": "Supernova remnants", "open_cluster": "Open clusters",
    "globular_cluster": "Globular clusters", "galaxy": "Galaxies",
    "galaxy_cluster": "Galaxy clusters", "galaxy_group": "Galaxy groups / pairs",
    "cluster_nebula": "Clusters with nebulosity", "stellar_association": "Stellar associations",
    "nebula": "Nebulae (unspecified)", "star": "Stars", "double_star": "Double stars",
    "asterism": "Asterisms", "unknown": "Unknown / unclassified",
}


def normalize_identifier(value, *, namespace=None):
    """Normalize identifiers; source-qualified C/S shorthands require explicit context.

    The default C convention remains Caldwell for compatibility. Never infer a
    source namespace from object location or apply Cederblad/Sharpless globally.
    """
    if namespace not in (None, "caldwell", "cederblad", "sh2"):
        raise ValueError("Unknown identifier namespace")
    text = unicodedata.normalize("NFKD", value).casefold()
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.replace("−", "-").strip()
    # Bare catalogue name + number differs from explicit edition "Sharpless 2-129".
    sharpless = re.fullmatch(r"sharpless[\s-]+(\d+)([a-z]?)",text)
    if sharpless:return f"sh2{int(sharpless[1])}{sharpless[2]}"
    # Parse coordinate-form Lynds designations before removing punctuation.
    # Decimal spelling is normalized lexically, without rounding measurements.
    lynds = re.fullmatch(
        r"(lbn|ldn)\s*(?:g\s*)?(\d+(?:\.\d+)?)\s*([+-])\s*(\d+(?:\.\d+)?)([a-z]?)",
        text,
    )
    if lynds:
        def decimal_token(value):
            integer, _, fraction = value.partition(".")
            fraction = fraction.rstrip("0")
            return (integer.lstrip("0") or "0") + ("." + fraction if fraction else "")
        sign_token = "p" if lynds[3] == "+" else "m"
        return (f"{lynds[1]}g{decimal_token(lynds[2])}"
                f"{sign_token}{decimal_token(lynds[4])}{lynds[5]}")
    if text.startswith(("lbn", "ldn")) and ("." in text or "+" in text):
        # Incomplete coordinate forms must never become integer sequence IDs.
        return "lyndsraw" + text.encode("utf-8").hex()
    compact = re.sub(r"[^a-z0-9]", "", text)
    if namespace == "cederblad" and re.fullmatch(r"c\d+[a-z]?", compact):
        compact = "ced" + compact[1:]
    elif namespace == "sh2" and re.fullmatch(r"s\d+[a-z]?", compact):
        compact = "sh2" + compact[1:]
    prefixes = (
        (r"(?:sharpless2|sh2)(\d+)([a-z]?)", "sh2"),
        (r"(?:ngc)(\d+)([a-z]?)", "ngc"), (r"ic(\d+)([a-z]?)", "ic"),
        (r"(?:messier|m)(\d+)([a-z]?)", "m"),
        (r"(?:caldwell|c)(\d+)([a-z]?)", "c"),
        (r"(?:cederblad|ced)(\d+)([a-z]?)", "ced"),
        (r"(?:barnard|b)(\d+)([a-z]?)", "b"),
        (r"(?:collinder|col|cr|cl)(\d+)([a-z]?)", "cr"),
        (r"(?:melotte|mel)(\d+)([a-z]?)", "mel"),
        (r"lbn(\d+)([a-z]?)", "lbn"), (r"ldn(\d+)([a-z]?)", "ldn"),
        (r"(?:abellpn|pngabell)(\d+)([a-z]?)", "abellpn"),
        (r"(?:abellgc|aco)(\d+)([a-z]?)", "abellgc"),
    )
    for pattern, prefix in prefixes:
        match = re.fullmatch(pattern, compact)
        if match:
            return f"{prefix}{int(match[1])}{match[2]}"
    # Bare Abell stays ambiguous: never infer PN versus galaxy cluster from a number.
    match = re.fullmatch(r"abell(\d+)([a-z]?)", compact)
    return f"abell{int(match[1])}{match[2]}" if match else compact


@lru_cache(maxsize=4)
def _read_text(path, modified, inode, size):
    return path.read_text()


def installed_text(path):
    stat = path.stat()
    return _read_text(path, stat.st_mtime_ns, stat.st_ino, stat.st_size)


def manifest():
    # Callers extend the decoded result with their private target IDs.
    return json.loads(installed_text(MANIFEST))


def actionable(record):
    ra, dec = record.get('ra_hours'), record.get('dec_degrees')
    return (record.get('planning_available', True) and record.get('frame') == 'J2000'
            and record.get('identification_status') != 'uncertain'
            and record.get('coordinate_quality') not in ('uncertain', 'conflicting')
            and type(ra) in (float, int) and type(dec) in (float, int)
            and math.isfinite(ra) and math.isfinite(dec)
            and 0 <= ra < 24 and -90 <= dec <= 90)


def identifiers(record):
    return {normalize_identifier(term) for term in (
        record['id'], record['name'], *record['identifiers'], *record['aliases'])}


def cautions(normalized, path=DATABASE):
    file = Path(path).with_name('discovery-cautions.json')
    if file.is_file():
        return json.loads(installed_text(file)).get(normalized, [])
    return []


def complete_designation(key):
    return bool(re.fullmatch(
        r'(?:ngc|ic|sh2|b|ldn|lbn|m|ced|vdb|rcw|gum|ou|cr|mel|s|c|hip|hd|hyg|abell|abellpn|abellgc)\d+[a-z]?', key
    ) or key.startswith(('lyndsraw', 'atlasq', 'oss', 'custom', 'wdq'))
                or re.fullmatch(r'(?:lbn|ldn)g[0-9.]+[mp][0-9.]+[a-z]?', key))


def has_exact(db, key, schemas=('main',)):
    return any(db.execute(f'SELECT 1 FROM {schema}.identifiers WHERE normalized=? LIMIT 1', (key,)).fetchone()
               for schema in schemas)


def exact_search(key, path=DATABASE):
    if not key:
        return False
    if complete_designation(key) or cautions(key, path):
        return True
    with closing(open_catalogues(path)) as db:
        return has_exact(db, key, catalogue_schemas(path))


def decode_record(raw, hyg=None):
    record = json.loads(raw)
    if record['id'].startswith('HYG:'):
        source = hyg or manifest()['sources']['hyg']
        record['provenance'] = [dict(dataset='HYG', source_id=record['id'][4:],
                                    version=source['version'], revision=source['revision'],
                                    licence=source['licence'], url=source['url'])]
    return record


def connect(path=DATABASE):
    return sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro&immutable=1", uri=True)


def catalogue_schemas(path=DATABASE):
    # Only the installed library requests the combined view.
    return ('main', 'sky') if Path(path).resolve() == DATABASE.resolve() else ('main',)


def open_catalogues(path=DATABASE):
    db = connect(path)
    if 'sky' in catalogue_schemas(path):
        try:
            db.execute('ATTACH DATABASE ? AS sky', (OPEN_SKIES.resolve().as_uri() + '?mode=ro&immutable=1',))
        except Exception:
            db.close()
            raise
    return db


def validate_lookup_ids(ids):
    if not isinstance(ids, list) or len(ids) > 100 or any(not isinstance(i, str) or len(i) > 100 for i in ids):
        raise ValueError("At most 100 canonical IDs are accepted")


def lookup(ids, path=DATABASE):
    validate_lookup_ids(ids)
    if not ids:
        return []
    places = ','.join('?' for _ in ids)
    schemas = catalogue_schemas(path)
    hyg = manifest()['sources']['hyg'] if any(key.startswith('HYG:') for key in ids) else None
    found = {}
    with closing(open_catalogues(path)) as db:
        for schema in schemas:
            rows = db.execute(f'SELECT id,record FROM {schema}.objects WHERE id IN ({places})', ids)
            found.update((key, decode_record(record, hyg)) for key, record in rows)
    return [found[i] for i in ids if i in found and actionable(found[i])]


def search(query="", types=(), page=0, page_size=20, ids=None, path=DATABASE, *, exact=False, exclude=()):
    if type(page_size) is not int or not 1 <= page_size <= 50 or any(t not in TAXONOMY for t in types):
        raise ValueError("Invalid type filter or page size")
    # Bound the query cost by rows skipped, regardless of client page size.
    if not isinstance(query, str) or len(query) > 100 or type(page) is not int or not 0 <= page * page_size <= 500_000:
        raise ValueError("Invalid search query or page")
    if ids is not None and (len(ids) > 15000 or any(not isinstance(i, str) or len(i) > 100 for i in ids)):
        raise ValueError("Invalid favourite ID filter")
    normalized = normalize_identifier(query)
    if normalized in MOVING_NAMES or query.strip() and not normalized:
        return {"targets": [], "total": 0, "page": page, "page_size": page_size}
    where, args = [], []
    if types:
        where.append(f"o.type IN ({','.join('?' for _ in types)})")
        args.extend(types)
    if ids is not None:
        if not ids:
            return {"targets": [], "total": 0, "page": page, "page_size": page_size}
        # Bound parameters, including IDs. No arbitrary SQL or catalogue filenames.
        where.append(f"o.id IN ({','.join('?' for _ in ids)})")
        args.extend(ids)
    if exclude:
        where.append(f"o.id NOT IN ({','.join('?' for _ in exclude)})")
        args.extend(exclude)
    schemas = catalogue_schemas(path)
    with closing(open_catalogues(path)) as db:
        exact_match = normalized and (exact or complete_designation(normalized) or
                                      has_exact(db, normalized, schemas) or cautions(normalized, path))
        clauses, parameters = [], []
        for schema in schemas:
            conditions, terms = where.copy(), args.copy()
            if exact_match:
                conditions.append(f'o.id IN (SELECT object_id FROM {schema}.identifiers WHERE normalized=?)')
                terms.append(normalized)
            elif normalized and len(normalized) >= 3:
                conditions.append(f'o.rowid IN (SELECT rowid FROM {schema}.search_index WHERE text LIKE ?)')
                terms.append(f'%{normalized}%')
            elif normalized:
                conditions.append('o.search_text LIKE ?')
                terms.append(f'%{normalized}%')
            clause = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
            clauses.append(f' FROM {schema}.objects o' + clause)
            parameters.extend(terms)
        # Apply the same stable order before pagination, across both catalogues.
        total = sum(row[0] for row in db.execute(' UNION ALL '.join('SELECT count(*)' + c for c in clauses), parameters))
        records = db.execute(' UNION ALL '.join('SELECT o.record,o.sort_order,o.id' + c for c in clauses) +
                             ' ORDER BY sort_order,id LIMIT ? OFFSET ?',
                             [*parameters, page_size, page * page_size]).fetchall()
        hyg = manifest()['sources'].get('hyg') if any('"HYG:' in row[0] for row in records) else None
        targets = [decode_record(r[0], hyg) for r in records]
        return dict(targets=[target for target in targets if actionable(target)], total=total,
                    page=page, page_size=page_size)



INVERSE={'same_object':'same_object','contains':'part_of','part_of':'contains','overlaps':'overlaps','associated_with':'associated_with'}


def discover(query,limit=8,path=DATABASE,*,searcher=None):
    """One-hop identity browsing. Related positions are never alias replacements."""
    if type(query) is not str or not 1<=len(query.strip())<=100 or type(limit) is not int or not 1<=limit<=12:raise ValueError('Bounded discovery query required')
    normalized=normalize_identifier(query)
    if normalized in MOVING_NAMES:
        return dict(schema_version=1,query=query,normalized=normalized,matches=[],resolution='unreviewed',
                    message='Solar-system targets need a time-dependent position. Online ephemerides are unavailable.',
                    physical_control=False)
    if not normalized:return dict(schema_version=1,query=query,normalized='',matches=[],resolution='unreviewed',message='No indexed designation or common name in this query.',physical_control=False)
    found = searcher(query, page_size=limit) if searcher else search(query, page_size=limit, path=path)
    direct = {target['id']: target for target in found['targets']}
    with closing(connect(path)) as db:
        def get(key):
            return next(iter(lookup([key], path=path)), None)
        def kind(t):
            if normalized in [normalize_identifier(v) for v in [t['id'],*t['identifiers']]]:return 'designation'
            if normalized in [normalize_identifier(v) for v in [t['name'],*t['aliases']]]:return 'common_name'
            return 'partial'
        ordered=sorted(direct.values(),key=lambda t:({'designation':0,'common_name':1,'partial':2}[kind(t)],t['id']))[:limit]
        matches={t['id']:dict(target=t,match_kind=kind(t),planning_available=t.get('planning_available',True),relationships=[]) for t in ordered}
        has_relationships = db.execute("SELECT 1 FROM sqlite_master WHERE name='relationships'").fetchone()
        for t in ordered:
            if not has_relationships:
                continue
            for source,target,relation,encoded in db.execute('SELECT source_id,target_id,relation,evidence FROM relationships WHERE source_id=? OR target_id=? ORDER BY source_id,target_id',(t['id'],t['id'])):
                other=target if source==t['id'] else source;relative=relation if source==t['id'] else INVERSE[relation];record=get(other)
                if not record or not actionable(record): continue
                edge=dict(id=other,name=record['name'],relation=relative,evidence=json.loads(encoded))
                matches[t['id']]['relationships'].append(edge)
                if other not in matches and len(matches)<24:matches[other]=dict(target=record,match_kind='related',via=dict(id=t['id'],name=t['name'],relation=relative,evidence=edge['evidence']),planning_available=record.get('planning_available',True),relationships=[dict(id=t['id'],name=t['name'],relation=INVERSE[relative],evidence=edge['evidence'])])
        unresolved = cautions(normalized, path)
        ambiguous = found['total']>1 or bool(unresolved and ordered)
        return dict(schema_version=1,query=query,normalized=normalized,matches=list(matches.values()),
            resolution='ambiguous' if ambiguous else 'direct' if ordered else 'unreviewed',
            message='Multiple identities match; choose explicitly and review type and position.' if ambiguous else 'Related objects retain their own identities and planning coordinates.' if ordered else 'No indexed match; this query has no reviewed mapping in this library.',
            other_interpretations=unresolved, direct_total=found['total'], physical_control=False)

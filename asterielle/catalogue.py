# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only offline target library. No telescope or network code."""
from contextlib import closing
import json
import re
import sqlite3
import unicodedata
from pathlib import Path

DATABASE = Path(__file__).resolve().parent.parent / "data/library.sqlite"
MANIFEST = DATABASE.with_name("library-manifest.json")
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


def manifest():
    return json.loads(MANIFEST.read_text())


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


def lookup(ids, path=DATABASE):
    if not isinstance(ids, list) or len(ids) > 100 or any(not isinstance(i, str) or len(i) > 100 for i in ids):
        raise ValueError("At most 100 canonical IDs are accepted")
    if not ids:
        return []
    with closing(connect(path)) as db:
        rows = db.execute(f"SELECT id,record FROM objects WHERE id IN ({','.join('?' for _ in ids)})", ids)
        hyg = manifest()['sources'].get('hyg') if any(key.startswith('HYG:') for key in ids) else None
        found = {key: decode_record(record, hyg) for key, record in rows}
    return [found[i] for i in ids if i in found]


def search(query="", types=(), page=0, page_size=20, ids=None, path=DATABASE):
    if not isinstance(query, str) or len(query) > 100 or type(page) is not int or not 0 <= page <= 10000:
        raise ValueError("Invalid search query or page")
    if type(page_size) is not int or not 1 <= page_size <= 50 or any(t not in TAXONOMY for t in types):
        raise ValueError("Invalid type filter or page size")
    if ids is not None and (len(ids) > 15000 or any(not isinstance(i, str) or len(i) > 100 for i in ids)):
        raise ValueError("Invalid favourite ID filter")
    normalized = normalize_identifier(query)
    if normalized in MOVING_NAMES and ids is None:
        return {"targets": [], "total": 0, "page": page, "page_size": page_size}
    where, args = [], []
    if len(normalized) >= 3:
        where.append('o.rowid IN (SELECT rowid FROM search_index WHERE text LIKE ?)')
        args.append(f"%{normalized}%")
    elif normalized:
        where.append("o.search_text LIKE ?")
        args.append(f"%{normalized}%")
    if types:
        where.append(f"o.type IN ({','.join('?' for _ in types)})")
        args.extend(types)
    if ids is not None:
        if not ids:
            return {"targets": [], "total": 0, "page": page, "page_size": page_size}
        # Bound parameters, including IDs. No arbitrary SQL or catalogue filenames.
        where.append(f"o.id IN ({','.join('?' for _ in ids)})")
        args.extend(ids)
    clause = " WHERE " + " AND ".join(where) if where else ""
    with closing(connect(path)) as db:
        total = db.execute("SELECT count(*) FROM objects o" + clause, args).fetchone()[0]
        rank = ('CASE WHEN EXISTS (SELECT 1 FROM identifiers i WHERE i.object_id=o.id AND i.normalized=?)'
                ' THEN 0 ELSE 1 END, ' if normalized else '')
        params = [*args, *([normalized] if normalized else []), page_size, page * page_size]
        records = db.execute("SELECT o.record FROM objects o" + clause +
                             " ORDER BY " + rank + "o.sort_order,o.id LIMIT ? OFFSET ?", params).fetchall()
        hyg = manifest()['sources'].get('hyg') if any('"HYG:' in row[0] for row in records) else None
        return {"targets": [decode_record(r[0], hyg) for r in records], "total": total,
                "page": page, "page_size": page_size}



INVERSE={'same_object':'same_object','contains':'part_of','part_of':'contains','overlaps':'overlaps','associated_with':'associated_with'}


def discover(query,limit=8,path=DATABASE):
    """One-hop identity browsing. Related positions are never alias replacements."""
    if type(query) is not str or not 1<=len(query.strip())<=100 or type(limit) is not int or not 1<=limit<=12:raise ValueError('Bounded discovery query required')
    normalized=normalize_identifier(query)
    if normalized in MOVING_NAMES:
        return dict(schema_version=1,query=query,normalized=normalized,matches=[],resolution='unreviewed',
                    message='Solar-system targets need a time-dependent position. Online ephemerides are unavailable.',
                    physical_control=False)
    if not normalized:return dict(schema_version=1,query=query,normalized='',matches=[],resolution='unreviewed',message='No indexed designation or common name in this query.',physical_control=False)
    direct={t['id']:t for t in search(query,page_size=limit,path=path)['targets']}
    with closing(connect(path)) as db:
        for raw, in db.execute('SELECT record FROM identity_nodes WHERE search_text LIKE ? ORDER BY id LIMIT ?',('%'+normalized+'%',limit)):
            t=json.loads(raw);direct[t['id']]=t
        def get(key):
            row=db.execute('SELECT record FROM objects WHERE id=?',(key,)).fetchone() or db.execute('SELECT record FROM identity_nodes WHERE id=?',(key,)).fetchone()
            return decode_record(row[0]) if row else None
        def kind(t):
            if normalized in [normalize_identifier(v) for v in [t['id'],*t['identifiers']]]:return 'designation'
            if normalized in [normalize_identifier(v) for v in [t['name'],*t['aliases']]]:return 'common_name'
            return 'partial'
        ordered=sorted(direct.values(),key=lambda t:({'designation':0,'common_name':1,'partial':2}[kind(t)],t['id']))[:limit]
        exact_direct=[t for t in ordered if kind(t) in ('designation','common_name')]
        if exact_direct:ordered=exact_direct
        matches={t['id']:dict(target=t,match_kind=kind(t),planning_available=t.get('planning_available',True),relationships=[]) for t in ordered}
        for t in ordered:
            for source,target,relation,encoded in db.execute('SELECT source_id,target_id,relation,evidence FROM relationships WHERE source_id=? OR target_id=? ORDER BY source_id,target_id',(t['id'],t['id'])):
                other=target if source==t['id'] else source;relative=relation if source==t['id'] else INVERSE[relation];record=get(other)
                edge=dict(id=other,name=record['name'],relation=relative,evidence=json.loads(encoded))
                matches[t['id']]['relationships'].append(edge)
                if other not in matches and len(matches)<24:matches[other]=dict(target=record,match_kind='related',via=dict(id=t['id'],name=t['name'],relation=relative,evidence=edge['evidence']),planning_available=record.get('planning_available',True),relationships=[dict(id=t['id'],name=t['name'],relation=INVERSE[relative],evidence=edge['evidence'])])
        exact=[m for m in matches.values() if m['match_kind'] in ('designation','common_name')]
        ambiguous=len(exact)>1 or len(ordered)>1 and not exact
        return dict(schema_version=1,query=query,normalized=normalized,matches=list(matches.values()),
            resolution='ambiguous' if ambiguous else 'direct' if ordered else 'unreviewed',
            message='Multiple identities match; choose explicitly and review type and position.' if ambiguous else 'Related objects retain their own identities and planning coordinates.' if ordered else 'No indexed match; this query has no reviewed mapping in this library.',
            physical_control=False)

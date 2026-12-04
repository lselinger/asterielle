# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in bounded Wikidata CC0 lookup. No images, telescope calls or automatic retries."""
from datetime import datetime, timezone
import hashlib
import json
import re
import threading
import time
import urllib.parse
import urllib.request
import uuid

from .personal_targets import coordinates, text

SOURCE = 'https://www.wikidata.org'
MAX_BYTES = 1_000_000


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('Online lookup redirect refused')


def fetch_json(url):
    request = urllib.request.Request(url, headers={'User-Agent': 'Asterielle/1.0 (optional astronomical object lookup)', 'Accept': 'application/json'})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=8) as response:
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES: raise ValueError('Online result exceeds the size limit')
    return json.loads(raw)


# Wikidata class IDs from the Astronomy ontology. A generic astronomical-object
# ancestor alone does not establish that fixed coordinates are appropriate.
FIXED_CLASSES = {'Q523', 'Q318', 'Q42372', 'Q152093', 'Q2488', 'Q204107', 'Q1931185',
                 'Q13632', 'Q204194', 'Q11282', 'Q11387', 'Q1457376'}
MOVING_CLASSES = {'Q634', 'Q3504248', 'Q2537', 'Q1022867', 'Q3559', 'Q3863'}
SUN = 'Q525'
ITEM_ID = re.compile(r'Q[1-9][0-9]{0,14}')


def statements(entity, prop):
    return [c for c in entity.get('claims', {}).get(prop, [])
            if c.get('rank') != 'deprecated' and 'datavalue' in c.get('mainsnak', {})]


def values(entity, prop):
    return [c['mainsnak']['datavalue']['value'] for c in statements(entity, prop)]


def class_ids(entity, prop):
    return {v['id'] for v in values(entity, prop) if isinstance(v, dict)
            and isinstance(v.get('id'), str) and ITEM_ID.fullmatch(v['id'])}


def entity_target(entity, query_id):
    if entity.get('id') != query_id: raise ValueError('Online identity did not match the selected result')
    epochs = values(entity, 'P6259')
    if len(epochs) != 1 or epochs[0].get('id') != 'Q1264450':
        raise ValueError('No single explicit J2000 epoch. Use manual entry only with independently verified J2000 coordinates.')
    def degree(prop):
        entries = statements(entity, prop)
        if len(entries) != 1: raise ValueError('Missing or conflicting coordinates; no position will be guessed')
        v = entries[0]['mainsnak']['datavalue']['value']
        if v.get('unit') != 'http://www.wikidata.org/entity/Q28390': raise ValueError('Coordinate units are not explicitly degrees')
        for qualifier in entries[0].get('qualifiers', {}).get('P6259', []):
            if qualifier.get('datavalue', {}).get('value', {}).get('id') != 'Q1264450': raise ValueError('Conflicting coordinate epoch')
        return float(v['amount'])
    ra, dec = degree('P6257') / 15, degree('P6258'); coordinates(ra, dec, 'J2000')
    label = text(entity.get('labels', {}).get('en', {}).get('value', query_id))
    identifiers = list(dict.fromkeys(text(v) for v in values(entity, 'P528') if isinstance(v, str)))[:100] or [query_id]
    aliases = list(dict.fromkeys(text(v['value']) for v in entity.get('aliases', {}).get('en', [])))[:100]
    revision = entity.get('lastrevid')
    if type(revision) is not int or revision < 1: raise ValueError('Online source revision unavailable')
    evidence = {p: statements(entity, p) for p in ('P6257', 'P6258', 'P6259', 'P31')}
    digest = hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest()
    kinds = {'Q13632': 'planetary_nebula', 'Q204107': 'galaxy_cluster', 'Q204194': 'dark_nebula', 'Q11282': 'emission_nebula'}
    types = {kinds[v['id']] for v in values(entity, 'P31') if isinstance(v, dict) and v.get('id') in kinds}
    return dict(id='WD:' + query_id, name=label, identifiers=identifiers, aliases=aliases, type=next(iter(types)) if len(types) == 1 else 'unknown',
                frame='J2000', ra_hours=ra, dec_degrees=dec, dimensions=None,
                provenance=[dict(dataset='Wikidata', source_id=query_id, version=str(revision), licence='CC0-1.0',
                    url=SOURCE + '/wiki/' + query_id, revision_url=SOURCE + '/w/index.php?title=' + query_id + '&oldid=' + str(revision),
                    retrieved_at=datetime.now(timezone.utc).isoformat(), coordinate_evidence=evidence, coordinate_sha256=digest)],
                identity_note='Community-maintained source position, explicitly J2000. Not independently measured or qualified for hardware pointing.')


class TargetLookup:
    def __init__(self, transport=fetch_json, clock=time.monotonic):
        self.transport = transport; self.clock = clock; self.lock = threading.Lock()
        self.next_request = 0; self.reviews = {}

    def _api(self, **params):
        url = SOURCE + '/w/api.php?' + urllib.parse.urlencode(dict(params, format='json', maxlag=5))
        data = self.transport(url)
        if 'error' in data:
            raise RuntimeError('Wikidata is temporarily unavailable; manual entry remains offline')
        return data

    def _classify(self, entities):
        classes = {key: class_ids(entity, 'P31') for key, entity in entities.items()}
        parents = {}
        for _ in range(2):
            # Batch unresolved classes; avoid broad queries or an unbounded ontology crawl.
            unknown = set().union(*(ids for ids in classes.values()
                                    if not ids & (FIXED_CLASSES | MOVING_CLASSES)))
            unknown -= parents.keys()
            if not unknown or len(unknown) > 32:
                break
            batch = self._api(action='wbgetentities', ids='|'.join(sorted(unknown)), props='claims')
            for key in unknown:
                parents[key] = class_ids(batch.get('entities', {}).get(key, {}), 'P279')
            for ids in classes.values():
                ids.update(set().union(*(parents.get(key, set()) for key in ids)))
        return {key: 'moving' if key == SUN or ids & MOVING_CLASSES else 'fixed' if ids & FIXED_CLASSES else None
                for key, ids in classes.items()}

    def action(self, value):
        if value.get('consent') is not True: raise ValueError('Explicit online lookup consent required')
        if not self.lock.acquire(blocking=False): raise RuntimeError('Another online lookup is in progress')
        try:
            now = self.clock()
            self.reviews = {key: item for key, item in self.reviews.items() if item[0] > now}
            if now < self.next_request: raise RuntimeError('Please wait one second between online requests')
            self.next_request = now + 1
            if set(value) == {'action', 'query', 'consent'} and value['action'] == 'search_online':
                query = text(value['query'])
                designation = re.fullmatch(r'(M|NGC|IC)\s*(\d+[a-z]?)', query, re.IGNORECASE)
                if designation:
                    query = f'{designation[1].upper()} {designation[2]}'
                data = self._api(action='wbsearchentities', search=query, language='en',
                                 uselang='en', type='item', limit=12)
                rows = {row['id']: row for row in data.get('search', [])[:12]
                        if ITEM_ID.fullmatch(row.get('id', ''))}
                matches = []
                if rows:
                    batch = self._api(action='wbgetentities', ids='|'.join(rows),
                                      props='claims|info|labels', languages='en')
                    entities = {key: entity for key, entity in batch.get('entities', {}).items()
                                if key in rows and entity.get('id') == key}
                    for key, kind in self._classify(entities).items():
                        if kind is None:
                            continue
                        note = 'Moving target. A time-dependent position is required.'
                        if kind == 'fixed':
                            try:
                                entity_target(entities[key], key)
                            except ValueError:
                                note = 'Wikidata has no usable, unambiguous J2000 position for this result.'
                            else:
                                note = None
                        row = rows[key]
                        matches.append(dict(id=key, name=text(row.get('label', key)),
                                            description=str(row.get('description', ''))[:300],
                                            reviewable=note is None, note=note))
                    matches = matches[:5]
                return dict(matches=matches, source='Wikidata · CC0 structured data', online=True)
            if set(value) == {'action', 'id', 'consent'} and value['action'] == 'review_online':
                key = value['id']
                if not isinstance(key, str) or not ITEM_ID.fullmatch(key): raise ValueError('Select a Wikidata identity')
                data = self.transport(SOURCE + '/wiki/Special:EntityData/' + key + '.json')
                entity = data.get('entities', {}).get(key, {})
                kind = self._classify({key: entity})[key]
                if kind == 'moving':
                    raise ValueError('Moving targets require a time-dependent position and cannot be saved as fixed targets.')
                if kind != 'fixed':
                    raise ValueError('Wikidata classification did not establish a supported astronomical target.')
                target = entity_target(entity, key)
                token = uuid.uuid4().hex
                if len(self.reviews) >= 50: self.reviews.pop(next(iter(self.reviews)))
                self.reviews[token] = (now + 900, target)
                return dict(target=target, review_id=token, expires_seconds=900)
            raise ValueError('Choose an explicit online search or identity review')
        except (KeyError, TypeError, AttributeError, OverflowError) as error:
            raise ValueError('Online result is incomplete or malformed; no target was saved') from error
        finally:
            self.lock.release()

    def reviewed(self, key):
        with self.lock:
            if not isinstance(key, str) or key not in self.reviews or self.reviews[key][0] <= self.clock():
                raise ValueError('Online review expired; review the identity again before saving')
            return self.reviews[key][1]

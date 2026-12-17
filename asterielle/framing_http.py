# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Authenticated framing routes. This module has no equipment or network clients."""
import json
import sqlite3
from urllib.parse import parse_qs

from .compositions import Conflict, FIELD, OPTICS, centre, j2000, nearby_objects, number, stars
from .mosaic import ideal_grid
from .device_registry import _unique

ROUTE = '/api/framing/v1'


def target(library, identifier):
    if not isinstance(identifier, str) or not 1 <= len(identifier) <= 100 or (
            FIELD.fullmatch(identifier) or identifier.startswith('previous:')):
        raise ValueError('Choose a catalogue or personal target.')
    rows = library.lookup([identifier])
    if not rows:
        raise ValueError('The reference target is unavailable.')
    return rows[0]


def workspace(library, query):
    if query == {'list': '1'}:
        return {'compositions': library.compositions.catalogue()}
    if set(query) == {'field'} and FIELD.fullmatch(query['field']):
        resolved = library.compositions.resolve([query['field']]).get(query['field'])
        if not resolved:
            raise ValueError('The saved field could not be found in this observatory.')
        record, panel = resolved
        reference = target(library, record['subject_id'])
    elif set(query) == {'target'}:
        record, panel = None, None
        reference = target(library, query['target'])
    else:
        raise ValueError('Open a target in Explore Sky or choose a saved composition.')
    catalogue_reference = target(library, reference['framing_for']) if reference.get('framing_for') else reference
    return dict(reference=reference, catalogue_reference=catalogue_reference, start=j2000(reference),
                catalogue_centre=j2000(catalogue_reference), optics=OPTICS, field=record, selected_panel=panel['field_id'] if panel else None,
                compositions=[{k: item[k] for k in ('field_id', 'name', 'revision', 'composition_id')}
                              for item in library.compositions.latest(reference['id'])])


def get(handler, url):
    try:
        query = parse_qs(url.query, keep_blank_values=True, max_num_fields=7, strict_parsing=True)
        if any(len(values) != 1 for values in query.values()):
            raise ValueError('Repeated framing parameters are not supported.')
        query = {key: values[0] for key, values in query.items()}
        if url.path == ROUTE:
            result = workspace(handler.library(), query)
        elif url.path == ROUTE + '/mosaic' and set(query)-{'base'} == {
                'ra_hours','dec_degrees','pa_deg','width_deg','height_deg','overlap'}:
            optics = OPTICS
            if 'base' in query:
                base = handler.library().compositions.resolve([query.pop('base')])
                if not base:
                    raise ValueError('The saved camera geometry is unavailable.')
                optics = next(iter(base.values()))[0]['optics']
            angles = {k:float(v) for k,v in query.items()}
            position = centre({k:angles.pop(k) for k in ('ra_hours','dec_degrees')})
            pa = number(angles.pop('pa_deg'),0,360)
            result = ideal_grid(position,pa,angles,optics)
        elif url.path in (ROUTE + '/stars', ROUTE + '/objects') and set(query) == {'ra_hours', 'dec_degrees', 'radius'}:
            radius = number(float(query.pop('radius')), .1, 75)
            position = centre({k: float(v) for k, v in query.items()}, pole=True)
            result = stars(position, radius) if url.path.endswith('/stars') else nearby_objects(position, radius)
        else:
            raise ValueError('A sky position and chart radius are required.')
        handler.reply(200, result)
    except (ValueError, TypeError, OverflowError) as error:
        handler.reply(400, {'error': str(error)[:240]})
    except (OSError, sqlite3.Error):
        handler.reply(503, {'error': 'Framing data is unavailable. Saved fields were preserved.'})


def post(handler):
    if not handler.post_authorized():
        handler.reject_operation_csrf('Sign in to save a composition.')
        return
    try:
        size = int(handler.headers.get('Content-Length', '0'))
        if handler.headers.get('Content-Type') != 'application/json' or not 0 < size <= 4096:
            raise ValueError('A bounded JSON composition request is required.')
        value = json.loads(handler.rfile.read(size), object_pairs_hook=_unique)
        if type(value) is not dict:
            raise ValueError('A composition request is required.')
        library = handler.library()
        record = library.compositions.save(value, target(library, value.get('subject_id')))
        handler.reply(200, {'field': record})
    except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError) as error:
        handler.reply(400, {'error': str(error)[:240]})
    except Conflict as error:
        handler.reply(409, {'error': str(error)})
    except (OSError, sqlite3.Error):
        handler.reply(503, {'error': 'Composition storage is unavailable. Keep your draft and try again.'})

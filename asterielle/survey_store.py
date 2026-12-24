# SPDX-License-Identifier: GPL-3.0-or-later
"""Profile-owned obstruction measurements and a revision for planning checks."""
import json
import os
import stat

from .device_registry import _unique
from .settings import Conflict, SettingsStore

SURVEY_ENDPOINT = '/api/obstruction-survey/v1'
LIMIT = 192 * 1024


def scope(value):
    from .clear_horizon import _identity

    if (type(value) is not dict or set(value) != {'site_id', 'mode'}
            or not _identity(value['site_id']) or value['mode'] not in ('live', 'simulator')
            or (value['mode'] == 'simulator') != value['site_id'].startswith('holodeck-')):
        raise ValueError('Invalid obstruction survey scope.')
    return value


def validate_entries(entries):
    from .clear_horizon import Survey, _identity

    if type(entries) is not dict or len(entries) > 64:
        raise ValueError('Invalid obstruction survey inventory.')
    for site_id, row in entries.items():
        if (not _identity(site_id) or type(row) is not dict or set(row) != {'enabled', 'placement', 'history'}
                or type(row['enabled']) is not bool or not _identity(row['placement'])
                or type(row['history']) is not list or not row['history']):
            raise ValueError('Invalid saved obstruction survey.')
        for record in row['history']:
            if type(record) is not dict:
                raise ValueError('Invalid saved obstruction measurement.')
            location = record.get('location')
            if type(location) is not list or len(location) != 3 or record.get('site_id') != site_id:
                raise ValueError('Survey location or site identity is invalid.')
            intent = scope(dict(site_id=site_id, mode='simulator' if site_id.startswith('holodeck-') else 'live'))
            Survey(dict(survey=record, context=dict(intent, instrument=row['placement'])),
                   dict(zip(('latitude', 'longitude', 'elevation_m'), location)))


class SurveyStore(SettingsStore):
    stage = '.obstruction-survey.pending'
    stage_owner = '.obstruction-survey.owner'
    published = 'obstruction-survey.json'

    def snapshot(self):
        path = self.directory / self.published
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return dict(revision=0, entries={})
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError('Survey file is not a private regular file. Original retained.')
            data = stream.read(LIMIT + 65)
        if len(data) > LIMIT + 64:
            raise ValueError('Survey file exceeds its size limit. Original retained.')
        value = json.loads(data, object_pairs_hook=_unique)
        if (type(value) is not dict or set(value) != {'revision', 'entries'}
                or type(value['revision']) is not int or not 0 < value['revision'] < 2**53):
            raise ValueError('Survey revision is invalid. Original retained.')
        validate_entries(value['entries'])
        return value

    def check(self, revision):
        current = self.snapshot()
        if type(revision) is not int or current['revision'] != revision:
            raise Conflict('Obstruction survey changed. Refresh observing windows and review the plan again.')
        return current

    def save(self, request):
        if type(request) is not dict or set(request) != {'revision', 'entries'}:
            raise ValueError('Expected a survey revision and entries.')
        entries = request['entries']
        validate_entries(entries)
        raw_entries = json.dumps(entries, allow_nan=False, separators=(',', ':')).encode()
        # Leave room for invalidation even at the storage ceiling.
        reserve = sum(len(json.dumps(row['history'][-1], ensure_ascii=True).encode()) + 1
                      for row in entries.values() if row['history'][-1]['valid'])
        if len(raw_entries) + reserve > LIMIT:
            raise ValueError('Survey storage is full. Existing measurements were retained.')
        with self.writer() as fd:
            current = self.check(request['revision'])
            for key, row in current['entries'].items():
                history = row['history']
                if entries.get(key, {}).get('history', [])[:len(history)] != history:
                    raise Conflict('Earlier survey measurements must be preserved.')
            for key, row in entries.items():
                old = current['entries'].get(key, {}).get('history', [])
                for record in row['history'][len(old):]:
                    if record.get('valid') and record.get('schema_version') == 3:
                        self.verify_frames(key, record)
            revision = current['revision'] + 1
            self.clear_stage(fd)
            with self.evidence_revision.changing():
                self.publish(fd, self.published, b'{"revision":%d,"entries":' % revision + raw_entries + b'}',
                             replace=True)
            return dict(revision=revision, entries=entries)


    def verify_frames(self, site, record):
        from .captures import CaptureStore, regular
        from .clear_horizon import _utc
        from .preview import IMAGE_BYTES

        evidence = record['evidence']
        calibration = evidence['calibration']
        lens = calibration['lens']
        captures = CaptureStore(self.directory)
        with captures.root() as fd:
            for identifier in evidence['frames']:
                raw, meta, warning, _ = captures.metadata(fd, identifier)
                receipt = meta.get('survey') or {}
                if (warning or raw['camera'] != 1 or meta.get('source') != 'native_alpaca'
                        or [raw['width'],raw['height']] != [lens['width'],lens['height']]
                        or receipt.get('site') != site or receipt.get('placement') != record['instrument']
                        or receipt.get('instrument') != calibration['instrument']
                        or receipt.get('environment') != 'outdoor'
                        or not (max(_utc(calibration['measured_utc']), _utc(record['measured_utc'])) <= _utc(meta.get('received_at'))
                                < _utc(record['expires_utc']))):
                    raise ValueError('Survey frames must agree with the outdoor site, placement, instrument, lens and validity dates.')
                stream, info = regular(fd, identifier+'.pixels', IMAGE_BYTES)
                stream.close()
                if info.st_size != raw['bytes']:
                    raise ValueError('A supporting survey original is incomplete. Its files were retained.')

    def horizon(self, revision, requested_scope, skyline):
        active = self.check(revision)['entries'].get(scope(requested_scope)['site_id'])
        if not active or not active['enabled']:
            return skyline
        return dict(survey=active['history'][-1], context=dict(requested_scope, instrument=active['placement']))

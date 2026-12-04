# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Saved-image dome associations; no device transport or scientific processing."""
from datetime import datetime
import json
import math
import os

from .captures import CaptureError, ID, HASH, regular
from .device_registry import _unique
from .fits_export import timestamp
from .seestar_protocol import _check_depth

FIELDS = {'schema_version', 'source_sha256', 'label', 'scene', 'note', 'pointing'}
POINTING = {'altitude_degrees', 'azimuth_degrees', 'measured_at',
            'source', 'heading_qualified', 'boresight_qualified', 'during_capture', 'evidence'}


def text(value, maximum):
    return type(value) is str and len(value) <= maximum and (not value or value.isprintable())


def validate(value, raw, meta):
    if (type(value) is not dict or set(value)-{'mount_bracket'} != FIELDS
            or type(value['schema_version']) is not int or value['schema_version'] != 1
            or type(value['source_sha256']) is not str or not HASH.fullmatch(value['source_sha256'])
            or value['source_sha256'] != raw['sha256']
            or not text(value['label'], 100) or not value['label'].strip()
            or value['scene'] not in ('indoor', 'sky', 'unknown') or not text(value['note'], 300)):
        raise CaptureError('Invalid or mismatched image observation')
    point = value['pointing']
    orientation = dict(state='unknown', reason='No qualified camera orientation is recorded.')
    if point is not None:
        if type(point) is not dict or set(point) != POINTING:
            raise CaptureError('Invalid observation pointing')
        for name, low, high in (('altitude_degrees', -90, 90), ('azimuth_degrees', 0, 360)):
            v = point[name]
            if (type(v) not in (int, float) or not math.isfinite(v) or not low <= v <= high
                    or name == 'azimuth_degrees' and v == 360):
                raise CaptureError('Invalid observation direction')
        if (point['source'] != 'native_alpaca' or not text(point['evidence'], 300)
                or any(type(point[k]) is not bool for k in ('heading_qualified', 'boresight_qualified', 'during_capture'))):
            raise CaptureError('Invalid pointing evidence')
        try:
            if type(point['measured_at']) is not str or len(point['measured_at']) > 40:
                raise ValueError()
            timestamp(point['measured_at'])
            measured = datetime.fromisoformat(point['measured_at'].replace('Z', '+00:00'))
        except (ValueError, TypeError):
            raise CaptureError('Invalid pointing timestamp') from None
        contemporaneous = False
        try:
            start = datetime.fromisoformat(meta['command_sent_at'].replace('Z', '+00:00'))
            end = datetime.fromisoformat(meta['received_at'].replace('Z', '+00:00'))
            contemporaneous = start <= measured <= end
        except (KeyError, ValueError, TypeError, AttributeError):
            pass
        if (point['heading_qualified'] and point['boresight_qualified'] and point['during_capture']
                and contemporaneous and point['evidence'].strip()):
            orientation = dict(state='qualified', altitude_degrees=point['altitude_degrees'],
                               azimuth_degrees=point['azimuth_degrees'])
        else:
            orientation['reason'] = 'Heading, camera boresight or capture-time pointing is unqualified.'
    instrument=None
    if 'mount_bracket' in value:
        bracket=value['mount_bracket']
        if type(bracket) is not dict or set(bracket)!={'before','after'}:raise CaptureError('Invalid mount-position bracket')
        ticks=[]
        for key in ('before','after'):
            tick=bracket[key]
            if (type(tick) is not dict or set(tick)!={'altitude','azimuth','alignmentmode','tracking','slewing','measured_at'}
                    or type(tick['alignmentmode']) is not int or tick['alignmentmode']!=0
                    or tick['tracking'] is not False or tick['slewing'] is not False
                    or type(tick['altitude']) not in (int,float) or not math.isfinite(tick['altitude']) or not -90<=tick['altitude']<=90
                    or type(tick['azimuth']) not in (int,float) or not math.isfinite(tick['azimuth']) or not 0<=tick['azimuth']<360):
                raise CaptureError('Mount was not a verified stationary Alt/Az observation')
            try:
                timestamp(tick['measured_at']);ticks.append(datetime.fromisoformat(tick['measured_at'].replace('Z','+00:00')))
            except (TypeError,ValueError,AttributeError):raise CaptureError('Invalid bracket timestamp') from None
        try:
            start=datetime.fromisoformat(meta['command_sent_at'].replace('Z','+00:00'));end=datetime.fromisoformat(meta['received_at'].replace('Z','+00:00'))
            if not ticks[0]<=start<=end<=ticks[1] or (ticks[1]-ticks[0]).total_seconds()>30:raise ValueError()
        except (KeyError,ValueError,TypeError,AttributeError):raise CaptureError('Mount readbacks do not bracket this capture') from None
        before,after=bracket['before'],bracket['after'];delta=(after['azimuth']-before['azimuth']+180)%360-180
        if abs(after['altitude']-before['altitude'])>.03 or abs(delta)>.03:raise CaptureError('Mount position changed during capture')
        instrument=dict(altitude_degrees=(before['altitude']+after['altitude'])/2,azimuth_degrees=(before['azimuth']+delta/2)%360,
                        reference='mount_encoder_only',bracket=bracket)
    return dict(label=value['label'], scene=value['scene'], note=value['note'],
                state='observed', classification='unclassified', orientation=orientation,
                reported_pointing=point, field_of_view_degrees=None,instrument_position=instrument)


def read(fd, identifier, raw, meta):
    try:
        stream, _ = regular(fd, identifier + '.observation.json', 8192)
    except FileNotFoundError:
        return None
    with stream:
        body = stream.read(8193).decode('utf-8')
    _check_depth(body, 8)
    value = json.loads(body, object_pairs_hook=_unique)
    return validate(value, raw, meta)


def attach(store, identifier, value):
    """Explicit local association only. Never overwrites any existing file."""
    if type(identifier) is not str or not ID.fullmatch(identifier):
        raise CaptureError('Invalid capture reference')
    with store.operation(), store.root() as fd:
        store.image(fd, identifier)  # Verify all original samples before association.
        raw, meta, _, _ = store.metadata(fd, identifier)
        result = validate(value, raw, meta)
        body = json.dumps(value, allow_nan=False, separators=(',', ':')).encode()
        if len(body) > 8192:
            raise CaptureError('Observation is too large')
        out = os.open(identifier + '.observation.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        with os.fdopen(out, 'wb') as stream:
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
        return result

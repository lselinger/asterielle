# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Physical visit binding and accepted exposure evidence for supervised execution."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import file_digest, sha256
import json
import os
from math import radians, sin, hypot

from .acquisition import bound_exposure_start, exposure_timestamp
from .camera_evidence import camera_raster
from .project_history import normalize_band
from .recorded_sky import open_registered, original_name
from .visit_revisions import visit_key

FIELD_LIMIT_ARCMIN = 3
EVIDENCE_LIMIT = 8 * 1024 * 1024
UTC_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
MICROSECOND = timedelta(microseconds=1)


def coordinates(target):
    return [target[key] for key in ('id', 'ra_hours', 'dec_degrees', 'frame')]


class PhysicalVisit:
    def __init__(self, plan, row, session, check_window, *, prepare_pointing=None):
        self.link = dict(plan=plan, entry=row['id'], field=row['centre'], revision=None,
                         session=session, mode='physical', filter=row['capture']['filter'],
                         seconds=row['capture']['seconds'])
        self.project = row['project']
        self.digest = row['composition_digest']
        self.check_window = check_window
        self.prepare_pointing = prepare_pointing
        self.angle = None
        self.seen = set()

    def check_target(self, target, seconds, session):
        if (not target or coordinates(target) != self.link['field']
                or seconds != self.link['seconds'] or session != self.link['session']):
            raise ValueError('The physical visit differs from the reviewed acquisition centre or settings.')

    def pin(self, observe, target):
        from .projects import observing_projects
        projects = observing_projects(observe)
        if target['id'].startswith('FIELD:'):
            members = projects.compositions.fields([target['id']])
            if len(members) != 1 or members[0]['digest'] != self.digest:
                raise ValueError('The pinned physical composition is unavailable.')
            self.angle = members[0]['pa_deg']
        if self.project:
            key = visit_key(self.link['plan'], self.link['entry'], None)
            projects.pin_session(key, self.link, target, physical=True)

    def select_filter(self, adapter):
        from .onboard_accessories import Accessory
        positions = Accessory(adapter, 'filterwheel').run()
        names = [name for name in positions['names'] if normalize_band(name) == self.link['filter']]
        if len(names) != 1:
            raise ValueError('The reviewed filter could not be identified on the camera.')
        wheel = Accessory(adapter, 'filterwheel').run(names[0]) if positions['name'] != names[0] else positions
        if wheel['name'] != names[0]:
            raise ValueError('The reviewed filter could not be verified.')
        return wheel

    def verify(self, frame, target):
        if frame.invalid:
            return frame
        if normalize_band(frame.filter) != self.link['filter']:
            return replace(frame, invalid='Camera filter does not verify the reviewed physical visit.')
        # A started and completed exposure can be useful for display even
        # when its device duration or timestamp is unavailable for accounting.
        timed = (frame.seconds == self.link['seconds'] and frame.observed and
                 frame.observed not in self.seen)
        if (frame.requested_seconds != self.link['seconds'] or not frame.commanded_at
                or not (timed or self.project)):
            return frame
        if timed:
            self.seen.add(frame.observed)
        from .field_astrometry import verify
        try:
            with open_registered(frame.path) as source:
                info = os.fstat(source.fileno())
                if info.st_size > 64*1024*1024:
                    raise ValueError('Original exceeds field verification size.')
                original_digest = file_digest(source, 'sha256').hexdigest()
                identity = (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
            measured = verify(frame.path, target, identity=identity)
        except (OSError, ValueError):
            return replace(frame, invalid='The exposure did not verify the reviewed sky field.') if timed else frame
        offset = measured['offset_arcmin']
        if self.angle is not None:
            delta = abs((measured['position_angle_deg'] - self.angle + 90) % 180 - 90)
            # Bound combined translation and corner displacement, in arcminutes.
            radius = hypot(2160, 3840) * measured['scale_arcsec_px'] / 120
            offset += 2 * radius * sin(radians(delta) / 2)
        if offset > FIELD_LIMIT_ARCMIN:
            return replace(frame, invalid='Measured sky geometry differs from the reviewed field.') if timed else frame
        return replace(frame, verified_field=dict(measured, max_displacement_arcmin=offset, original_sha256=original_digest))


def accepted_exposures(folder, report, link, *, nominal=False, check_budget=None):
    """Check finalized originals. The nominal path claims samples without a shutter interval."""
    from astropy.io import fits

    stats = report['stats']
    if (folder.is_symlink() or report.get('source') != 'alpaca' or report.get('plan_visit') != link
            or report.get('id') != link['session'] or report.get('outcome') not in ('completed', 'stopped')
            or type(stats['accepted']) is not int or not 0 < stats['accepted'] <= 4320
            or 'fits' not in report['products']):
        raise ValueError('Finalized physical visit evidence could not be verified.')
    with open_registered(folder / 'frames.jsonl') as stream:
        raw = stream.read(EVIDENCE_LIMIT+1)
    if len(raw) > EVIDENCE_LIMIT:
        raise ValueError('Physical exposure journal exceeds its size limit.')
    originals = folder / 'exposures'
    if originals.is_symlink():
        raise ValueError('Physical exposure directory must be local.')
    opened = exposure_timestamp(report['started_at'])
    ended = exposure_timestamp(report['ended_at'])
    if opened > ended:
        raise ValueError('Physical visit ended before it started.')
    seen, files, exposures = set(), set(), {}
    previous_receipt = opened
    seconds = accepted = 0
    for line in raw.splitlines():
        row = json.loads(line)
        if row['accepted'] is not True:
            continue
        name = row['file']
        accepted += 1
        geometry = row.get('verified_field')
        if nominal and geometry is None:
            continue
        if (not geometry or geometry['state'] != 'verified' or geometry['file'] != name
                or not 0 <= geometry['max_displacement_arcmin'] <= FIELD_LIMIT_ARCMIN):
            raise ValueError('Measured geometry is missing from the accepted exposure.')
        if (not original_name(name) or name in files
                or not nominal and row['exposure_seconds'] != link['seconds']
                or row['requested_seconds'] != link['seconds']
                or normalize_band(row['filter'] or '') != link['filter']):
            raise ValueError('Physical acquisition evidence contains an ineligible exposure.')
        if check_budget is not None:
            check_budget()
        with open_registered(originals / name) as stream:
            if (os.fstat(stream.fileno()).st_size > 64*1024*1024
                    or file_digest(stream,'sha256').hexdigest() != geometry['original_sha256']):
                raise ValueError('A preserved camera exposure changed.')
            stream.seek(0)
            with fits.open(stream,memmap=False,do_not_scale_image_data=True) as hdus:
                header = hdus[0].header
                if (header.get('ORIGSRC') != 'ALPACA' or header.get('EXPTIME') != row['exposure_seconds']
                        or header.get('REQEXPT') != row['requested_seconds']
                        or header.get('CAMNUM', 0) != 0
                        or header.get('TIMESYS', 'UTC') != 'UTC'
                        or normalize_band(header.get('FILTER','')) != link['filter']):
                    raise ValueError('A preserved exposure differs from its acquisition receipt.')
                commanded = exposure_timestamp(header['CMDSTART'])
                received = exposure_timestamp(header['DATE-REC'])
                if commanded != exposure_timestamp(row['commanded_at']):
                    raise ValueError('A preserved exposure differs from its acquisition receipt.')
                # Host command and delivery establish order only.
                if commanded < previous_receipt or not commanded < received <= ended:
                    raise ValueError('Accepted exposures overlap or fall outside the finalized visit.')
                previous_receipt = received
                raster = camera_raster(hdus[0])
                if not nominal:
                    observed = header['DATE-OBS']
                    start = bound_exposure_start(observed, header['CMDSTART'],
                                                 header['DATE-REC'], row['exposure_seconds'])
                    if start != exposure_timestamp(row['observed_at']):
                        raise ValueError('A preserved exposure differs from its acquisition receipt.')
        files.add(name)
        if nominal:
            exposures[raster] = link['seconds']
            continue
        if start in seen or raster in exposures:
            raise ValueError('The same physical exposure cannot receive credit twice in a visit.')
        seen.add(start)
        # Keep the full possible shutter interval supported by the device
        # reading. Even a whole-second start must fit the measured shutter
        # between command and receipt. Fractional starts have no such leeway.
        duration = timedelta(seconds=row['exposure_seconds'])
        latest_start = start if '.' in observed else start.replace(microsecond=999999)
        earliest = max(start, commanded)
        latest_end = min(latest_start, received - duration) + duration
        exposures[raster] = ((earliest - UTC_EPOCH) // MICROSECOND,
                             (latest_end - UTC_EPOCH) // MICROSECOND)
        seconds += row['exposure_seconds']
    if accepted != stats['accepted']:
        raise ValueError('The accepted journal count does not match the final receipt.')
    if nominal:
        return sum(exposures.values()), sha256(raw).hexdigest(), exposures
    if len(seen) != accepted or seconds != stats['integration_seconds']:
        raise ValueError('Measured physical integration does not match the final receipt.')
    return int(seconds), sha256(raw).hexdigest(), exposures

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Recorded Sky session runner and private generated products."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import logging
import os
import re
import stat
from pathlib import Path
from threading import Thread
from time import monotonic


LOG = logging.getLogger(__name__)
PRODUCTS = {'preview': ('stack.jpg', 'image/jpeg'),
            'actual': ('stack-actual.jpg', 'image/jpeg'),
            'fits': ('integrated.fits', 'application/fits'),
            'report': ('session.json', 'application/json'),
            'frames': ('frames.jsonl', 'application/x-ndjson')}



def download_name(folder, session, product):
    """Name a saved product using recorded metadata and a header-safe character set."""
    import re
    source = ''
    try:
        with open_registered(folder / 'session.json') as stream:
            report = json.loads(stream.read(65536))
        if report.get('source') == 'synthetic_fixture':
            source = 'Simulated'
        elif report.get('source') in ('recorded', 'archived-rehearsal'):
            source = 'Archived'
        name = re.sub(r'[^a-zA-Z0-9]+', '-', report['dataset']['name']).strip('-')[:60]
        stamp = report['ended_at'][:10]
        if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', stamp):
            stamp = ''
    except (KeyError, OSError, TypeError, ValueError):
        name, stamp = '', ''
    return '-'.join(part for part in ('Asterielle',source,name,stamp,session[:8],product) if part)

def datasets(config, native=None):
    if config is None:
        return {}
    entries = json.loads(config.read_text())
    if type(entries) is not list or len(entries) > 50:
        raise ValueError('Use a list of up to 50 Recorded Sky datasets.')
    result = {}
    for entry in entries:
        if (type(entry) is not dict or not {'id', 'name', 'directory'} <= set(entry)
                or set(entry) - {'id', 'name', 'directory', 'native_stack'}):
            raise ValueError('Each dataset requires an id, name and absolute directory.')
        key, name = entry['id'], entry['name']
        path = Path(entry['directory'])
        if (type(key) is not str or not 0 < len(key) <= 48 or not key.replace('-', '').isascii()
                or not key.replace('-', '').isalnum() or key in result
                or type(name) is not str or not 0 < len(name) <= 120 or not path.is_absolute()):
            raise ValueError('Invalid Recorded Sky dataset definition.')
        result[key] = (name, path.resolve())
        stack = entry.get('native_stack', {})
        if type(stack) is not dict or set(stack) - {'fits', 'preview'}:
            raise ValueError('Native stack accepts explicitly registered FITS and JPEG paths.')
        for kind, value in stack.items():
            suffixes = ('.fit', '.fits', '.fts') if kind == 'fits' else ('.jpg', '.jpeg')
            if not isinstance(value, str) or not Path(value).is_absolute() or Path(value).suffix.lower() not in suffixes:
                raise ValueError('Native stack paths must be absolute and match the product format.')
        if native is not None and stack:
            native[key] = {kind:Path(value) for kind, value in stack.items()}
    return result


def original_name(name):
    return (isinstance(name, str) and 0 < len(name) <= 255 and '/' not in name
            and '\\' not in name and all(char.isprintable() for char in name)
            and Path(name).suffix.lower() in ('.fit', '.fits', '.fts'))


def original_names(directory):
    return sorted(p.name for p in directory.iterdir()
                  if original_name(p.name) and not p.is_symlink() and p.is_file())


def open_registered(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise FileNotFoundError()
    return os.fdopen(fd, 'rb')


def native_stack_info(path):
    try:
        with open_registered(path) as stream:
            return native_stack_metadata(stream)
    except OSError:
        return {}


def native_stack_metadata(stream):
    """Use only native FITS cards. Omit fields missing or malformed."""
    from astropy.io import fits
    from math import isfinite

    try:
        header = fits.getheader(stream)
        values = {}
        count, seconds = header.get('STACKCNT'), header.get('EXPTIME')
        if type(count) is int and count > 0:
            values['subframes'] = count
        if type(seconds) in (int, float) and isfinite(seconds) and seconds > 0:
            values['exposure_seconds'] = seconds
        if header.get('FILTER') in ('IRCUT', 'LP'):
            values['filter'] = 'IR/CUT' if header['FILTER'] == 'IRCUT' else 'LP'
        if type(header.get('EQMODE')) is bool:
            values['mount_mode'] = 'EQ' if header['EQMODE'] else 'Alt/Az'
        stamp = header.get('DATE-OBS')
        if isinstance(stamp, str):
            try:
                value = datetime.fromisoformat(stamp)
                values['observed_at'] = (
                    value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
                ).isoformat()
            except ValueError:
                pass
        return values
    except (OSError, ValueError, TypeError):
        return {}


def original_preview(stream):
    """A bounded display stretch of one original. Never writes back to FITS."""
    from .recorded_stack import BAYER, DisplayRenderer, _unsigned_image, bayer_pattern, fits, cv2, np

    if os.fstat(stream.fileno()).st_size > 96 * 1024 * 1024:
        raise ValueError('FITS exceeds the single-exposure display limit.')
    with fits.open(stream, mode='readonly', do_not_scale_image_data=True, memmap=False) as hdus:
        hdu = hdus[0]
        pattern = bayer_pattern(hdu.header)
        if (len(hdu.shape) != 2 or not all(4 <= axis <= 8192 for axis in hdu.shape)
                or hdu.shape[0] * hdu.shape[1] > 24_000_000):
            raise ValueError('FITS layout has no supported display preview.')
        rgb = cv2.demosaicing(_unsigned_image(hdu), BAYER[pattern])
    scale = min(1., 1400/max(rgb.shape[:2]))
    if scale < 1:
        rgb = cv2.resize(rgb, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return DisplayRenderer().tone('actual', rgb.astype(np.float32),
                                  np.ones(rgb.shape[:2], dtype=bool))


def supported():
    try:
        from . import recorded_stack  # Import only for configured replay deployments.
    except (ImportError, OSError) as error:
        LOG.warning('Optional Recorded Sky dependencies could not load (%s)', type(error).__name__)
        return False
    recorded_stack.cv2.setNumThreads(2)
    return True


def _replace(path, content):
    temp = path.with_suffix(path.suffix + '.partial')
    with temp.open('xb') as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    _publish(temp, path)


def _publish(temporary, path):
    # These products belong to a new unique session. An unexpected existing
    # output must survive. Keep staging evidence if publication fails.
    os.link(temporary, path, follow_symlinks=False)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
        temporary.unlink()
        os.fsync(fd)
    finally:
        os.close(fd)


def save_integration(stack, destination, target, previews, *, source):
    from .observatory_storage import integration_budget, require_capacity

    height, width = stack.coverage.shape
    preview_bytes = sum(len(data) for data in previews.values()) if previews else 0
    size = integration_budget(width, height, rejection_map=stack.pixel_rejection is not None,
                              preview_bytes=preview_bytes, receipt_bytes=262144 + 1024 * stack.accepted)
    require_capacity((destination, size, 4))
    pending = destination / 'integrated.fits.partial'
    raw = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(raw, 'wb') as stream:
        stack.save(stream, target, source=source)
        stream.flush()
        os.fsync(stream.fileno())
    _publish(pending, destination / 'integrated.fits')


# An acquisition intent records writer ownership, independent of credit.
INTENT = 'acquisition-intent.json'


def acquisition_intent(folder, source):
    with open_registered(folder / INTENT) as stream:
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise ValueError('Acquisition intent exceeds its size limit.')
    value = json.loads(raw)
    if (not isinstance(value, dict) or value.get('id') != folder.name
            or value.get('source') != source or 'visit' not in value
            or not isinstance(value.get('dataset'), dict)):
        raise ValueError('Invalid acquisition intent.')
    if value['visit'] is not None:
        if source != 'synthetic_fixture':
            raise ValueError('Visit intent requires Holodeck.')
        from .visit_revisions import visit_key
        visit = value['visit']
        if not isinstance(visit, dict) or set(visit) != {'plan', 'entry'}:
            raise ValueError('Invalid Holodeck acquisition association.')
        visit_key(visit['plan'], visit['entry'])
    return value


def _has_accepted_frames(folder):
    """When no durable count is available, a torn first line earns no action."""
    from .recorded_finalization import accepted_journal
    try:
        return bool(accepted_journal(folder))
    except (OSError, ValueError):
        return False


def interrupted_session(folder, source, active=None):
    """Read an interrupted run without modifying its evidence or issuing a receipt."""
    if folder.name == active or folder.is_symlink() or not folder.is_dir():
        return None
    if (folder / 'session.json').exists() or (folder / 'session.json').is_symlink():
        return None
    try:
        intent = acquisition_intent(folder, source)
    except FileNotFoundError:
        # Older Holodeck runs have their own root. A live folder without
        # explicit ownership is ambiguous and stays outside the library.
        if source != 'synthetic_fixture':
            return None
        intent = None
    exposures = folder / 'exposures'
    has_originals = not exposures.is_symlink() and exposures.is_dir() and bool(original_names(exposures))
    if intent is None and not has_originals:
        return None
    dataset=dict(intent['dataset']) if intent else {'name':'Unfinished Holodeck session'}
    dataset.setdefault('id', folder.name)
    return dict(id=folder.name, dataset=dataset,
                source=source, outcome='interrupted', stats={}, products=[],
                ended_at='', has_originals=has_originals,
                recoverable=has_originals and _has_accepted_frames(folder),
                error='Session interrupted. Saved exposures are available for inspection or offline processing.',
                association_unknown=intent is None)


def session_originals(folder, *, virtual=False, active=None):
    """Return originals for a committed receipt or an interrupted virtual run."""
    from .recorded_finalization import read_receipt

    if folder.is_symlink():
        raise FileNotFoundError()
    try:
        report = read_receipt(folder)
    except FileNotFoundError:
        report = interrupted_session(folder, 'synthetic_fixture' if virtual else 'alpaca', active)
    directory = folder / 'exposures'
    if (not isinstance(report, dict) or report.get('id') != folder.name
            or report.get('source') not in ('alpaca','synthetic_fixture') or directory.is_symlink() or not directory.is_dir()):
        raise FileNotFoundError()
    return directory


def history(root, *, virtual=False, active=None):
    results = []
    try:
        qualifications = json.loads((root / 'qualification-sessions.json').read_text())
    except (OSError, ValueError):
        qualifications = []
    if not isinstance(qualifications, list):
        qualifications = []
    for report in root.glob('*/session.json'):
        try:
            value = json.loads(report.read_bytes())
            row = {k: value[k] for k in ('id', 'dataset', 'ended_at', 'outcome', 'stats', 'products')}
            if row['id'] != report.parent.name:
                continue
            row['source'] = value.get('source','recorded')
            if value.get('derived_from'):
                row.update(derived_from=value['derived_from'], acquisition_outcome=value.get('acquisition_outcome'))
            if isinstance(value.get('error'), str):
                row['error'] = value['error']
            row['qualification'] = row['id'] in qualifications
            if row['source']=='synthetic_fixture' and isinstance(value.get('plan_visit'),dict):
                row['plan_visit'] = value['plan_visit']
            if row['source'] in ('alpaca','synthetic_fixture'):
                try:
                    row['has_originals'] = bool(original_names(session_originals(report.parent)))
                except (OSError, ValueError):
                    row['has_originals'] = False
                if 'provisional_stack_accepted' in value:
                    row['provisional_stack_accepted'] = value['provisional_stack_accepted']
                row['recoverable'] = bool(row['has_originals'] and row['outcome'] in ('stopped', 'failed')
                    and (row['stats'].get('accepted', 0) or
                         (value.get('pending_acceptance') and _has_accepted_frames(report.parent)))
                    and (row['stats'].get('final_integration') != 'complete'
                         or not (report.parent/'integrated.fits').is_file()))
            try:
                with (report.parent / 'frames.jsonl').open() as frames:
                    first = json.loads(frames.readline(65536))
                row.update({field:first[field] for field in ('observed_at','exposure_seconds','filter') if first.get(field) is not None})
            except (OSError, ValueError, TypeError):
                pass
            results.append(row)
        except (OSError, ValueError, KeyError):
            continue
    indexed = {row['id'] for row in results}
    for folder in root.glob('*'):
        if folder.name in indexed or not re.fullmatch(r'[0-9a-f]{32}', folder.name):
            continue
        try:
            row = interrupted_session(folder, 'synthetic_fixture' if virtual else 'alpaca', active)
        except (ValueError, OSError):
            continue
        if row:
            results.append(row)
    return sorted(results, key=lambda row: row['ended_at'] or '', reverse=True)


def replay(observe, key, name, folder, speed, destination, reject_trails=True, reject_clouds=False):
    from .recorded_acquisition import RecordedSource, WAKE
    source = RecordedSource(folder, speed, observe.stop)
    integrate(observe, key, name, source, destination, reject_trails, reject_clouds, speed=speed)


def integrate(observe, key, name, source, destination, reject_trails=True, reject_clouds=False, *, speed=None, provenance="recorded", plan_visit=None):
    from .recorded_acquisition import WAKE
    from .observatory_storage import FinalizationSpaceError, integration_budget, require_capacity

    def reserve(width, height):
        require_capacity((destination, integration_budget(width, height, rejection_map=True), 4))

    import cv2
    from . import exposure_quality, robust_integration
    from .recorded_finalization import original_digest
    from .recorded_stack import (ALGORITHM, MAX_FWHM, MAX_RMS, MIN_MATCHES, MIN_OVERLAP,
                                 MIN_STARS, DisplayRenderer, Stack, UnusableFrame)

    started = monotonic()
    started_at = datetime.now(timezone.utc).isoformat()
    pulse = getattr(observe, 'pulse', None)
    if pulse:
        from .pulse import rejection_event
    pending_publish = None
    stack = Stack(refine_final=True, reject_trails=reject_trails, reject_clouds=reject_clouds,
                  live_camera=provenance == 'alpaca')
    observe.recorded_source = source
    loader = Thread(target=source.produce, name='recorded-fits-delivery', daemon=True)
    rejected = Counter()
    processed = 0
    durations = []
    current = None
    preview = None
    error = None
    products = []

    def membership():
        values = dict(accepted=stack.accepted, integration_seconds=stack.integration)
        if provenance == 'alpaca':
            values.update(nominal_integration_seconds=sum(stack.nominal_samples.values()),
                          nominal_accepted=len(stack.nominal_samples))
        if stack.requested_integration:
            values['requested_integration_seconds'] = stack.requested_integration
        return values

    # The running mean can be one exposure ahead of the durable journal.
    committed = membership()
    pending_acceptance = None

    def counters():
        elapsed = monotonic() - started
        return dict(source.snapshot(), processed=processed, **committed,
                    rejected=sum(rejected.values()), reasons=dict(rejected),
                    trail_rejected=rejected[exposure_quality.TRAIL_REASON] if reject_trails else None,
                    cloud_rejected=rejected[exposure_quality.CLOUD_REASON] if reject_clouds else None,
                    elapsed_seconds=round(elapsed, 3),
                    processing_mean_seconds=round(sum(durations)/len(durations), 4) if durations else None,
                    processing_max_seconds=round(max(durations), 4) if durations else None,
                    final_integration=stack.refinement['state'], **{key:value for key,value in
                        stack.refinement.items() if key != 'state'})

    renderer = DisplayRenderer()
    display = ThreadPoolExecutor(max_workers=1, thread_name_prefix='recorded-display')
    pending = None
    rendered_revision = 0
    skipped_previews = 0
    display_times = []
    mode_times = renderer.timings

    def render(snapshot):
        start = monotonic()
        result = renderer.render(*snapshot)
        finished = monotonic()
        display_times.append(finished-start)
        return result, start, finished

    def receive_preview():
        nonlocal preview, rendered_revision, pending, pending_publish
        if pending is not None:
            revision, future, offered = pending
            pending = None
            try:
                preview, render_start, rendered = future.result()
                rendered_revision = revision
                if pulse:
                    pending_publish = (offered, render_start, rendered)
                    observe.pulse_recorded_timing(render_ms=round((rendered-render_start)*1000,2),
                                                  render_queue_ms=round((render_start-offered)*1000,2))
                return True
            except (ValueError, RuntimeError, cv2.error):
                LOG.warning('Keeping the last valid recorded preview')
                if pulse:
                    pulse.event('preview-failed', source=provenance)
        return False

    def queue_preview():
        try:
            snapshot = stack.display_snapshot()
            offered = monotonic()
            future = display.submit(render, snapshot)
            future.add_done_callback(lambda _: source.wake())
            return stack.accepted, future, offered
        except (ValueError, RuntimeError, cv2.error):
            LOG.warning('Keeping the last valid recorded preview after a snapshot failure')
            return None

    def publish_preview():
        nonlocal pending_publish
        if pending_publish:
            offered, _, rendered = pending_publish
            now = monotonic()
            observe.pulse_recorded_timing(publish_wait_ms=round((now-rendered)*1000,2),
                                          preview_total_ms=round((now-offered)*1000,2),
                                          preview_revision=rendered_revision)
            pending_publish = None

    loader.start()
    try:
        with (destination / 'frames.jsonl').open('x', encoding='utf-8') as journal:
            # The same consumer publishes previews while the source paces exposures.
            while (frame := source.receive(wake_when=lambda: pending is not None and pending[1].done())) is not None:
                if frame is WAKE:
                    if receive_preview():
                        observe.recorded_frame(preview, rendered_revision, counters(), current)
                        publish_preview()
                    continue
                t0 = monotonic()
                metrics = {}
                reason = frame.invalid
                stage = lambda text: observe.recorded_progress(text)
                if not reason:
                    try:
                        stack.add(frame, stage, metrics, reserve=reserve)
                    except FinalizationSpaceError:
                        raise
                    except UnusableFrame as failure:
                        reason = str(failure)
                    except (OSError, ValueError, TypeError, IndexError, OverflowError, cv2.error):
                        reason = 'Could not decode the FITS pixel data.'
                if reason:
                    rejected[reason] += 1
                if pending and pending[1].done():
                    receive_preview()
                if not reason:
                    if stack.accepted == 1 and provenance in ('alpaca','recorded'):
                        observe.keep_field_reference(frame.path, stack.registrations[0][1])
                    if pending:
                        skipped_previews += 1
                    else:
                        pending = queue_preview()
                processed += 1
                durations.append(monotonic() - t0)
                row = dict(file=frame.path.name, observed_at=frame.observed, exposure_seconds=frame.seconds,
                               **({'requested_seconds':frame.requested_seconds, 'commanded_at':frame.commanded_at} if frame.requested_seconds is not None else {}),
                               **({'verified_field':frame.verified_field} if frame.verified_field else {}),
                               filter=frame.filter, accepted=not reason, rejection=reason,
                               processing_seconds=round(durations[-1], 4), **metrics)
                retained = not reason and provenance in ('alpaca','synthetic_fixture')
                if retained:
                    path, matched_identity, transform, _ = stack.registrations[-1]
                    row['fits_sha256'] = original_digest(path)
                    if stack.identity(path) != matched_identity:
                        raise RuntimeError('A retained exposure changed before its accepted record was committed.')
                    row['registration_matrix'] = None if transform is None else transform.tolist()
                line = json.dumps(row, allow_nan=False) + '\n'
                # A write or sync error can leave either a torn tail or the
                # complete line. Only the latter can be verified on replay.
                if retained:
                    pending_acceptance = row
                if journal.write(line) != len(line):
                    raise OSError('Incomplete frame record.')
                journal.flush()
                if retained:
                    os.fsync(journal.fileno())
                committed = membership()
                pending_acceptance = None
                current = row
                observe.recorded_frame(preview, rendered_revision, counters(), current)
                publish_preview()
                if pulse:
                    processing = round(durations[-1]*1000, 2)
                    observe.pulse_recorded_timing(processing_ms=processing, queue_wait_ms=source.queue_wait,
                                                  previews_coalesced=skipped_previews)
                    pulse.event(rejection_event(reason), {
                        'frame':processed, 'processing_ms':processing,
                        'rms_px':metrics.get('registration_rms_px'),
                        'matches':metrics.get('matches'),
                        'trail_check_ms':metrics.get('trail_check_ms'),
                        'transparency_vs_recent':metrics.get('transparency_vs_recent'),
                        'background_rise_adu':metrics.get('background_rise_adu'),
                    }, source=provenance)
                stage('Waiting for the next exposure')
    except (OSError, RuntimeError, ValueError, cv2.error) as failure:
        LOG.warning('Recorded Sky interrupted (%s)', type(failure).__name__)
        error = str(failure) if isinstance(failure, (RuntimeError, FinalizationSpaceError)) else 'Could not continue the acquisition session.'
        observe.stop.set()
    finally:
        loader.join()
        receive_preview()
        if stack.accepted and rendered_revision != stack.accepted:
            pending = queue_preview()
            receive_preview()
        display.shutdown()
        if current is not None:
            observe.recorded_frame(preview, rendered_revision, counters(), current)
            publish_preview()
    if stack.accepted:
        if observe.stop.is_set() or error:
            stack.refinement = {'state': 'cancelled' if observe.stop.is_set() else 'unavailable'}
        else:
            def refine_progress(label):
                observe.recorded_frame(preview, rendered_revision, counters(), current)
                observe.recorded_progress(label)
            try:
                stack.refine(observe.stop.is_set, refine_progress)
            except (OSError, ValueError, IndexError, OverflowError, MemoryError, cv2.error) as failure:
                LOG.warning('Recorded Sky retained the running mean (%s)', type(failure).__name__)
                if pulse:
                    pulse.event('refinement-unavailable', source=provenance)
    try:
        if stack.accepted:
            observe.recorded_progress('Saving linear stack and display preview')
            if stack.refinement['state'] == 'complete':
                if pulse:
                    pulse.event('refinement-complete', stack.refinement, source=provenance)
                try:
                    preview, _, _ = render(stack.display_snapshot())
                    rendered_revision = stack.accepted + 1
                except (ValueError, RuntimeError, cv2.error):
                    LOG.warning('Retaining the running-mean display after refined preview failed')
                    if pulse:
                        pulse.event('preview-failed', source=provenance)
            save_integration(stack, destination, name, preview, source=provenance)
            products.append('fits')
            if pulse:
                pulse.event('fits-saved', {'bytes':(destination/'integrated.fits').stat().st_size}, source=provenance)
            if preview:
                _replace(destination / 'stack.jpg', preview['artistic'])
                _replace(destination / 'stack-actual.jpg', preview['actual'])
                products.append('actual')
                products.append('preview')
                if current is not None and rendered_revision > stack.accepted:
                    observe.recorded_frame(preview, rendered_revision, counters(), current)
    except (OSError, RuntimeError, ValueError) as failure:
        LOG.warning('Recorded Sky could not finalize a generated product')
        if pulse:
            pulse.event('save-failed', source=provenance)
        error = (str(failure) if isinstance(failure, FinalizationSpaceError) else
                 'Could not save every generated product. Free space and process the retained FITS again.')
    if not stack.accepted and not observe.stop.is_set() and not error and (provenance=='recorded' or not processed):
        error = 'No exposures passed the stack quality checks. Originals are preserved.'
    outcome = 'failed' if error else 'stopped' if observe.stop.is_set() else 'completed'
    summary = dict(id=destination.name, source=provenance, dataset=dict(id=key, name=name), started_at=started_at,
                   ended_at=datetime.now(timezone.utc).isoformat(), outcome=outcome, error=error,
                   speed=speed, algorithm=ALGORITHM,
                   preview_integration='running arithmetic mean',
                   exposure_checks=dict(reject_trails=reject_trails, reject_clouds=reject_clouds,
                                        trail_method=exposure_quality.TRAIL_METHOD if reject_trails else None,
                                        cloud_method=exposure_quality.CLOUD_METHOD if reject_clouds else None),
                   final_algorithm=robust_integration.ALGORITHM if stack.pixel_rejection is not None else ALGORITHM,
                   final_display='refined integration' if rendered_revision > stack.accepted else 'running mean',
                   rejected_pixel_samples_by_exposure=[
                       {'file':record[0].name, 'count':count}
                       for record,count in zip(stack.registrations, stack.pixel_rejection_counts or [])
                   ],
                   normalizable_exposures=stack.normalized_frames,
                   detector_correction=stack.detector_correction,
                   calibration='Unconfirmed; no calibration applied',
                   parameters=dict(min_stars=MIN_STARS, min_matches=MIN_MATCHES, max_rms_px=MAX_RMS,
                                   max_fwhm_px=MAX_FWHM, min_overlap=MIN_OVERLAP,
                                   pixel_max_geometry=robust_integration.MAX_PIXELS,
                                   pixel_min_samples=robust_integration.MIN_SAMPLES,
                                   pixel_two_outliers_at=robust_integration.TWO_OUTLIERS_AT,
                                   pixel_sigma=robust_integration.SIGMA,
                                   pixel_noise_floor_adu=robust_integration.MIN_SCALE_ADU,
                                   pixel_structure_margin=robust_integration.PSF_MARGIN,
                                   sky_normalization='Paired smooth-sky RGB medians relative to the first accepted frame; equal weights',
                                   preview='Coverage-weighted area resampling, clean-border crop, smoothed asinh stretch and optional bounded planar correction'),
                   products=products, stats=counters(),
                   **({'plan_visit':plan_visit} if plan_visit is not None else {}),
                   display=dict(skipped=skipped_previews, rendered=len(display_times),
                                mean_seconds=sum(display_times)/len(display_times) if display_times else None,
                                max_seconds=max(display_times, default=None),
                                modes={mode:dict(mean_seconds=sum(values)/len(values),
                                                 max_seconds=max(values))
                                       for mode, values in mode_times.items() if values}))
    if stack.accepted != committed['accepted']:
        summary['provisional_stack_accepted'] = stack.accepted
    if pending_acceptance is not None:
        summary['pending_acceptance'] = pending_acceptance
    try:
        _replace(destination / 'session.json', json.dumps(summary, indent=2, allow_nan=False).encode())
    except OSError:
        message = (error or 'Could not save the session report.') + ' Retained FITS can be processed again after freeing space.'
        observe.recorded_finished('failed', message, products, summary['stats'])
    else:
        observe.recorded_finished(outcome, error, products, summary['stats'])

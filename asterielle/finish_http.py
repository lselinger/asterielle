# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded authenticated finishing of completed local integrations."""
from dataclasses import asdict
import hashlib
import json
import os
import re
from threading import Lock, Timer
from time import monotonic

from .captures import ID
from .device_registry import _unique
from .recorded_sky import download_name, open_registered

# One worker and one small prepared preview across windows. Admission never
# queues another acquisition-sized operation or takes an equipment lease.
WORKER = Lock()
CACHED = None
CACHE_IDLE_SECONDS = 60
STELLAR_PREPARATION_SECONDS = 75
_cache_until = 0.
_cache_timer = None
MAX_REQUEST = 2048
IDLE = frozenset(('disconnected','ready','stopped','failed','acquired'))


def _expire():
    global CACHED, _cache_timer
    # Do not take an object away from an admitted preview or export.
    if not WORKER.acquire(blocking=False):
        _schedule_expiry(1.)
        return
    try:
        _cache_timer = None
        remaining = _cache_until - monotonic()
        if CACHED is not None:
            if remaining > 0:
                _schedule_expiry(remaining)
            else:
                CACHED = None
    finally:
        WORKER.release()


def _schedule_expiry(delay):
    global _cache_timer
    _cache_timer = Timer(delay, _expire)
    _cache_timer.daemon = True
    _cache_timer.start()


def set_idle_cache(key, prepared):
    global CACHED, _cache_until
    CACHED = key, prepared
    _cache_until = monotonic() + CACHE_IDLE_SECONDS
    if _cache_timer is None:
        _schedule_expiry(CACHE_IDLE_SECONDS)


def clear_cache():
    global CACHED
    CACHED = None


def release_idle_cache():
    """Yield the prepared image when a new observing operation needs resources."""
    if WORKER.acquire(blocking=False):
        try:
            clear_cache()
        finally:
            WORKER.release()


class Busy(RuntimeError):
    pass


class Changed(RuntimeError):
    pass


class PaletteUnavailable(ValueError):
    pass


def request_body(handler):
    size = int(handler.headers.get('Content-Length', '0'))
    if not 0 < size <= MAX_REQUEST or handler.headers.get('Content-Type') != 'application/json':
        raise ValueError('Invalid finishing request.')
    value = json.loads(handler.rfile.read(size), object_pairs_hook=_unique)
    if (not isinstance(value,dict) or set(value)!={'session','action','settings','revision'}
            or not isinstance(value['session'],str) or not ID.fullmatch(value['session'])
            or value['action'] not in ('preview','export')
            or (value['action']=='preview' and value['revision'] is not None)
            or (value['action']=='export' and (not isinstance(value['revision'],str)
                    or not re.fullmatch('[0-9a-f]{64}',value['revision'])))):
        raise ValueError('Choose a completed stack and a finishing action.')
    return value


def identity(st):
    return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)


def saved_session(folder):
    if folder.is_symlink():
        raise FileNotFoundError()
    with open_registered(folder/'session.json') as info:
        raw=info.read(262145)
    if len(raw)>262144:
        raise FileNotFoundError()
    row=json.loads(raw,object_pairs_hook=_unique)
    if (not isinstance(row,dict) or row.get('id')!=folder.name
            or row.get('outcome')!='completed' or 'fits' not in row.get('products',[])
            or row.get('source','recorded') not in ('recorded','archived-rehearsal','alpaca','synthetic_fixture')):
        raise FileNotFoundError()
    return row,hashlib.sha256(raw).hexdigest()


def run(handler, request):
    global CACHED
    from . import photographic_finish as finishing, stellar_finish as stellar
    from astropy.io import fits

    settings=finishing.Settings.parse(request['settings'])
    observation=handler.immediate_observing()
    root=observation.product_root()
    folder=root/request['session']
    deadline=monotonic()+(18 if request['action']=='preview' else 30)

    def check():
        # Read only the already-published local state. Never wait on a device
        # or hold its lock while decoding or rendering.
        if observation.product_root()!=root:
            raise Changed('Observatory mode changed. Open the intended stack again.')
        if (observation.state.get('phase') not in IDLE or observation.recorded_source is not None):
            raise Busy('Finishing pauses while observing is active. Try again after the session.')
        if monotonic()>deadline:
            raise Busy('Finishing reached its processing limit. The original stack is available.')

    def with_palette(prepared):
        if settings.palette == 'natural' or prepared.palette_mix is not None:
            return
        if prepared.palette_availability != 'available':
            raise PaletteUnavailable('Open a saved LP-filter integration to use artistic palettes.')
        finishing.prepare_palette(prepared,check)

    check()
    row, receipt=saved_session(folder)
    path=folder/'integrated.fits'
    with open_registered(path) as stream:
        stamp=identity(os.fstat(stream.fileno()))
        if stamp[2]>finishing.MAX_BYTES:
            raise ValueError('This FITS exceeds the finishing size limit.')
        revision=hashlib.sha256(repr((folder.name,stamp,receipt)).encode()).hexdigest()
        if request['action']=='export' and request['revision']!=revision:
            raise Changed('The saved stack changed. Preview the current stack before exporting.')
        adaptive=settings.look=='adaptive'
        key=(folder,revision,settings.clean_edges,settings.look)
        export=request['action']=='export'
        prepared=CACHED[1] if CACHED is not None and CACHED[0]==key else None
        needs_stars=settings.stars != 1. and (prepared is None or prepared.stars is None)
        if needs_stars:
            # Only cold modelling needs the extra time. A cached adjustment or
            # ordinary export keeps its original budget and acquisition still
            # takes priority at every processing checkpoint.
            deadline += STELLAR_PREPARATION_SECONDS
        if prepared is None or needs_stars or export:
            with os.fdopen(os.dup(stream.fileno()),'rb') as fits_stream, fits.open(
                    fits_stream,mode='readonly',do_not_scale_image_data=True,memmap=True) as hdus:
                raster=finishing.Raster(hdus,check)
                if prepared is None:
                    CACHED=None
                    prepared=finishing.prepare(raster,settings.clean_edges,check,adaptive=adaptive)
                if needs_stars:
                    prepared.stars=finishing.prepare_stars(raster,prepared,check)
                with_palette(prepared)
                rgb=finishing.export(raster,prepared,settings,check) if export else finishing.preview(prepared,settings)
        else:
            with_palette(prepared)
            rgb=finishing.preview(prepared,settings)
        current=os.stat(path,follow_symlinks=False)
        if identity(current)!=stamp or identity(os.fstat(stream.fileno()))!=stamp or saved_session(folder)[1]!=receipt:
            CACHED=None
            raise Changed('The saved stack changed while finishing. Open it again.')
        check()
        set_idle_cache(key, prepared)
    stars_count=prepared.stars.model.count if settings.stars != 1. else 0
    source=row.get('source','recorded')
    comment=None
    if export:
        comment=json.dumps({
            'presentation':'Asterielle photographic derivative',
            'algorithm':finishing.version(settings), 'session':folder.name, 'source':source,
            'source_revision':revision, 'parameters':asdict(settings),
            'pixel_bounds_xyxy':prepared.box,'min_geometric_overlap_percent':95,
            'estimated_stellar_cores': stars_count,
            'stellar_processing': {
                'method': stellar.METHOD, 'version': stellar.VERSION,
                'strength': finishing.stellar_strength(settings),
                'estimated_profiles': stars_count,
            },
            'enhancement': finishing.enhancement_recipe(prepared, settings),
            **({'palette_processing': prepared.palette_mix.recipe(settings.palette, settings.palette_balance)}
               if settings.palette != 'natural' else {}),
            'generative_ai': False,
        },sort_keys=True,separators=(',',':'))
    image=finishing.jpeg(rgb,comment)
    check()
    handler.response_headers={
        'X-Asterielle-Finish-Revision':revision,
        'X-Asterielle-Finish-Algorithm':finishing.version(settings),
        'X-Asterielle-Sky-Tilt':prepared.tilt.reason if adaptive else 'classic',
        'X-Asterielle-Stellar-Cores':str(stars_count),
        'X-Asterielle-Palette-Availability':prepared.palette_availability,
        'X-Asterielle-Palette-State':prepared.palette_mix.status if settings.palette!='natural' else 'natural',
    }
    if export:
        filename=download_name(folder,folder.name,'photon-finish.jpg')
        handler.response_headers['Content-Disposition']=f'attachment; filename="{filename}"'
    return image


def post(handler):
    if not handler.post_authorized():
        handler.reject_operation_csrf('Sign in before finishing a saved photograph.')
        return
    try:
        request=request_body(handler)
    except (ValueError,TypeError,RecursionError,OverflowError):
        handler.reply(400,{'error':'Choose a completed stack and valid finishing settings.'})
        return
    if not WORKER.acquire(blocking=False):
        handler.reply(429,{'error':'Another finishing request is running. Try again shortly.'})
        return
    try:
        data=run(handler,request)
    except FileNotFoundError:
        handler.reply(404,{'error':'Finishing is available for completed Asterielle RGB stacks.'})
    except Changed as exc:
        handler.reply(409,{'error':str(exc)})
    except Busy as exc:
        observation = handler.immediate_observing()
        if observation.state.get('phase') not in IDLE or observation.recorded_source is not None:
            clear_cache()
        handler.reply(423,{'error':str(exc)})
    except ImportError:
        handler.reply(503,{'error':'The local photographic finishing runtime is unavailable.'})
    except PaletteUnavailable as exc:
        handler.reply(422,{'error':str(exc)})
    except (ValueError,TypeError,OSError,EOFError,IndexError,OverflowError,MemoryError,RecursionError):
        handler.reply(422,{'error':'The stack or its support map cannot be finished. Your original is available.'})
    else:
        handler.reply(200,data,'image/jpeg')
    finally:
        WORKER.release()


def post_finalization(handler):
    """Recover a saved integration using the same single offline imaging slot as Photon."""
    if not handler.post_authorized():
        handler.reject_operation_csrf('Sign in before refining retained exposures.')
        return
    try:
        size = int(handler.headers.get('Content-Length', '0'))
        if not 0 < size <= MAX_REQUEST or handler.headers.get('Content-Type') != 'application/json':
            raise ValueError()
        request = json.loads(handler.rfile.read(size), object_pairs_hook=_unique)
        if (not isinstance(request, dict) or set(request) != {'session'}
                or not isinstance(request['session'], str) or not ID.fullmatch(request['session'])):
            raise ValueError()
    except (ValueError, TypeError, RecursionError):
        handler.reply(400, {'error':'Choose a retained imaging session.'})
        return
    if not WORKER.acquire(blocking=False):
        handler.reply(429, {'error':'An offline image operation is already running.'})
        return
    try:
        from .recorded_finalization import recover
        observation = handler.immediate_observing()
        root = observation.product_root()
        virtual = root != observation.recorded_root

        def check():
            if (root != observation.product_root() or observation.state.get('phase') not in IDLE
                    or observation.recorded_source is not None):
                raise Busy('Stop observing before refining retained exposures. The saved inputs are available.')

        check()
        clear_cache()
        receipt = recover(root, request['session'], virtual=virtual, check=check)
        with observation.lock:
            observation.recorded_history = None
    except FileNotFoundError:
        handler.reply(404, {'error':'The retained exposure journal or an accepted original is unavailable.'})
    except Busy as error:
        handler.reply(423, {'error':str(error)})
    except ImportError:
        handler.reply(503, {'error':'The local image processing runtime is unavailable.'})
    except ValueError as error:
        handler.reply(422, {'error':str(error)})
    except (OSError, TypeError, KeyError, IndexError, OverflowError, MemoryError, RecursionError):
        handler.reply(422, {'error':'The saved integration could not be completed. Its journal and originals are available.'})
    else:
        handler.reply(200, receipt)
    finally:
        WORKER.release()

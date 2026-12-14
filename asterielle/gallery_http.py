# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Authenticated gallery routes, independent of telescope and science storage."""
import json
import re
import sqlite3
from threading import BoundedSemaphore
from urllib.parse import parse_qs

from .device_registry import _unique
from .target_gallery import GalleryChanged, MAX_ORIGINAL, MAX_RENDER, TARGET, TargetGallery, render

BASE = '/api/target-gallery/v1'
MEDIA = re.compile(BASE+r'/([a-f0-9]{32})/(thumb|image|original)\Z')
UPLOAD = 'application/vnd.asterielle.target-photo'
HEADER_LIMIT = 8192
UPLOAD_SLOTS = BoundedSemaphore(2)


def get(handler,url):
    media=MEDIA.fullmatch(url.path)
    if url.path!=BASE and not media:
        handler.reply(404,{'error':'Picture Studio resource unavailable.'})
        return
    try:
        gallery=TargetGallery(handler.settings().directory)
        if media and (not url.query or re.fullmatch(r'v=[a-f0-9]{64}',url.query)):
            # A content revision prevents a decoded browser thumbnail from
            # covering a replacement stored under the same photograph ID.
            photo,variant=media.groups()
            value=gallery.download(photo,variant)
            if value is None:
                handler.reply(404,{'error':'Photograph unavailable.'})
                return
            raw,kind=value
            if variant=='original':
                extension='png' if kind=='image/png' else 'jpg'
                handler.response_headers={'Content-Disposition':f'attachment; filename="original-{photo}.{extension}"'}
            handler.reply(200,raw,kind)
        elif url.path==BASE and not url.query:
            handler.reply(200,{'selections':gallery.selections()})
        elif url.path==BASE:
            args=parse_qs(url.query,max_num_fields=1,strict_parsing=True)
            target,=args.get('target',[])
            if not TARGET.fullmatch(target):
                raise ValueError('Choose a valid astronomical identity.')
            handler.reply(200,gallery.gallery(target))
        else:
            raise ValueError('Invalid picture request.')
    except ValueError as error:
        handler.reply(400,{'error':str(error)})
    except (OSError,sqlite3.Error):
        handler.reply(503,{'error':'Private picture storage is unavailable.'})


def post(handler):
    if not handler.post_authorized():
        handler.reply(403,{'error':'Same-origin authenticated picture editing is required.'})
        return
    content=handler.headers.get('Content-Type')
    upload=content==UPLOAD
    if upload and not UPLOAD_SLOTS.acquire(blocking=False):
        handler.reply(429,{'error':'Other photos are uploading. Try again shortly.'})
        handler.close_connection=True
        return
    try:
        total=int(handler.headers.get('Content-Length','0'))
        connection_timeout=handler.connection.gettimeout()
        try:
            handler.connection.settimeout(20)
            request,prepared,original=body(handler,content,total)
        finally:
            handler.connection.settimeout(connection_timeout)
        target=request.pop('target',None)
        if not isinstance(target,str) or not TARGET.fullmatch(target) or target.startswith('previous:') or not handler.library().lookup([target]):
            raise ValueError('This identity is unavailable in the local target library.')
        gallery=TargetGallery(handler.settings().directory)
        action=request.get('action')
        if action in ('import','replace') and content==UPLOAD:
            rendition=render(prepared,original,request.pop('quality',None))
        elif content=='application/json' and action not in ('import','replace'):
            rendition=None
        else:
            raise ValueError('Use the Picture Studio import workflow.')
        handler.reply(200,gallery.mutate(target,request,rendition))
    except GalleryChanged as error:
        handler.reply(409,{'error':str(error)})
    except (ValueError,TypeError,KeyError,UnicodeError) as error:
        handler.reply(400,{'error':str(error)})
    except (ImportError,OSError,sqlite3.Error):
        handler.reply(503,{'error':'Private image preparation or storage is unavailable.'})
    finally:
        if upload:
            UPLOAD_SLOTS.release()


def body(handler,content,total):
    def read(length):
        raw=handler.rfile.read(length)
        if len(raw)!=length:
            raise ValueError('Picture upload ended early.')
        return raw

    if content=='application/json' and 0<total<=HEADER_LIMIT:
        if not isinstance(request:=json.loads(read(total),object_pairs_hook=_unique),dict):
            raise ValueError('Invalid picture request.')
        return request,b'',b''
    if content!=UPLOAD or not 4<total<=4+HEADER_LIMIT+MAX_RENDER+MAX_ORIGINAL:
        raise ValueError('The picture request exceeds the upload limit.')
    header=int.from_bytes(read(4),'big')
    if not 0<header<=HEADER_LIMIT or header+4>=total:
        raise ValueError('Invalid upload header.')
    request=json.loads(read(header),object_pairs_hook=_unique)
    if not isinstance(request,dict):
        raise ValueError('Invalid picture request.')
    size=request.pop('prepared_bytes',None)
    extra=total-header-4
    if type(size) is not int or not 0<size<=min(extra,MAX_RENDER) or extra-size>MAX_ORIGINAL:
        raise ValueError('Prepared or original file exceeds the upload limit.')
    return request,read(size),read(extra-size)

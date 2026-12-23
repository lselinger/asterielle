# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Authenticated programme authorization and observer controls."""
import json
import sqlite3

from . import wish
from .compositions import Conflict
from .magic import attended_review, attended_status, clock
from .device_registry import _unique
from .projects import digest, uuid
from .recorded_acquisition import SPEEDS
from .settings import Conflict as SettingsConflict


def post(handler, calculate, calculations):
    if not handler.post_authorized():
        handler.reject_operation_csrf('Sign in before authorizing or changing MAGIC.')
        return
    acquired = False
    try:
        size=int(handler.headers.get('Content-Length','0'))
        if (handler.headers.get('Content-Type')!='application/json' or
                handler.headers.get('Transfer-Encoding') or not 0<size<=196608):
            raise ValueError('Use a bounded JSON MAGIC request.')
        body=json.loads(handler.rfile.read(size),object_pairs_hook=_unique)
        action=body.get('action') if type(body) is dict else None
        magic=handler.magic()
        if action=='start':
            wish.exact(body,'action id kind acknowledge adapt autofocus source')
            key=uuid(body['id'])
            signature=digest(body)
            with magic.lock:
                repeated = magic.run and magic.run['request_key']==key
                if repeated and magic.run['signature']!=signature:
                    raise wish.Changed('This authorization already belongs to another request.')
            if repeated:
                handler.reply(200,magic.snapshot())
                return
            if (body['acknowledge'] is not True or type(body['adapt']) is not bool or
                    type(body['autofocus']) is not bool or body['kind'] not in ('holodeck','recorded','attended','physical')):
                raise ValueError('Explicitly authorize the selected MAGIC mode and scope.')
            kind,source=body['kind'],body['source']
            if kind=='recorded':
                wish.exact(source,'dataset speed')
                if (not isinstance(source['dataset'],str) or not 1<=len(source['dataset'])<=100
                        or type(source['speed']) is not int or source['speed'] not in SPEEDS):
                    raise ValueError('Choose a registered Recorded Sky dataset and speed.')
                selected=source['dataset']
                available=magic.observe.recorded_datasets
                preserved=magic.observe.preservation
                if not (selected in available and available[selected][1].is_dir()) and not (preserved and any(
                    row['id']==selected and row['originals'] and row['originals']==row['expected']
                    for row in preserved.collections()) and preserved.mounted()):
                    raise ValueError('The registered replay originals are unavailable.')
                programme=dict(source='genuine archived exposures · replay', **source)
            else:
                from .magic_programme import programme as verify
                acquired=calculations.acquire(blocking=False)
                if not acquired:
                    handler.reply(503,{'error':'Astronomy calculations are busy. Retry programme review.'})
                    return
                programme=verify(handler,source,kind,body['autofocus'],calculate)
            result=magic.start(key,signature,kind,programme,body['adapt'])
        elif action=='weather':
            wish.exact(body,'action site enabled')
            result=magic.permission(body['site'],body['enabled'])
        elif action in ('pause','resume','stop'):
            wish.exact(body,'action run')
            result=magic.command(action,body['run'])
        else:
            raise ValueError('Choose a MAGIC control.')
        handler.reply(200,result)
    except (wish.Changed, Conflict, SettingsConflict, PermissionError) as error:
        handler.reply(409,{'error':str(error)[:240]})
    except (ValueError,TypeError,KeyError,RecursionError,OverflowError) as error:
        handler.reply(400,{'error':str(error)[:240]})
    except (OSError,RuntimeError,sqlite3.Error,ImportError):
        handler.reply(503,{'error':'MAGIC could not complete the request. Check its current run before retrying.'})
    finally:
        if acquired:
            calculations.release()


def summary(magic):
    if not magic:
        return None
    with magic.lock:
        run=magic.run
        if not run:
            return None
        row=run.get('current') or {}
        rows=run['programme'].get('visits', [])
        visit=row.get('visit') or (rows[run['cursor']] if run['cursor']<len(rows) else {})
        review = attended_review(run, clock())
        reason = run['reason']
        if review and run['state'] == 'waiting' and not run.get('intent'):
            reason = attended_status(run, review)
        return dict(id=run['id'],kind=run['kind'],state=run['state'],reason=magic.gate_error or reason,
                    target=visit.get('name'),session=row.get('session'),done=run['cursor'],
                    total=len(run['programme'].get('visits', [])) or 1,
                    attended_review=review)

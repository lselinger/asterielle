# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Authenticated private Picture Perfect project routes."""
import json
import logging
import sqlite3
from urllib.parse import parse_qs

from .compositions import Conflict
from .settings import Conflict as SettingsConflict
from .outlook_review import OutlookChanged
from .device_registry import _unique
from .observatory_context import ObservatoryContext, virtual_data_root
from .projects import Projects, exact, integer, require, uuid

ROUTE = '/api/projects/v1'
LOG = logging.getLogger(__name__)


def history_service(handler, projects):
    from .project_history import History
    return History(projects,getattr(handler.server,'recorded_datasets',{}),
                   getattr(handler.server,'recorded_native_products',{}))


def service(handler):
    from .storage import Paths
    directory = handler.settings().directory
    legacy = directory / 'recorded-sky'
    physical_root = legacy if legacy.exists() else Paths.read(directory).data / 'recorded-sky'
    return Projects(handler.library().compositions, virtual_data_root(directory), physical_root)


def failure(handler, error):
    if isinstance(error, OutlookChanged):
        handler.reply(409, {'error':str(error), 'code':'outlook_changed'})
    elif isinstance(error, (Conflict, SettingsConflict)):
        handler.reply(409, {'error':str(error)})
    elif isinstance(error,(OSError,sqlite3.Error)):
        handler.reply(503, {'error':'Project storage is unavailable. Keep your draft and retry.'})
    else:
        handler.reply(400, {'error':str(error)[:240]})


ERRORS = (Conflict, SettingsConflict, OSError, sqlite3.Error, ValueError, TypeError, KeyError, RecursionError, OverflowError)


def widget(projects, query):
    key=uuid(query['id']) if 'id' in query else None
    session=uuid(query['session']) if 'session' in query else None
    with projects.db() as db:
        entries=projects.list_in(db)
        active=projects.linked_session(db,session)
        selected=None
        if any(row['id']==key for row in entries):
            project=projects.project(db,key)
            doc=projects.previous(db,project)
            record=projects.geometry(doc['root'],doc['digest'])
            selected=projects.summary(db,project,doc)
            if project['mode']=='physical':
                from .project_coverage import Coverage
                selected['coverage']=Coverage(projects,None,{}).widget_summary(db,project,doc,record)
        return dict(projects=entries,active=active,selected=selected)


def get(handler, url):
    try:
        query = parse_qs(url.query, max_num_fields=3, strict_parsing=True)
        require(all(len(v)==1 for v in query.values()))
        query = {k:v[0] for k,v in query.items()}
        projects = service(handler)
        if set(query)=={'archive','offset'}:
            result=history_service(handler,projects).list_files(query['archive'],integer(int(query['offset']),0,1000000))
            if result['unavailable']:
                LOG.warning('Registered archive directory unavailable: %s',query['archive'])
                handler.reply(503,{'error':'Archive storage is unavailable. Reconnect it and retry.'})
                return
        elif set(query)=={'history'}:
            result={'archives':[dict(id=key,name=item[0]) for key,item in history_service(handler,projects).archives.items()]}
        elif set(query) in ({'history_project'},{'history_project','job','offset'}):
            from .project_archive_import import ArchiveImport
            jobs=ArchiveImport(history_service(handler,projects))
            result={'job':jobs.status(query['history_project'],query.get('job'),int(query.get('offset','0')))}
        elif query.get('widget')=='1' and set(query)<={'widget','id','session'}:
            result=widget(projects,query)
        elif not query:
            result = {'projects':projects.list()}
        elif set(query)=={'id','plan'}:
            result = {'pending':projects.handoff(query['id'],query['plan'])}
        elif 'id' in query and set(query)<={'id','offset','version'}:
            offset = integer(int(query.get('offset','0')),0,1000000)
            version = integer(int(query['version']),1,2**53-1) if 'version' in query else None
            if offset==0 and version is None:
                projects.recover_pending_physical(query['id'])
            result = projects.detail(query['id'],offset,version)
        else:
            raise ValueError('Invalid project query.')
        handler.reply(200,result)
    except ERRORS as error:
        failure(handler,error)


def post(handler):
    if not handler.post_authorized():
        handler.reject_operation_csrf('Sign in to change a photographic project.')
        return
    try:
        size = int(handler.headers.get('Content-Length','0'))
        require(handler.headers.get('Content-Type')=='application/json' and 0<size<=131072,
                'A bounded JSON project request is required.')
        body = json.loads(handler.rfile.read(size),object_pairs_hook=_unique)
        exact(body,'action request value')
        action, request_id, value = (body[k] for k in ('action','request','value'))
        require(isinstance(action,str) and type(value) is dict)
        projects = service(handler)
        if action in ('coverage-status','coverage-reference','coverage-scan'):
            from .project_coverage import details_handler
            result=details_handler(handler,projects,value,action)
        elif action.startswith('history-'):
            history = history_service(handler,projects)
            if action.startswith('history-job-'):
                from .project_archive_import import ArchiveImport
                jobs=ArchiveImport(history)
                if action=='history-job-start':
                    result=jobs.start(request_id,value)
                elif action=='history-job-next':
                    exact(value,'project job phase cursor')
                    result=jobs.next(value['project'],value['job'],value['phase'],value['cursor'])
                elif action in ('history-job-confirm','history-job-discard'):
                    exact(value,'project job')
                    method=jobs.begin_commit if action=='history-job-confirm' else jobs.discard
                    result=method(value['project'],value['job'])
                else:
                    raise ValueError('Unknown archive import action.')
            elif action=='history-archives':
                exact(value,'')
                result = {'archives':[dict(id=key,name=item[0]) for key,item in history.archives.items()]}
            elif action=='history-files':
                exact(value,'archive offset')
                result = history.list_files(value['archive'],integer(value['offset'],0,1000000))
            elif action=='history-prepare':
                result = history.prepare(request_id,value)
            elif action=='history-pending':
                exact(value,'project')
                result = {'review':history.pending(value['project'])}
            elif action=='history-commit':
                result = history.commit(request_id,value)
            elif action=='history-evidence':
                exact(value,'project offset')
                result = history.evidence(value['project'],integer(value['offset'],0,1000000))
            else:
                raise ValueError('Unknown archive action.')
        elif action=='links':
            exact(value,'plan items')
            result = projects.links(value['plan'],value['items'])
        elif action=='recover':
            exact(value,'project')
            projects.recover(value['project'])
            result = projects.detail(value['project'])
        else:
            if action=='create' and value.get('reference') is not None:
                from .personal_sky import store
                require(any(value['reference']==r['id'] for r in store(handler).list()),
                        'The private reference photograph is unavailable.')
            if action in ('prepare','resume','bind-programme'):
                context = ObservatoryContext.read_saved(handler.settings().directory)
                mode = 'simulator' if context['mode']=='simulator' else 'physical'
                require(value.get('mode')==mode, 'Switch to the project’s observing mode before continuing.')
            result = projects.mutate(action, request_id, value, settings=handler.settings())
        handler.reply(200,result)
    except ERRORS as error:
        failure(handler,error)

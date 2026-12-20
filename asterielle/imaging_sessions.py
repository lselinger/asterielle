# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Durable local imaging jobs. Synthetic acquisition or saved originals only.

This owner has no telescope service, adapter, socket or hardware lease. The real
single-exposure acquisition remains separately qualified and gated. Receipts use
reserved identities/tokens; uncertain work is never automatically dispatched again.
"""
from copy import deepcopy
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
import re
import stat
import struct
from threading import Condition, Thread
from uuid import UUID, uuid4

from .config_paths import directory_fd
from .captures import CaptureStore
from .imaging import review, synthetic_capabilities
from .acquisition import preserve, save_display
from .preview import Pixels, display_png
from . import stacking
from . import scientific
from .imaging_inputs import Inputs

ID = re.compile(r'[0-9a-f]{32}\Z')
LIVE = {'running','pause_pending','stopping','processing'}
FRAME_STATES = {'pending','importing','capturing','captured','accepted','rejected','failed','unknown'}


class LocalStop(Exception):pass


def stamp(): return datetime.now(timezone.utc).isoformat()


def identifier(value):
    if type(value) is not str or not ID.fullmatch(value): raise ValueError('Invalid session or frame identity')
    return value


def request_id(value):
    if type(value) is not str or str(UUID(value)) != value: raise ValueError('Canonical request identity required')
    return value


def synthetic_capture(directory, plan, session, frame, target):
    """Same immutable raster/metadata/display functions as the acquisition path."""
    from .synthetic_sky import raster
    pixels = raster(frame['index'],plan['camera'])
    image = Pixels(pixels.shape[1],pixels.shape[0],memoryview(pixels.astype('<u2').T.copy().tobytes()),struct.Struct('<H'))
    metadata = dict(source='synthetic_fixture', requested_exposure_seconds=plan['duration_seconds'],
                    gain=plan['gain'], received_at=stamp(), imaging_mode=plan['mode'],
                    sequence_id=session,sequence_index=frame['index'],sequence_count=plan['count'])
    if target: metadata['target']=target
    preserve(directory,image,frame['id'],capture_metadata=metadata,camera=plan['camera'])
    try: save_display(directory,frame['id'],display_png(image,lambda:None))
    except OSError: pass  # The original already committed; the display is regenerable.


class SessionEngine:
    def __init__(self,directory,*,pace=None):
        self.directory=directory;self.condition=Condition();self.thread=None;self.closed=False
        self.pace=pace or (lambda duration:min(2,max(.2,duration/10)))
        self.captures=CaptureStore(directory)
        self.integration=None;self.integration_key=None
        self.preview_product = None
        from .storage import area_fd
        self.fd=area_fd(directory,'imaging_sessions',create=True)
        try:
            self.lock=os.open('.writer.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600,dir_fd=self.fd)
            self._regular(self.lock,1024)
            fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BaseException:
            if hasattr(self,'lock'):os.close(self.lock)
            os.close(self.fd)
            raise RuntimeError('Another local imaging-session owner is active or its storage is unsafe') from None
        self.sessions={};self.recovery_errors=0;self.inputs=Inputs(self)
        try:
            self.inputs.recover()
            names=os.listdir(self.fd)
            if len(names)>8192:raise RuntimeError('Imaging session directory exceeds its inventory limit')
            for name in sorted(names):
                if not name.endswith('.json') or not ID.fullmatch(name[:-5]):continue
                try:
                    from .device_registry import _unique
                    value=json.loads(self._read(name,262144),object_pairs_hook=_unique)
                    self._validate(value,name[:-5],directory=self.directory)
                    try:
                        self._recover_product(value)
                    except (ValueError, OSError, TypeError):
                        self.recovery_errors += 1
                        value['processing_error'] = 'An interrupted product needs review. Existing files and the previous stack were retained.'
                    recovered=value['state'] in LIVE
                    if value['state'] in LIVE:
                        value.update(state='interrupted',phase='idle',error='Backend interrupted. No capture was replayed; review unknown frames before continuing.')
                        for frame in value['frames']:
                            if frame['state']=='capturing':frame.update(state='unknown',reason='Dispatch outcome unknown after interruption; never replayed')
                            elif frame['state']=='importing':frame.update(state='pending',reason='Local FITS export interrupted; same saved original can be verified again')
                    if 'processor' in value:
                        if value['state']=='interrupted' and value['processor']['state']=='processing':value['processor']['state']='interrupted';recovered=True
                    if 'acquisition' in value and value['state']=='interrupted' and value['acquisition']['state']!='complete':value['acquisition']['state']='interrupted'
                    if recovered:self._save(value)
                    self.sessions[value['id']]=value
                except (ValueError,KeyError,TypeError,OSError,RecursionError):self.recovery_errors+=1
            if len(self.sessions)>64:raise RuntimeError('Local session limit reached')
        except BaseException:
            os.close(self.lock);os.close(self.fd);raise

    @staticmethod
    def _regular(fd,limit):
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>limit:raise ValueError('Unsafe or oversized imaging file')

    def _read(self,name,limit):
        fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=self.fd)
        try:
            self._regular(fd,limit)
            with os.fdopen(fd,'rb',closefd=False) as stream:data=stream.read(limit+1)
            if len(data)>limit:raise ValueError('Imaging file exceeds its read limit')
            return data
        finally:os.close(fd)

    def _write(self,name,data,*,replace=False,temporary=None):
        temporary = temporary or '.'+uuid4().hex+'.pending'
        fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=self.fd)
        try:
            with os.fdopen(fd,'wb',closefd=False) as stream:stream.write(data);stream.flush();os.fsync(fd)
            if replace:os.replace(temporary,name,src_dir_fd=self.fd,dst_dir_fd=self.fd)
            else:
                os.link(temporary,name,src_dir_fd=self.fd,dst_dir_fd=self.fd,follow_symlinks=False)
                os.unlink(temporary,dir_fd=self.fd)
            os.fsync(self.fd)
        finally:
            os.close(fd)
            try:os.unlink(temporary,dir_fd=self.fd)
            except FileNotFoundError:pass

    @staticmethod
    def _validate(s,key,*,directory=None):
        json.dumps(s,allow_nan=False)  # Invalid/non-finite optional report fields cannot poison API JSON.
        if (type(s) is not dict or s.get('schema_version')!=1 or s.get('id')!=key
                or s.get('source') not in ('synthetic_fixture','saved_captures','imported_fits')
                or s.get('state') not in LIVE|{'ready','paused','stopped','complete','interrupted','error'}
                or type(s.get('frames')) is not list or not 1<=len(s['frames'])<=20):raise ValueError('Invalid session journal')
        request_id(s['request_id'])
        if 'recipe' in s:
            scientific.recipe(s['recipe'])
            for name,states in (('acquisition',{'ready','running','paused','complete','stopped','interrupted','error'}),('processor',{'ready','pending','processing','current','interrupted','error'})):
                stage=s.get(name)
                if type(stage) is not dict or stage.get('state') not in states or stage.get('error') is not None and type(stage['error']) is not str:raise ValueError('Invalid imaging stage journal')
            if type(s['processor'].get('attempted_revision')) is not int:raise ValueError('Invalid processing revision')
        for field in ('created_at','updated_at'):
            value=s[field]
            if type(value) is not str or len(value)>64 or datetime.fromisoformat(value).tzinfo is None:raise ValueError('Invalid session timestamp')
        if type(s.get('phase')) is not str or len(s['phase'])>64:raise ValueError('Invalid processing phase')
        if s.get('error') is not None and (type(s['error']) is not str or len(s['error'])>1000):raise ValueError('Invalid session error')
        if type(s.get('creation')) is not dict or len(json.dumps(s['creation']))>4096:raise ValueError('Invalid creation receipt')
        if type(s.get('input_sources')) is not list or not 1<=len(s['input_sources'])<=3 or any(v not in ('native_alpaca','synthetic_fixture','unknown') for v in s['input_sources']):raise ValueError('Invalid input provenance')
        report=s.get('processing')
        if report is not None:
            if type(report) is not dict or any(type(report.get(k)) is not int or not 0<=report[k]<=20 for k in ('accepted','rejected')):raise ValueError('Invalid processing report')
            for field in ('actual_integration_seconds','requested_integration_seconds'):
                if report[field] is not None and (type(report[field]) not in (int,float) or not 0<=report[field]<=1728000):raise ValueError('Invalid integration metadata')
        ids=set()
        for index,frame in enumerate(s['frames'],1):
            if type(frame) is not dict:raise ValueError('Invalid frame journal')
            identifier(frame['id'])
            if frame['id'] in ids or type(frame.get('index')) is not int or frame['index']!=index or frame.get('state') not in FRAME_STATES:raise ValueError('Invalid frame journal')
            ids.add(frame['id'])
            if frame.get('original_sha256') is not None and not re.fullmatch('[0-9a-f]{64}',frame['original_sha256']):raise ValueError('Invalid original receipt')
            if frame['state'] in ('captured','accepted','rejected') and not frame.get('original_sha256'):raise ValueError('Committed frame is missing its receipt')
            if s['source'] in ('saved_captures','imported_fits') and not re.fullmatch('[0-9a-f]{64}',frame['source_sha256']):raise ValueError('Saved source receipt is missing')
        if type(s.get('revision')) is not int or type(s.get('capture_revision')) is not int:raise ValueError('Invalid journal revision')
        product=s.get('product')
        if product is not None:
            identifier(product['id'])
            if not re.fullmatch('[0-9a-f]{64}',product['sha256']) or type(product['capture_revision']) is not int:raise ValueError('Invalid product receipt')
            pinned=product.get('processing')
            if pinned is not None and (type(pinned) is not dict or type(pinned.get('accepted')) is not int or not 1<=pinned['accepted']<=20 or pinned.get('sha256')!=product['sha256']):raise ValueError('Invalid pinned product metadata')
        if s['source']=='synthetic_fixture':
            if not review(s['plan'],synthetic_capabilities(),directory=directory)['valid']:raise ValueError('Invalid saved camera configuration')
        if 'saved_qualification' in s:
            from .cfa_qualification import saved_session_qualification
            authority=saved_session_qualification(s['saved_qualification'])
            if s['source']!='imported_fits' or 'synthetic_fixture' in s['input_sources'] or any(f['source_sha256'] not in authority.input_sha256 for f in s['frames']):raise ValueError('Qualification does not cover these saved originals')

    def _save(self,s,*,initial=False):
        s['revision']+=1;s['updated_at']=stamp()
        data=json.dumps(s,allow_nan=False,separators=(',',':')).encode()
        if len(data)>262144:raise ValueError('Session journal exceeds its limit')
        self._write(s['id']+'.json',data,replace=not initial)

    @staticmethod
    def _product_stage(product):
        return '.' + identifier(product['id']) + '.product-pending'

    def _product_matches(self, name, product):
        from .scientific_stack import MAX_PRODUCT_BYTES

        try:
            return hashlib.sha256(self._read(name, MAX_PRODUCT_BYTES)).hexdigest() == product['sha256']
        except FileNotFoundError:
            return False

    def _save_product_receipt(self, session, product):
        committed = deepcopy(session)
        previous = committed.get('product')
        if product:
            if previous and previous['id'] != product['id']:
                history = committed.setdefault('retained_products', [])
                history.append({key: previous[key] for key in ('id', 'sha256', 'capture_revision')})
            committed['product'] = product
        committed.pop('pending_product', None)
        self._save(committed)
        session.update(committed)
        session.pop('pending_product', None)

    def _recover_product(self, session):
        product = session.get('pending_product')
        if product is None:
            return
        stage = self._product_stage(product)
        name = product['id'] + '.fits'
        if product.get('capture_revision') != session['capture_revision'] or not re.fullmatch(
                r'[0-9a-f]{64}', product.get('sha256', '')):
            raise ValueError('Invalid pending processing receipt')
        try:
            info = os.stat(stage, dir_fd=self.fd, follow_symlinks=False)
        except FileNotFoundError:
            info = None
        if info is not None:
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError('Unexpected processing stage retained')
            try:
                final = os.stat(name, dir_fd=self.fd, follow_symlinks=False)
            except FileNotFoundError:
                final = None
            if final is None and self._product_matches(stage, product):
                os.link(stage, name, src_dir_fd=self.fd, dst_dir_fd=self.fd, follow_symlinks=False)
            elif final is not None and (info.st_dev, info.st_ino) != (final.st_dev, final.st_ino):
                raise ValueError('Conflicting processing stage retained')
            # The receipt reserved this name. Any incomplete scratch can be
            # regenerated from the verified originals. Keep any published FITS.
            os.unlink(stage, dir_fd=self.fd)
            os.fsync(self.fd)
        if self._product_matches(name, product):
            self._save_product_receipt(session, product)
        else:
            try:
                os.stat(name, dir_fd=self.fd, follow_symlinks=False)
            except FileNotFoundError:
                session['processing_error'] = 'Processing was interrupted. Reprocess from the saved originals.'
                self._save_product_receipt(session, None)
            else:
                raise ValueError('An interrupted processing product differs from its receipt. Both were retained.')

    def _commit_preview(self, session):
        if self.preview_product is None or self.preview_product[0] != session['id']:
            return
        _, product, data = self.preview_product
        if product['capture_revision'] != session['capture_revision']:
            return
        prior = session.get('product')
        if (prior and prior['sha256'] == product['sha256']
                and prior.get('recipe_hash') == product['recipe_hash']
                and self._product_matches(prior['id'] + '.fits', prior)):
            self._save_product_receipt(session, dict(product, id=prior['id'], created_at=prior['created_at']))
            return
        from .observatory_storage import require_capacity
        from .storage import Paths

        require_capacity((Paths.read(self.directory).data / 'imaging_sessions',
                          len(data) + 2 * 262144, 3))
        session['pending_product'] = product
        self._save(session)
        self._write(product['id'] + '.fits', data, temporary=self._product_stage(product))
        self._save_product_receipt(session, product)

    def _public(self,s):
        value=deepcopy(s)
        value.pop('pending_product', None)
        value.pop('retained_products', None)
        if self.preview_product and self.preview_product[0] == s['id']:
            value['product'] = dict(deepcopy(self.preview_product[1]), transient=True)
        for frame in value['frames']:frame.pop('dispatch_token',None)
        value['counts']={state:sum(f['state']==state for f in s['frames']) for state in sorted(FRAME_STATES)}
        value['originals']=sum(f.get('original_sha256') is not None for f in s['frames'])
        value['product_current']=bool(value.get('product') and value['product']['capture_revision']==s['capture_revision'] and
            value['product'].get('recipe_hash')==self._recipe_hash(s))
        value['product_incomplete']=any(f['state'] in ('pending','importing','capturing','unknown','failed') for f in s['frames'])
        value['needs_attention']=bool(s['state'] in ('interrupted','error') or s.get('error') or s.get('processing_error') or any(f['state']=='unknown' for f in s['frames']))
        value['hardware_execution_enabled']=False
        return value

    def snapshot(self):
        with self.condition:
            return dict(schema_version=1,hardware_execution_enabled=False,recovery_errors=self.recovery_errors,
                        sessions=[self._public(s) for s in sorted(self.sessions.values(),key=lambda s:s['created_at'],reverse=True)])

    def get(self,key):
        with self.condition:return self._public(self.sessions[identifier(key)])

    @staticmethod
    def _recipe_hash(s):
        value=s.get('recipe')
        if 'saved_qualification' in s:value=dict(recipe=value,saved_qualification=s['saved_qualification'])
        return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest() if 'recipe' in s else None

    def _pin_product_processing(self,s):
        # Upgrade a legacy product only while its report is demonstrably current.
        # Never attach a failed/new recipe's report to retained scientific pixels.
        p=s.get('product');report=s.get('processing')
        if (p and 'processing' not in p and report and report.get('accepted',0)>0
                and report.get('sha256')==p['sha256'] and p['capture_revision']==s['capture_revision'] and p.get('recipe_hash')==self._recipe_hash(s)):
            p['processing']=deepcopy(report)

    def _check_recipe_inputs(self,settings):
        for role,key in settings['calibration'].items():
            if key and (key not in self.inputs.items or self.inputs.items[key]['role']!=role):raise ValueError('Select an imported '+role+' master for this recipe')

    def action(self,value):
        if type(value) is not dict:raise ValueError('Session action object required')
        action=value.get('action')
        with self.condition:
            if self.closed:raise RuntimeError('Imaging sessions stopped')
            if action in ('create_simulation','create_saved','create_imported'):
                expected={'action','request_id','plan','confirmed_simulation'} if action=='create_simulation' else {'action','request_id','input_ids' if action=='create_imported' else 'capture_ids'}
                if set(value) not in (expected,expected|{'recipe'}):raise ValueError('Exact session creation fields required')
                settings=scientific.recipe(value.get('recipe'));self._check_recipe_inputs(settings)
                key=request_id(value['request_id'])
                identity=deepcopy(value)
                for prior in self.sessions.values():
                    if prior['request_id']==key:
                        if prior['creation']!=identity:raise ValueError('Request ID already belongs to different settings')
                        return self._public(prior)
                if len(self.sessions)>=64:raise RuntimeError('64 local sessions already saved; originals are retained')
                checked=None
                if action=='create_simulation':
                    if value['confirmed_simulation'] is not True:raise ValueError('Explicit synthetic acquisition confirmation required')
                    checked=review(value['plan'],synthetic_capabilities(),directory=self.directory)
                    if not checked['valid']:raise ValueError('Camera settings fail capability validation')
                    count=value['plan']['count'];ids=[uuid4().hex for _ in range(count)]
                else:
                    ids=value['input_ids' if action=='create_imported' else 'capture_ids']
                    if type(ids) is not list or not 1<=len(ids)<=20 or len(set(ids))!=len(ids):raise ValueError('Choose 1–20 different saved originals')
                    for key in ids:identifier(key)
                s=dict(schema_version=1,id=uuid4().hex,request_id=value['request_id'],creation=identity,
                       source='synthetic_fixture' if checked else 'imported_fits' if action=='create_imported' else 'saved_captures',
                       plan=deepcopy(value.get('plan')),target=checked['target'] if checked else None,
                       capability_signature=hashlib.sha256(json.dumps(synthetic_capabilities(),sort_keys=True).encode()).hexdigest() if checked else None,
                       state='ready',phase='idle',revision=0,capture_revision=0,created_at=stamp(),updated_at=stamp(),
                       error=None,product=None,processing=None,input_sources=['synthetic_fixture'] if checked else [],
                       recipe=settings,processing_error=None,acquisition=dict(state='ready',error=None),processor=dict(state='ready',error=None,attempted_revision=-1),
                       frames=[dict(id=key,index=i,state='pending',original_sha256=None,reason=None) for i,key in enumerate(ids,1)])
                if not checked:
                    # Record identities now; expensive verification/export belongs to the worker.
                    targets=[]
                    for frame in s['frames']:
                        if action=='create_imported':
                            item=self.inputs.items[frame['id']]
                            if item['role']!='light':raise ValueError('Select light frames as session inputs')
                            frame.update(input_id=item['id'],camera=item['metadata']['CAMNUM'],source_sha256=item['sha256'])
                            source='synthetic_fixture' if item['metadata']['ORIGSRC']=='SYNTHETIC' else 'native_alpaca' if item['metadata']['ORIGSRC']=='ALPACA' else 'unknown'
                            frame['source']=source
                            if source not in s['input_sources']:s['input_sources'].append(source)
                            targets.append(None);continue
                        metadata=self.captures.export_metadata(frame['id'])
                        if metadata['element']!='<H':raise ValueError('Saved sessions require unsigned-16 originals')
                        detail=metadata['capture'];frame['camera']=metadata['camera'];frame['source']=detail['source']
                        frame['source_sha256']=metadata['sha256']
                        if detail['source'] not in s['input_sources']:s['input_sources'].append(detail['source'])
                        targets.append(detail.get('target'))
                    if targets[0] and all(t==targets[0] for t in targets):s['target']=targets[0]
                self._save(s,initial=True);self.sessions[s['id']]=s
                return self._public(s)
            if action=='qualify_saved':
                if set(value)!={'action','session_id','qualification'}:raise ValueError('Exact recorded qualification fields required')
                s=self.sessions[identifier(value['session_id'])]
                if s['source']!='imported_fits' or s['state']!='ready' or s['capture_revision'] or 'synthetic_fixture' in s['input_sources']:raise ValueError('Attach evidence only before starting an imported real saved-frame session')
                from .cfa_qualification import saved_session_qualification
                recorded=value['qualification']
                if type(recorded) is str:
                    from .device_registry import _unique
                    if len(recorded.encode('utf-8'))>3500:raise ValueError('Recorded qualification exceeds its file limit')
                    recorded=json.loads(recorded,object_pairs_hook=_unique)
                authority=saved_session_qualification(recorded)
                if any(f['source_sha256'] not in authority.input_sha256 for f in s['frames']):raise ValueError('Recorded qualification does not cover every selected original hash')
                s['saved_qualification']=deepcopy(recorded)
                self._save(s);return self._public(s)
            if action=='configure_processing':
                if set(value)!={'action','session_id','recipe'}:raise ValueError('Exact processing configuration required')
                s=self.sessions[identifier(value['session_id'])]
                if self.thread and self.thread.is_alive():raise RuntimeError('Stop the local job before changing its scientific recipe')
                settings=scientific.recipe(value['recipe']);self._check_recipe_inputs(settings)
                self._pin_product_processing(s)
                s['recipe']=settings;s['processing_error']=None;s['processor']=dict(state='pending',error=None,attempted_revision=-1)
                self.integration=None;self.integration_key=None
                self._save(s);return self._public(s)
            if action not in ('start','pause','resume','stop','process') or set(value)!={'action','session_id'}:raise ValueError('Unsupported session action or fields')
            s=self.sessions[identifier(value['session_id'])]
            if action in ('start','resume','process'):
                if self.thread and self.thread.is_alive():
                    if s['state'] in ('paused','pause_pending') and action=='resume':
                        s.update(state='running',error=None)
                        if 'acquisition' in s:s['acquisition']['state']='running'
                        self._save(s);self.condition.notify_all();return self._public(s)
                    raise RuntimeError('A local imaging job is still active')
                self._recover_product(s)
                if action=='process' and not any(f.get('original_sha256') for f in s['frames']):raise ValueError('No committed originals to process')
                if action=='start' and s['state']!='ready':raise ValueError('Use Resume for an existing session')
                if action=='resume' and s['state'] not in ('paused','interrupted','stopped','error'):raise ValueError('Session is not resumable')
                stacking.libraries()  # Reject a missing processor before reserving any work.
                if s['source']=='synthetic_fixture':
                    current=hashlib.sha256(json.dumps(synthetic_capabilities(),sort_keys=True).encode()).hexdigest()
                    if current!=s['capability_signature'] or not review(s['plan'],synthetic_capabilities(),directory=self.directory)['valid']:
                        raise ValueError('Camera capabilities changed; create a newly validated session')
                s.update(state='processing' if action=='process' or s['source']=='saved_captures' else 'running',error=None)
                if s['source']=='imported_fits':s['state']='processing'
                if action=='process':self.integration=None;self.integration_key=None
                if 'acquisition' in s and action!='process':s['acquisition'].update(state='running',error=None)
                self._save(s)
                self.thread=Thread(target=self._run,args=(s['id'],action=='process'),daemon=True,name='offline-imaging-session')
                self.thread.start()
            elif action=='pause' and s['state']=='running':
                s['state']='pause_pending';self._save(s);self.condition.notify_all()
            elif action=='stop' and s['state'] in LIVE|{'paused'}:
                s['state']='stopping';self._save(s);self.condition.notify_all()
            return self._public(s)

    def _original_name(self,s,frame):return s['id']+'-'+frame['id']+'.original.fits'

    def _preserve_fits(self,s,frame):
        if frame.get('input_id'):
            data=self.inputs.bytes(frame['input_id'],'light')
            if hashlib.sha256(data).hexdigest()!=frame['source_sha256']:raise ValueError('Imported light identity changed')
        else:
            if frame.get('source_sha256') and self.captures.export_metadata(frame['id'])['sha256']!=frame['source_sha256']:
                raise ValueError('Saved source changed since session creation')
            with self.captures.fits(frame['id']) as stream:data=stream.read(stacking.MAX_BYTES+1)
        if len(data)>stacking.MAX_BYTES:raise ValueError('Original FITS exceeds session limit')
        digest=hashlib.sha256(data).hexdigest()
        try:self._write(self._original_name(s,frame),data)
        except FileExistsError:
            if hashlib.sha256(self._read(self._original_name(s,frame),stacking.MAX_BYTES)).hexdigest()!=digest:
                raise ValueError('Existing original export differs; no overwrite permitted') from None
        return digest

    def _receipt(self,s,frame,token,digest):
        # Delayed callbacks cannot complete a different reservation, nor complete twice.
        if frame['state'] not in ('capturing','importing') or frame.get('dispatch_token')!=token:return False
        if not re.fullmatch('[0-9a-f]{64}',digest):raise ValueError('Invalid original receipt hash')
        frame.update(state='captured',acquisition_state='saved',processing_state='pending',reason=None,original_sha256=digest);s['capture_revision']+=1
        self._save(s);return True

    def _run(self,key,process_only):
        s=self.sessions[key]
        try:
            if not process_only and s['source']=='synthetic_fixture':
                for frame in s['frames']:
                    with self.condition:
                        if frame['state']!='pending':continue
                        if self.closed or s['state']=='stopping':break
                        if s['state']=='pause_pending':
                            s.update(state='paused',phase='between_exposures')
                            if 'acquisition' in s:s['acquisition']['state']='paused'
                            self._save(s)
                        self.condition.wait_for(lambda:self.closed or s['state']!='paused')
                        if self.closed or s['state']=='stopping':break
                        token=uuid4().hex
                        frame.update(state='capturing',acquisition_state='capturing',dispatch_token=token,started_at=stamp())
                        s.update(phase='synthetic_exposure',current_frame=frame['index'],exposure_started_at=stamp(),
                                 simulated_wait_seconds=self.pace(s['plan']['duration_seconds']))
                        self._save(s)  # Reservation is durable before invoking the producer.
                        interrupted=self.condition.wait_for(lambda:self.closed or s['state']=='stopping',timeout=s['simulated_wait_seconds'])
                        if interrupted:
                            frame.update(state='unknown' if self.closed else 'failed',reason='Interrupted; no automatic replay' if self.closed else 'Synthetic exposure cancelled before pixel generation')
                            frame['acquisition_state']=frame['state']
                            self._save(s);break
                    synthetic_capture(self.directory,s['plan'],s['id'],frame,s['target'])
                    digest=self._preserve_fits(s,frame)
                    with self.condition:self._receipt(s,frame,token,digest)
                    if 'recipe' in s:self._advance(s)
            elif not process_only:
                for frame in s['frames']:
                    with self.condition:
                        if frame['state']!='pending':continue
                        if self.closed or s['state']=='stopping':break
                        token=uuid4().hex;frame.update(state='importing',dispatch_token=token)
                        s.update(phase='preserving_originals',current_frame=frame['index']);self._save(s)
                    digest=self._preserve_fits(s,frame)
                    with self.condition:self._receipt(s,frame,token,digest)
                    if 'recipe' in s:self._advance(s)
            with self.condition:
                if self.closed:
                    s.update(state='interrupted',phase='idle')
                    if 'acquisition' in s:s['acquisition']['state']='interrupted'
                    self._save(s);return
                if s['state']=='stopping':
                    self._commit_preview(s)
                    s.update(state='stopped',phase='idle')
                    if 'acquisition' in s:s['acquisition']['state']='stopped'
                    self._save(s);return
                s.update(state='processing',phase='registering');self._save(s)
                if 'acquisition' in s and not process_only:s['acquisition']['state']='complete'
            if 'recipe' not in s:self._process(s)
            elif process_only or s['processor']['attempted_revision']!=s['capture_revision']:self._advance(s)
            with self.condition:
                if not s.get('processing_error'):
                    self._commit_preview(s)
                    if 'processing' in s and s['processing'] and s['processing'].get('accepted') == 0 and s.get('product'):
                        s['product']['capture_revision'] = -1
                s.update(state='stopped' if s['state']=='stopping' else 'error' if s.get('processing_error') else 'complete',phase='idle');self._save(s)
        except LocalStop:
            with self.condition:
                s.update(state='stopped',phase='idle')
                if 'acquisition' in s and not process_only and s['acquisition']['state']!='complete':s['acquisition']['state']='stopped'
                if 'processor' in s:s['processor']['state']='pending'
                self._save(s)
        except Exception:
            with self.condition:
                for frame in s['frames']:
                    if frame['state']=='capturing':frame.update(state='unknown',acquisition_state='unknown',reason='Capture or preservation outcome uncertain; no replay')
                    elif frame['state']=='importing':frame.update(state='pending',reason='Local FITS export incomplete; saved source retained')
                s.update(state='interrupted' if self.closed else 'error',phase='idle',error='Local capture or processing failed. Originals and previous products are retained; no capture was retried.')
                if 'acquisition' in s and not process_only and s['acquisition']['state']!='complete':s['acquisition'].update(state='interrupted' if self.closed else 'error',error=s['error'])
                try:self._save(s)
                except OSError:pass
        finally:
            with self.condition:
                self.preview_product = None
                self.integration = self.integration_key = None
                self.condition.notify_all()

    def _advance(self,s):
        with self.condition:
            s['processor'].update(state='processing',error=None,attempted_revision=s['capture_revision'])
            s['phase']='processing_frame';self._save(s)
        try:
            self._process(s)
            with self.condition:
                s['processor'].update(state='current',error=None);s['processing_error']=None
                s['phase']='between_exposures';self._save(s)
        except (LocalStop,InterruptedError):
            self.integration=None;self.integration_key=None;raise
        except Exception as error:
            self.integration=None;self.integration_key=None
            with self.condition:
                message='Processing only: '+(str(error)[:180] if isinstance(error,(ValueError,OSError)) else 'local processing stage failed')+'. Originals and previous products retained.'
                s['processor'].update(state='error',error=message);s['processing_error']=message;s['phase']='between_exposures';self._save(s)
                history=s['processor'].setdefault('failures',[]);history.append(dict(capture_revision=s['capture_revision'],error=message));del history[:-20]
                self._save(s)

    def _process(self,s):
        with self.condition:
            self._pin_product_processing(s)
            frames=[deepcopy(f) for f in s['frames'] if f.get('original_sha256')]
            revision=s['capture_revision']
        if not frames:raise ValueError('No committed originals to process')
        def load(frame):
            try:data=self._read(self._original_name(s,frame),stacking.MAX_BYTES)
            except (OSError,ValueError):raise stacking.ProcessingError('Session original is missing or unsafe') from None
            if hashlib.sha256(data).hexdigest()!=frame['original_sha256']:raise stacking.ProcessingError('Session original hash failed')
            return data
        def check():
            if self.closed:raise InterruptedError('Backend closing')
            with self.condition:
                if s['state']=='stopping':raise LocalStop()
        sources=[dict(id=f['id'],load=lambda f=f:load(f)) for f in frames]
        if 'recipe' in s:
            from .scientific_stack import Integration
            context=(s['id'],self._recipe_hash(s))
            if self.integration_key!=context:
                masters={role:self.inputs.master(key,role) for role,key in s['recipe']['calibration'].items() if key}
                options={}
                if 'saved_qualification' in s:
                    from .cfa_qualification import saved_session_qualification
                    from .saved_fits_qualification import REGISTRATION
                    options=dict(cfa_qualification=saved_session_qualification(s['saved_qualification']),registration=REGISTRATION)
                self.integration=Integration(s['recipe'],masters=masters,**options);self.integration_key=context
            product,report=stacking.stack(sources,check=check,settings=s['recipe'],integration=self.integration)
        else:product,report=stacking.stack(sources,check=check)
        generation=uuid4().hex
        product_info=None
        if product is not None:
            _,histogram=stacking.product_display(product)
            check()
            product_info=dict(id=generation,sha256=hashlib.sha256(product).hexdigest(),capture_revision=revision,
                              created_at=stamp(),histogram=histogram,combined=report['combined'],recipe_hash=self._recipe_hash(s),processing=deepcopy(report))
        with self.condition:
            if revision!=s['capture_revision']:raise RuntimeError('Frame set changed while processing')
            lookup={f['id']:f for f in s['frames']}
            for record in report['frames']:
                frame=lookup[record['id']];frame.update(state=record['state'],processing_state=record['state'],reason=record.get('reason'),quality=record.get('quality'),registration=record.get('registration'))
            s['processing']=report
            self.preview_product = (s['id'], product_info, product) if product_info else None
            self._save(s)

    def asset(self,key,kind,frame_id=None,stretch='percentile',product_id=None):
        with self.condition:
            s=self.sessions[identifier(key)]
            if kind=='original':
                frame=next(f for f in s['frames'] if f['id']==identifier(frame_id))
                if not frame.get('original_sha256'):raise ValueError('Original has no committed receipt')
                data=self._read(self._original_name(s,frame),stacking.MAX_BYTES)
                if hashlib.sha256(data).hexdigest()!=frame['original_sha256']:raise ValueError('Original integrity failed')
                return data
            if kind=='metadata':return self._public(s)
            if kind not in ('fits','preview','histogram'):
                raise ValueError('Unknown processing product')
            draft = self.preview_product
            if (kind != 'fits' and draft and draft[0] == key and product_id == draft[1]['id']):
                data = draft[2]
            else:
                product = s.get('product')
                if not product:
                    raise ValueError('No finalized processing product available')
                identifier(product['id'])
                if product_id is not None and identifier(product_id) != product['id']:
                    raise ValueError('Displayed product changed; refresh the session')
                from .scientific_stack import MAX_PRODUCT_BYTES
                data = self._read(product['id']+'.fits', MAX_PRODUCT_BYTES)
                if hashlib.sha256(data).hexdigest() != product['sha256']:
                    raise ValueError('Processing product integrity failed')
        if kind=='fits':return data
        png,histogram=stacking.product_display(data,stretch=stretch)
        return png if kind=='preview' else histogram

    def shutdown(self):
        with self.condition:self.closed=True;self.condition.notify_all()
        if self.thread:self.thread.join(10)
        if self.thread and self.thread.is_alive():return  # Keep the writer lock while work still owns its directory.
        if hasattr(self,'fd'):
            os.close(self.lock);os.close(self.fd);del self.fd

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit legacy Telescope 0 link ownership; no motion/acquisition authority."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
import stat
from threading import Thread, Event
import time
from urllib.parse import urlencode

from .alpaca import (HTTPTransport, AlpacaEndpoint, AlpacaError, _envelope, _property,
                     MAX_RESPONSE_BYTES)
from .config_paths import directory_fd
from .wire_json import _check_depth, _object, _integer, _float, _reject_constant

BASE = '/api/v1/telescope/0/'
COORDINATE_SYSTEMS = {0: 'Unknown/custom', 1: 'Topocentric (of date)', 2: 'J2000',
                      3: 'J2050', 4: 'B1950 (FK4)'}
OWNER_LEASE_SECONDS = 300


def utc():
    return datetime.now(timezone.utc).isoformat()


def ack(body, transaction):
    """Void PUT ACK has no required Value; GET decoding stays strict."""
    try:
        if type(body) is not bytes or not 1 <= len(body) <= MAX_RESPONSE_BYTES:
            raise ValueError()
        text = body.decode('utf-8')
        _check_depth(text, 16)
        data = json.loads(text, object_pairs_hook=_object, parse_int=_integer,
                          parse_float=_float, parse_constant=_reject_constant)
        if (type(data) is not dict or type(data.get('ClientTransactionID')) is not int
                or data['ClientTransactionID'] != transaction
                or type(data.get('ServerTransactionID')) is not int
                or not 0 <= data['ServerTransactionID'] <= 2**32-1
                or type(data.get('ErrorNumber')) is not int
                or not -2**31 <= data['ErrorNumber'] < 2**31
                or type(data.get('ErrorMessage')) is not str
                or (data['ErrorNumber'] == 0 and data['ErrorMessage'] != '')):
            raise ValueError()
        return data
    except Exception:
        raise AlpacaError('invalid_ack') from None


class ConnectionTransport(HTTPTransport):
    def set_connected(self, endpoint, value, transaction, timeout):
        if (type(endpoint) is not AlpacaEndpoint or type(value) is not bool
                or type(transaction) is not int or not 1 <= transaction <= 12):
            raise ValueError('Only bounded Telescope 0 Connected changes are allowed')
        body = urlencode({'ClientID': 4261, 'ClientTransactionID': transaction,
                          'Connected': str(value).lower()})
        return self._exchange(endpoint, 'PUT', BASE+'connected', timeout, body)

    def set_interface_connected(self, endpoint, kind, number, value, transaction, timeout):
        if (kind not in ('camera','focuser','filterwheel','switch') or type(number) is not int
                or not 0 <= number <= 255 or type(endpoint) is not AlpacaEndpoint
                or type(value) is not bool or type(transaction) is not int or not 1 <= transaction <= 12):
            raise ValueError('Explicit bounded equipment Connected change required')
        body = urlencode({'ClientID':4261,'ClientTransactionID':transaction,'Connected':str(value).lower()})
        return self._exchange(endpoint, 'PUT', f'/api/v1/{kind}/{number}/connected', timeout, body)


class LiveDashboard:
    """Owned by TelescopeService's lock; background operations serialize all hardware."""
    def __init__(self, service, *, transport_factory=ConnectionTransport, kind="telescope", number=0):
        if (kind not in ('telescope','camera','focuser','filterwheel','switch')
                or type(number) is not int or not 0 <= number <= 255
                or (kind=='telescope' and number!=0)):
            raise ValueError('Explicit bounded interface owner required')
        self.service, self.factory = service, transport_factory
        self.kind, self.number = kind, number
        self.equipment = kind != 'telescope'
        self.base = f'/api/v1/{kind}/{number}/'
        self.marker_name = f'equipment-{kind}-{number}-session.json' if self.equipment else 'live-session.json'
        self.links, self.samples = {}, {}
        # Authority is never reconstructed from a saved profile, marker or true GET.
        self._leases = {}
        self.job = None
        self.thread = None
        self.stopped = False
        self.cancel = Event()
        self.marker = service.directory / self.marker_name
        if self.marker.exists() or self.marker.is_symlink():
            try:
                fd = directory_fd(service.directory)
                try:
                    raw = os.open(self.marker_name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                    with os.fdopen(raw, 'rb') as source:
                        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):raise ValueError()
                        value = json.loads(source.read(4097))
                    key = value['profile_id']
                    if type(key) is not str:raise ValueError()
                finally:os.close(fd)
            except Exception:
                key = 'recovery_required'
            self.links[key] = self.empty(phase='unknown', intent='uncertain', error='previous_session_unreconciled')

    @staticmethod
    def empty(**extra):
        return dict(phase='idle', intent='none', connected=None, observed_at=None,
                    interface_version=None, error=None, error_number=None,
                    source='not_observed', history=[], **{}) | extra

    def busy(self):
        return bool(self.job and self.job['state'] == 'running')

    def _lease_valid(self, record):
        lease=self._leases.get(record['id'])
        if not lease or self.stopped or self.service._stopped:return False
        try:info=self.marker.lstat()
        except OSError:return False
        return (lease['epoch']==self.service._epoch and lease['endpoint']==(record['ip'],record['port'])
                and time.monotonic()<lease['expires_at'] and stat.S_ISREG(info.st_mode)
                and info.st_nlink==1 and lease['marker']==(info.st_dev,info.st_ino))

    def _lose(self, key, link, reason):
        self._leases.pop(key,None)
        link.update(intent='uncertain',phase='safety_stop' if link['phase']=='safety_stop' else 'unknown',error=reason)

    def expire(self, record):
        """Local-only invalidation; no I/O to hardware and no renewal on snapshots."""
        with self.service.lock:
            link=self.links.get(record['id'])
            if link and link['intent']=='local_confirmed' and not self._lease_valid(record):
                self._lose(record['id'],link,'owner_lease_expired_or_context_lost')

    def owns(self, record):
        with self.service.lock:
            self.expire(record)
            link=self.links.get(record['id'],{})
            return (self._lease_valid(record) and link.get('intent')=='local_confirmed'
                    and link.get('connected') is True and link.get('phase') not in ('unknown','safety_stop'))

    def _grant(self, record):
        with self.service.lock:
            info=self.marker.lstat();now=time.monotonic()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise AlpacaError('invalid_owner_marker')
            self._leases[record['id']]=dict(epoch=self.service._epoch,endpoint=(record['ip'],record['port']),
                marker=(info.st_dev,info.st_ino),issued_at=now,expires_at=now+OWNER_LEASE_SECONDS,last_read_at=now)
            if hasattr(self.service,'_session'):self.service._session.ensure_ticker()

    def _renew(self, record, link):
        with self.service.lock:
            if link['intent']=='local_confirmed':
                if self._lease_valid(record):
                    now=time.monotonic();self._leases[record['id']].update(expires_at=now+OWNER_LEASE_SECONDS,last_read_at=now)
                else:self._lose(record['id'],link,'owner_lease_expired_or_context_lost')

    def maintain(self, record):
        """Live controller heartbeat only; never telemetry freshness or new authority."""
        with self.service.lock:
            if not self.owns(record):return False
            lease=self._leases[record['id']];now=time.monotonic()
            if lease['expires_at']-now<60:
                lease['expires_at']=now+OWNER_LEASE_SECONDS
                lease['last_controller_at']=now
            return True

    def ownership(self, record):
        self.expire(record)
        link=self.links.get(record['id'],self.empty());local=self.owns(record)
        unresolved=link['intent']!='none' or link['connected'] is True or link['phase'] in ('unknown','safety_stop')
        return dict(status='confirmed_local' if local else 'unknown' if unresolved else 'none',
                    scope='current_backend_session',exclusive=False,
                    external_owner_confirmed=False,
                    seconds_remaining=round(max(0,self._leases[record['id']]['expires_at']-time.monotonic()),1) if local else None,
                    lease_seconds=OWNER_LEASE_SECONDS,
                    proof='local_false_ack_true_readback' if local else 'no_current_local_proof',
                    # Legacy intent=external means unowned/unknown, not proof of another client.
                    requires_reconciliation=bool(unresolved and not local))

    def unsafe(self):
        for record in self.service._store['devices']:
            if record['source']=='alpaca':self.expire(record)
        return self.busy() or self.marker.exists() or self.marker.is_symlink() or any(link['intent'] != 'none' or link['connected'] is True
                                  or link['phase'] in ('unknown', 'safety_stop')
                                  for link in self.links.values())

    def view(self, key):
        from .alpaca_telemetry import view
        record = self.service._record(key)
        ownership=self.ownership(record)
        link = deepcopy(self.links.get(key, self.empty()))
        age = ((datetime.now(timezone.utc)-datetime.fromisoformat(link['observed_at'])).total_seconds()
               if link['observed_at'] else None)
        link['age_seconds'] = max(0, round(age, 1)) if age is not None else None
        link['stale'] = age is None or age >= 30
        current = self.service._setup.current_for(record['ip'], record['port'])
        verification_age = (datetime.now(timezone.utc)-datetime.fromisoformat(record['alpaca']['last_verified_at'])).total_seconds()
        verified = bool(current and current['management_verified'] and 0 <= verification_age < 300)
        telemetry_record = deepcopy(record)
        if self.equipment:
            telemetry_record['alpaca']['interfaces'] = [d for d in record['alpaca']['interfaces']
                if d['device_type']==self.kind and d['number']==self.number]
        telemetry = view(telemetry_record, self.samples.get(key), verified=verified)
        uncertain = link['phase'] in ('unknown','safety_stop')
        if link['connected'] is not True or link['stale'] or uncertain:
            for group in telemetry['groups']:
                if group['device_type']==self.kind and group['number']==self.number:
                    group['device_connected']=None if link['stale'] or uncertain else link['connected']
                    for name,reading in group['properties'].items():
                        if reading['state'] in ('available','cached','not_verified') and (name!='connected' or uncertain or link['stale']):
                            state='unavailable' if uncertain else 'stale' if link['stale'] else 'connection_required'
                            reading.update(state=state,api_state=state,value=None)
        return dict(link=link, ownership=ownership, telemetry=telemetry, job=deepcopy(self.job),
                    hardware_control_ready=False, physical_pointing_verified=False)

    def _mark(self, key):
        fd = directory_fd(self.service.directory)
        try:
            raw = os.open(self.marker_name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                          0o600, dir_fd=fd)
            with os.fdopen(raw, 'w') as out:
                record=self.service._record(key)
                json.dump({'schema_version': 2, 'profile_id': key,
                           'ip':record['ip'],'port':record['port']}, out)
                out.flush();os.fsync(out.fileno())
            os.fsync(fd)
        finally:os.close(fd)

    def marker_data(self):
        """Bounded, anchored safety metadata. A marker never supplies authority."""
        fd=directory_fd(self.service.directory)
        try:
            try:raw=os.open(self.marker_name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
            except FileNotFoundError:return None
            with os.fdopen(raw,'rb') as stream:
                info=os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise ValueError('Invalid connection record')
                body=stream.read(4097)
            if len(body)>4096:raise ValueError('Invalid connection record')
            value=json.loads(body)
            if type(value) is not dict or type(value.get('schema_version')) is not int:raise ValueError('Invalid connection record')
            fields={'schema_version','profile_id'}
            if value.get('schema_version')==2:
                fields|={'ip','port'};AlpacaEndpoint(value['ip'],value['port'])
            elif value.get('schema_version')!=1:raise ValueError('Unknown connection record')
            if set(value)!=fields or type(value['profile_id']) is not str:raise ValueError('Invalid connection record')
            return value
        finally:os.close(fd)

    def _rewrite_marker(self, previous, value):
        """Promote legacy metadata under the hardware lock, preserving its lease inode.

        The original profile reference remains valid for a genuinely owning backend.
        Neither promotion nor endpoint matching supplies a lease to this backend.
        """
        self.service._begin_hardware()
        fd=None
        try:
            fd=directory_fd(self.service.directory)
            raw=os.open(self.marker_name,os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
            with os.fdopen(raw,'r+b') as stream:
                info=os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise ValueError('Invalid connection record')
                original=stream.read(4097)
                if len(original)>4096 or json.loads(original)!=previous:raise RuntimeError('Connection record changed; check again')
                current=os.stat(self.marker_name,dir_fd=fd,follow_symlinks=False)
                if (info.st_dev,info.st_ino)!=(current.st_dev,current.st_ino):raise RuntimeError('Connection record changed; check again')
                try:
                    stream.seek(0);stream.write(json.dumps(value).encode());stream.truncate();stream.flush();os.fsync(stream.fileno())
                except Exception:
                    stream.seek(0);stream.write(original);stream.truncate();stream.flush();os.fsync(stream.fileno())
                    raise
        finally:
            if fd is not None:os.close(fd)
            self.service._end_hardware()

    def prepare_forget(self, record):
        """Keep endpoint uncertainty while allowing removal of an unowned profile."""
        key=record['id'];link=self.links.get(key,{})
        if self.busy() and self.job['record_id']==key:raise RuntimeError('Wait for the pending connection operation before forgetting')
        if self.owns(record) or link.get('phase')=='safety_stop':
            raise PermissionError('Disconnect owned equipment or review its safety stop before forgetting')
        try:data=self.marker_data()
        except (OSError,ValueError,KeyError,TypeError):return  # Preserve an unreadable guard unchanged.
        if data and data['profile_id']==key and data['schema_version']==1:
            self._rewrite_marker(data,dict(schema_version=2,profile_id=key,ip=record['ip'],port=record['port']))
        elif not data and (link.get('connected') is True or link.get('intent','none')!='none'):
            self._mark(key)

    def forget_cached(self, key):
        self.links.pop(key,None);self.samples.pop(key,None);self._leases.pop(key,None)
        if self.job and self.job['record_id']==key:self.job=None

    def bind_profile(self, record):
        """Rediscovery can inherit uncertainty for the same endpoint, never a lease."""
        try:data=self.marker_data()
        except (OSError,ValueError,KeyError,TypeError):return  # Surface unmatched recovery; never discard it.
        if not data or data.get('schema_version')!=2 or (data['ip'],data['port'])!=(record['ip'],record['port']):return
        if data['profile_id']==record['id']:return
        if data['profile_id'] in self._leases:raise RuntimeError('An owned connection cannot be rebound')
        # Keep the guard inode and original profile reference intact: another
        # backend may still possess its genuine lease and need to release it.
        old=data['profile_id']
        self.forget_cached(old)
        self.links[record['id']]=self.empty(phase='unknown',intent='uncertain',error='previous_session_unreconciled')

    def _clear(self, key):
        self._leases.pop(key,None)
        fd = directory_fd(self.service.directory)
        try:
            try:raw = os.open(self.marker_name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            except FileNotFoundError:return
            with os.fdopen(raw, 'rb') as source:
                info=os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise ValueError('Invalid session marker')
                body=source.read(4097)
                if len(body)>4096:raise ValueError('Invalid session marker')
                value=json.loads(body)
            if type(value) is not dict or type(value.get('schema_version')) is not int or type(value.get('profile_id')) is not str:raise ValueError('Invalid session marker')
            expected={'schema_version','profile_id'}|({'ip','port'} if value.get('schema_version')==2 else set())
            if value.get('schema_version') not in (1,2) or set(value)!=expected:raise ValueError('Invalid session marker')
            if value.get('schema_version')==2:
                AlpacaEndpoint(value['ip'],value['port'])
                record=self.service._record(key)
                if (value.get('ip'),value.get('port'))!=(record['ip'],record['port']):raise RuntimeError('Connection endpoint differs')
            elif value.get('profile_id') != key:raise RuntimeError('Connection ownership marker differs')
            current=os.stat(self.marker_name,dir_fd=fd,follow_symlinks=False)
            if (info.st_dev,info.st_ino)!=(current.st_dev,current.st_ino):raise RuntimeError('Connection record changed; check again')
            os.unlink(self.marker_name, dir_fd=fd);os.fsync(fd)
        finally:os.close(fd)

    def action(self, value, *, independent_camera=False, field_accessory=None):
        if set(value) != {'action', 'id'} or value['action'] not in (
                'live_connect', 'live_disconnect', 'live_reconcile', 'live_refresh', 'live_stop'):
            raise ValueError('Exact live dashboard action required')
        key, action = value['id'], value['action']
        with self.service.lock:
            if self.stopped or self.service._stopped or self.service._resetting:raise RuntimeError('Service stopped or configuration reset pending')
            if action=='live_stop':
                if self.service._record(key)['source']!='alpaca':raise ValueError('Alpaca profile required')
                self.cancel.set()
                self._leases.pop(key,None)
                link=self.links.setdefault(key,self.empty())
                link.update(phase='safety_stop',error='operator_safety_stop')
                return self.service.snapshot()
            if self.busy() or (self.service._setup.job and self.service._setup.job['state'] in ('running','cancelling')):
                raise RuntimeError('A hardware operation is already pending')
            record = deepcopy(self.service._record(key))
            self.expire(record)
            from .camera_observation import wide_camera_identity
            session=getattr(self.service,'_session',None)
            wide=(self.kind=='camera' and self.number==1 and wide_camera_identity(record)
                  and session and session.busy() and session.job['record_id']==key
                  and (action in ('live_reconcile','live_refresh') or session.job['action'] in (
                      'session_wide_camera_connect','session_wide_camera_disconnect',
                      'session_disconnect','session_reconcile','session_review','session_arm_open','session_arm_close')))
            qualified=independent_camera and self.kind=='camera' and record.get('model_key')=='s30-pro' and (self.number==0 or wide)
            if independent_camera and not qualified:raise PermissionError('Independent camera connection is not qualified for this profile')
            if field_accessory is not None:
                from threading import current_thread
                observing = getattr(self.service,'immediate_observing',None)
                if (not observing or observing.adapter is not field_accessory or current_thread() is not observing.worker
                        or observing.state.get('source')!='alpaca' or self.kind not in ('focuser','filterwheel','switch')
                        or self.number!=0 or record.get('model_key')!='s30-pro'
                        or action not in ('live_connect','live_disconnect')
                        or not self.service._equipment.owner('camera',0).owns(record)):
                    raise PermissionError('An owned stationary Camera 0 session is required.')
            if self.equipment and field_accessory is None and not qualified and not self.service.experimental_equipment and action not in ('live_reconcile','live_refresh'):
                raise PermissionError('Experimental equipment connections are disabled')
            if self.equipment and not any(d['device_type']==self.kind and d['number']==self.number for d in record.get('alpaca',{}).get('interfaces',[])):
                raise PermissionError('Interface was not advertised by this profile')
            if record['source'] != 'alpaca' or not any(d['device_type']=='telescope' and d['number']==0 for d in record['alpaca']['interfaces']):
                raise PermissionError('Verified native Alpaca Telescope 0 profile required')
            if action in ('live_connect','live_refresh') and not self.service._setup.management_fresh(record):
                raise PermissionError('Explicitly reverify this profile in Telescope Setup first')
            link = self.links.setdefault(key, self.empty())
            if link['phase'] == 'safety_stop':raise PermissionError('Safety stop: inspect the telescope; no automatic requests or cleanup')
            if action == 'live_connect' and self.unsafe():raise PermissionError('Resolve existing connection ownership before connecting')
            if not self.equipment and action=='live_connect' and self.service._equipment.conflict(key,ignore_mount=True):
                raise PermissionError('Resolve equipment ownership before connecting Telescope 0')
            if not self.equipment and action=='live_disconnect' and self.service._equipment.unsafe():
                raise PermissionError('Disconnect or reconcile equipment interfaces before Telescope 0')
            if self.service._motion.unsafe():raise PermissionError('Resolve the motion workflow first')
            if self.equipment and self.service._live.links.get(key,{}).get('phase')=='safety_stop':
                raise PermissionError('Inspect the telescope safety stop before further equipment requests')
            if self.equipment and action=='live_connect' and self.service._equipment.conflict(key,ignore_mount=qualified and not wide,observe_core=bool(wide)):
                raise PermissionError('Another interface has uncertain ownership or another telescope is active')
            if action == 'live_disconnect' and not self.owns(record):
                raise PermissionError('No confirmed local ownership; use read-only Check connection')
            if action == 'live_refresh' and link['phase']=='unknown' and not self.equipment:
                raise PermissionError('Resolve uncertain connection state first')
            self.service._begin_hardware()
            self.job = dict(state='running', action=action, record_id=key, started_at=utc(),
                            finished_at=None, requests=0, error=None)
            link['phase'] = 'reading' if action in ('live_refresh','live_reconcile') else 'connecting' if action=='live_connect' else 'disconnecting'
            link['error']=None;link['error_number']=None
            self.cancel=Event()
            reconcile_release = bool(action == 'live_disconnect' and qualified and self.number == 0
                                     and session and session.busy() and session.job['record_id'] == key
                                     and session.job['action'] == 'session_disconnect')
            self.thread = Thread(target=self._run, args=(record, action, bool(qualified), field_accessory is not None,
                                                        reconcile_release), daemon=True)
            try:self.thread.start()
            except Exception:
                self.service._end_hardware();link.update(phase='failed',error='worker_unavailable')
                self.job.update(state='complete',error='worker_unavailable')
                raise RuntimeError('Could not start the operation; no hardware requests sent') from None
        return self.service.snapshot()

    def _run(self, record, action, independent_camera=False, field_accessory=False, reconcile_release=False):
        key = record['id'];deadline = time.monotonic()+45
        with self.service.lock:link = deepcopy(self.links[key])
        transport = None;requests = 0;mutated = False;finish_sentinel=True
        def query(member='connected', setting=None, *, sentinel=False):
            nonlocal requests
            if self.cancel.is_set():raise AlpacaError('operator_safety_stop')
            if self.stopped or time.monotonic() >= deadline or requests >= 12:raise AlpacaError('operation_deadline')
            requests += 1;timeout = min(5, deadline-time.monotonic());tx = requests
            link['error_number'] = None
            endpoint = AlpacaEndpoint(record['ip'], record['port'])
            try:
                if setting is None:
                    body = transport.get(endpoint, (BASE if sentinel else self.base)+member+'?'+urlencode({'ClientID':4261,'ClientTransactionID':tx}), timeout)
                    data = _envelope(body, tx)
                else:
                    if (self.equipment and not independent_camera and self.service._live.links.get(key,{}).get('connected') is True
                            and not self.service._live.owns(record)):
                        raise AlpacaError('unowned_telescope_connection')
                    body = (transport.set_interface_connected(endpoint, self.kind, self.number, setting, tx, timeout)
                            if self.equipment else transport.set_connected(endpoint, setting, tx, timeout))
                    data = ack(body, tx)
                if transport.closed is not True:raise AlpacaError('cleanup_failed')
                link['source'] = 'synthetic_fixture' if transport.fixture_only else 'native_http_observation'
                link['error_number'] = data['ErrorNumber']
                if data['ErrorNumber'] != 0:raise AlpacaError('alpaca_error')
                result = None if setting is not None else _property(data['Value'], 'positive' if member=='interfaceversion' else 'text' if member=='driverversion' else 'bool')
                if member=='connected' and setting is None and not sentinel:
                    link.update(connected=result, observed_at=utc())
                    if result is True:self._renew(record,link)
                    else:self._leases.pop(key,None)
                return result
            finally:
                link['history'] = (link['history']+[dict(member=('telescope0.' if sentinel else '')+member, method='GET' if setting is None else 'PUT',
                    requested_value=setting, at=utc(), error_number=link['error_number'])])[-24:]
                with self.service.lock:self.job['requests'] = requests
        try:
            if action!='live_refresh' or self.equipment:transport=self.factory()
            sentinel = query(sentinel=True) if self.equipment else None
            if self.equipment:
                self._observe_mount(record,sentinel,link['source'])
                if (not independent_camera and action in ('live_connect','live_disconnect') and sentinel is True
                        and not self.service._live.owns(record)):
                    raise AlpacaError('unowned_telescope_connection')
            if action == 'live_refresh':
                from .alpaca_telemetry import collect
                telemetry_record=deepcopy(record)
                if self.equipment:
                    telemetry_record['alpaca']['interfaces']=[d for d in record['alpaca']['interfaces'] if d['device_type']==self.kind and d['number']==self.number]
                result = collect(telemetry_record, client_factory=self.service._setup.client_factory,
                    previous=self.samples.get(key), cancel=self.cancel, deadline=deadline,
                    progress=lambda stage, count: None, dashboard=not self.equipment, equipment=self.equipment)
                requests += result['requests']
                if self.equipment:
                    group = next(iter(result['groups']),None)
                    sample = group['properties']['connected'] if group else None
                    if sample and sample['outcome']=='success':
                        link.update(connected=sample['last_success']['value'], observed_at=sample['last_success']['received_at'], source=sample['source'])
                        if link['connected'] is False:self._clear(key);link['intent']='none'
                        elif link['intent']=='local_confirmed':self._renew(record,link)
                        elif link['intent']=='none':
                            link['intent']='uncertain' if self.marker.exists() else 'external'
                    if not sample or sample['outcome']!='success' or group['connection_lost']:
                        link.update(connected=None,phase='unknown',intent='uncertain',error='connection_read_failed')
                telescope = next((g for g in result['groups'] if g['device_type']=='telescope'), None)
                if telescope:
                    readings = telescope['properties'];sample = readings['connected']
                    if sample['outcome']=='success':
                        link.update(connected=sample['last_success']['value'], observed_at=sample['last_success']['received_at'], source=sample['source'])
                        if link['connected'] is False:
                            self._clear(key);link['intent']='none'
                        elif link['intent']=='local_confirmed':self._renew(record,link)
                        elif link['intent']=='none':
                            link['intent']='uncertain' if self.marker.exists() else 'external'
                    else:link.update(connected=None, phase='unknown', intent='uncertain', error='connection_read_failed')
                    if telescope['connection_lost']:link.update(connected=None, phase='unknown', intent='uncertain', error='connection_lost')
                    slewing = readings['slewing']
                    if slewing['outcome']=='success' and slewing['last_success']['value'] is True:
                        link.update(phase='safety_stop', error='unexpected_slewing')
                with self.service.lock:self.samples[key] = result
                if result['outcome'] in ('unexpected_slewing','camera_acquisition_active','camera_reported_error','unexpected_focus_motion','unexpected_filter_motion'):
                    link.update(phase='safety_stop',error=result['outcome'])
                if result['outcome'] not in ('complete','no_interfaces'):
                    finish_sentinel=False
                    link['error']=result['outcome']
                    if self.equipment and link['phase']!='unknown':link['phase']='safety_stop'
                    if link['intent']=='local_confirmed':self._lose(key,link,result['outcome'])
            elif action == 'live_connect':
                from .alpaca import S30_ALPACA_DRIVERS
                version = query('interfaceversion');link['interface_version']=version
                if not 1 <= version <= 3:
                    if not (field_accessory and self.kind=='focuser' and self.number==0 and version==4
                            and record['model_key']=='s30-pro' and query('driverversion') in S30_ALPACA_DRIVERS):
                        raise AlpacaError('unsupported_interface_version')
                if independent_camera and self.number==1 and (version!=3 or query('driverversion') not in S30_ALPACA_DRIVERS):
                    raise AlpacaError('wide_camera_driver_not_qualified')
                if query() is not False:
                    link['intent']='uncertain' if self.marker.exists() else 'external'
                    raise AlpacaError('already_connected_no_takeover')
                link.pop('handoff_error', None)
                session_job = self.service._session.job or {}
                owned_mount = self.service._live.owns(record)
                sky_handoff = (owned_mount and independent_camera and self.number == 0
                               and session_job.get('state') == 'running'
                               and session_job.get('action') == 'session_camera_connect'
                               and session_job.get('sky_camera_reconnect') is True)
                if record.get('model_key') == 's30-pro' and not (
                        sky_handoff or field_accessory and owned_mount):
                    try:
                        pose, reads = self.service._session.review_cold_connection(
                            record, self.cancel)
                    except (PermissionError, AlpacaError) as error:
                        link['handoff_error'] = str(error)
                        raise AlpacaError(str(error)) from error
                    link['handoff_pose'] = pose
                    link['handoff_reads'] = reads
                    if query() is not False:
                        raise AlpacaError('already_connected_no_takeover')
                if deadline-time.monotonic() < 20:raise AlpacaError('insufficient_cleanup_budget')
                self._mark(key);link['intent']='uncertain';mutated=True
                try:query(setting=True)
                except Exception:
                    try:query()
                    except Exception:pass
                    raise
                if query() is not True:raise AlpacaError('connect_readback_failed')
                self._grant(record)
                link['intent']='local_confirmed'
            else:
                if query() is False:
                    self._clear(key);link['intent']='none'
                elif action == 'live_disconnect':
                    if not self._lease_valid(record) or link['intent']!='local_confirmed':
                        raise AlpacaError('owner_lease_expired_or_context_lost')
                    self._leases.pop(key,None)
                    mutated=True;link['intent']='uncertain'
                    link.pop('release_verification', None)
                    try:
                        query(setting=False)
                    except Exception as error:
                        missing_reply = (transport.closed is True
                                         and (isinstance(error, (TimeoutError, ConnectionError))
                                              or isinstance(error, AlpacaError)
                                              and str(error) in ('invalid_ack', 'truncated_response')))
                        try:
                            released = query() is False
                        except Exception:
                            released = False
                        # Only normal Camera 0 session teardown may finish on
                        # this proof. Arm and accessory paths retain their guards.
                        if not (reconcile_release and missing_reply and released):
                            raise
                        link['release_verification']='disconnected_after_missing_reply'
                    else:
                        if query() is not False:raise AlpacaError('disconnect_readback_failed')
                    self._clear(key);link['intent']='none'
                elif link['intent'] != 'local_confirmed':
                    # A passive observation cannot create evidence that this
                    # backend sent a setter or may later release the connection.
                    link['intent']='uncertain' if self.marker.exists() else 'external'
            if self.equipment and finish_sentinel:
                final_mount=query(sentinel=True)
                if final_mount is not sentinel:
                    self._quarantine_mount(key)
                    if not self.marker.exists():self._mark(key)
                    self._leases.pop(key,None)
                    link.update(phase='safety_stop',intent='uncertain',error='telescope_connection_changed')
                else:self._observe_mount(record,final_mount,link['source'])
            if link['phase'] not in ('unknown','safety_stop'):
                link['phase']='connected' if link['connected'] else 'idle';link['error']=link.get('error')
        except Exception as error:
            reason = str(error) if isinstance(error, AlpacaError) else 'timeout' if isinstance(error, TimeoutError) else 'connection_refused' if isinstance(error,ConnectionRefusedError) else 'transport_error'
            link.update(phase='unknown' if mutated or link['intent']!='none' else 'failed', error=reason)
            self._leases.pop(key,None)
            if mutated or link['intent']=='local_confirmed':link['intent']='uncertain'
            if self.equipment and mutated:
                if not self.marker.exists():self._mark(key)
                # Camera 1 ambiguity does not establish a mount side effect.
                # Its own guard survives; only an observed core change quarantines core state.
                if not (independent_camera and self.number==1):self._quarantine_mount(key)
            elif self.equipment and reason not in ('unowned_telescope_connection','already_connected_no_takeover','unsupported_interface_version'):
                # A failed mount sentinel cannot leave a reusable local mount lease.
                if link['history'] and link['history'][-1]['member']=='telescope0.connected':
                    self._quarantine_mount(key)
            if action=='live_refresh':
                with self.service.lock:
                    previous=deepcopy(self.samples.get(key))
                    if previous:
                        previous['outcome']=reason
                        for group in previous['groups']:
                            for reading in group['properties'].values():reading['outcome']='operation_failed'
                        self.samples[key]=previous
        finally:
            if self.cancel.is_set():
                self._leases.pop(key,None)
                link.update(phase='safety_stop',error=link['error'] or 'operator_safety_stop')
            with self.service.lock:
                if link['intent']!='local_confirmed':self._leases.pop(key,None)
                if link['intent']=='local_confirmed' and not self._lease_valid(record):
                    self._lose(key,link,'owner_lease_expired_or_context_lost')
                self.service._end_hardware()
                self.links[key]=link
                self.job.update(state='complete', finished_at=utc(), requests=requests, error=link['error'])

    def _quarantine_mount(self, key):
        with self.service.lock:
            self.service._live._leases.pop(key,None)
            mount = self.service._live.links.setdefault(key,self.empty())
            mount.update(phase='unknown',intent='uncertain',connected=None,error='equipment_connection_side_effect')
            if not self.service._live.marker.exists():self.service._live._mark(key)

    def _observe_mount(self, record, connected, source):
        """Retain a sentinel as an observation; never adopt another backend's link."""
        owner=self.service._live;key=record['id']
        with self.service.lock:
            owned=owner.owns(record)
            mount=owner.links.setdefault(key,self.empty())
            mount.update(connected=connected,observed_at=utc(),source=source)
            if connected is True:
                if owned:owner._renew(record,mount)
                else:
                    mount.update(phase='unknown',intent='uncertain' if owner.marker.exists() else 'external',
                                 error=mount.get('error') or 'unowned_telescope_connection')
            elif owned:
                owner._lose(key,mount,'telescope_connection_lost')
                raise AlpacaError('telescope_connection_lost')
            else:
                owner._clear(key)
                mount.update(intent='none',phase='idle',error=None)

    def shutdown(self):
        self.stopped=True
        self.cancel.set()
        self._leases.clear()
        # No implicit hardware cleanup; an unresolved marker survives restart.

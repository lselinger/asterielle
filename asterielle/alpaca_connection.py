# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit legacy Telescope 0 link ownership; no motion/acquisition authority."""
from contextlib import contextmanager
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


def _interface_owner(service, kind, number):
    if (kind, number) == ('telescope', 0):
        return getattr(service, '_live', None)
    return getattr(getattr(service, '_equipment', None), 'owners', {}).get((kind, number))


def command_ack(context, kind, number, send, transaction):
    """Never interpose disk I/O between command admission and an urgent Stop.

    Pin the current lease before dispatch. Suspend restart authority while
    decoding the response, only for that generation. Connect and release
    already use pending or consumed records and do not need this wrapper.
    """
    if context is None:
        return ack(send(), transaction)
    service, record = context
    owner = _interface_owner(service, kind, number)
    if not isinstance(owner, LiveDashboard):
        return ack(send(), transaction)
    lease = owner._leases.get(record['id'])
    body = send()
    if lease is None:
        return ack(body, transaction)
    snapshot = owner.marker_data(with_identity=True)
    if snapshot[1] != lease['marker']:
        raise AlpacaError('connection_record_changed_during_command')
    return observe_interface(context, kind, number, lambda: ack(body, transaction), snapshot=snapshot)


def observe_interface(context, kind, number, exchange, *, connected=None,
                      snapshot=None, observations=None):
    """Bind evidence to the interface before the exchange, including error replies.

    Only the protocol decoders can supply a correlated NotConnected. Boolean
    values from Tracking, ImageReady, etc. are never connection observations.
    Management and standalone diagnostic requests have no local grant.
    """
    if context is None:
        return exchange()
    service, record = context
    owner = _interface_owner(service, kind, number)
    if not isinstance(owner, LiveDashboard):
        return exchange()

    def evidence(result):
        error = result.get('ErrorNumber') if isinstance(result, dict) else getattr(result, 'error_number', None)
        if error == 1031:
            return False
        return connected(result) if connected is not None else None

    return owner.read_connected(record, exchange, verified=evidence,
                                snapshot=snapshot, observations=observations)


def read_interface_property(service, record, client, device, member, *, observations=None):
    def read():
        if ':' in member:
            name, index = member.split(':')
            return client.read_switch(device, name, int(index))
        return client.read_property(device, member)

    def connected(result):
        return result.value if result.outcome == 'success' and result.socket_closed is True else None

    return observe_interface((service, record), device.device_type, device.number, read,
                             connected=connected if member == 'connected' else None,
                             observations=observations)


def read_interface_envelope(context, kind, number, member, transport, read, *,
                            snapshot=None, observations=None):
    def connected(reply):
        return reply['Value'] if not reply['ErrorNumber'] and transport.closed is True else None

    return observe_interface(context, kind, number, read, snapshot=snapshot, observations=observations,
                             connected=connected if member == 'connected' else None)


class ConnectionTransport(HTTPTransport):
    def set_connected(self, endpoint, value, transaction, timeout, *, write_guard=None, before_send=None, cancel=None):
        if (type(endpoint) is not AlpacaEndpoint or type(value) is not bool
                or type(transaction) is not int or not 1 <= transaction <= 12):
            raise ValueError('Only bounded Telescope 0 Connected changes are allowed')
        body = urlencode({'ClientID': 4261, 'ClientTransactionID': transaction,
                          'Connected': str(value).lower()})
        return self._exchange(endpoint, 'PUT', BASE+'connected', timeout, body, write_guard=write_guard, before_send=before_send, cancel=cancel)

    def set_interface_connected(self, endpoint, kind, number, value, transaction, timeout, *, write_guard=None, before_send=None, cancel=None):
        if (kind not in ('camera','focuser','filterwheel','switch') or type(number) is not int
                or not 0 <= number <= 255 or type(endpoint) is not AlpacaEndpoint
                or type(value) is not bool or type(transaction) is not int or not 1 <= transaction <= 12):
            raise ValueError('Explicit bounded equipment Connected change required')
        body = urlencode({'ClientID':4261,'ClientTransactionID':transaction,'Connected':str(value).lower()})
        return self._exchange(endpoint, 'PUT', f'/api/v1/{kind}/{number}/connected', timeout, body, write_guard=write_guard, before_send=before_send, cancel=cancel)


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
        self._observing = {}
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
        try:
            info = self.marker.lstat()
            identity = lease['marker']
            if identity not in self._observing and self._fenced(identity):
                return False
        except OSError:
            return False
        return (lease['epoch']==self.service._epoch and lease['endpoint']==(record['ip'],record['port'])
                and time.monotonic()<lease['expires_at'] and stat.S_ISREG(info.st_mode)
                and info.st_nlink==1 and lease['marker']==self.marker_identity(info))

    def keeps_lease(self, record, lease):
        return (lease is not None and self._leases.get(record['id']) is lease
                and self._lease_valid(record))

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

    def _grant(self, record, *, expected=None):
        with self.service.lock:
            info=self.marker.lstat();now=time.monotonic()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise AlpacaError('invalid_owner_marker')
            if expected is not None and self.marker_identity(info) != expected:
                raise AlpacaError('connection_record_changed_before_grant')
            self._leases[record['id']]=dict(epoch=self.service._epoch,endpoint=(record['ip'],record['port']),
                marker=self.marker_identity(info),issued_at=now,expires_at=now+OWNER_LEASE_SECONDS,last_read_at=now)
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

    def _mark(self, key, *, provenance='unknown'):
        fd = directory_fd(self.service.directory)
        try:
            raw = os.open(self.marker_name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                          0o600, dir_fd=fd)
            with os.fdopen(raw, 'w') as out:
                record=self.service._record(key)
                json.dump(dict(schema_version=3, profile_id=key, ip=record['ip'],
                               port=record['port'], provenance=provenance), out)
                out.flush();os.fsync(out.fileno())
            os.fsync(fd)
        finally:os.close(fd)

    @staticmethod
    def marker_identity(info):
        return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns)

    @staticmethod
    def _decode_marker(body):
        if len(body) > 4096:
            raise ValueError('Invalid connection record')
        value = json.loads(body)
        if type(value) is not dict or type(value.get('schema_version')) is not int:
            raise ValueError('Invalid connection record')
        version = value['schema_version']
        fields = {'schema_version', 'profile_id'}
        if version in (2, 3):
            fields |= {'ip', 'port'}
        if version == 3:
            fields.add('provenance')
        if version not in (1, 2, 3) or set(value) != fields or type(value['profile_id']) is not str:
            raise ValueError('Invalid connection record')
        if version in (2, 3):
            AlpacaEndpoint(value['ip'], value['port'])
        if version == 3 and value['provenance'] not in ('pending_connect', 'confirmed', 'unknown'):
            raise ValueError('Invalid connection provenance')
        return value

    def marker_data(self, *, with_identity=False):
        """Read bounded safety metadata. Only confirmed provenance permits residual release."""
        fd = directory_fd(self.service.directory)
        try:
            try:
                raw = os.open(self.marker_name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            except FileNotFoundError:
                return (None, None) if with_identity else None
            with os.fdopen(raw, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError('Invalid connection record')
                value = self._decode_marker(stream.read(4097))
            return (value, self.marker_identity(info)) if with_identity else value
        finally:
            os.close(fd)

    def _observation_fence(self, identity):
        device, inode, *_ = identity
        return f'{self.marker_name}.observing-{device}-{inode}'

    def _fenced(self, identity):
        try:
            (self.service.directory / self._observation_fence(identity)).lstat()
        except FileNotFoundError:
            return False
        return True

    def confirmed_record(self, snapshot):
        value, identity = snapshot
        return bool(value and value.get('provenance') == 'confirmed' and not self._fenced(identity))

    def _install_fence(self, identity):
        directory = directory_fd(self.service.directory)
        try:
            try:
                fd = os.open(self._observation_fence(identity),
                             os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=directory)
            except FileExistsError:
                return False
            os.close(fd)
            os.fsync(directory)
            return True
        finally:
            os.close(directory)

    @contextmanager
    def _suspend_recovery(self, record, identity):
        """One durable fence for overlapping observations of the same generation.

        A Stop reply can overlap a status read. Neither may clear the
        other's protection or mistake that live operation for a crash.
        """
        with self.service.lock:
            active = self._observing.get(identity)
            if active is None:
                try:
                    created = self._install_fence(identity)
                except OSError:
                    self._revoke_observed_lease(record, identity)
                    raise
                if not created:
                    # A later true reply cannot clear an interrupted read.
                    self._revoke_observed_lease(record, identity)
                active = self._observing[identity] = dict(users=0, restore=created)
            active['users'] += 1
        try:
            yield active
        except BaseException as error:
            if not isinstance(error, Exception):
                active['restore'] = False
                self._revoke_observed_lease(record, identity)
            raise
        finally:
            with self.service.lock:
                active['users'] -= 1
                if not active['users']:
                    del self._observing[identity]
                    if active['restore']:
                        try:
                            self._remove_fence(identity)
                        except OSError:
                            # Never discard a decoded raster or an ACK on
                            # cleanup failure. Withdraw the live grant instead.
                            self._revoke_observed_lease(record, identity)

    def _remove_fence(self, identity):
        fd = directory_fd(self.service.directory)
        try:
            try:
                os.unlink(self._observation_fence(identity), dir_fd=fd)
            except FileNotFoundError:
                return
            os.fsync(fd)
        finally:
            os.close(fd)

    def read_connected(self, record, read, *, verified=lambda value: value, snapshot=None, observations=None):
        """Retire an observed break before any caller can reuse an earlier success."""
        with self.service.lock:
            current = self.marker_data(with_identity=True)
            if snapshot is not None and current != snapshot:
                raise AlpacaError('connection_record_changed_during_observation')
            snapshot = current
            saved, identity = snapshot
        if (saved is None or saved.get('provenance') != 'confirmed'
                or (saved['ip'], saved['port']) != (record['ip'], record['port'])):
            result = read()
            if observations is not None and verified(result) is not None:
                observations[self] = snapshot
            return result
        with self._suspend_recovery(record, identity) as active:
            def retire():
                # Keep restart suspended even if the retirement write fails.
                active['restore'] = False
                return self.observed_disconnect(record, snapshot=snapshot)

            try:
                result = read()
            except Exception as error:
                # Correlated ImageBytes and JSON image errors are raised by
                # the image decoder instead of returning a result envelope.
                if getattr(error, 'error_number', None) == 1031:
                    retire()
                raise
            connected = verified(result)
            if connected is False:
                snapshot = retire()
            if observations is not None and connected is not None:
                observations[self] = snapshot
            return result

    def _update_marker(self, snapshot, data):
        """Change only the anchored record used by this operation."""
        previous, identity = snapshot
        fd = directory_fd(self.service.directory)
        try:
            raw = os.open(self.marker_name, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            with os.fdopen(raw, 'r+b') as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                        or self.marker_identity(info) != identity
                        or self._decode_marker(stream.read(4097)) != previous
                        or self.marker_identity(os.stat(self.marker_name, dir_fd=fd,
                                                        follow_symlinks=False)) != identity):
                    raise ValueError('Connection record changed')
                stream.seek(0)
                stream.write(json.dumps(data).encode())
                stream.truncate()
                stream.flush()
                os.fsync(stream.fileno())
                expected = self.marker_identity(os.fstat(stream.fileno()))
                if self.marker_identity(os.stat(self.marker_name, dir_fd=fd, follow_symlinks=False)) != expected:
                    raise ValueError('Connection record changed')
                return data, expected
        finally:
            os.close(fd)

    def retire_record(self, snapshot):
        """Revoke durable release authority while preserving the uncertainty guard."""
        if snapshot[0] is not None and snapshot[0].get('provenance') == 'confirmed':
            return self._update_marker(snapshot, dict(snapshot[0], provenance='unknown'))
        return snapshot

    def _revoke_observed_lease(self, record, identity):
        with self.service.lock:
            key = record['id']
            lease = self._leases.get(key)
            if lease is not None and lease['marker'] == identity:
                link = self.links.setdefault(key, self.empty())
                self._lose(key, link, 'connection_continuity_lost')
                link['connected'] = None

    def observed_disconnect(self, record, *, snapshot=None):
        """Retire only the generation bound to the validated false read."""
        with self.service.lock:
            if snapshot is None:
                snapshot = self.marker_data(with_identity=True)
            saved, identity = snapshot
            self._revoke_observed_lease(record, identity)
            if saved is None or (saved.get('ip'), saved.get('port')) != (record['ip'], record['port']):
                return snapshot
            updated = self.retire_record(snapshot)
            self._remove_fence(identity)
            return updated

    def _record_uncertainty(self, key):
        snapshot = self.marker_data(with_identity=True)
        saved = snapshot[0]
        if saved is None:
            self._mark(key)
        elif self.confirmed_record(snapshot):
            record = self.service._record(key)
            if (saved['ip'], saved['port']) != (record['ip'], record['port']):
                raise ValueError('Connection endpoint differs')
            self.retire_record(snapshot)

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
        if not data or data.get('schema_version') not in (2, 3) or (data['ip'],data['port'])!=(record['ip'],record['port']):return
        if data['profile_id']==record['id']:return
        if data['profile_id'] in self._leases:raise RuntimeError('An owned connection cannot be rebound')
        # Keep the guard inode and original profile reference intact: another
        # backend may still possess its genuine lease and need to release it.
        old=data['profile_id']
        self.forget_cached(old)
        self.links[record['id']]=self.empty(phase='unknown',intent='uncertain',error='previous_session_unreconciled')

    def apply_refresh(self, record, link, sample, observations):
        """Publish only fresh samples for the generation actually read, never cached ones."""
        if sample['outcome'] != 'success' or not sample['network_attempted']:
            return
        with self.service.lock:
            snapshot = observations.get(self)
            if snapshot is None or self.marker_data(with_identity=True) != snapshot:
                raise AlpacaError('connection_record_changed_during_observation')
            reading = sample['last_success']
            if reading['value'] is False:
                self._clear(record['id'], expected_record=snapshot)
                link.update(intent='none', phase='idle', error=None)
            elif link['intent'] == 'local_confirmed':
                self._renew(record, link)
            elif link['intent'] == 'none':
                link['intent'] = 'uncertain' if snapshot[0] else 'external'
            link.update(connected=reading['value'], observed_at=reading['received_at'], source=sample['source'])

    def _clear(self, key, *, expected_record=None):
        # Direct cleanup takes its snapshot here. Deferred callers always
        # supply the exact generation bound to their earlier observation.
        if expected_record is None:
            expected_record = self.marker_data(with_identity=True)
        fd = directory_fd(self.service.directory)
        try:
            try:raw = os.open(self.marker_name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            except FileNotFoundError:
                if expected_record != (None, None):
                    raise ValueError('Connection record disappeared during recovery')
                self._leases.pop(key,None)
                return
            with os.fdopen(raw, 'rb') as source:
                info=os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise ValueError('Invalid session marker')
                value = self._decode_marker(source.read(4097))
            if value['schema_version'] in (2, 3):
                AlpacaEndpoint(value['ip'],value['port'])
                record=self.service._record(key)
                if (value.get('ip'),value.get('port'))!=(record['ip'],record['port']):raise RuntimeError('Connection endpoint differs')
            elif value.get('profile_id') != key:raise RuntimeError('Connection ownership marker differs')
            if (value, self.marker_identity(info)) != expected_record:
                raise ValueError('Connection record changed during recovery')
            current=os.stat(self.marker_name,dir_fd=fd,follow_symlinks=False)
            if self.marker_identity(info)!=self.marker_identity(current):raise RuntimeError('Connection record changed; check again')
            self._revoke_observed_lease(self.service._record(key), self.marker_identity(info))
            os.unlink(self.marker_name, dir_fd=fd)
            try:
                os.unlink(self._observation_fence(self.marker_identity(info)), dir_fd=fd)
            except FileNotFoundError:
                pass
            os.fsync(fd)
        finally:os.close(fd)

    def require_release_custody(self, record):
        """A release can discard the only copy, even on an idle camera."""
        if self.kind != 'camera':
            return
        from .acquisition import needs_camera_preservation
        try:
            pending = needs_camera_preservation(self.service, record, self.number)
        except (OSError, ValueError) as error:
            raise AlpacaError('Cannot verify saved camera evidence. Check local storage before disconnecting.') from error
        if pending:
            raise AlpacaError('An image still needs saving. Check communication and storage, then retry Disconnect in Observe.')

    def action(self, value, *, independent_camera=False, field_accessory=None, recovery_record=None):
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
            if action == 'live_disconnect':
                # A normal hold keeps the lease usable for another save attempt.
                self.require_release_custody(record)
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
                                                        reconcile_release, recovery_record), daemon=True)
            try:self.thread.start()
            except Exception:
                self.service._end_hardware();link.update(phase='failed',error='worker_unavailable')
                self.job.update(state='complete',error='worker_unavailable')
                raise RuntimeError('Could not start the operation; no hardware requests sent') from None
        return self.service.snapshot()

    def _run(self, record, action, independent_camera=False, field_accessory=False, reconcile_release=False,
             recovery_record=None):
        key = record['id'];deadline = time.monotonic()+45
        with self.service.lock:
            link = deepcopy(self.links[key])
            epoch = self.service._epoch
        transport = None;requests = 0;mutated = False;finish_sentinel=True
        guard = releasing = None
        keep_mount_record = False
        observations = {}
        def query(member='connected', setting=None, *, sentinel=False, expected=None):
            nonlocal requests, releasing
            if self.cancel.is_set():raise AlpacaError('operator_safety_stop')
            if self.stopped or time.monotonic() >= deadline or requests >= 12:raise AlpacaError('operation_deadline')
            requests += 1;timeout = min(5, deadline-time.monotonic());tx = requests
            link['error_number'] = None
            endpoint = AlpacaEndpoint(record['ip'], record['port'])
            try:
                if setting is None:
                    path = (BASE if sentinel else self.base)+member+'?'+urlencode(
                        {'ClientID':4261,'ClientTransactionID':tx})
                    def read():
                        return _envelope(transport.get(endpoint,path,timeout),tx)
                    role = ('telescope', 0) if sentinel else (self.kind, self.number)
                    data = read_interface_envelope((self.service, record), *role, member, transport, read,
                                                   snapshot=expected, observations=observations)
                else:
                    if (self.equipment and not independent_camera and self.service._live.links.get(key,{}).get('connected') is True
                            and not self.service._live.owns(record)):
                        raise AlpacaError('unowned_telescope_connection')
                    def authority_deadline(lease, mount):
                        if (self.cancel.is_set() or self.stopped or self.service._stopped
                                or self.service._epoch != epoch):
                            raise AlpacaError('operator_safety_stop')
                        expiry = min([deadline, *(item['expires_at'] for item in (lease, mount) if item is not None)])
                        if time.monotonic() >= expiry:
                            raise AlpacaError('owner_lease_expired_or_context_lost')
                        return expiry

                    @contextmanager
                    def admit():
                        nonlocal releasing
                        with self.service.lock:
                            lease, marker = guard if guard is not None else (None, pending)
                            mount = sentinel_mount_lease if self.equipment else None
                            authority_deadline(lease, mount)
                            if lease is not None and not self.keeps_lease(record, lease):
                                raise AlpacaError('owner_lease_expired_or_context_lost')
                            if self.marker_data(with_identity=True) != marker:
                                raise AlpacaError('connection_record_changed_before_dispatch')
                            if mount is not None and not self.service._live.keeps_lease(record, mount):
                                raise AlpacaError('mount_owner_lease_expired_or_context_lost')
                            if lease is not None:
                                self.require_release_custody(record)
                                # The durable proof is consumed before release. The
                                # pinned lease still sets the deadline of this write.
                                releasing = marker = self.retire_record(marker)

                            def validate():
                                if (self.marker_data(with_identity=True) != marker
                                        or lease is not None and self._leases.get(key) is not lease
                                        or mount is not None and not self.service._live.keeps_lease(record, mount)):
                                    raise AlpacaError('connection_authority_changed_before_dispatch')
                                if lease is not None:
                                    self.require_release_custody(record)
                                return authority_deadline(lease, mount)

                            validate()
                            yield validate

                    args = ((endpoint, self.kind, self.number, setting, tx, timeout) if self.equipment
                            else (endpoint, setting, tx, timeout))
                    setter = transport.set_interface_connected if self.equipment else transport.set_connected
                    body = HTTPTransport.dispatch(transport, setter, args, admit, self.cancel)
                    data = ack(body, tx)
                if transport.closed is not True:raise AlpacaError('cleanup_failed')
                link['source'] = 'synthetic_fixture' if transport.fixture_only else 'native_http_observation'
                link['error_number'] = data['ErrorNumber']
                if data['ErrorNumber'] != 0:raise AlpacaError('alpaca_error')
                result = None if setting is not None else _property(data['Value'], 'positive' if member=='interfaceversion' else 'text' if member=='driverversion' else 'bool')
                if member=='connected' and setting is None and not sentinel:
                    link.update(connected=result, observed_at=utc())
                    if result is True:self._renew(record,link)
                return result
            finally:
                link['history'] = (link['history']+[dict(member=('telescope0.' if sentinel else '')+member, method='GET' if setting is None else 'PUT',
                    requested_value=setting, at=utc(), error_number=link['error_number'])])[-24:]
                with self.service.lock:self.job['requests'] = requests
        try:
            if action!='live_refresh' or self.equipment:transport=self.factory()
            sentinel = query(sentinel=True) if self.equipment else None
            sentinel_mount_lease = (self.service._live._leases.get(key)
                                    if sentinel is True and not independent_camera else None)
            if self.equipment:
                if recovery_record is not None:
                    if sentinel is not False:
                        raise AlpacaError('mount_connection_changed_during_recovery')
                else:
                    self._observe_mount(record,sentinel,link['source'],observations)
                if (not independent_camera and action in ('live_connect','live_disconnect') and sentinel is True
                        and not self.service._live.owns(record)):
                    raise AlpacaError('unowned_telescope_connection')
            if action == 'live_refresh':
                from .alpaca_telemetry import collect
                telemetry_record=deepcopy(record)
                if self.equipment:
                    telemetry_record['alpaca']['interfaces']=[d for d in record['alpaca']['interfaces'] if d['device_type']==self.kind and d['number']==self.number]
                result = collect(telemetry_record, service=self.service, observations=observations, client_factory=self.service._setup.client_factory,
                    previous=self.samples.get(key), cancel=self.cancel, deadline=deadline,
                    progress=lambda stage, count: None, dashboard=not self.equipment, equipment=self.equipment)
                requests += result['requests']
                if self.equipment:
                    group = next(iter(result['groups']),None)
                    sample = group['properties']['connected'] if group else None
                    if sample and not group['connection_lost']:
                        self.apply_refresh(record, link, sample, observations)
                    if not sample or sample['outcome']!='success' or group['connection_lost']:
                        link.update(connected=None,phase='unknown',intent='uncertain',error='connection_read_failed')
                telescope = next((g for g in result['groups'] if g['device_type']=='telescope'), None)
                if telescope:
                    readings = telescope['properties'];sample = readings['connected']
                    if sample['outcome']=='success' and not telescope['connection_lost']:
                        self.apply_refresh(record, link, sample, observations)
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
                self._mark(key, provenance='pending_connect')
                pending = self.marker_data(with_identity=True)
                link['intent']='uncertain';mutated=True
                # A missing Camera 0 reply stops control. It need not erase a
                # separately confirmed mount's history. Pin that generation
                # across the setter and the two independent checks below.
                mount = self.service._live
                prior_mount = (mount._leases.get(key) if independent_camera
                               and self.kind == 'camera' and self.number == 0
                               and sentinel is True and mount.owns(record) else None)
                try:
                    query(setting=True)
                except Exception as failure:
                    try:
                        if (query() is False and prior_mount is not None
                                and isinstance(failure, OSError)
                                and query(sentinel=True, expected=observations[mount]) is True
                                and self.marker_data(with_identity=True) == pending):
                            keep_mount_record = mount.keeps_lease(record, prior_mount)
                    except Exception:
                        pass  # Preserve the original error and quarantine both links.
                    raise
                if query() is not True:raise AlpacaError('connect_readback_failed')
                _, confirmed = self._update_marker(pending, dict(pending[0], provenance='confirmed'))
                self._grant(record, expected=confirmed)
                link['intent']='local_confirmed'
            else:
                expected_record = recovery_record if recovery_record is not None else self.marker_data(with_identity=True)
                if query(expected=expected_record) is False:
                    self._clear(key, expected_record=observations[self]);link['intent']='none'
                elif recovery_record is not None:
                    raise AlpacaError('connection_not_released_during_recovery')
                elif action == 'live_disconnect':
                    if not self._lease_valid(record) or link['intent']!='local_confirmed':
                        raise AlpacaError('owner_lease_expired_or_context_lost')
                    releasing = expected_record
                    lease = self._leases[key]
                    guard = (lease, releasing)
                    mutated=True;link['intent']='uncertain'
                    link.pop('release_verification', None)
                    try:
                        query(setting=False)
                    except Exception as error:
                        missing_reply = ((transport.fixture_only or transport.progress.write_started)
                                         and transport.closed is True
                                         and (isinstance(error, (TimeoutError, ConnectionError))
                                              or isinstance(error, AlpacaError)
                                              and str(error) in ('invalid_ack', 'truncated_response')))
                        try:
                            released = query(expected=releasing) is False
                        except Exception:
                            released = False
                        if released:
                            self._clear(key, expected_record=releasing)
                            link['intent'] = 'none'
                        # Only normal Camera 0 session teardown may finish on
                        # this proof. Arm and accessory paths retain their guards.
                        if not (reconcile_release and missing_reply and released):
                            raise
                        link['release_verification']='disconnected_after_missing_reply'
                    else:
                        if query(expected=releasing) is not False:raise AlpacaError('disconnect_readback_failed')
                        self._clear(key, expected_record=releasing);link['intent']='none'
                elif link['intent'] != 'local_confirmed':
                    # A passive observation cannot create evidence that this
                    # backend sent a setter or may later release the connection.
                    link['intent']='uncertain' if self.marker.exists() else 'external'
            if self.equipment and finish_sentinel:
                final_mount=query(sentinel=True)
                if final_mount is not sentinel:
                    self._quarantine_mount(key)
                    self._record_uncertainty(key)
                    self._leases.pop(key,None)
                    link.update(phase='safety_stop',intent='uncertain',error='telescope_connection_changed')
                elif recovery_record is None:self._observe_mount(record,final_mount,link['source'],observations)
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
                if not (independent_camera and self.number==1):
                    self._quarantine_mount(key, keep_record=keep_mount_record)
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

    def _quarantine_mount(self, key, *, keep_record=False):
        with self.service.lock:
            self.service._live._leases.pop(key,None)
            mount = self.service._live.links.setdefault(key,self.empty())
            mount.update(phase='unknown',intent='uncertain',connected=None,error='equipment_connection_side_effect')
            # Never grant live authority here. A surviving record can only
            # be reconciled through the supervised idle recovery checks.
            if not keep_record:
                self.service._live._record_uncertainty(key)

    def _observe_mount(self, record, connected, source, observations):
        """Retain a sentinel as an observation; never adopt another backend's link."""
        owner=self.service._live;key=record['id']
        with self.service.lock:
            snapshot = observations.get(owner)
            if snapshot is None or owner.marker_data(with_identity=True) != snapshot:
                raise AlpacaError('connection_record_changed_during_observation')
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
                owner._record_uncertainty(key)
                raise AlpacaError('telescope_connection_lost')
            else:
                owner._clear(key, expected_record=snapshot)
                mount.update(intent='none',phase='idle',error=None)

    def shutdown(self):
        self.stopped=True
        self.cancel.set()
        self._leases.clear()
        # No implicit hardware cleanup; an unresolved marker survives restart.

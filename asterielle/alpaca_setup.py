# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""User-initiated management and read-only telemetry. One bounded worker, no controls."""
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
import re
from threading import Event, RLock, Thread
import time
import uuid

from .alpaca import AlpacaClient, AlpacaEndpoint, ReadPermit, MANAGEMENT, confirmation_token
from .alpaca_discovery import discover

ACTIONS = {'find_alpaca': {'action'}, 'verify_alpaca': {'action', 'ip', 'port'},
           'reverify_alpaca': {'action', 'id'}, 'cancel_discovery': {'action', 'job_id'},
           'remember_alpaca': {'action', 'candidate_id', 'name'},
           'refresh_telemetry': {'action', 'id'}}
ERRORS = {
    'connection_refused': 'The address responded, but the Alpaca port refused the connection. Check the port and Seestar Alpaca setting.',
    'network_unreachable': 'The network could not reach this address. Check Station Mode and the computer’s Wi-Fi network.',
    'timeout': 'The service did not finish responding before the deadline. Check the address, Wi-Fi and service, then explicitly test again.',
    'network_permission_denied': 'This environment does not permit the network connection. Review local network permissions.',
    'discovery_unavailable': 'UDP discovery is unavailable in this environment. Verify a numeric IP address manually instead.',
    'discovery_timeout': 'No Alpaca discovery replies arrived. Broadcasts may be blocked, or the service may be unavailable. Try manual IP verification.',
    'identity_changed': 'The endpoint advertised different equipment. Check the telescope identity in Setup.',
    'unsupported_api_version': 'The service did not advertise Alpaca API version 1. This client cannot qualify it.',
    'alpaca_error': 'The service returned an Alpaca management error. HTTP success alone does not verify the API.',
    'not_connected': 'The management service reported a not-connected error. No connection setter was sent.',
    'not_implemented': 'A required management operation is not implemented by this service.',
    'persistence_failed': 'The verification finished, but the saved profile could not be updated. Existing data is preserved; reload before retrying.',
    'invalid_http_response': 'The endpoint did not return a valid HTTP response. Check the address and Alpaca port.',
    'cancelled': 'Cancelled. No further telescope requests will be sent.',
}


def utc():
    return datetime.now(timezone.utc).isoformat()


def guidance(error):
    return ERRORS.get(error, 'The HTTP or Alpaca response could not be validated. Check the address and port; do not assume Alpaca is disabled.')


def identity(interfaces):
    matches = set()
    for interface in interfaces:
        match = re.search(r'\bSeestar (S30 Pro|S50 Pro|S30|S50)(?=$|_|\s+(?:Telephoto|Wide Angle|Telescope|Camera|Focuser|Filter Wheel|Switch)\b)', interface['name'])
        if match:
            matches.add('Seestar ' + match[1])
    return next(iter(matches)) if len(matches) == 1 else None


class AlpacaSetup:
    def __init__(self, service, *, discoverer=discover, client_factory=AlpacaClient):
        self.service, self.discoverer, self.client_factory = service, discoverer, client_factory
        self.lock = RLock()
        self.job = None
        self.cancel = Event()
        self.thread = None
        self.stopped = False
        self.current = {}
        self.telemetry = {}

    def telemetry_for(self, record, verified):
        from .alpaca_telemetry import view
        with self.lock:
            return view(record, self.telemetry.get(record['id']), verified=verified)

    def forget(self, key, record=None):
        with self.lock:
            self.telemetry.pop(key, None)
            if record and record['source']=='alpaca':
                endpoint=(record['ip'],record['port']);self.current.pop(endpoint,None)
                if self.job:
                    if self.job.get('record_id')==key:self.job=None
                    else:self.job['results']=[r for r in self.job['results'] if (r['ip'],r['port'])!=endpoint]

    def view(self):
        with self.lock:
            return deepcopy(self.job)

    def current_for(self, ip, port):
        with self.lock:
            return deepcopy(self.current.get((ip, port)))

    def management_fresh(self, record):
        current = self.current_for(record['ip'], record['port'])
        age = (datetime.now(timezone.utc) -
               datetime.fromisoformat(record['alpaca']['last_verified_at'])).total_seconds()
        return bool(current and current['management_verified'] and 0 <= age < 300)

    def busy_for(self, key):
        with self.lock:
            return bool(self.job and self.job.get('record_id') == key and self.job['state'] in ('running', 'cancelling'))

    def action(self, value, *, preserve_inventory=False):
        action = value['action']
        if preserve_inventory and action != 'reverify_alpaca':
            raise ValueError('Matching inventory requires a saved endpoint verification')
        if set(value) != ACTIONS[action]:
            raise ValueError('Invalid Alpaca setup fields')
        if action == 'remember_alpaca':
            with self.service.lock, self.lock:
                if self.service._resetting:raise RuntimeError('Configuration reset pending')
                if not self.job or self.job['state'] != 'complete':
                    raise ValueError('Complete a management verification first')
                result = next((item for item in self.job['results'] if item['candidate_id'] == value['candidate_id']), None)
                if not result or not result['management_verified']:
                    raise ValueError('Only a successfully verified candidate can be remembered')
                self.service.remember_alpaca(result, value['name'])
            return self.service.snapshot()
        if action == 'cancel_discovery':
            with self.lock:
                if not self.job or value['job_id'] != self.job['id']:
                    raise ValueError('Unknown setup operation')
                if self.job['state'] == 'running':
                    self.cancel.set()
                    self.job.update(state='cancelling', stage='Cancelling after the bounded active request…')
            return self.service.snapshot()
        endpoint, key, record = None, None, None
        with self.service.lock, self.lock:
            if self.service._resetting:raise RuntimeError('Configuration reset pending')
            if self.service._live.busy() or self.service._equipment.busy() or self.service._motion.unsafe():
                raise RuntimeError('A live connection or dashboard read is already running')
            expected = None
            if action == 'verify_alpaca':
                endpoint = AlpacaEndpoint(value['ip'], value['port'])
            elif action in ('reverify_alpaca', 'refresh_telemetry'):
                record = self.service._record(value['id'])
                if record['source'] != 'alpaca':
                    raise ValueError('Alpaca profile required')
                endpoint = AlpacaEndpoint(record['ip'], record['port'])
                key = record['id']
                if preserve_inventory:
                    expected = deepcopy(record['alpaca']['interfaces'])
                if action == 'refresh_telemetry':
                    current = self.current.get((endpoint.host, endpoint.port))
                    age = (datetime.now(timezone.utc) - datetime.fromisoformat(record['alpaca']['last_verified_at'])).total_seconds()
                    if not current or not current['management_verified'] or age >= 300:
                        raise PermissionError('Reverify this Alpaca profile before refreshing telemetry')
                    record = deepcopy(record)
            if self.stopped:
                raise RuntimeError('Telescope setup stopped')
            if self.job and self.job['state'] in ('running', 'cancelling'):
                raise RuntimeError('A discovery, verification or telemetry refresh is already running')
            self.service._begin_hardware(read_only=True)
            self.cancel = Event()
            telemetry = action == 'refresh_telemetry'
            if endpoint and not telemetry:self.current.pop((endpoint.host,endpoint.port),None)
            self.job = {'id': str(uuid.uuid4()), 'state': 'running',
                        'kind': 'telemetry' if telemetry else 'management',
                        'stage': 'Reading device telemetry…' if telemetry else 'Looking for Alpaca discovery replies…' if endpoint is None else 'Verifying management API…',
                        'results': [], 'error': None, 'guidance': None, 'record_id': key,
                        'started_at': utc(), 'requests': 0}
            target = self._run_telemetry if telemetry else self._run
            args = (self.job['id'], record, self.cancel) if telemetry else (self.job['id'], endpoint, key, self.cancel, expected)
            self.thread = Thread(target=target, args=args, daemon=True)
            try:self.thread.start()
            except Exception:
                self.service._end_hardware()
                self.job.update(state='complete',error='worker_unavailable')
                raise RuntimeError('Could not start the operation; no hardware requests sent') from None
        return self.service.snapshot()

    def _run_telemetry(self, job_id, record, cancel):
        from .alpaca_telemetry import collect, groups_for
        key = record['id']
        with self.lock:
            previous = deepcopy(self.telemetry.get(key))
        try:
            result = collect(record, service=self.service, client_factory=self.client_factory, previous=previous,
                             cancel=cancel, deadline=time.monotonic() + 45,
                             progress=lambda stage, requests: self._publish(job_id, stage=stage, requests=requests))
            error = result['outcome'] if result['outcome'] not in ('complete', 'no_interfaces') else None
        except Exception:
            error = 'telemetry_failed'
            result = previous or dict(groups=groups_for(record), requests=0, started_at=utc())
            with self.lock:
                requests = self.job['requests'] if self.job and self.job['id'] == job_id else 0
            result.update(outcome=error, requests=requests, started_at=utc(), finished_at=utc())
            for group in result['groups']:
                for reading in group['properties'].values():
                    reading.update(outcome=error, error_number=None, source='not_observed', network_attempted=False,
                                   attempted_at=None, client_transaction_id=None, server_transaction_id=None)
        with self.service.lock, self.lock:
            self.service._end_hardware()
            if self.stopped or not self.job or self.job['id'] != job_id:
                return
            if result:
                self.telemetry[key] = result
            self.job.update(state='cancelled' if cancel.is_set() else 'complete',
                            stage='Telemetry refresh finished', requests=result['requests'] if result else 0,
                            error=error, guidance=guidance(error) if error else None)

    def _publish(self, job_id, **fields):
        with self.lock:
            if not self.stopped and self.job and self.job['id'] == job_id:
                self.job.update(fields)

    def _verify(self, endpoint, cancel, deadline, job_id):
        result = {'candidate_id': str(uuid.uuid4()), 'ip': endpoint.host, 'port': endpoint.port,
                  'name': 'Alpaca telescope', 'model': None, 'interfaces': [], 'api_versions': [], 'server': {},
                  'attempted_at': utc(), 'verified_at': None, 'service_reachable': None,
                  'management_verified': False, 'device_connected': None, 'control_ready': False,
                  'error': None, 'guidance': None, 'source': 'not_observed', 'error_number': None}
        paths = tuple(MANAGEMENT.values())
        # Scope count is part of the token, so bind to precisely these three GETs.
        permit = ReadPermit(endpoint, paths, True, confirmation_token(endpoint, paths, 3), 3)
        with self.client_factory(endpoint, permit=permit) as client:
            for label, operation in (('advertised interfaces', client.discover), ('server description', client.description), ('API versions', client.api_versions)):
                remaining = deadline - time.monotonic()
                if cancel.is_set() or remaining <= 0:
                    result['error'] = 'cancelled' if cancel.is_set() else 'timeout'
                    break
                client.timeout = min(5, remaining)
                self._publish(job_id, stage=f'Checking {label} at {endpoint.host}:{endpoint.port}…')
                response = operation()
                with self.lock:
                    self.job['requests'] += int(response.network_attempted)
                result['source'] = response.source
                if response.outcome != 'success':
                    result['error'] = response.outcome
                    result['error_number'] = response.error_number
                    if response.outcome in ('connection_refused', 'network_unreachable', 'network_permission_denied'):
                        result['service_reachable'] = False
                    elif response.outcome not in ('timeout', 'transport_error'):
                        result['service_reachable'] = True
                    break
                result['service_reachable'] = True
                if label == 'advertised interfaces':
                    result['interfaces'] = [asdict(device) for device in response.value]
                elif label == 'API versions':
                    result['api_versions'] = list(response.value)
                    if 1 not in response.value:
                        result['error'] = 'unsupported_api_version'
                        break
                else:
                    result['server'] = response.value
        if cancel.is_set():
            result['error'] = 'cancelled'
        if not result['error']:
            result.update(management_verified=True, verified_at=utc())
            result['model'] = identity(result['interfaces'])
            result['name'] = result['model'] or result['server'].get('ServerName') or 'Alpaca telescope'
        else:
            result['guidance'] = guidance(result['error'])
        return result

    def _run(self, job_id, endpoint, key, cancel, expected=None):
        results = []
        error = None
        deadline = time.monotonic() + (20 if endpoint else 35)
        try:
            if endpoint:
                endpoints = [endpoint]
            else:
                discovered = self.discoverer(cancel=cancel)
                endpoints = discovered['endpoints'][:4]
                if not endpoints:
                    error = discovered['outcome']
            for candidate in endpoints:
                if cancel.is_set() or time.monotonic() >= deadline:
                    break
                result=self._verify(candidate, cancel, deadline, job_id)
                if expected is not None and result['management_verified']:
                    def hardware_signature(items):
                        return sorted((device['device_type'], device['number'], device['name']) for device in items)
                    if hardware_signature(result['interfaces']) != hardware_signature(expected):
                        result.update(management_verified=False, verified_at=None, error='identity_changed',
                                      guidance=guidance('identity_changed'))
                result['discovery_method']='manual_ip' if endpoint and not key else 'saved_endpoint' if endpoint else 'alpaca_udp'
                results.append(result)
                self._publish(job_id, results=deepcopy(results))
            if cancel.is_set():
                error = 'cancelled'
            elif not results and not error:
                error = 'timeout'
            elif results and not any(item['management_verified'] for item in results):
                error = results[0]['error']
        except Exception:
            error = 'verification_failed'
        # Lock order is always service -> setup. No lock is held during network I/O.
        with self.service.lock, self.lock:
            if self.stopped or not self.job or self.job['id'] != job_id:
                self.service._end_hardware()
                return
            if cancel.is_set():
                results = []
                error = 'cancelled'
            for item in results:
                self.current[(item['ip'], item['port'])] = deepcopy(item)
                while len(self.current)>64:self.current.pop(next(iter(self.current)))
            if key:
                try:
                    self.service.record_alpaca_verification(key, results[0] if results else None,
                                                            self.job['started_at'], error)
                except (ValueError, OSError, RuntimeError):
                    error = 'persistence_failed'
            self.service._end_hardware()
            self.job.update(state='cancelled' if error == 'cancelled' else 'complete', stage='Verification finished',
                            results=results, error=error, guidance=guidance(error) if error else None)

    def shutdown(self):
        with self.lock:
            self.stopped = True
            self.cancel.set()

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local IPv4 preferences and explicit authenticated HTTP/HTTPS LAN access.

No router changes or network probes. Certificate provisioning is a separate local module.
"""
from collections import deque
import hashlib
import hmac
from http.cookies import SimpleCookie, CookieError
import ipaddress
import secrets
import socket
import struct
from threading import Lock
import time


def interfaces():
    """Linux ioctl reads local interface configuration; never opens a connection."""
    result=[dict(name='Localhost',address='127.0.0.1')]
    try:
        import fcntl
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
            for _,name in socket.if_nameindex()[:64]:
                try:
                    address=socket.inet_ntoa(fcntl.ioctl(sock.fileno(),0x8915,struct.pack('256s',name.encode()[:15]))[20:24])
                    ip=ipaddress.IPv4Address(address)
                    if not (ip.is_loopback or ip.is_unspecified or ip.is_multicast):result.append(dict(name=name,address=address))
                except (OSError,ValueError):continue
    except (ImportError,OSError):pass
    return result


def validate_listener(value):
    if value=={'mode':'loopback','address':'127.0.0.1'}:
        value=dict(value,port=8765,all_confirmed=False)
    old={'mode','address','port','all_confirmed'}
    # AJ LAN intent always migrates to HTTPS; adding HTTP is never an implicit downgrade.
    if isinstance(value,dict) and set(value)==old:
        value=dict(value,protocol='http' if value['mode']=='loopback' else 'https',http_acknowledged=False,certificate_id=None)
    if not isinstance(value,dict) or set(value)!=old|{'protocol','http_acknowledged','certificate_id'}:raise ValueError('Invalid listener settings')
    if type(value['port']) is not int or not 1024<=value['port']<=65535:raise ValueError('Listening port must be 1024–65535')
    if type(value['all_confirmed']) is not bool or type(value['address']) is not str:raise ValueError('Invalid listening address')
    try:address=ipaddress.IPv4Address(value['address'])
    except ipaddress.AddressValueError:raise ValueError('Use a local numeric IPv4 address') from None
    if str(address)!=value['address'] or address.is_multicast or str(address)=='255.255.255.255' or address.is_reserved:raise ValueError('Use a local unicast IPv4 address')
    mode=value['mode']
    matches=(mode=='loopback' and str(address)=='127.0.0.1' or
             mode=='interface' and not (address.is_loopback or address.is_unspecified) or
             mode=='all' and str(address)=='0.0.0.0' and value['all_confirmed'])
    if not matches:raise ValueError('Listening mode/address mismatch; all interfaces requires explicit confirmation')
    if value['protocol'] not in ('http','https') or type(value['http_acknowledged']) is not bool:raise ValueError('Choose Local Only, LAN HTTP or LAN HTTPS')
    if mode!='loopback' and value['protocol']=='http' and value['http_acknowledged'] is not True:
        raise ValueError('LAN HTTP requires explicit acknowledgement: authentication and telescope requests are unencrypted')
    identifier=value['certificate_id']
    if identifier is not None:
        import re
        if type(identifier) is not str or not re.fullmatch('[0-9a-f]{32}',identifier):raise ValueError('Invalid certificate version')
    return dict(value)


def required_addresses(value,local=None):
    local=interfaces() if local is None else local
    if value['mode']=='all':return sorted({a['address'] for a in local}|{'127.0.0.1'})
    return [value['address']]


def startup_listener(value,*,tls=False,addresses=None):
    value=validate_listener(value)
    addresses=interfaces() if addresses is None else addresses
    if value['mode']=='interface' and value['address'] not in {a['address'] for a in addresses}:raise ValueError('Selected address is not currently assigned locally; choose another interface or use --bind 127.0.0.1')
    if value['protocol']=='https' and not tls:raise ValueError('HTTPS is not ready. Generate a certificate in local Settings; HTTP fallback is disabled.')
    if value['mode']!='loopback' and value['protocol']=='http' and tls:raise ValueError('HTTP preference and TLS startup override disagree; explicitly choose HTTPS instead')
    return value


def snapshot(server,saved):
    saved=validate_listener(saved)
    fallback=dict(mode='loopback',address='127.0.0.1',port=server.server_port,all_confirmed=False)
    current=validate_listener(getattr(server,'listener_config',fallback))
    current['protocol']='https' if getattr(server,'tls_enabled',False) else 'http'
    local=interfaces();scheme=current['protocol']
    hosts=[a['address'] for a in local if a['address']!='127.0.0.1'] if current['mode']=='all' else [current['address']]
    hosts=getattr(server,'accessible_hosts',hosts)
    proposed=getattr(server,'certificate_names',None) or required_addresses(saved,local)
    if saved['mode']!='loopback':proposed=[a for a in proposed if a!='127.0.0.1']
    allowed=getattr(server,'allowed_hosts',None)
    return dict(current=current,saved=saved,interfaces=local,
                restart_required=any(current[k]!=saved[k] for k in ('mode','address','port','protocol')) or (saved['protocol']=='https' and current['certificate_id']!=saved['certificate_id']),
                urls=[f'{scheme}://{host}:{current["port"]}' for host in hosts if host!='0.0.0.0' and (allowed is None or f'{host}:{current["port"]}' in allowed)],
                proposed_urls=[f'{saved["protocol"]}://{host}:{saved["port"]}' for host in proposed],
                tls=getattr(server,'tls_enabled',False),authentication=bool(getattr(server,'access',None)),
                lan_prerequisite='All LAN modes require authentication. HTTP is unencrypted and needs explicit consent. HTTPS never falls back to HTTP.')


class Access:
    """Per-process access code and bounded browser grants. Only trusted hashes persist."""
    cookie='__Host-OpenSeestar'
    def __init__(self,code,*,clock=time.monotonic,secure=True,port=None,trust_directory=None):
        self.secure=secure;self.cookie='__Host-OpenSeestar' if secure else 'OpenSeestarHTTP'
        if port is not None and port!=8765:
            # A host's cookie jar is shared across ports.
            self.cookie+=f'-{port}'
        self.code_hash=hashlib.sha256(code.encode()).digest();self.clock=clock
        self.sessions={};self.attempts=deque();self.lock=Lock();self.mobile={};self.mobile_issues=deque()
        from .trusted_browsers import TrustedBrowsers
        self.trusted = TrustedBrowsers(trust_directory) if secure and trust_directory is not None else None
    def _digest(self,token):return hashlib.sha256(token.encode()).digest()
    def _allowed_digest(self,digest,now):
        return self.sessions.get(digest,0)>now or bool(self.trusted and self.trusted.remaining(digest))

    def _grant(self,now,remember):
        token=secrets.token_urlsafe(32)
        digest=self._digest(token)
        if remember:
            if self.trusted is None:
                return None,'trust_unavailable'
            try:
                if not self.trusted.remember(digest):
                    return None,'trust_limit'
            except OSError:
                return None,'trust_unavailable'
            return token,None
        self.sessions={key:expiry for key,expiry in self.sessions.items() if expiry>now}
        if len(self.sessions)>=16:
            return None,'session_limit'
        self.sessions[digest]=now+8*3600
        return token,None

    def _confirm_code(self, code, now):
        while self.attempts and self.attempts[0] <= now-60:
            self.attempts.popleft()
        if len(self.attempts) >= 10:
            return 'rate_limited'
        self.attempts.append(now)
        if (not isinstance(code, str) or not code.isascii() or len(code) > 128
                or not hmac.compare_digest(self._digest(code), self.code_hash)):
            return 'denied'
        return None

    def login(self, code, *, remember=False):
        with self.lock:
            now = self.clock()
            error = self._confirm_code(code, now)
            return (None, error) if error else self._grant(now, remember)

    def confirm_owner(self, header, code):
        """Require a current session and its owner's access code for protected setup."""
        token = self.token(header)
        with self.lock:
            now = self.clock()
            if not token or not self._allowed_digest(self._digest(token), now):
                return 'denied'
            return self._confirm_code(code, now)

    def issue_mobile(self,header,origin):
        """Authenticated, short-lived delegation; never store the bearer token."""
        parent=self.token(header)
        with self.lock:
            now=self.clock();digest=self._digest(parent) if parent else None
            if not self.secure or not self._allowed_digest(digest,now):return None,'denied'
            while self.mobile_issues and self.mobile_issues[0]<=now-60:self.mobile_issues.popleft()
            if len(self.mobile_issues)>=10:return None,'rate_limited'
            self.mobile_issues.append(now)
            self.mobile={k:v for k,v in self.mobile.items() if v['expires']>now and v['parent']!=digest and self._allowed_digest(v['parent'],now)}
            token=secrets.token_urlsafe(32)
            self.mobile[self._digest(token)]={'expires':now+120,'parent':digest,'origin':origin}
            return token,None
    def cancel_mobile(self,header):
        parent=self.token(header)
        with self.lock:
            digest=self._digest(parent) if parent else None
            if not self.secure or not self._allowed_digest(digest,self.clock()):return False
            self.mobile={key:value for key,value in self.mobile.items() if value['parent']!=digest}
            return True
    def redeem_mobile(self,token,origin,*,remember=False):
        with self.lock:
            now=self.clock()
            while self.attempts and self.attempts[0]<=now-60:self.attempts.popleft()
            if len(self.attempts)>=10:return None,'rate_limited'
            self.attempts.append(now)
            if not self.secure or not isinstance(token,str) or not token.isascii() or len(token)!=43:return None,'denied'
            digest=self._digest(token);record=self.mobile.get(digest)
            if not record or record['origin']!=origin:return None,'denied'
            # Atomic consume before session creation; parallel redemption cannot win twice.
            self.mobile.pop(digest,None)
            if record['expires']<=now or not self._allowed_digest(record['parent'],now):return None,'denied'
            return self._grant(now,remember)
    def token(self,header):
        try:
            cookie=SimpleCookie();cookie.load(header or '')
            token=cookie[self.cookie].value
            return token if token.isascii() and len(token)<=128 else None
        except (CookieError,KeyError,TypeError):return None
    def allowed(self,header):
        token=self.token(header)
        with self.lock:return bool(token and self._allowed_digest(self._digest(token),self.clock()))
    def logout(self,header):
        token=self.token(header)
        with self.lock:
            if token:
                digest=self._digest(token)
                if self.trusted:
                    self.trusted.revoke(digest)
                self.sessions.pop(digest,None)

    def set_cookie(self,token):
        age = 28800 if token else 0
        if token and self.trusted:
            with self.lock:
                age = self.trusted.remaining(self._digest(token)) or age
        return f'{self.cookie}={token}; '+('Secure; ' if self.secure else '')+f'HttpOnly; SameSite=Strict; Path=/; Max-Age={age}'

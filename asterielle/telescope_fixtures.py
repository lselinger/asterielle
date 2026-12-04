# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Original in-memory telescope simulation. No socket, credential or real signature.

Protocol envelopes follow the existing independent synthetic authentication schema.
These replies are not captured device data or firmware compatibility evidence.
"""
import json
from threading import RLock
from .native_authentication import Algorithm, request, Challenge, Signature
from .handshake import Method

OUTCOMES=('success','authentication_rejected','transport_failure','cleanup_failure')


class FixtureSigner:
    fixture_only=True
    algorithm=Algorithm.RSA_PKCS1V15_SHA1
    signature_size=256
    synthetic_key_handle='openseestar-ui-fixture-no-private-key'
    def __init__(self):self.closed=False
    def sign(self,message):
        if self.closed:raise ValueError('Synthetic signer closed')
        return b'\xa5'*256  # Explicit noncryptographic protocol stub.
    def close(self):self.closed=True


class FixtureTransport:
    fixture_only=True
    def __init__(self,challenge,outcome='success'):
        if outcome not in OUTCOMES:raise ValueError('Unknown simulation outcome')
        self._challenge=Challenge(challenge.encode(),1);self._outcome=outcome
        self._index=0;self._pending=b'';self._opened=self._closed=False;self._lock=RLock()
    def open(self,timeout):
        with self._lock:
            if self._opened or self._closed:raise OSError('One fixture connection only')
            if self._outcome=='transport_failure':raise OSError('Synthetic connection unavailable')
            self._opened=True
    def write(self,data,timeout):
        with self._lock:
            if not self._opened or self._closed or self._pending or self._index>=4:raise OSError('Fixture order')
            method=(Method.CHALLENGE,Method.AUTHENTICATION,Method.VERIFICATION,Method.STATUS)[self._index]
            index=self._index+1
            expected=(request(method,index,challenge=self._challenge,signature=Signature(b'\xa5'*256))
                      if method is Method.AUTHENTICATION else request(method,index))
            if data!=expected:raise ValueError('Fixture canonical request required')
            result=({'str':self._challenge.data.decode()},0,{'is_verified':True},{})[self._index]
            value={'jsonrpc':'2.0','id':index,'method':method.value,'code':0,'result':result}
            if method is Method.AUTHENTICATION and self._outcome=='authentication_rejected':
                value={'jsonrpc':'2.0','id':index,'method':method.value,'code':1,'error':'Synthetic rejection'}
            self._pending=json.dumps(value,separators=(',',':')).encode()+b'\r\n'
            self._index+=1
            return len(data)
    def read(self,size,timeout):
        with self._lock:
            if self._closed:return b''
            value=self._pending[:size];self._pending=self._pending[size:];return value
    def close(self):
        with self._lock:
            if self._outcome=='cleanup_failure':raise OSError('Synthetic cleanup failure')
            self._closed=True;self._pending=b'';self._challenge=None

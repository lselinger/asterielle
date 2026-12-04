# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Original offline authentication structures. No key loader, crypto backend or I/O.

Candidate wire behavior is attributed in docs/native-authentication.md. Provider
contracts delegate cryptography; shape validation never proves a valid signature.
"""
import base64
from dataclasses import dataclass, field
from enum import Enum
import json
from typing import Protocol
from .handshake import Method
from .protocol_profiles import ProfileID, status_frame
from .seestar_protocol import (_check_depth, _integer, _float, _object,
                               _reject_constant, _Rejected, _decode, Message, Category)

MAX_CHALLENGE_BYTES = 1024
MAX_SIGNATURE_BYTES = 1024
MAX_FRAME_BYTES = 8192


class Algorithm(str, Enum):
    RSA_PKCS1V15_SHA1 = 'rsa-pkcs1v15-sha1'


class AuthError(ValueError):
    """Fixed diagnostic only; never exception text from signer or peer."""
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Challenge:
    data: bytes = field(repr=False)
    request_id: int

    def __post_init__(self):
        if (type(self.data) is not bytes or not 1 <= len(self.data) <= MAX_CHALLENGE_BYTES
                or type(self.request_id) is not int or not 1 <= self.request_id <= 4):
            raise AuthError('malformed_challenge')
        try:
            self.data.decode('utf-8', errors='strict')
        except UnicodeError:
            raise AuthError('malformed_challenge') from None


@dataclass(frozen=True)
class Signature:
    data: bytes = field(repr=False)

    def __post_init__(self):
        if type(self.data) is not bytes or not 128 <= len(self.data) <= MAX_SIGNATURE_BYTES:
            raise AuthError('invalid_signature')


class SigningProvider(Protocol):
    algorithm: Algorithm
    signature_size: int
    fixture_only: bool
    def sign(self, message: bytes) -> bytes: ...


def validate_provider(provider):
    if provider is None:
        raise AuthError('missing_credentials')
    try:
        algorithm,size,sign = provider.algorithm,provider.signature_size,provider.sign
    except Exception:
        raise AuthError('signing_failed') from None
    if algorithm is not Algorithm.RSA_PKCS1V15_SHA1:
        raise AuthError('unsupported_algorithm')
    if type(size) is not int or not 128 <= size <= MAX_SIGNATURE_BYTES:
        raise AuthError('invalid_signature_size')
    if not callable(sign):
        raise AuthError('signing_failed')
    return size


def sign_challenge(challenge, provider):
    if type(challenge) is not Challenge:
        raise AuthError('malformed_challenge')
    size = validate_provider(provider)
    try:
        value = provider.sign(challenge.data)  # Exact UTF-8 bytes, no normalization.
    except Exception:
        raise AuthError('signing_failed') from None
    if type(value) is not bytes or len(value) != size:
        raise AuthError('invalid_signature')
    return Signature(value)


def _id(request_id):
    if type(request_id) is not int or not 1 <= request_id <= 4:
        raise AuthError('invalid_request_id')


def request(method, request_id, *, challenge=None, signature=None):
    """Only four reviewed methods; auth methods never get verify parameters."""
    _id(request_id)
    if type(method) is not Method:
        raise AuthError('unsupported_method')
    if method is Method.STATUS:
        if challenge is not None or signature is not None:
            raise AuthError('unexpected_auth_payload')
        return status_frame(ProfileID.VERIFY,request_id)
    data = {'id': request_id, 'method': method.value}
    if method is Method.AUTHENTICATION:
        if type(challenge) is not Challenge or type(signature) is not Signature:
            raise AuthError('missing_auth_payload')
        if challenge.request_id != request_id - 1:
            raise AuthError('correlation_error')
        data['params'] = {'sign': base64.b64encode(signature.data).decode('ascii'),
                          'data': challenge.data.decode('utf-8')}
    elif challenge is not None or signature is not None:
        raise AuthError('unexpected_auth_payload')
    return json.dumps(data,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('ascii')+b'\r\n'


@dataclass(frozen=True)
class AuthReply:
    method: Method | None = None
    request_id: int | None = None
    challenge: Challenge | None = field(default=None,repr=False)
    accepted: bool = False
    verified: bool | None = None
    issue: str | None = None
    status: Message | None = None
    event: bool = False
    session_envelope: bool = False  # Fixed shape marker only, never contents.
    ignored_setting_duplicates: int = 0


@dataclass(frozen=True)
class AuthenticationResult:
    remote_verified_claim: bool = False
    status_received: bool = False
    failure: str | None = None
    schema_verified: bool = False
    ownership_confirmed: bool = False
    failed_method: Method | None = None
    verification_basis: str | None = None
    ignored_setting_duplicates: int = 0


class _StatusPairs(list):
    """Distinguish JSON objects from arrays until paths are known."""


def _status_object(text):
    """Count exact duplicate unused settings; operational fields remain strict."""
    tree = json.loads(text,parse_int=_integer,parse_float=_float,
                      parse_constant=_reject_constant,object_pairs_hook=_StatusPairs)
    duplicates = 0
    def normalize(node,path=()):
        nonlocal duplicates
        if isinstance(node,_StatusPairs):
            result = {}
            for key,value in node:
                value = normalize(value,path+(key,))
                if key in result:
                    if (path[:2] != ('result','setting') or
                            json.dumps(result[key],sort_keys=True,allow_nan=False) !=
                            json.dumps(value,sort_keys=True,allow_nan=False)):
                        raise AuthError('malformed_response')
                    duplicates += 1
                result[key] = value
            return result
        if type(node) is list:
            return [normalize(value,path+('[]',)) for value in node]
        return node
    return normalize(tree),duplicates


def parse_reply(body, *, expected_method=None, expected_id=None):
    """Bounded untrusted frame body; no raw fields survive except hidden challenge."""
    if type(body) is not bytes or len(body) > MAX_FRAME_BYTES:
        return AuthReply(issue='malformed_response')
    contextual = expected_method is not None or expected_id is not None
    if contextual and (type(expected_method) is not Method or type(expected_id) is not int
                       or not 1 <= expected_id <= 4):
        raise ValueError('Explicit pending method and ID required')
    base = {}  # Preserve only validated method/ID when later fields fail.
    try:
        text = body.decode('utf-8',errors='strict')
        _check_depth(text,16)
        ignored_duplicates = 0
        if contextual and expected_method is Method.STATUS:
            data,ignored_duplicates = _status_object(text)
        else:
            data = json.loads(text,parse_int=_integer,parse_float=_float,
                              parse_constant=_reject_constant,object_pairs_hook=_object)
        if type(data) is not dict:
            raise AuthError('malformed_response')
        if 'Event' in data:
            if type(data['Event']) is str and not any(k in data for k in ('id','method','result','error','jsonrpc')):
                return AuthReply(event=True)
            raise AuthError('malformed_response')
        request_id = data.get('id')
        if ((data.get('jsonrpc', '2.0' if contextual else None) != '2.0')
                or type(request_id) is not int or not 1 <= request_id <= 4):
            raise AuthError('malformed_response')
        try:
            method = Method(data.get('method', expected_method.value if contextual else None))
        except (ValueError,TypeError):
            raise AuthError('unsupported_method') from None
        base = {'method':method,'request_id':request_id}
        if contextual and (method is not expected_method or request_id != expected_id):
            return AuthReply(**base,issue='correlation_error')
        if 'error' in data:
            return AuthReply(**base,issue='remote_rejected')
        code = data.get('code')
        if 'code' in data and type(code) is not int:
            raise AuthError('malformed_response')
        if 'code' in data and code != 0:
            return AuthReply(**base,issue='remote_rejected')
        result = data.get('result')
        if method is Method.AUTHENTICATION:
            if 'key_envelope' in data or (type(result) is dict and 'key_envelope' in result):
                if (type(code) is int and code == 0 and type(result) is dict
                        and type(result.get('key_envelope')) is dict and 'key_envelope' not in data):
                    return AuthReply(**base,accepted=True,session_envelope=True)
                return AuthReply(**base,issue='unsupported_session_envelope')
            # ALP accepts code==0 OR result==0. Contradictory/nonzero indicators
            # fail closed here; missing success and bool==0 are never accepted.
            result_zero = type(result) is int and result == 0
            if type(result) is int and result != 0:
                return AuthReply(**base,issue='remote_rejected')
            if 'result' in data and not (result_zero or type(result) is dict):
                raise AuthError('malformed_response')
            return AuthReply(**base,accepted=(code == 0 or result_zero),
                             issue=None if code == 0 or result_zero else 'malformed_response')
        # Some reference envelopes omit code. Accept only in an explicit pending
        # context with a validated result schema and no contradictory error/code.
        if code is None and contextual and 'code' not in data:
            code = 0
        if type(code) is not int or code != 0:
            raise AuthError('malformed_response')
        if method is Method.CHALLENGE:
            if 'key_envelope' in data or (type(result) is dict and 'key_envelope' in result):
                return AuthReply(**base,issue='unsupported_challenge_schema')
            value = result.get('str') if type(result) is dict else result
            if type(value) is not str:
                raise AuthError('malformed_challenge')
            challenge = Challenge(value.encode('utf-8',errors='strict'),request_id)
            return AuthReply(**base,challenge=challenge,accepted=True)
        if method is Method.VERIFICATION:
            verified = result.get('is_verified') if type(result) is dict else result
            if type(verified) is not bool:
                raise AuthError('malformed_response')
            return AuthReply(**base,accepted=True,verified=verified)
        if type(result) is not dict:
            raise AuthError('malformed_response')
        # Supply only the already validated pending context to the existing decoder.
        normalized = dict(data, jsonrpc='2.0', method=method.value, code=code)
        status = _decode(json.dumps(normalized,ensure_ascii=True).encode(),16)
        if status.category is not Category.DEVICE_STATUS:
            raise AuthError('malformed_response')
        return AuthReply(**base,accepted=True,status=status,
                         ignored_setting_duplicates=ignored_duplicates)
    except AuthError as error:
        return AuthReply(**base,issue=error.reason)
    except (UnicodeError,ValueError,TypeError,RecursionError,_Rejected):
        return AuthReply(**base,issue='malformed_response')


class ReplyStream:
    """Bounded CRLF parser for auth envelopes; overlimit is terminal, no recovery."""
    def __init__(self):
        self._buffer = bytearray()
        self.failed = False
        self._expected_method = self._expected_id = None

    def expect(self, method, request_id):
        if (type(method) is not Method or type(request_id) is not int or not 1 <= request_id <= 4
                or self.failed or self._buffer):
            raise AuthError('invalid_pending_request')
        self._expected_method, self._expected_id = method, request_id

    @property
    def buffered_bytes(self):
        return len(self._buffer)

    def clear(self):
        self._buffer.clear()

    def feed(self,chunk):
        if type(chunk) is not bytes or len(chunk)>4096:
            raise AuthError('transport_contract_error')
        if self.failed:
            raise AuthError('stream_failed')
        for byte in chunk:
            self._buffer.append(byte)
            if self._buffer[-2:] == b'\r\n':
                body = bytes(self._buffer[:-2]);self.clear()
                yield parse_reply(body,expected_method=self._expected_method,expected_id=self._expected_id)
            elif len(self._buffer)>MAX_FRAME_BYTES+1:
                self.clear();self.failed=True
                raise AuthError('message_limit')

    def finish(self):
        incomplete = bool(self._buffer)
        self.clear()
        return 'malformed_response' if incomplete else 'peer_closed'

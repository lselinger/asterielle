# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit-key RSA provider. No discovery, persistence, key cache or network I/O.

The optional cryptography backend is loaded only by an explicit constructor.
Never supply an existing telescope/ALP key without separate lawful authorization.
"""
import base64
import os
from pathlib import Path
import re
import stat
from threading import RLock
from .native_authentication import Algorithm, AuthError, MAX_CHALLENGE_BYTES

MAX_PEM_BYTES = 65536
MAX_PASSWORD_BYTES = 1024
_PEM = re.compile(br'-----BEGIN (PRIVATE KEY|ENCRYPTED PRIVATE KEY|RSA PRIVATE KEY)-----\r?\n'
                  br'([A-Za-z0-9+/=\r\n]+)-----END \1-----[\r\n\t ]*')


def _backend():
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
        from cryptography.exceptions import UnsupportedAlgorithm
        return hashes,serialization,padding,rsa,UnsupportedAlgorithm
    except Exception:
        raise AuthError('crypto_backend_unavailable') from None


def _options(algorithm,fixture_only,password,allow_legacy_1024):
    if algorithm is not Algorithm.RSA_PKCS1V15_SHA1:
        raise AuthError('unsupported_algorithm')
    if type(fixture_only) is not bool:
        raise AuthError('invalid_fixture_context')
    if type(allow_legacy_1024) is not bool:
        raise AuthError('invalid_legacy_compatibility_option')
    if password is not None and (type(password) is not bytes or not 1 <= len(password) <= MAX_PASSWORD_BYTES):
        raise AuthError('invalid_password')


def _pem(pem,password):
    if pem is None:
        raise AuthError('missing_credentials')
    if type(pem) is not bytes or not 1 <= len(pem) <= MAX_PEM_BYTES:
        raise AuthError('invalid_pem')
    match = _PEM.fullmatch(pem)
    if match is None:
        raise AuthError('invalid_pem')
    body = match[2].replace(b'\r',b'').replace(b'\n',b'')
    try:
        der = base64.b64decode(body,validate=True)
        if not der or base64.b64encode(der) != body:
            raise ValueError
    except ValueError:
        raise AuthError('invalid_pem') from None
    if match[1] == b'ENCRYPTED PRIVATE KEY' and password is None:
        raise AuthError('missing_password')


class RSASigner:
    """RSA-2048..8192 / exponent 65537; explicit legacy-1024 interoperability.

    Construct only with from_pem_bytes/from_pem_path. No repr/pickle exposes a key.
    close() drops its reference; neither Python nor the backend promises erasure.
    """
    __slots__ = ('__key','__size','__fixture','__lock','__hashes','__padding','__unsupported')
    algorithm = Algorithm.RSA_PKCS1V15_SHA1

    def __init__(self):
        raise AuthError('explicit_credentials_required')

    @classmethod
    def from_pem_bytes(cls,pem,*,password=None,algorithm=Algorithm.RSA_PKCS1V15_SHA1,fixture_only=False,allow_legacy_1024=False):
        _options(algorithm,fixture_only,password,allow_legacy_1024)
        _pem(pem,password)
        hashes,serialization,padding,rsa,unsupported = _backend()
        try:
            key = serialization.load_pem_private_key(pem,password=password)
        except unsupported:
            raise AuthError('unsupported_key_algorithm') from None
        except Exception:
            raise AuthError('invalid_credentials') from None
        if not isinstance(key,rsa.RSAPrivateKey):
            raise AuthError('wrong_key_type')
        allowed_size = 2048 <= key.key_size <= 8192 or (allow_legacy_1024 and key.key_size == 1024)
        if (not allowed_size or key.key_size % 256
                or key.public_key().public_numbers().e != 65537):
            raise AuthError('unsupported_rsa_parameters')
        result = object.__new__(cls)
        result.__key = key
        result.__size = key.key_size // 8
        result.__fixture = fixture_only
        result.__lock = RLock()
        result.__hashes,result.__padding,result.__unsupported = hashes,padding,unsupported
        return result

    @classmethod
    def from_pem_path(cls,path,*,password=None,algorithm=Algorithm.RSA_PKCS1V15_SHA1,fixture_only=False,allow_legacy_1024=False):
        _options(algorithm,fixture_only,password,allow_legacy_1024)
        if path is None:
            raise AuthError('missing_credentials')
        if not isinstance(path,(str,Path)) or not Path(path).is_absolute():
            raise AuthError('explicit_absolute_path_required')
        fd = None
        try:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
            fd = os.open(path,flags)
            metadata = os.fstat(fd)
            if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.geteuid()
                    or metadata.st_nlink != 1 or metadata.st_mode & 0o077):
                raise AuthError('unsafe_key_permissions')
            if not 1 <= metadata.st_size <= MAX_PEM_BYTES:
                raise AuthError('invalid_pem')
            with os.fdopen(fd,'rb') as stream:
                fd = None
                pem = stream.read(MAX_PEM_BYTES+1)
        except AuthError:
            raise
        except Exception:
            raise AuthError('credential_file_unavailable') from None
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    raise AuthError('credential_file_unavailable') from None
        return cls.from_pem_bytes(pem,password=password,algorithm=algorithm,fixture_only=fixture_only,
                                  allow_legacy_1024=allow_legacy_1024)

    @property
    def signature_size(self):
        return self.__size

    @property
    def fixture_only(self):
        return self.__fixture

    def __repr__(self):
        return '<RSASigner credentials=redacted>'

    def __reduce_ex__(self,protocol):
        raise AuthError('credential_serialization_forbidden')

    def __copy__(self):
        raise AuthError('credential_serialization_forbidden')

    def __deepcopy__(self,memo):
        raise AuthError('credential_serialization_forbidden')

    def sign(self,message):
        if type(message) is not bytes or not 1 <= len(message) <= MAX_CHALLENGE_BYTES:
            raise AuthError('invalid_challenge')
        with self.__lock:
            if self.__key is None:
                raise AuthError('credentials_closed')
            try:
                signature = self.__key.sign(message,self.__padding.PKCS1v15(),self.__hashes.SHA1())
            except self.__unsupported:
                raise AuthError('unsupported_algorithm') from None
            except Exception:
                raise AuthError('signing_failed') from None
            if type(signature) is not bytes or len(signature) != self.__size:
                raise AuthError('invalid_signature')
            return signature

    def close(self):
        with self.__lock:
            self.__key = None

    def __enter__(self):
        with self.__lock:
            if self.__key is None:
                raise AuthError('credentials_closed')
        return self

    def __exit__(self,*exc):
        self.close()

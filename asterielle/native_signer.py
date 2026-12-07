# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Private operator credential discovery and local registration.

The reference stores a path only. The signer validates the explicitly selected
key locally. Device enrollment and device trust are separate operations.
"""
import json
import os
from pathlib import Path
import stat
from uuid import uuid4

from .config_paths import directory_fd
from .seestar_protocol import _object


def credential_reference(directory):
    fd=directory_fd(directory)
    try:
        raw=os.open('native-signer.json',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
        with os.fdopen(raw,'rb') as stream:
            info=os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_uid!=os.geteuid()
                    or info.st_mode&0o077 or not 1<=info.st_size<=8192):
                raise ValueError('Private operator credential reference required')
            value=json.loads(stream.read(8193),object_pairs_hook=_object)
    finally:os.close(fd)
    if (type(value) is not dict or set(value)!={'schema_version','pem_path','allow_legacy_1024'}
            or type(value['schema_version']) is not int or value['schema_version']!=1
            or type(value['pem_path']) is not str or not 1<=len(value['pem_path'])<=4096
            or not Path(value['pem_path']).is_absolute() or '\x00' in value['pem_path']
            or type(value['allow_legacy_1024']) is not bool):
        raise ValueError('Explicit operator credential reference required')
    return Path(value['pem_path']),value['allow_legacy_1024']


def credential_configured(directory, *, host=None):
    """Recognize only the selected profile's two supported credential entries."""
    if host is not None:
        from .native_grants import grant_path
        try:
            grant_path(directory, host)
            return True
        except (OSError, ValueError):
            pass
    return any((directory / name).exists() or (directory / name).is_symlink()
               for name in ('native-signer.json', 'native-signer.pem'))


def _discover_credential(directory):
    try:
        return credential_reference(directory)
    except FileNotFoundError:
        if (directory / 'native-signer.json').is_symlink():
            raise
    # A local issuer may provision this fixed entry directly into a private
    # profile. Neither scanning other accounts nor legacy-key opt-in is implicit.
    fd = directory_fd(directory)
    try:
        profile = os.fstat(fd)
        if profile.st_uid != os.geteuid() or profile.st_mode & 0o077:
            raise ValueError('The telescope credential requires a private local profile.')
    finally:
        os.close(fd)
    path = directory / 'native-signer.pem'
    if _key_metadata(path).st_uid != os.geteuid():
        raise ValueError('The telescope credential must belong to this account.')
    return path, False


def signing_credential(directory, *, portable=False, host=None):
    """Check the private reference and its metadata without opening the key."""
    try:
        if host is not None:
            from .native_grants import grant_path
            try:
                path, legacy = grant_path(directory, host), False
            except FileNotFoundError:
                path, legacy = _discover_credential(Path(directory))
        else:
            path, legacy = _discover_credential(Path(directory))
        info = _key_metadata(path)
    except (OSError, ValueError, TypeError):
        raise RuntimeError('The configured telescope signing credential is unavailable.') from None
    if portable and info.st_uid != os.geteuid():
        raise RuntimeError('This portable build cannot use the current delegated telescope signer. '
                           'Keep the working release active or enroll a device-trusted signer for this account.')
    return path, legacy, info.st_uid


def _key_metadata(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_nlink != 1
            or not 1 <= info.st_size <= 65536 or info.st_uid == 0 and os.geteuid() != 0):
        raise ValueError('Use an owner-only, non-linked private key file.')
    return info


def configure_reference(directory, key_path, *, allow_legacy_1024=False):
    """Validate an owner-selected signer and publish its reference without replacing one."""
    import ctypes
    from .rsa_signer import AuthError, RSASigner

    key_path = Path(key_path)
    path = str(key_path)
    if (not key_path.is_absolute() or len(path) > 4096 or any(ord(char) < 32 for char in path)
            or type(allow_legacy_1024) is not bool):
        raise ValueError('Select an absolute private key file path.')
    payload = (json.dumps(dict(schema_version=1, pem_path=path, allow_legacy_1024=allow_legacy_1024),
                          ensure_ascii=False) + '\n').encode('utf-8')
    if len(payload) > 8192:
        raise ValueError('Private key file path is too long.')

    fd = None
    pending = None
    name = 'native-signer.json'
    try:
        fd = directory_fd(directory)
        profile = os.fstat(fd)
        if profile.st_uid != os.geteuid() or profile.st_mode & 0o022:
            raise ValueError('Use an existing Asterielle profile writable only by its owner.')
        try:
            os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError()
        if _key_metadata(key_path).st_uid != os.geteuid():
            raise ValueError('The private key must belong to the local Asterielle account.')
        try:
            RSASigner.from_pem_path(key_path, allow_legacy_1024=allow_legacy_1024).close()
        except AuthError:
            raise ValueError('The selected file could not be loaded as a supported native signer.') from None

        temporary = '.native-signer-' + uuid4().hex
        raw = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        pending = temporary
        with os.fdopen(raw, 'wb') as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        # Linux RENAME_NOREPLACE keeps the reference single-linked even if
        # the writer is interrupted, and refuses a concurrent registration.
        rename = ctypes.CDLL(None, use_errno=True).renameat2
        if rename(fd, os.fsencode(pending), fd, os.fsencode(name), 1):
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))
        pending = None
        os.fsync(fd)
    except FileExistsError:
        raise ValueError('An existing signer reference must be preserved. Use a separate profile to test another signer.') from None
    except (OSError, AttributeError):
        raise ValueError('Could not register the signer securely. Check the selected profile and key permissions.') from None
    finally:
        if fd is not None:
            try:
                if pending is not None:
                    try:
                        os.unlink(pending, dir_fd=fd)
                    except FileNotFoundError:
                        pass
            finally:
                os.close(fd)

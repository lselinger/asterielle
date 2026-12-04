# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit private operator credential reference; no discovery or third-party lookup.

This stores/reads a path, never key bytes. The signer independently enforces key
ownership and permissions. No network, enrollment, credential copying or fallback.
"""
import json
import os
from pathlib import Path
import stat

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


def signing_credential(directory, *, portable=False):
    """Check the private reference and its metadata without opening the key."""
    try:
        path, legacy = credential_reference(directory)
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_nlink != 1
                or not 1 <= info.st_size <= 65536 or info.st_uid == 0 and os.geteuid() != 0):
            raise ValueError()
    except (OSError, ValueError, TypeError):
        raise RuntimeError('The configured telescope signing credential is unavailable.') from None
    if portable and info.st_uid != os.geteuid():
        raise RuntimeError('This portable build cannot use the current delegated telescope signer. '
                           'Keep the working release active or enroll a device-trusted signer for this account.')
    return path, legacy, info.st_uid

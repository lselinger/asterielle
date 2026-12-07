# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Locally managed, endpoint-scoped credentials already issued by an authorized source."""
import os
from contextlib import contextmanager
from pathlib import Path
import socket
import stat
from uuid import uuid4

from .config_paths import directory_fd
from .native_arm import NativeArmOperation, OBSERVATION_AUTHORIZATION
from .native_transport import NativeTarget
from .rsa_signer import AuthError, RSASigner

DIRECTORY = 'telescope-authorizations'
FILE = 'authorization.pem'


@contextmanager
def grant_directory(profile, host, *, create=False):
    target = NativeTarget(host, 4700)
    descriptor = directory_fd(profile)
    try:
        info = os.fstat(descriptor)
        if info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise PermissionError('The observatory profile must be private to its owner.')
        for part in (DIRECTORY, target.host):
            if create:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=descriptor)
                except FileExistsError:
                    pass
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
            info = os.fstat(descriptor)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise PermissionError('The telescope authorization directory is not private.')
        yield descriptor
    finally:
        os.close(descriptor)


def grant_path(profile, host):
    with grant_directory(profile, host) as descriptor:
        info = os.stat(FILE, dir_fd=descriptor, follow_symlinks=False)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o077 or not 1 <= info.st_size <= 65536):
            raise PermissionError('The telescope authorization file is not private.')
    return Path(profile) / DIRECTORY / NativeTarget(host, 4700).host / FILE


def publish_grant(profile, host, credential):
    # Only after the device has verified the candidate. An interrupted or
    # rejected replacement leaves the currently working authorization intact.
    with grant_directory(profile, host, create=True) as descriptor:
        temporary = '.pending-' + uuid4().hex
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=descriptor)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(credential)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, FILE, src_dir_fd=descriptor, dst_dir_fd=descriptor)
            os.fsync(descriptor)
        finally:
            try:
                os.unlink(temporary, dir_fd=descriptor)
            except FileNotFoundError:
                pass


def verify_grant(host, credential):
    try:
        signer = RSASigner.from_pem_bytes(credential)
    except AuthError:
        raise ValueError('Choose a supported authorization file issued for your telescope.') from None
    try:
        operation = NativeArmOperation(NativeTarget(host, 4700), signer, socket_factory=socket.socket)
        reading = operation.observe(authorization=OBSERVATION_AUTHORIZATION, arm_recovery=True)
    finally:
        signer.close()
    if (reading.get('outcome') != 'OBSERVED' or reading.get('qualified_firmware') is not True
            or reading.get('socket_closed') is not True):
        raise RuntimeError('The telescope did not verify this authorization. Check the telescope and the file from your issuer.')
    if reading.get('mount_stationary') is not True:
        raise RuntimeError('Stop the telescope before checking authorization.')


def import_grant(service, identifier, credential):
    """Verify a new grant on the already remembered telescope before saving it."""
    with service.lock:
        record = service._record(identifier)
        if (service._store['selected_id'] != identifier or record['source'] != 'alpaca'
                or record['model_key'] != 's30-pro'
                or record['alpaca']['provenance'] != 'native_http_observation'):
            raise ValueError('Select the remembered physical S30 Pro first.')
        observer = getattr(service, 'immediate_observing', None)
        if (service._stopped or service._resetting or service._session.busy() or service._session.safety
                or service._session.owned(record) or service._native_arm.busy() or service._native_arm.unsafe()
                or service._motion.unsafe() or (observer and observer.hardware_reserved.is_set())):
            raise RuntimeError('Disconnect the telescope and finish any equipment operation first.')
        service._begin_hardware()
    try:
        service._native_arm._admission(record, purpose='authorization', allow_disconnected_mount=True,
                                      require_owned_mount=True, allow_cancelled=True)
        verify_grant(record['ip'], credential)
        with service.lock:
            if (service._stopped or service._resetting or service._store['selected_id'] != identifier
                    or service._record(identifier) != record):
                raise RuntimeError('The telescope selection changed. Choose it and try again.')
            publish_grant(service.directory, record['ip'], credential)
    finally:
        with service.lock:
            service._end_hardware()

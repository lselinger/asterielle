# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hashed, expiring HTTPS browser grants stored in the private observatory profile."""
import json
import os
import re
import secrets
import stat
import time

from .config_paths import directory_fd


LIFETIME = 30 * 24 * 3600
LIMIT = 16


class TrustedBrowsers:
    filename = 'trusted-browsers.json'

    def __init__(self, directory, *, clock=time.time):
        self.directory = directory
        self.clock = clock
        self.grants = self._load()

    def _load(self):
        try:
            directory = directory_fd(self.directory)
            try:
                fd = os.open(self.filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                with os.fdopen(fd, 'rb') as stream:
                    info = os.fstat(stream.fileno())
                    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                            or info.st_mode & 0o077 or info.st_nlink != 1 or info.st_size > 4096):
                        raise ValueError('Invalid trust file')
                    value = json.loads(stream.read(4097))
            finally:
                os.close(directory)
            if (not isinstance(value, dict) or len(value) > LIMIT or any(
                    not re.fullmatch(r'[a-f0-9]{64}', key) or type(expires) is not int
                    for key, expires in value.items())):
                raise ValueError('Invalid trust grants')
            now = self.clock()
            return {bytes.fromhex(key): expires for key, expires in value.items() if now < expires <= now + LIFETIME}
        except (OSError, UnicodeError, ValueError):
            return {}

    def _save(self, grants):
        directory = directory_fd(self.directory)
        name = '.trust-' + secrets.token_hex(16)
        try:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(json.dumps({key.hex(): expires for key, expires in grants.items()}).encode())
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.filename, src_dir_fd=directory, dst_dir_fd=directory)
            self.grants = grants
            os.fsync(directory)
        finally:
            try:
                os.unlink(name, dir_fd=directory)
            except FileNotFoundError:
                pass
            finally:
                os.close(directory)

    def remember(self, digest):
        now = self.clock()
        live = {key: expires for key, expires in self.grants.items() if expires > now}
        if len(live) >= LIMIT:
            return False
        live[digest] = int(now) + LIFETIME
        self._save(live)
        return True

    def remaining(self, digest):
        return max(0, int(self.grants.get(digest, 0) - self.clock()))

    def revoke(self, digest):
        if digest in self.grants:
            self._save({key: expiry for key, expiry in self.grants.items() if key != digest})

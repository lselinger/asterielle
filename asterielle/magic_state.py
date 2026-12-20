# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""One local MAGIC run journal and per-site, revocable forecast permissions."""
import json
import os
import stat

from .device_registry import _unique
from .settings import SettingsStore

LIMIT = 192 * 1024


class Journal(SettingsStore):
    stage = '.magic-run.pending'
    stage_owner = '.magic-run.owner'
    published = 'magic-run.json'

    def load(self):
        path = self.directory / self.published
        try:
            info = path.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                with self.writer() as directory:
                    self.clear_stage(directory)
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return dict(version=1, current=None, weather={})
        with os.fdopen(fd, 'rb') as f:
            info = os.fstat(f.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or
                    info.st_nlink != 1 or info.st_mode & 0o077):
                raise OSError('MAGIC journal is not a private regular file. Original retained.')
            content = f.read(LIMIT + 1)
        if len(content)>LIMIT:
            raise ValueError('MAGIC journal exceeds its size limit. Original retained.')
        data = json.loads(content, object_pairs_hook=_unique)
        if (type(data) is not dict or set(data) != {'version','current','weather'} or data['version'] != 1
                or type(data['weather']) is not dict or len(data['weather'])>32
                or data['current'] is not None and type(data['current']) is not dict):
            raise ValueError('MAGIC journal is invalid. Original retained.')
        return data

    def save_state(self, value):
        content = json.dumps(value, allow_nan=False, separators=(',', ':')).encode()
        if len(content)>LIMIT:
            raise ValueError('The MAGIC run exceeds its journal limit.')
        with self.writer() as fd:
            self.clear_stage(fd)
            self.publish(fd, self.published, content, replace=True)

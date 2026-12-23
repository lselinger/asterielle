# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Order forward command commitment against evidence published by the backend."""
from contextlib import contextmanager
from os.path import abspath
from threading import Lock
from weakref import WeakValueDictionary


class EvidenceRevision:
    _lock = Lock()
    _stores = WeakValueDictionary()

    @classmethod
    def for_path(cls, path):
        key = abspath(path)
        with cls._lock:
            source = cls._stores.get(key)
            if source is None:
                source = cls()
                cls._stores[key] = source
            return source

    def __init__(self):
        self.version = 0
        self.writers = 0

    @contextmanager
    def changing(self):
        # Mark before publication and through completion, including failed
        # writes. Keep filesystem, database and network I/O outside this lock.
        with self._lock:
            self.writers += 1
            self.version += 1
        try:
            yield
        finally:
            with self._lock:
                self.writers -= 1

    @classmethod
    def snapshot(cls, sources):
        with cls._lock:
            if any(source.writers for source in sources):
                return None
            return tuple((source, source.version) for source in sources)

    @classmethod
    def admit(cls, snapshot, commit):
        with cls._lock:
            if any(source.writers or source.version != version for source, version in snapshot):
                return False
            return commit()

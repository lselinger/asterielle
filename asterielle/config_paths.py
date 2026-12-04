# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Anchored access to an explicitly designated configuration directory."""
import os
from pathlib import Path


def directory_fd(directory):
    path = Path(os.path.abspath(directory))
    if path == Path('/'):
        raise ValueError('A dedicated configuration directory is required')
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


class HardwareLease:
    """Cross-process operation guard; a stale guard is never silently removed."""
    def __init__(self, directory, *, autofocus_recovery=False):
        path=Path(directory).absolute()
        try:self.directory=directory_fd(path)
        except FileNotFoundError:
            parent=directory_fd(path.parent)
            try:
                try:os.mkdir(path.name,mode=0o700,dir_fd=parent)
                except FileExistsError:pass
            finally:os.close(parent)
            self.directory=directory_fd(path)
        try:
            self.file=os.open('hardware.lock',os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600,dir_fd=self.directory)
        except BaseException:
            os.close(self.directory)
            raise RuntimeError('Hardware operation lock exists or is unavailable; inspect/recover before retrying') from None
        self.identity=os.fstat(self.file).st_ino
        guards = {'reset.pending.json': 'Configuration reset pending; hardware requests are blocked'}
        if not autofocus_recovery:
            guards['native-autofocus-session.json'] = 'Autofocus recovery pending; hardware requests are blocked'
        for name, reason in guards.items():
            try:
                os.stat(name, dir_fd=self.directory, follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError:
                self.close()
                raise
            self.close()
            raise RuntimeError(reason)

    def close(self):
        try:
            current=os.stat('hardware.lock',dir_fd=self.directory,follow_symlinks=False)
            if current.st_ino!=self.identity:raise RuntimeError('Hardware guard changed; no blind cleanup')
            os.unlink('hardware.lock',dir_fd=self.directory)
        finally:os.close(self.file);os.close(self.directory)

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Anchored access to an explicitly designated configuration directory."""
import fcntl
import os
import stat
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


class HardwareInterlock(RuntimeError):
    """A local operation may still have authority or an unresolved result."""


class HardwareLease:
    """Keep persistent operation guards, with narrowly recoverable read leases."""
    NAME = 'hardware.lock'
    READ_ONLY = b'asterielle-alpaca-read-only-v1\n'

    def __init__(self, directory, *, autofocus_recovery=False, read_only=False):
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
            try:
                self.file=self._create()
            except FileExistsError:
                if not self._recover_read_lease():
                    raise
                self.file=self._create()
        except OSError:
            os.close(self.directory)
            raise HardwareInterlock('A previous telescope operation or another local controller still holds the hardware guard.') from None
        self.identity=os.fstat(self.file).st_ino
        try:
            fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if read_only and os.write(self.file,self.READ_ONLY)!=len(self.READ_ONLY):
                raise HardwareInterlock('Could not record the telescope read guard.')
        except BaseException:
            self.close()
            raise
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
            raise HardwareInterlock(reason)

    def _create(self):
        return os.open(self.NAME,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600,dir_fd=self.directory)

    def _recover_read_lease(self):
        # Never infer safety from a PID, mtime or empty legacy file. Only an
        # explicitly read-only Alpaca lease with no remaining kernel owner
        # can be reclaimed automatically. Mutation/unknown guards stay put.
        try:
            fd=os.open(self.NAME,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=self.directory)
        except FileNotFoundError:
            return True
        try:
            info=os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_nlink!=1
                    or stat.S_IMODE(info.st_mode)!=0o600 or info.st_size!=len(self.READ_ONLY)):
                return False
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            if os.read(fd,len(self.READ_ONLY)+1)!=self.READ_ONLY:
                return False
            current=os.stat(self.NAME,dir_fd=self.directory,follow_symlinks=False)
            if (info.st_dev,info.st_ino)!=(current.st_dev,current.st_ino):
                return False
            os.unlink(self.NAME,dir_fd=self.directory)
            return True
        except BlockingIOError:
            return False
        finally:
            os.close(fd)

    def close(self):
        try:
            current=os.stat(self.NAME,dir_fd=self.directory,follow_symlinks=False)
            if current.st_ino!=self.identity:raise RuntimeError('Hardware guard changed; no blind cleanup')
            os.unlink(self.NAME,dir_fd=self.directory)
        finally:os.close(self.file);os.close(self.directory)

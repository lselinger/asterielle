# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""One backend per data directory, across standalone and service launch modes."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path

@contextmanager
def single_instance(directory):
    directory=Path(directory);directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    fd=os.open(directory/'backend.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('Asterielle is already running with this data directory. Stop that instance before starting another.') from None
        yield
    finally:os.close(fd)

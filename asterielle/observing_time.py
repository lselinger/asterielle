# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Authoritative IANA rules for all observing-site civil-time calculations."""

from functools import lru_cache
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

TZDATA = Path(__file__).resolve().parent.parent / 'data' / 'observing-tzdata.zip'


@lru_cache(maxsize=1)
def version():
    with ZipFile(TZDATA) as archive:
        return archive.read('version').decode('ascii')

@lru_cache(maxsize=1)
def zone_names():
    with ZipFile(TZDATA) as archive:
        return tuple(name for name in archive.namelist() if name != 'version')


@lru_cache(maxsize=256)
def site_zone(key):
    if not isinstance(key, str) or not 1 <= len(key) <= 80 or key == 'version':
        raise ZoneInfoNotFoundError(key)
    with ZipFile(TZDATA) as archive:
        try:
            data = archive.read(key)
        except KeyError:
            raise ZoneInfoNotFoundError(key) from None
    return ZoneInfo.from_file(BytesIO(data), key=key)

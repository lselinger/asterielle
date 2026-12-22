# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Identity of an original unsigned Camera 0 detector raster."""
from hashlib import sha256
from struct import pack


def camera_raster(hdu):
    header, data = hdu.header, hdu.data
    if (data is None or data.ndim != 2 or header.get('BITPIX') != 16
            or header.get('BZERO') != 32768 or header.get('BSCALE', 1) != 1 or 'BLANK' in header):
        raise ValueError('A preserved exposure is not an unsigned 16-bit camera raster.')
    pixels = sha256(pack('>II', *data.shape))
    pixels.update(memoryview(data).cast('B'))
    return pixels.hexdigest()

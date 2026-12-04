# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local QR presentation; no telescope access or outbound address discovery."""
import ipaddress
from urllib.parse import urlsplit


def reachable_origin(host):
    url=urlsplit('https://'+host)
    name=url.hostname
    if url.port is not None and not 1<=url.port<=65535:raise ValueError('Valid port required')
    if not name or url.username or url.password or url.path or url.query or url.fragment:
        raise ValueError('Exact HTTPS authority required')
    if name.lower()=='localhost' or name.lower().endswith('.localhost'):
        raise ValueError('Phone cannot use desktop localhost')
    try:address=ipaddress.ip_address(name)
    except ValueError:pass  # Already exact-allowlisted server authority; no DNS probing.
    else:
        if address.is_loopback or address.is_unspecified or address.is_multicast or address.is_link_local:
            raise ValueError('Reachable configured LAN/VPN authority required')
    return 'https://'+host


def qr_rows(link):
    from .vendor.qrcodegen import QrCode
    qr=QrCode.encode_text(link,QrCode.Ecc.MEDIUM)
    size=qr.get_size()
    return [''.join('1' if qr.get_module(x,y) else '0' for x in range(size)) for y in range(size)]

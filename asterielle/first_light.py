# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""The bounded native image reader and private per-camera qualification receipts."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlencode

from .alpaca import AlpacaEndpoint, AlpacaError, HTTPTransport, MAX_RESPONSE_BYTES
from .preview import (CAMERA_ROLES, IMAGE_BYTES, IMAGE_HEADER, PIXEL, Pixels, PreviewError,
                      decode_image, image_layout)
from .device_registry import _unique

FORMAT = 'imagebytes-v1-rank2'
RGB_FORMAT = 'imagebytes-v1-rank3-rgb'
DRIVER = '1.3.1-1'
INTERFACE = 3
RECEIPT_BYTES = 4096


def camera_path(number, member):
    if type(number) is not int or number not in CAMERA_ROLES or member not in (
        'connected', 'camerastate', 'imageready', 'interfaceversion', 'driverversion', 'imagearray',
    ):
        raise ValueError('Unsupported First Light camera or member')
    return f'/api/v1/camera/{number}/{member}'


def matching_camera(name, number):
    if type(name) is not str or number not in CAMERA_ROLES:
        return False
    tele = bool(re.search(r'\bTelephoto Camera\b', name, re.I))
    wide = bool(re.search(r'\bWide Angle Camera\b', name, re.I))
    return bool(re.search(r'\bSeestar S30 Pro(?=$|[\s_-])', name, re.I)) and (tele, wide) == (number == 0, number == 1)


@dataclass(frozen=True)
class Qualification:
    endpoint: AlpacaEndpoint
    camera: int
    name: str
    interface_version: int
    driver_version: str
    encoding: str
    channels: int = 1

    def __post_init__(self):
        if (type(self.endpoint) is not AlpacaEndpoint or type(self.camera) is not int
                or not matching_camera(self.name, self.camera) or len(self.name) > 256
                or not self.name.isprintable() or type(self.interface_version) is not int
                or self.interface_version != INTERFACE or type(self.driver_version) is not str
                or self.driver_version != DRIVER or type(self.encoding) is not str
                or self.encoding not in {element.format for element in PIXEL.values()}
                or type(self.channels) is not int or self.channels not in (1,3)):
            raise ValueError('Unsupported First Light qualification')

    def payload(self):
        return dict(schema=1, format=RGB_FORMAT if self.channels==3 else FORMAT, outcome='verified_existing_frame',
                    host=self.endpoint.host, port=self.endpoint.port, camera=self.camera,
                    name=self.name, interface_version=self.interface_version,
                    driver_version=self.driver_version, encoding=self.encoding)

    @classmethod
    def parse(cls, payload):
        if (type(payload) is not dict or set(payload) != {
            'schema', 'format', 'outcome', 'host', 'port', 'camera', 'name',
            'interface_version', 'driver_version', 'encoding',
        } or type(payload['schema']) is not int or payload['schema'] != 1
                or payload['format'] not in (FORMAT,RGB_FORMAT) or payload['outcome'] != 'verified_existing_frame'):
            raise ValueError('Invalid First Light receipt')
        endpoint = AlpacaEndpoint(payload['host'], payload['port'])
        if endpoint.host != payload['host']:
            raise ValueError('Canonical First Light endpoint required')
        return cls(endpoint, payload['camera'], payload['name'], payload['interface_version'],
                   payload['driver_version'], payload['encoding'],3 if payload['format']==RGB_FORMAT else 1)


def private_path(path):
    """Keep receipts out of the project tree, including through parent symlinks."""
    path = Path(path).expanduser()
    parent = path.parent.resolve(strict=True)
    target = parent / path.name
    root = Path(__file__).resolve().parents[1]
    if target.is_relative_to(root):
        raise ValueError('Keep First Light receipts outside the project')
    return target


def load_receipt(path):
    fd = os.open(private_path(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1 or not 0 < info.st_size <= RECEIPT_BYTES):
            raise ValueError('A private regular First Light receipt is required')
        data = stream.read(RECEIPT_BYTES + 1)
        if len(data) > RECEIPT_BYTES:
            raise ValueError('First Light receipt exceeds limit')
    return Qualification.parse(json.loads(data, object_pairs_hook=_unique))


def save_receipt(path, receipt):
    target = private_path(path)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        json.dump(receipt.payload(), stream, indent=2)
        stream.write('\n')


FIELD_IMAGE_TRANSFER_SECONDS = 8


class ImageTransport(HTTPTransport):
    """One GET, one pinned camera, header-first validation and a bounded raster."""
    # A verified raster remains useful when its socket cannot be verified closed.
    retain_completed_response = True

    def __init__(self, endpoint, number, *, cancel=None, encoding=None, channels=None, **options):
        super().__init__(**options)
        if type(endpoint) is not AlpacaEndpoint:
            raise ValueError('An explicit numeric endpoint is required')
        self.endpoint = endpoint
        self.path = camera_path(number, 'imagearray')
        self.cancel = cancel
        self.encoding = encoding
        self.channels = channels
        self.attempted = False
        self.media_type = None
        self.image_acknowledged = False

    def _timeout_limit(self, method, path):
        if method == 'GET' and path.partition('?')[0] == self.path:
            return FIELD_IMAGE_TRANSFER_SECONDS
        return super()._timeout_limit(method, path)

    def get_image(self, endpoint, path, timeout, *, client_id, transaction, before_send=None, write_guard=None):
        if (endpoint != self.endpoint or path != self.path or self.attempted
                or any(type(value) is not int or not 1 <= value <= 2**32 - 1
                       for value in (client_id, transaction))):
            raise PreviewError('image_scope_refused')
        self.attempted = True
        query = urlencode(dict(ClientID=client_id, ClientTransactionID=transaction))
        return self._request(endpoint, 'GET', path + '?' + query, timeout, None,
                             accept='application/imagebytes, application/json',
                             consume=lambda response: self._image_response(response, transaction),
                             cancel=self.cancel, before_send=before_send, write_guard=write_guard)

    def _image_response(self, response, transaction):
        if len(response.headers.get_all('Content-Type', [])) != 1:
            raise PreviewError('malformed_response')
        if len(response.headers.get_all('Content-Encoding', [])) > 1:
            raise PreviewError('malformed_response')
        lengths = response.headers.get_all('Content-Length', [])
        transfers = response.headers.get_all('Transfer-Encoding', [])
        if (len(lengths) > 1 or (transfers and (lengths or len(transfers) != 1
                                               or transfers[0].lower() != 'chunked'))):
            raise PreviewError('malformed_response')
        if lengths and (len(lengths[0]) > 10 or not lengths[0].isascii() or not lengths[0].isdecimal()):
            raise PreviewError('malformed_response')
        length = int(lengths[0]) if lengths else None
        self.media_type = response.headers.get_content_type()
        if self.media_type == 'application/json':
            if length is not None and length >= MAX_RESPONSE_BYTES:
                raise PreviewError('unsupported_format')
            try:
                image = decode_image('application/json', self._json_response(response), transaction)
                self.image_acknowledged = True
                return image
            except AlpacaError as error:
                if str(error) == 'response_limit':
                    raise PreviewError('unsupported_format') from None
                raise
        if self.media_type != 'application/imagebytes':
            raise PreviewError('unsupported_format')
        if length is not None and length > IMAGE_BYTES:
            raise PreviewError('response_limit')

        header = response.read(IMAGE_HEADER.size)
        offset, size, width, height, element = image_layout(header, transaction, length)
        self.image_acknowledged = True
        channels=3 if IMAGE_HEADER.unpack_from(header)[7]==3 else 1
        if self.channels is not None and channels!=self.channels:raise PreviewError('qualification_changed')
        if self.encoding is not None and element.format != self.encoding:
            raise PreviewError('qualification_changed')
        self._wire_limit = IMAGE_BYTES + MAX_RESPONSE_BYTES
        padding = offset - IMAGE_HEADER.size
        if len(response.read(padding)) != padding:
            raise PreviewError('malformed_image')
        raster = bytearray(size)
        pixels = memoryview(raster)
        for start in range(0, size, MAX_RESPONSE_BYTES):
            self.check_cancel()
            part = pixels[start:start+MAX_RESPONSE_BYTES]
            if response.readinto(part) != len(part):
                raise PreviewError('malformed_image')
        if response.read(1):
            raise PreviewError('malformed_image')
        return Pixels(width, height, pixels, element,3 if IMAGE_HEADER.unpack_from(header)[7]==3 else 1)

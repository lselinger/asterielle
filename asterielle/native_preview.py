# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""One v2 Seestar preview pull from a camera-bound socket.

Wire reference: https://seestarpy.readthedocs.io/en/latest/info/image_stream_protocol.html
No view changes, continuous streaming or CFA inference.
"""
from dataclasses import dataclass
import json
import socket
import struct
import time

from .stack_reader import HEADER_BYTES, MAX_PIXELS, MAX_SIDE, StackReadError, Transport, _exchange

REQUEST_ID = 2
REQUEST = b'{"id": 2, "method": "get_current_img"}\r\n'
PREFIX = struct.Struct('>HHHIHBBBBHH')
MAX_CONTROL_MESSAGES = 8
MAX_JSON_BYTES = 1024
NO_IMAGE = b'there is no image now'


class CameraSocket:
    """Open only the image port for the camera on the already selected endpoint."""
    def __init__(self, endpoint, camera):
        self.address = (endpoint.host, {0:4800, 1:4804}[camera])
        self.socket = None

    def open(self, timeout):
        self.socket = socket.create_connection(self.address, timeout)

    def write(self, data, timeout):
        self.socket.settimeout(timeout)
        self.socket.sendall(data)

    def read(self, maximum, timeout):
        self.socket.settimeout(timeout)
        return self.socket.recv(maximum)

    def close(self):
        if self.socket is not None:
            self.socket.close()


@dataclass(frozen=True)
class PreviewFrame:
    camera: int
    width: int
    height: int
    byte_order: str
    bayer_flag: bool
    frame_id: int
    image_counter: int
    raw: bytes
    capture_time: None = None


def fetch(transport: Transport, *, camera, cancelled=lambda: False, clock=time.monotonic):
    """Return a sample supplied by the bound camera port, with unknown capture time.

    The transport must already be bound to the selected device and camera. The
    camera number is caller provenance. The v2 image header carries no camera ID.
    A matching JSON acknowledgement is never treated as an image.
    """
    if type(camera) is not int or camera not in (0, 1):
        raise StackReadError('unsupported_camera')

    def receive(exact, _check):
        for index in range(MAX_CONTROL_MESSAGES + 1):
            first = exact(1)
            if first == b'{':
                if index == MAX_CONTROL_MESSAGES:
                    break
                line = bytearray(first)
                while not line.endswith(b'\r\n') and len(line) < MAX_JSON_BYTES:
                    line.extend(exact(1))
                if not line.endswith(b'\r\n'):
                    raise StackReadError('control_message_limit')
                try:
                    message = json.loads(line)
                except (ValueError, RecursionError):
                    raise StackReadError('invalid_control_message') from None
                if not isinstance(message, dict):
                    raise StackReadError('invalid_control_message')
                if message.get('id') == REQUEST_ID and (message.get('error') or message.get('code', 0) != 0):
                    raise StackReadError('preview_rejected')
                continue
            if first != b'\x03' or exact(1) != b'\xc3':
                raise StackReadError('malformed_header')
            header = b'\x03\xc3' + exact(HEADER_BYTES - 2)
            _, version, header_size, size, _, endian, kind, format_id, frame_id, width, height = PREFIX.unpack_from(header)
            if version != 2 or header_size != HEADER_BYTES:
                raise StackReadError('unsupported_header')
            if (kind, format_id, frame_id, width, height, size) == (0, 1, REQUEST_ID, 0, 0, len(NO_IMAGE)):
                if exact(size) == NO_IMAGE:
                    raise StackReadError('no_preview_frame')
                raise StackReadError('unexpected_response')
            if kind == 0 and width == height == 0 and 4 <= size <= 17:
                if index == MAX_CONTROL_MESSAGES:
                    break
                exact(size)
                continue
            if (kind, format_id) != (1, 2):
                raise StackReadError('unexpected_response')
            if not (0 < width <= MAX_SIDE and 0 < height <= MAX_SIDE and width * height <= MAX_PIXELS):
                raise StackReadError('dimension_limit')
            bayer, image_counter = struct.unpack_from('>HH', header, 26)
            if size != width * height * 2 or endian not in (0, 1) or bayer not in (0, 1):
                raise StackReadError('unsupported_layout')
            raw = exact(size)
            return PreviewFrame(camera, width, height, 'big' if endian else 'little',
                                bool(bayer), frame_id, image_counter, raw)
        raise StackReadError('control_message_limit')

    return _exchange(transport, REQUEST, receive, cancelled=cancelled, clock=clock)


def preview_png(frame, check):
    """Render only measured intensity until the native Bayer layout is verified."""
    from .preview import Pixels, display_png

    element = struct.Struct('>H' if frame.byte_order == 'big' else '<H')
    pixels = Pixels(frame.width, frame.height, memoryview(frame.raw), element)
    return display_png(pixels, check, row_major=True)

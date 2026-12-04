# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""One ALP-derived stack fetch through an explicitly supplied transport.

No socket factory, startup hook, authentication, streaming or retry implementation.
Raw samples remain uninterpreted until byte order/channel/CFA evidence is qualified.
See docs/live-stack-monitoring.md. This is not an acquisition or stacking engine.
"""
from dataclasses import dataclass
import hashlib
import json
from io import BytesIO
import math
import struct
import time
from typing import Protocol
import zipfile
import zlib

REQUEST = b'{"id": 23, "method": "get_stacked_img"}\r\n'
HEADER_BYTES = 80
PREFIX = struct.Struct('>HHHIHHBBHH')
MAX_PAYLOAD = 64 * 1024 * 1024 - HEADER_BYTES
MAX_RAW = 64 * 1024 * 1024
MAX_PIXELS = 16_000_000
MAX_SIDE = 8192
SECONDS = 15


class StackReadError(ValueError):
    """Fixed public reason only; never include upstream payloads or exception text."""
    def __init__(self, reason, *, packet_metadata=None):
        super().__init__(reason)
        self.packet_metadata = packet_metadata


class Transport(Protocol):
    def open(self, timeout: float): ...
    def write(self, data: bytes, timeout: float): ...
    def read(self, maximum: int, timeout: float) -> bytes: ...
    def close(self): ...


@dataclass(frozen=True)
class StackPayload:
    width: int
    height: int
    samples_per_pixel_candidate: int
    raw: bytes
    sha256: str
    representation: str = 'unverified_uint16_layout'
    capture_time: None = None


def layout(header):
    if type(header) is not bytes or len(header) != HEADER_BYTES:
        raise StackReadError('malformed_header')
    _, _, _, size, _, _, _, message_id, width, height = PREFIX.unpack_from(header)
    metadata = dict(message_id=message_id, payload_bytes=size, width=width, height=height)
    if message_id != 23:
        raise StackReadError('unexpected_response', packet_metadata=metadata)
    if not 0 < size <= MAX_PAYLOAD:
        raise StackReadError('payload_limit', packet_metadata=metadata)
    if not 0 < width <= MAX_SIDE or not 0 < height <= MAX_SIDE or width * height > MAX_PIXELS:
        raise StackReadError('dimension_limit', packet_metadata=metadata)
    return size, width, height


def decode(header, payload, *, check=lambda: None):
    """Validate the observed ALP format, preserving exact ZIP raw_data bytes.

    Channel count is a length-based candidate, not evidence of RGB/CFA semantics.
    No archive paths are extracted and ancillary members are not decompressed.
    """
    size, width, height = layout(header)
    if type(payload) is not bytes or len(payload) != size:
        raise StackReadError('truncated_payload')
    check()
    # Bound the central-directory entry count before ZipFile allocates ZipInfos.
    # The inspected format is an ordinary single-disk ZIP, not ZIP64/SFX.
    end = payload.rfind(b'PK\x05\x06', max(0, len(payload) - 65557))
    if end < 0 or end + 22 > len(payload) or not payload.startswith(b'PK\x03\x04'):
        raise StackReadError('invalid_archive')
    _, disk, directory_disk, entries_disk, entries, directory_size, offset, comment = struct.unpack_from('<4s4H2IH', payload, end)
    if (disk or directory_disk or entries_disk != entries or not 1 <= entries <= 16
            or directory_size > 1024 * 1024 or offset + directory_size != end
            or end + 22 + comment != len(payload)):
        raise StackReadError('archive_limit')
    # Do not trust the EOCD count: ZipFile enumerates the actual directory contents.
    position = offset
    for _ in range(entries):
        if position + 46 > end or payload[position:position + 4] != b'PK\x01\x02':
            raise StackReadError('archive_limit')
        name_size, extra_size, comment_size = struct.unpack_from('<3H', payload, position + 28)
        position += 46 + name_size + extra_size + comment_size
    if position != end:
        raise StackReadError('archive_limit')
    try:
        with zipfile.ZipFile(BytesIO(payload)) as archive:
            members = archive.infolist()
            if not 1 <= len(members) <= 16:
                raise StackReadError('archive_limit')
            names = [m.filename for m in members]
            if len(names) != len(set(names)) or names.count('raw_data') != 1:
                raise StackReadError('archive_members')
            if any(m.flag_bits & 1 or m.is_dir() or m.file_size < 0 or
                   m.file_size > MAX_RAW or '/' in m.filename or '\\' in m.filename
                   for m in members) or sum(m.file_size for m in members) > MAX_RAW:
                raise StackReadError('archive_limit')
            member = archive.getinfo('raw_data')
            if member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise StackReadError('unsupported_compression')
            if member.file_size not in (width * height * 2, width * height * 6):
                raise StackReadError('unsupported_layout')
            chunks = []
            received = 0
            with archive.open(member) as stream:
                while True:
                    check()
                    chunk = stream.read(min(65536, member.file_size - received + 1))
                    if not chunk:
                        break
                    received += len(chunk)
                    if received > member.file_size:
                        raise StackReadError('archive_limit')
                    chunks.append(chunk)
            if received != member.file_size:
                raise StackReadError('truncated_payload')
            raw = b''.join(chunks)
    except StackReadError:
        raise
    except (zipfile.BadZipFile, RuntimeError, ValueError, NotImplementedError, OSError, EOFError, zlib.error):
        raise StackReadError('invalid_archive') from None
    check()
    return StackPayload(width, height, len(raw) // (width * height * 2), raw,
                        hashlib.sha256(raw).hexdigest())


def fetch(transport: Transport, *, cancelled=lambda: False, clock=time.monotonic):
    """At most one request / 15s, finite reads, local close only, no replay.

    Caller must supply the separately authorized device-bound transport. This module
    is not wired to a production route and cannot select or connect a telescope itself.
    Every method receives the remaining wall-clock budget; concrete transport must
    enforce it. Any failed dispatch/response remains unknown; never try inverse cleanup.
    """
    def receive(exact, check):
        header = exact(HEADER_BYTES)
        size, _, _ = layout(header)
        return decode(header, exact(size), check=check)

    return _exchange(transport, REQUEST, receive, cancelled=cancelled, clock=clock)


def _exchange(transport, request, receive, *, cancelled, clock):
    """Apply the same single-dispatch and deadline policy to native image reads."""
    start = previous = clock()
    if type(start) not in (int, float) or not math.isfinite(start):
        raise StackReadError('invalid_clock')

    def remaining():
        nonlocal previous
        if cancelled():
            raise StackReadError('cancelled')
        now = clock()
        if type(now) not in (int, float) or not math.isfinite(now) or now < previous:
            raise StackReadError('invalid_clock')
        previous = now
        if now - start >= SECONDS:
            raise StackReadError('timeout_unknown')
        return SECONDS - (now - start)

    def exact(count):
        parts = []
        left = count
        while left:
            chunk = transport.read(min(left, 65536), remaining())
            remaining()
            if type(chunk) is not bytes or len(chunk) > min(left, 65536):
                raise StackReadError('invalid_transport')
            if not chunk:
                raise StackReadError('disconnected_unknown')
            parts.append(chunk)
            left -= len(chunk)
        return b''.join(parts)

    try:
        transport.open(min(5, remaining()))
        remaining()
        written = transport.write(request, remaining())
        if written is not None and (type(written) is not int or written != len(request)):
            raise StackReadError('dispatch_unknown')
        remaining()
        result = receive(exact, remaining)
        remaining()
        return result
    except StackReadError:
        raise
    except TimeoutError:
        raise StackReadError('timeout_unknown') from None
    except Exception:
        raise StackReadError('transport_unknown') from None
    finally:
        # Close only the locally owned transport.
        try:
            transport.close()
        except Exception:
            pass


def fetch_jpeg(transport: Transport, *, cancelled=lambda:False, clock=time.monotonic):
    """One type-4 firmware stack preview. The JPEG has its own dimensions."""
    def receive(exact, check):
        for _ in range(9):
            first=exact(1)
            if first==b'{':
                line=bytearray(first)
                while not line.endswith(b'\r\n') and len(line)<1024:
                    line.extend(exact(1))
                if not line.endswith(b'\r\n'):
                    raise StackReadError('control_message_limit')
                try:
                    message=json.loads(line)
                except (ValueError,RecursionError):
                    raise StackReadError('invalid_control_message') from None
                if isinstance(message,dict) and message.get('id')==23 and (
                        'error' in message or message.get('code',0)!=0):
                    raise StackReadError('stack_jpeg_rejected')
                continue
            if first!=b'\x03' or exact(1)!=b'\xc3':
                raise StackReadError('malformed_header')
            header=b'\x03\xc3'+exact(HEADER_BYTES-2)
            _,version,length,size,_,_,kind,_,frame_id,width,height=struct.unpack_from('>HHHIHBBBBHH',header)
            if version!=2 or length!=HEADER_BYTES:
                raise StackReadError('unsupported_header')
            if kind==0 and width==height==0 and 4<=size<=17:
                exact(size)
                continue
            if kind!=4 or frame_id!=23 or not 0<size<=8*1024*1024:
                raise StackReadError('stack_jpeg_unavailable')
            data=exact(size)
            _jpeg_dimensions(data)
            check()
            return data
        raise StackReadError('control_message_limit')

    return _exchange(transport,REQUEST,receive,cancelled=cancelled,clock=clock)


def _jpeg_dimensions(data):
    # Bound JPEG dimensions before offering the untouched display bytes to
    # the browser decoder. Firmware can send zero dimensions in the wrapper.
    if data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9'):
        offset=2
        while offset+4<=len(data):
            if data[offset]!=0xff:
                break
            if data[offset+1]==0xff:
                offset+=1
                continue
            marker=data[offset+1]
            length=int.from_bytes(data[offset+2:offset+4],'big')
            if length<2 or offset+2+length>len(data) or marker in (0xda,0xd9):
                break
            if marker in (0xc0,0xc1,0xc2) and length>=8:
                height,width=struct.unpack_from('>HH',data,offset+5)
                if 0<width<=MAX_SIDE and 0<height<=MAX_SIDE and width*height<=MAX_PIXELS:
                    return width,height
                break
            offset+=length+2
    raise StackReadError('malformed_stack_jpeg')

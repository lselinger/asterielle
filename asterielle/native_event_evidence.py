# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Private, bounded native notification evidence; never normal application logs."""
import base64
from datetime import datetime, timezone
import json
import os
import tempfile


class NativeEventEvidence:
    MAX_BYTES = 2 * 1024 * 1024

    def __init__(self, *, directory=None):
        self.directory = directory
        self.path = None
        self.written = 0
        self.failed = False

    def __call__(self, body, offset):
        if self.failed:
            return
        try:
            row = dict(received_at=datetime.now(timezone.utc).isoformat(),
                       offset_seconds=offset, frame_base64=base64.b64encode(body+b'\r\n').decode('ascii'))
            encoded = (json.dumps(row, allow_nan=False)+'\n').encode('utf-8')
            if self.written+len(encoded) > self.MAX_BYTES:
                self.failed = True
                return
            if self.path is None:
                fd, self.path = tempfile.mkstemp(prefix='openseestar-native-events-',
                                                suffix='.jsonl', dir=self.directory)
            else:
                fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
            with os.fdopen(fd, 'ab') as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            self.written += len(encoded)
        except (OSError, ValueError):
            # Evidence failure must not change the command/stop path or conceal
            # a device error. Report it explicitly in the existing receipt.
            self.failed = True

    def receipt(self):
        return dict(path=self.path, bytes=self.written, incomplete=self.failed,
                    private=True, encoding='base64_crlf_frame')

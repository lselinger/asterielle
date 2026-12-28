# SPDX-License-Identifier: GPL-3.0-or-later
"""Durable photographic obligations. A local record never grants device authority."""

from contextlib import contextmanager
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import os
import stat
from uuid import uuid4

from .captures import CaptureError, HASH, ID, read_json
from .storage import area_fd


@dataclass(frozen=True)
class BufferState:
    unread: bool = False
    original_id: str | None = None
    digest: str | None = None
    # A local request token, never a claim about the device's exposure identity.
    shutter_id: str | None = None
    uncertain: bool = False

    @property
    def phase(self):
        if self.shutter_id is not None:
            if self.uncertain and self.unread:
                return 'uncertain'
            return 'in_flight' if self.unread else 'aborted_empty'
        return 'unread' if self.unread else 'clear'

    def arm(self):
        if self.unread:
            raise CaptureError('Preserve the previous image before another exposure.')
        return replace(self, unread=True, shutter_id=uuid4().hex)

    def interrupted(self):
        if self.phase != 'in_flight':
            raise CaptureError('No pending exposure to interrupt.')
        return replace(self, uncertain=True)

    def completed(self):
        if self.phase != 'in_flight':
            raise CaptureError('No pending exposure to complete.')
        return replace(self, shutter_id=None)

    def aborted(self, first, second):
        if self.phase != 'in_flight' or type(first) is not bool or first is not second:
            raise CaptureError('The aborted exposure buffer could not be verified.')
        # A completed image can win the race with AbortExposure.
        return self.completed() if first else replace(self, unread=False)


class CameraBuffer:
    def __init__(self, directory, record, number):
        device = next(item['name'] for item in record['alpaca']['interfaces']
                      if (item['device_type'], item['number']) == ('camera', number))
        scope = json.dumps([record['ip'], record['port'], number, device]).encode()
        self.directory = directory
        key = sha256(scope).hexdigest()
        self.name = 'camera-buffer-' + key + '.json'
        self.history = 'camera-rasters-' + key

    def remember(self, digest):
        """Return whether these bytes were already observed on this camera.

        One immutable, empty entry per digest. This is a negative attribution
        check, independent of the latest buffer, stack and paginated gallery.
        Never infer a new shutter merely because the digest was absent.
        """
        if type(digest) is not str or not HASH.fullmatch(digest):
            raise CaptureError('Invalid raster fingerprint.')
        fd = area_fd(self.directory, 'captures', create=True)
        try:
            try:
                os.mkdir(self.history, 0o700, dir_fd=fd)
            except FileExistsError:
                pass
            else:
                os.fsync(fd)
            index = os.open(self.history, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            try:
                try:
                    file = os.open(digest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                   0o600, dir_fd=index)
                except FileExistsError:
                    info = os.stat(digest, dir_fd=index, follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size:
                        raise CaptureError('Camera raster history is unreadable.')
                    return True
                else:
                    try:
                        os.fsync(file)
                    finally:
                        os.close(file)
                    os.fsync(index)
                    return False
            finally:
                os.close(index)
        finally:
            os.close(fd)

    def _read(self, fd):
        try:
            value = read_json(fd, self.name)
        except FileNotFoundError:
            return BufferState()
        return self._decode(value)

    @staticmethod
    def _decode(value):
        if type(value) is not dict or type(value.get('schema')) is not int:
            raise CaptureError('Camera buffer evidence is unreadable.')
        fields = {'schema', 'original_id', 'digest'}
        if value['schema'] == 1 and set(value) == fields | {'unread'} and type(value['unread']) is bool:
            # A legacy unread record has no proof of a particular abort.
            state = BufferState(value['unread'], value['original_id'], value['digest'])
        elif value['schema'] == 2 and set(value) == fields | {'phase', 'shutter_id'}:
            state = BufferState(value['phase'] in ('in_flight', 'unread', 'uncertain'),
                                value['original_id'], value['digest'], value['shutter_id'],
                                value['phase'] == 'uncertain')
            if state.phase != value['phase'] or (state.shutter_id is not None and
                    (type(state.shutter_id) is not str or not ID.fullmatch(state.shutter_id))):
                raise CaptureError('Camera buffer transition is invalid.')
        else:
            raise CaptureError('Camera buffer evidence is unreadable.')
        if not ((state.original_id is None and state.digest is None)
                or type(state.original_id) is str and ID.fullmatch(state.original_id)
                and type(state.digest) is str and HASH.fullmatch(state.digest)):
            raise CaptureError('Camera buffer evidence is incomplete.')
        return state

    @contextmanager
    def _area(self):
        fd = area_fd(self.directory, 'captures', create=True)
        try:
            yield fd
        finally:
            os.close(fd)

    def read(self):
        with self._area() as fd:
            return self._read(fd)

    @staticmethod
    def _encode(state):
        return dict(schema=2, phase=state.phase, shutter_id=state.shutter_id,
                    original_id=state.original_id, digest=state.digest)

    @staticmethod
    def _store(fd, name, data):
        raw = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        with os.fdopen(raw, 'w') as stream:
            json.dump(data, stream, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())

    def _commit(self, fd, name, data, *, expected=None, validate=None):
        temporary = '.camera-buffer-' + uuid4().hex
        try:
            self._store(fd, temporary, data)
            # A slow flush must not discharge a different operation's obligation.
            if expected is not None and self._read(fd) != expected:
                raise CaptureError('Camera buffer evidence changed during acquisition.')
            if validate is not None:
                validate()
            os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
            os.fsync(fd)
        finally:
            try:
                os.unlink(temporary, dir_fd=fd)
            except FileNotFoundError:
                pass

    def write(self, state, *, expected=None, validate=None):
        with self._area() as fd:
            self._commit(fd, self.name, self._encode(state), expected=expected, validate=validate)

    def _receipt(self, armed):
        if armed.phase != 'in_flight' or not ID.fullmatch(armed.shutter_id):
            raise CaptureError('Expected an armed shutter.')
        return f'.{self.name}.unsent-{armed.shutter_id}'

    @staticmethod
    def _check_pair(prior, armed):
        if (prior.unread or armed.shutter_id == prior.shutter_id or
                armed != replace(prior, unread=True, shutter_id=armed.shutter_id)):
            raise CaptureError('Unsubmitted shutter does not match its previous buffer.')

    def _note_unsent(self, fd, prior, armed):
        data = dict(camera=self.name, shutter=armed.shutter_id, prior=self._encode(prior))
        self._commit(fd, self._receipt(armed), data)

    def prepare(self, prior, armed):
        """Make submission possible only after durable custody takes effect.

        Before publishing in_flight, record which exact reservation cannot
        have sent bytes yet. Consume that proof durably before the wire gate.
        Losing the process after consumption is deliberately ambiguous.
        """
        self._check_pair(prior, armed)
        receipt = self._receipt(armed)
        with self._area() as fd:
            self._note_unsent(fd, prior, armed)
            self._commit(fd, self.name, self._encode(armed), expected=prior)
            os.unlink(receipt, dir_fd=fd)
            os.fsync(fd)

    def require_armed(self, armed):
        """Check the current reservation, including after any slow local write."""
        with self._area() as fd:
            if self._read(fd) != armed:
                raise CaptureError('The shutter reservation changed before submission.')
            try:
                os.stat(self._receipt(armed), dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                return
            raise CaptureError('The shutter reservation is incomplete.')

    def _unsent_prior(self, fd, current):
        if current.phase != 'in_flight':
            return None
        try:
            receipt = read_json(fd, self._receipt(current))
        except FileNotFoundError:
            return None
        if (type(receipt) is not dict or set(receipt) != {'camera', 'shutter', 'prior'}
                or receipt['camera'] != self.name or receipt['shutter'] != current.shutter_id):
            raise CaptureError('Unsubmitted shutter evidence is inconsistent.')
        prior = self._decode(receipt['prior'])
        self._check_pair(prior, current)
        return prior

    def _check_withdrawal(self, prior, armed, progress):
        if any(value is not False for value in (progress.write_started, progress.transmitted,
                                               progress.response_started, progress.completed)):
            raise CaptureError('Cannot withdraw a possibly submitted exposure.')
        self._check_pair(prior, armed)

    def withdraw(self, prior, armed, progress):
        """Only the live transport can establish zero bytes after preparation.

        A failed directory sync can follow a visible replace or unlink.
        Restore proof of non-submission before attempting rollback so even
        a second I/O failure remains recoverable on the next acquisition.
        """
        self._check_withdrawal(prior, armed, progress)
        with self._area() as fd:
            current = self._read(fd)
            if current == armed:
                if self._unsent_prior(fd, armed) is None:
                    self._note_unsent(fd, prior, armed)
                self._restore(fd, prior, armed)
            elif current == prior:
                # Failure before publication. Only our private receipt can
                # be redundant. Never rewrite or unlink the current ledger.
                try:
                    os.unlink(self._receipt(armed), dir_fd=fd)
                except FileNotFoundError:
                    return
                os.fsync(fd)
            else:
                raise CaptureError('Another shutter owns the camera buffer record.')

    def _restore(self, fd, prior, armed):
        def verify():
            if self._unsent_prior(fd, armed) != prior:
                raise CaptureError('Unsubmitted shutter evidence changed during recovery.')

        self._commit(fd, self.name, self._encode(prior), expected=armed, validate=verify)
        os.unlink(self._receipt(armed), dir_fd=fd)
        os.fsync(fd)

    def resume(self):
        """Resolve a matching unsent record under the exclusive hardware guard."""
        with self._area() as fd:
            current = self._read(fd)
            prior = self._unsent_prior(fd, current)
            if prior is None:
                return current
            self._restore(fd, prior, current)
            return prior

    def needs_preservation(self, pending=None):
        """Read-only handoff check. Do not consume a worker's reservation."""
        with self._area() as fd:
            current = self._read(fd)
            prior = self._unsent_prior(fd, current)
            if pending is not None and current == pending[1]:
                self._check_withdrawal(*pending)
                if prior is not None and prior != pending[0]:
                    raise CaptureError('Unsubmitted shutter evidence changed during recovery.')
                return False
            return current.unread and prior is None

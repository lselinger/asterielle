# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Relay the existing Observe gesture to one bounded signed worker."""
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
from subprocess import DEVNULL, PIPE, Popen, TimeoutExpired
from threading import Event, Thread
from time import monotonic

from .mount_recovery import MountStopUnverified


class NativeJoystickControl:
    def __init__(self, command, *, start, intent, owned, stop, position, process_factory=Popen):
        self.command = command
        self.start = start
        self.intent = intent
        self.owned = owned
        self.stop = stop
        self.position = position
        self.process_factory = process_factory
        self.rows = []

    @staticmethod
    def pose(raw):
        if (type(raw) is not list or len(raw) != 2 or any(type(v) not in (int, float) for v in raw)
                or not 0 <= raw[0] <= 80 or not 0 <= raw[1] <= 360):
            raise ValueError('The native mount position was unavailable.')
        return dict(altitude=raw[0], azimuth=raw[1])

    def run(self, mark):
        """Return None if no native movement was admitted."""
        updates = Queue(maxsize=32)
        closed = Event()
        dispatched = ready = stopping = False
        stop_deadline = float('inf')
        result = None
        try:
            process = self.process_factory(self.command, cwd=Path(__file__).resolve().parent.parent,
                                           stdin=PIPE, stdout=PIPE, stderr=DEVNULL, text=True)
        except OSError:
            return None

        def receive():
            try:
                while line := process.stdout.readline(32769):
                    if len(line) > 32768:
                        break
                    updates.put_nowait(json.loads(line))
            except (OSError, ValueError, Full):
                pass
            finally:
                closed.set()

        fd = process.stdin.fileno()
        os.set_blocking(fd, False)

        def send(message):
            frame = (json.dumps(message, separators=(',', ':'), allow_nan=False) + '\n').encode('ascii')
            # A complete local pipe frame fits within PIPE_BUF. A blocked
            # worker cannot build up a queue of partial motion instructions.
            if os.write(fd, frame) != len(frame):
                raise OSError('Incomplete steering input')

        reader = Thread(target=receive, name='signed-steering-replies', daemon=True)
        reader.start()
        deadline = monotonic() + 302
        sent_sequence = -1
        try:
            while monotonic() < min(deadline, stop_deadline):
                now = monotonic()
                sample = self.intent.sample()
                try:
                    if not stopping and (sample is None or self.stop.is_set() or not self.owned()):
                        stopping = True
                        stop_deadline = now + 8
                        send({'steering_stop': 'release'})
                    elif ready and not stopping and sample[0] > sent_sequence:
                        sequence, expires, vector = sample
                        if not dispatched and vector[0]**2 + vector[1]**2 >= .01:
                            mark()
                            dispatched = True
                        if monotonic() < expires and self.owned() and not self.stop.is_set():
                            send({'steer': [sequence, expires, list(vector)]})
                            sent_sequence = sequence
                except (BrokenPipeError, BlockingIOError):
                    # EOF supersedes any queued inputs. A final encoder
                    # receipt can still arrive after the write side closes.
                    stopping = True
                    stop_deadline = now + 8
                    process.stdin.close()
                try:
                    row = updates.get(timeout=.02)
                except Empty:
                    if closed.is_set() and updates.empty():
                        break
                    continue
                if type(row) is not dict:
                    break
                if row.get('type') == 'result':
                    result = row['result']
                    break
                if row.get('type') != 'progress':
                    continue
                info = row['value']
                self.rows.append(info)
                del self.rows[:-128]
                if info['phase'] == 'ready':
                    pose = self.pose(info['position'])
                    if any(abs(pose[k]-self.start[k]) > .12 for k in ('altitude', 'azimuth')):
                        raise PermissionError('The telescope position changed before steering. Refresh equipment state.')
                    ready = True
                if info['phase'] in ('ready', 'position'):
                    self.position(self.pose(info['position']))
        except PermissionError:
            raise
        except (OSError, ValueError, KeyError):
            pass
        finally:
            try:
                process.stdin.close()
            except OSError:
                pass
            # Let the worker send zero and reconcile after pipe loss.
            try:
                process.wait(timeout=8)
            except TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
            reader.join(1)
            process.stdout.close()

        if type(result) is dict and result.get('outcome') == 'INTERLOCK':
            if not dispatched:
                raise PermissionError('The telescope could not verify it was ready to steer. Check equipment state.')
        if type(result) is dict and result.get('outcome') in ('STOP_VERIFIED', 'NO_MOTION'):
            steering = result.get('steering') or {}
            verified = (steering.get('stationary_verified') is True
                        and steering.get('after') == result.get('position'))
            if result['outcome'] == 'NO_MOTION' or verified:
                pose = self.pose(result['position'])
                self.rows.append(dict(phase='stop', outcome=result['outcome'], error=result.get('error'),
                                      failed_method=result.get('failed_method'), **steering))
                self.position(pose)
                return pose
        if dispatched:
            raise MountStopUnverified('The telescope has not confirmed it stopped. Keep clear and check equipment.',
                                      missing_readback=True)
        return None

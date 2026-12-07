# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Timed, signed manual steering for a deployed idle Alt/Az mount."""
from math import atan2, cos, degrees, hypot, isfinite, radians, sin

from .axis_steering import SteeringIntent as BrowserSteeringIntent
from .native_arm import ArmStop
from .native_steering import NativeScenerySteeringProbe, SteeringIntent

MAX_SPEED = 60
RENEW_AFTER = .65


class NativeJoystick(NativeScenerySteeringProbe):
    """Reuse the signed transport and physical stop verification without a preview."""

    MAX_SECONDS = 300

    def _within_envelope(self, position):
        return 0 <= position[0] <= 80 and 0 <= position[1] <= 360

    def movement(self, vector, position):
        x, y = vector
        magnitude = hypot(x, y)
        if magnitude < .1:
            return None
        angle = round(degrees(atan2(y, x))) % 360
        speed = min(MAX_SPEED, max(1, round(MAX_SPEED * magnitude ** 2)))
        altitude, azimuth = position
        rise, turn = sin(radians(angle)), cos(radians(angle))
        # Reserve both axes against the full pulse and measured settling.
        # The same hard bounds apply to position and continuous updates.
        if ((rise > .01 and altitude >= 79.3) or (rise < -.01 and altitude <= .7)
                or (turn > .01 and azimuth >= 359.3) or (turn < -.01 and azimuth <= .7)):
            return None
        return angle, speed

    def _send_renewal(self, wanted):
        # Recheck at the signed transport's dispatch boundary. An encoder
        # read or a direction stop can consume the browser's remaining lease.
        self._renewal = True
        try:
            self._steering_command(*wanted, kind='pulse')
        finally:
            self._renewal = False

    def send(self, frame, end, *, method, request_id):
        if getattr(self, '_renewal', False) and self._motion_interrupted():
            self.pending_rpc = None
            raise InterruptedError()
        return super().send(frame, end, method=method, request_id=request_id)

    def _view_idle(self):
        views = self._exchange('get_view_state', None, timeout=.45)
        if (type(views) is not dict or set(views) - {'View', 'SecondView'}
                or any(type(view) is not dict or view.get('state') not in ('idle','cancel','complete')
                       for view in views.values())):
            raise ArmStop('native_view_not_idle')

    def run_joystick(self):
        self.steering_receipt = dict(commands=[], samples=[], stop_acknowledged=False)
        receipt = self.steering_receipt
        active = None
        dispatched = False
        position = None
        ready = authenticated = False
        error = failed_method = None
        try:
            first = self.authenticate()
            authenticated = True
            self.state(first, closed=False)
            if first['result']['mount'].get('move_type') != 'none':
                raise ArmStop('native_mount_not_stationary')
            self._view_idle()
            camera = self._exchange('get_camera_state', None, timeout=.45)
            if type(camera) is not dict or camera.get('state') != 'idle':
                raise ArmStop('native_camera_not_idle')
            position = self._settled_position(first['result'])
            if not self._within_envelope(position):
                raise ArmStop('native_steering_position_outside_envelope')
            self.progress(dict(phase='ready', position=position))
            ready = True
            renewal = sample_due = update_due = 0
            start_deadline = self.now() + 2
            state_due = self.now() + 1.25
            wire_window = self.now()
            while not self.cancel_requested.is_set():
                vector, reason = self.steering.read()
                now = self.now()
                # Close an unused worker when the controller cannot admit the gesture.
                if reason or (vector is None and now >= start_deadline):
                    break
                wanted = self.movement(vector, position) if vector is not None else None
                if active is not None and (wanted is None or
                        cos(radians(active[0] - wanted[0])) < 0):
                    self._steering_command(active[0], 0, 'direction_stop')
                    active = None
                    # Get a new physical position and new input before reversing.
                    position = self._horizontal_position(timeout=.5, interrupt=self._motion_interrupted)
                    renewal = 0
                    continue
                if wanted and (now >= renewal or wanted != active and now >= update_due):
                    if self._motion_interrupted():
                        break
                    dispatched = True
                    active = wanted
                    self._send_renewal(wanted)
                    renewed = self.now()
                    renewal = renewed + RENEW_AFTER
                    update_due = renewed + .15
                    self.progress(dict(phase='moving', angle=wanted[0], speed=wanted[1]))
                if vector is not None and now >= sample_due:
                    position = self._horizontal_position(timeout=.5, interrupt=self._motion_interrupted)
                    if not self._within_envelope(position):
                        raise ArmStop('native_steering_position_outside_envelope')
                    self.progress(dict(phase='position', position=position))
                    sample_due = self.now() + .15
                if active is None and now >= state_due:
                    # Full status can stall while the firmware is executing a
                    # joystick pulse. Active motion uses correlated encoders
                    # and the signed session's warning and mode notifications.
                    device = self._exchange('get_device_state', None, timeout=.5,
                                            interrupt=self._motion_interrupted)
                    self.state({'result': device}, closed=False)
                    state_due = self.now() + 1.25
                if now - wire_window >= 20:
                    self.received, self.frames = len(self.buffer), 0
                    del self.rows[:-128]
                    del self.tracking_faults[:-32]
                    wire_window = now
                if now - self.start >= self.MAX_SECONDS - 8:
                    break
                self.steering.wait(.02)
        except InterruptedError:
            pass
        except (ArmStop, OSError, ValueError, KeyError, TypeError) as problem:
            error = self._reason(problem)
            failed_method = self.failed_method
        finally:
            if dispatched:
                try:
                    # Stop even if the acknowledgement for an earlier reversal was lost.
                    self._steering_command(active[0] if active else 0, 0, 'stop')
                    receipt['stop_acknowledged'] = True
                    position = self._settled_position()
                except (ArmStop, OSError, ValueError, KeyError, TypeError) as problem:
                    receipt['stop_recovery_reason'] = self._reason(problem)
                    if self.sock is not None:
                        self.sock.close()
                        self.sock = None
                    position = self._recover_stopped_position()
                if position is not None and self._within_envelope(position):
                    receipt.update(stationary_verified=True, after=position)
            if self.sock is not None:
                self.sock.close()
        if not dispatched:
            outcome = 'INTERLOCK' if authenticated and error else 'NO_MOTION' if ready else 'PREFLIGHT_FAILED'
            return dict(outcome=outcome, position=position, error=error)
        return dict(outcome='STOP_VERIFIED' if receipt.get('stationary_verified') else 'UNCERTAIN',
                    position=receipt.get('after'), error=error, failed_method=failed_method, steering=receipt)


class JoystickInput(SteeringIntent):
    """An expiring vector rather than a latched velocity in the local worker."""

    sequence = -1
    expires = 0.

    def _expire(self):
        if self.value is not None and self.reason is None and self.clock() >= self.expires:
            self.stop('heartbeat_lost')

    def set(self, sample):
        if type(sample) is not list or len(sample) != 3:
            raise ValueError('Expected a browser steering lease.')
        sequence, expires, vector = sample
        if (type(sequence) is not int or not 0 <= sequence <= 10000
                or type(expires) not in (int, float) or not isfinite(expires)
                or type(vector) is not list or len(vector) != 2
                or any(type(value) not in (int, float) or not -1 <= value <= 1 for value in vector)
                or hypot(*vector) > 1.002):
            raise ValueError('Invalid timed steering lease.')
        with self.condition:
            self._expire()
            now = self.clock()
            if expires > now + BrowserSteeringIntent.LEASE:
                raise ValueError('Steering lease exceeds the browser limit.')
            if self.reason is None and sequence > self.sequence and expires > now:
                self.sequence = sequence
                self.value = tuple(vector)
                self.expires = expires
                self.condition.notify()

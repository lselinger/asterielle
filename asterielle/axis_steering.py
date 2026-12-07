# SPDX-License-Identifier: GPL-3.0-or-later
"""Press-and-hold steering of an already deployed Alt/Az mount."""
from math import copysign, hypot
from threading import Event, Lock, Thread
from time import monotonic

from .alpaca_motion import MotionTransport
from .mount_recovery import stationary_pose, stop_axes
from .survey import AxisPulse


class SteeringIntent:
    LEASE = .8

    def __init__(self, gesture):
        self.gesture = gesture
        self.lock = Lock()
        self.deadline = monotonic() + self.LEASE
        self.sequence = -1
        self.vector = (0, 0)
        self.ended = Event()

    def update(self, sequence, x, y):
        if (type(sequence) is not int or not 0 <= sequence <= 10000
                or any(type(v) not in (int, float) or not -1 <= v <= 1 for v in (x,y))
                or hypot(x, y) > 1.002):
            raise ValueError('Invalid joystick position.')
        with self.lock:
            now = monotonic()
            if self.ended.is_set() or now >= self.deadline or sequence <= self.sequence:
                return False
            self.sequence = sequence
            self.vector = (x, -y)
            self.deadline = now + self.LEASE
            return True

    def sample(self):
        with self.lock:
            if self.ended.is_set() or monotonic() >= self.deadline:
                return None
            return self.sequence, self.deadline, self.vector

    def read(self):
        sample = self.sample()
        return sample[2] if sample is not None else None


class AxisSteering(AxisPulse):
    READ_LIMIT = 450
    SPEEDS = (.10, .25, .50, 1., 2., 3., 4., 5., 6.)
    # Preserve the deployed no-wrap and altitude envelope. Reserve braking
    # distance against the last encoder sample, including request timeouts.
    # Use the rates with measured travel and verified ordinary Stop on both
    # hosts. The advertised maximum is not a tested stopping envelope.
    MAX_RATE = (1., 2.)
    ENCODER_TIMEOUT = 1.25
    PROGRESS_TIMEOUT = 2.3
    STOP_RESERVE = 3.4
    HISTORY_LIMIT = 400

    def __init__(self, endpoint, *, stop, intent, owned, position):
        super().__init__(endpoint, factory=MotionTransport, stop=stop)
        self.intent = intent
        self.owned = owned
        self.position = position
        self.active = [0., 0.]
        self.progress_until = [float('inf'), float('inf')]
        self.encoder_deadlines = [0., 0.]
        self.dispatch = Lock()
        self.finished = Event()

    def pose_checked(self):
        if not self.owned():
            raise RuntimeError('Telescope control changed hands.')
        values = {key: self.get('telescope', 0, key) for key in (
            'connected', 'tracking', 'alignmentmode', 'athome', 'atpark', 'slewing', 'azimuth', 'altitude'
        )}
        if (not values['connected'] or values['tracking'] or values['alignmentmode'] != 0
                or values['athome'] or values['atpark'] or not 0 <= values['altitude'] <= 80
                or any(self.get('camera', n, 'connected') for n in (0, 1))):
            raise RuntimeError('Steering requires a deployed Alt/Az mount with tracking off and the cameras idle.')
        return values

    def current_intent(self):
        if self.stop.is_set():
            return None
        return self.intent.read()

    def movement_deadline(self):
        return min(*self.encoder_deadlines, *self.progress_until)

    def axis_position(self, axis, member):
        started = monotonic()
        value = self.get('telescope', 0, member)
        if monotonic() >= self.movement_deadline():
            self.intent.ended.set()
        else:
            # Renew each witness at the time its request was sent. A second,
            # serialized encoder exchange cannot age the first measurement or
            # resurrect a previously expired movement authorization.
            self.encoder_deadlines[axis] = started + self.ENCODER_TIMEOUT
        return value

    def watchdog(self):
        while not self.finished.wait(.025):
            if self.current_intent() is None or monotonic() > self.movement_deadline():
                break
        self.intent.ended.set()
        with self.dispatch:
            stop_axes(self.endpoint, [axis for axis, rate in enumerate(self.active) if rate],
                      factory=self.factory, owned=self.owned, rows=self.rows)

    def settle(self):
        return stationary_pose(self.pose_checked, deadline=monotonic() + 6,
                               error='The mount has not confirmed a stop. Keep clear of the telescope.')

    def rates(self, vector, bands, current):
        result = []
        for axis, component in enumerate(vector):
            magnitude = abs(component)
            if magnitude < .10 or not bands[axis]:
                result.append(0.)
                continue
            angle, limit = ((current['azimuth'], 360) if axis == 0 else (current['altitude'], 80))
            room = limit - angle if component > 0 else angle
            # A quadratic curve keeps the inner ring useful for fine pointing.
            maximum = bands[axis][-1]
            desired = max(bands[axis][0], maximum * magnitude ** 2)
            if magnitude >= .99:
                desired = maximum
            ceiling = min(desired, max(0, (room - .2) / self.STOP_RESERVE))
            rate = max((speed for speed in bands[axis] if speed <= ceiling), default=0.)
            result.append(copysign(rate, component) if rate else 0.)
        return result

    def reverses_axis(self, rates):
        return any(rate * active < 0 for rate, active in zip(rates, self.active))

    def read_axes(self, pose):
        refreshed = dict(pose)
        for axis in sorted(range(2), key=self.encoder_deadlines.__getitem__):
            if self.current_intent() is None:
                break
            member = ('azimuth', 'altitude')[axis]
            refreshed[member] = self.axis_position(axis, member)
        return refreshed

    def run(self, mark):
        if self.intent.read() is None or self.stop.is_set():
            return None
        if self.get('telescope', 0, 'driverversion') != '1.3.1-1':
            raise PermissionError('Steering rates are unqualified for this telescope driver.')
        origin = self.pose_checked()
        if origin['slewing']:
            raise PermissionError('Wait for the mount to stop before steering.')
        bands = []
        for axis in (0, 1):
            ranges = self.get('telescope', 0, 'axisrates', axis) if self.get('telescope', 0, 'canmoveaxis', axis) else ()
            ceiling = self.MAX_RATE[axis]
            maxima = {min(ceiling, band['Maximum']) for band in ranges}
            bands.append(sorted(speed for speed in set(self.SPEEDS) | maxima if 0 < speed <= ceiling and any(
                band['Minimum'] <= speed <= band['Maximum'] for band in ranges)))
        if not any(bands):
            raise PermissionError('This telescope has no supported steering rates.')
        self.encoder_deadlines[:] = [monotonic() + self.ENCODER_TIMEOUT] * 2
        timer = Thread(target=self.watchdog, daemon=True, name='steering-stop')
        timer.start()
        phase = None
        pose = origin
        previous_azimuth = origin['azimuth']
        progress_position = [origin['azimuth'], origin['altitude']]
        safety_checks = (
            ('telescope', 0, 'connected', True), ('telescope', 0, 'tracking', False),
            ('telescope', 0, 'alignmentmode', 0), ('telescope', 0, 'athome', False),
            ('telescope', 0, 'atpark', False), ('camera', 0, 'connected', False),
            ('camera', 1, 'connected', False),
        )
        health_index = 0
        self.deadline = monotonic() + 8
        try:
            while (vector := self.current_intent()) is not None:
                # One serialized health read and a reversal can consume the
                # remaining witness window. Refresh both encoders before an
                # opposite command while the current authorization is valid.
                reversing = self.reverses_axis(self.rates(vector, bands, pose))
                if reversing:
                    pose = self.read_axes(pose)
                if (not 0 <= pose['altitude'] <= 80
                        or abs(pose['azimuth'] - previous_azimuth) > 180):
                    raise RuntimeError('The mount moved beyond the steering envelope.')
                previous_azimuth = pose['azimuth']
                self.position(pose)
                with self.dispatch:
                    vector = self.current_intent()
                    if (vector is None or monotonic() > self.movement_deadline()
                            or not self.owned()):
                        break
                    requested = self.rates(vector, bands, pose)
                    if self.reverses_axis(requested) and not reversing:
                        continue
                    for axis, rate in enumerate(requested):
                        if self.current_intent() is None:
                            break
                        if self.active[axis] == rate:
                            continue
                        if phase is None:
                            mark()
                            phase = 'moving'
                            if self.current_intent() is None:
                                break
                        # A timed-out delivery can still have reached the mount.
                        # Record nonzero before dispatch so finally sends a zero.
                        if rate:
                            if rate * self.active[axis] <= 0:
                                progress_position[axis] = pose['azimuth' if axis == 0 else 'altitude']
                                self.progress_until[axis] = monotonic() + self.PROGRESS_TIMEOUT
                            self.active[axis] = rate
                        try:
                            self.put(axis, rate)
                        except (OSError, RuntimeError, ValueError):
                            self.intent.ended.set()
                            break
                        self.active[axis] = rate
                        if not rate:
                            self.progress_until[axis] = float('inf')
                if self.finished.wait(.1) or self.current_intent() is None:
                    break
                sampled_at = monotonic()
                pose = self.read_axes(pose)
                if self.current_intent() is None:
                    break
                for axis, angle in enumerate((pose['azimuth'], pose['altitude'])):
                    rate = self.active[axis]
                    if rate and copysign(1., rate) * (angle - progress_position[axis]) >= .03:
                        progress_position[axis] = angle
                        self.progress_until[axis] = sampled_at + self.PROGRESS_TIMEOUT
                if self.current_intent() is None:
                    break
                kind, number, member, expected = safety_checks[health_index]
                if self.get(kind, number, member) != expected:
                    raise RuntimeError('Telescope state changed during steering.')
                health_index = (health_index + 1) % len(safety_checks)
                self.deadline = monotonic() + 8
                self.reads = 0
                del self.rows[:-self.HISTORY_LIMIT]
        except OSError:
            # The watchdog still stops the axes and verified readback decides
            # whether control can be restored after the interrupted transfer.
            pass
        finally:
            self.finished.set()
            timer.join(4)
            if timer.is_alive():
                raise RuntimeError('The stop request is still unresolved. Keep clear of the telescope.')
        if phase is None:
            return origin
        self.deadline = monotonic() + 8
        self.reads = 0
        pose = self.settle()
        if abs(pose['azimuth'] - previous_azimuth) > 180:
            raise RuntimeError('The mount moved beyond the steering envelope.')
        self.position(pose)
        return pose

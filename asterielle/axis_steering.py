# SPDX-License-Identifier: GPL-3.0-or-later
"""Press-and-hold steering of an already deployed Alt/Az mount."""
from math import copysign, hypot
from threading import Event, Lock, Thread
from time import monotonic

from .alpaca_motion import MotionTransport
from .mount_recovery import UPDATED_MANUAL_DRIVER, stationary_pose, stop_axes, verify_manual_driver
from .survey import AxisPulse, difference


class SteeringIntent:
    LEASE = .8

    def __init__(self, gesture, *, clock=monotonic):
        self.gesture = gesture
        self.clock = clock
        self.lock = Lock()
        self.deadline = self.clock() + self.LEASE
        self.sequence = -1
        self.vector = (0, 0)
        self.ended = Event()

    def update(self, sequence, x, y):
        if (type(sequence) is not int or not 0 <= sequence <= 10000
                or any(type(v) not in (int, float) or not -1 <= v <= 1 for v in (x,y))
                or hypot(x, y) > 1.002):
            raise ValueError('Invalid joystick position.')
        with self.lock:
            now = self.clock()
            if self.ended.is_set() or now >= self.deadline or sequence <= self.sequence:
                return False
            self.sequence = sequence
            self.vector = (x, -y)
            self.deadline = now + self.LEASE
            return True

    def sample(self):
        with self.lock:
            if self.ended.is_set() or self.clock() >= self.deadline:
                return None
            return self.sequence, self.deadline, self.vector

    def read(self):
        sample = self.sample()
        return sample[2] if sample is not None else None


class AxisSteering(AxisPulse):
    READ_LIMIT = 450
    # The older driver retains its qualified travel and stopping envelope.
    # The updated driver reports circular azimuth and uses its own axis rates.
    LEGACY_MAX_RATE = (1., 2.)
    ENCODER_TIMEOUT = 1.25
    PROGRESS_TIMEOUT = 2.3
    STOP_RESERVE = 3.4
    HISTORY_LIMIT = 400

    def __init__(self, endpoint, *, stop, intent, owned, position, keep_idle_camera=False, keep_idle_wide=False, readback=None, connection_context=None):
        super().__init__(endpoint, factory=MotionTransport, stop=stop, connection_context=connection_context)
        self.intent = intent
        self.owned = owned
        self.position = position
        self.keep_idle_camera = keep_idle_camera
        self.keep_idle_wide = keep_idle_wide
        self.updated_driver = False
        self.active = [0., 0.]
        self.progress_until = [float('inf'), float('inf')]
        self.encoder_deadlines = [0., 0.]
        self.dispatch = Lock()
        self.finished = Event()
        self.readback = readback

    def get(self, kind, number, member, axis=None):
        value = super().get(kind, number, member, axis)
        if self.readback and axis is None and member in (
                'connected','altitude','azimuth','tracking','slewing','athome','atpark','camerastate'):
            self.readback(kind,number,member,value,self.rows[-1]['at'],self.raw.fixture_only)
        return value

    def pose_checked(self, *, encoders=True):
        if not self.owned():
            raise RuntimeError('Telescope control changed hands.')
        fields = ('connected', 'tracking', 'alignmentmode', 'athome', 'atpark')
        if encoders:
            fields += ('slewing', 'azimuth', 'altitude')
        values = {key: self.get('telescope', 0, key) for key in fields}
        if (not values['connected'] or values['tracking'] or values['alignmentmode'] != 0
                or values['athome'] or values['atpark'] or (encoders and not 0 <= values['altitude'] <= 80)
                or self.get('camera', 0, 'connected') != self.keep_idle_camera
                or self.get('camera', 1, 'connected') != self.keep_idle_wide
                or self.keep_idle_camera and self.get('camera', 0, 'camerastate') != 0
                or self.keep_idle_wide and self.get('camera', 1, 'camerastate') != 0):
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
                      factory=self.factory, owned=self.owned, rows=self.rows, connection_context=self.connection_context)

    def settle(self):
        return stationary_pose(self.pose_checked, deadline=monotonic() + 6,
                               error='The mount has not confirmed a stop. Keep clear of the telescope.')

    def preflight_stop(self, axes, origin):
        if not stop_axes(self.endpoint, axes, factory=self.factory, owned=self.owned, rows=self.rows, connection_context=self.connection_context):
            raise PermissionError('Stop could not be verified. Steering was left stationary.')

        def encoders():
            if not self.owned():
                raise PermissionError('Telescope control changed hands.')
            return {key: self.get('telescope', 0, key) for key in ('slewing', 'azimuth', 'altitude')}

        verified = {}
        bands = []

        def check_during_settle():
            # The two encoder samples still have the same minimum spacing.
            # Use that interval for the remaining serialized admission GETs.
            bands[:] = self.rate_bands(axes)
            verified.update(self.pose_checked(encoders=False))

        halted = stationary_pose(encoders, deadline=monotonic()+5,
                                 error='The preflight Stop did not settle. Steering was left stationary.',
                                 while_settling=check_during_settle)
        if (not 0 <= halted['altitude'] <= 80 or abs(halted['altitude']-origin['altitude']) > .03
                or abs(difference(halted['azimuth'],origin['azimuth'])) > .03):
            raise PermissionError('The mount moved during the Stop check.')
        return dict(verified,**halted), bands

    def rate_bands(self, axes):
        bands = []
        for axis in (0, 1):
            ranges = self.get('telescope', 0, 'axisrates', axis) if axis in axes else ()
            ceiling = float('inf') if self.updated_driver else self.LEGACY_MAX_RATE[axis]
            bands.append([(band['Minimum'], min(ceiling, band['Maximum'])) for band in ranges
                          if band['Minimum'] <= ceiling and band['Maximum'] > 0])
        return bands

    def rates(self, vector, bands, current):
        if self.updated_driver:
            # This driver services one motor command at a time. A small
            # cross-axis deflection must not replace the intended command.
            axis = max(range(2), key=lambda axis: abs(vector[axis]) if bands[axis] else -1)
            vector = tuple(value if index == axis else 0. for index, value in enumerate(vector))
        result = []
        for axis, component in enumerate(vector):
            magnitude = abs(component)
            if not magnitude or not bands[axis]:
                result.append(0.)
                continue
            ceiling = float('inf')
            if axis == 1 or not self.updated_driver:
                angle, limit = ((current['azimuth'], 360) if axis == 0 else (current['altitude'], 80))
                room = limit - angle if component > 0 else angle
                ceiling = max(0, (room - .2) / self.STOP_RESERVE)
            desired = max(upper for _, upper in bands[axis]) * min(magnitude, 1.)
            # Continuous ranges retain the requested rate. For disjoint or
            # fixed device rates, select the closest rate that can still stop.
            reachable = [min(max(desired, lower), upper, ceiling)
                         for lower, upper in bands[axis] if lower <= ceiling]
            rate = min(reachable, key=lambda speed: abs(speed-desired), default=0.)
            result.append(copysign(rate, component) if rate else 0.)
        return result

    def azimuth_delta(self, current, previous):
        return difference(current, previous) if self.updated_driver else current-previous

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
        driver = verify_manual_driver(self)
        self.updated_driver = driver == UPDATED_MANUAL_DRIVER
        if self.keep_idle_camera and not self.updated_driver:
            raise PermissionError('The driver changed. Reconnect before steering with the camera connected.')
        origin = self.pose_checked()
        if origin['slewing']:
            raise PermissionError('Wait for the mount to stop before steering.')
        axes = [axis for axis in (0, 1) if self.get('telescope', 0, 'canmoveaxis', axis)]
        if self.updated_driver and axes:
            origin, bands = self.preflight_stop(axes, origin)
        else:
            bands = self.rate_bands(axes)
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
            ('telescope', 0, 'atpark', False), ('camera', 0, 'connected', self.keep_idle_camera),
            ('camera', 1, 'connected', self.keep_idle_wide),
        )
        if self.keep_idle_camera:
            safety_checks += (('camera', 0, 'camerastate', 0),)
        if self.keep_idle_wide:
            safety_checks += (('camera', 1, 'camerastate', 0),)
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
                if (not 0 <= pose['altitude'] <= 80 or
                        not self.updated_driver and abs(pose['azimuth'] - previous_azimuth) > 180):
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
                    # A zero on the old axis must reach the device before a
                    # new axis starts. On this driver it can stop either motor.
                    for axis, rate in sorted(enumerate(requested), key=lambda entry: bool(entry[1])):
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
                    progress = (angle - progress_position[axis] if axis else
                                self.azimuth_delta(angle, progress_position[axis]))
                    if rate and copysign(1., rate) * progress >= .03:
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
        if not self.updated_driver and abs(pose['azimuth'] - previous_azimuth) > 180:
            raise RuntimeError('The mount moved beyond the steering envelope.')
        self.position(pose)
        return pose

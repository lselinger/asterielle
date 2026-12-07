# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded, signed Scenery steering qualification. Local worker entry only."""

from threading import Condition, Lock
from time import monotonic, time

from .native_arm import (ArmStop, NativeArmOperation, OBSERVATION_AUTHORIZATION,
                         read_stationary_arm_recovery)
from .native_scenery import NativeSceneryLive

CARDINALS = (0, 90, 180, 270)
STEERING_RATES = {0:(60,240), 1:(120,480)}
RATES = frozenset(rate for pair in STEERING_RATES.values() for rate in pair)
HEARTBEAT = .38
RENEW = .42
PULSE_SECONDS = 1
ALTITUDE_RANGE = (2, 65)
ALTITUDE_TRAVEL_LIMIT = 15
AZIMUTH_TRAVEL_LIMIT = 30
POSITION_TIMEOUT = .55



class SteeringIntent:
    def __init__(self, clock=monotonic):
        self.clock = clock
        self.condition = Condition()
        self.value = None
        self.updated = 0
        self.reason = None
        self.stop_received_at = None

    def set(self, vector):
        if (type(vector) is not list or len(vector)!=2
                or type(vector[0]) is not int or vector[0] not in CARDINALS
                or type(vector[1]) is not int or vector[1] not in RATES):
            raise ValueError('Choose a bounded cardinal steering input')
        with self.condition:
            self._expire()
            if self.reason is None:
                self.value = tuple(vector)
                self.updated = self.clock()
                self.condition.notify()

    def stop(self, reason):
        with self.condition:
            if self.reason is None:
                self.reason = reason
                self.stop_received_at = time()
                self.condition.notify()

    def _expire(self):
        if self.value and self.reason is None and self.clock()-self.updated >= HEARTBEAT:
            self.reason = 'heartbeat_lost'
            self.stop_received_at = time()

    def read(self):
        with self.condition:
            self._expire()
            return self.value, self.reason

    def wait(self, seconds):
        with self.condition:
            self.condition.wait(seconds)


class NativeScenerySteeringProbe(NativeSceneryLive):
    """One short experimental gesture; final Stop and idle stay on the signed path."""

    MAX_SECONDS = 45

    def __init__(self, *args, steering, **kwargs):
        super().__init__(*args, **kwargs)
        self.steering = steering
        self.steering_receipt = None
        self.steering_origin = None

    def _prepare_steering(self):
        before = self._stationary_position(self.preview_device_readback[0])
        self._exchange('scope_speed_move', dict(angle=0,speed=0,dur_sec=PULSE_SECONDS), timeout=.25)
        self.stop.wait(.45)
        baseline = self._stationary_position()
        if max(abs(x) for x in self._delta(before, baseline)) > .02 or not ALTITUDE_RANGE[0] < baseline[0] < ALTITUDE_RANGE[1]:
            raise ArmStop('steering_initial_position_not_clear_and_stationary')
        if self.steering_origin is None:
            self.steering_origin = baseline
        return baseline

    def _await_steering(self, baseline):
        self.progress(dict(phase='steering_ready', baseline=baseline))
        ready_until = self.now()+6
        while self.now() < ready_until and not self.cancel_requested.is_set():
            wanted,reason = self.steering.read()
            if reason:
                return
            if wanted:
                self._run_steering(baseline)
                return
            self.steering.wait(.03)

    def _preview_iteration(self):
        self._await_steering(self._prepare_steering())
        self.cancel_requested.set()

    @staticmethod
    def _delta(before, after):
        return (after[0]-before[0],(after[1]-before[1]+180)%360-180)

    def _room_for_pulse(self, position, angle, speed=240):
        if not self._within_envelope(position):
            return False
        margin = .15 + 1.25 * speed / 240
        alt, az = self._delta(self.steering_origin, position)
        if angle == 90:
            return position[0] < ALTITUDE_RANGE[1]-margin and alt < ALTITUDE_TRAVEL_LIMIT-margin
        if angle == 270:
            return position[0] > ALTITUDE_RANGE[0]+margin and alt > -ALTITUDE_TRAVEL_LIMIT+margin
        return (az if angle == 0 else -az) < AZIMUTH_TRAVEL_LIMIT-margin

    def _within_envelope(self, position):
        alt, az = self._delta(self.steering_origin, position)
        return (abs(alt) <= ALTITUDE_TRAVEL_LIMIT and abs(az) <= AZIMUTH_TRAVEL_LIMIT
                and ALTITUDE_RANGE[0] < position[0] < ALTITUDE_RANGE[1])

    def _motion_interrupted(self):
        return self.cancel_requested.is_set() or self.steering.read()[1] is not None

    def _run_steering(self, baseline):
        receipt = self.steering_receipt = dict(baseline=baseline,commands=[],samples=[],stop_acknowledged=False)
        if self.steering_origin is None:
            self.steering_origin = baseline
        position = baseline
        started = self.now()
        wire_window = started
        last = None
        recovered_position = None
        renewal = sample_due = started
        try:
            while not self.cancel_requested.is_set():
                wanted,reason = self.steering.read()
                now = self.now()
                if reason:
                    receipt['stop_reason'] = reason
                    break
                if wanted != last or now >= renewal:
                    if not self._room_for_pulse(position, *wanted):
                        receipt['stop_reason'] = 'travel_limit'
                        break
                    if last is not None and wanted[0]!=last[0]:
                        self._steering_command(last[0],0,'direction_stop')
                        current, reason = self.steering.read()
                        if reason or self.cancel_requested.is_set():
                            receipt['stop_reason'] = reason or 'controller_cancelled'
                            break
                        if current != wanted:
                            continue
                    last = wanted
                    self._steering_command(*wanted,kind='pulse')
                    renewal = self.now()+RENEW
                    self.progress(dict(phase='steering_moving'))
                if self.now() >= sample_due:
                    sent_at = time()
                    try:
                        position = self._horizontal_position(timeout=POSITION_TIMEOUT,interrupt=self._motion_interrupted)
                    except InterruptedError:
                        receipt['stop_reason'] = self.steering.read()[1] or 'controller_cancelled'
                        break
                    except TimeoutError:
                        # Cancel the gesture immediately. Stop consumes the
                        # late coordinate reply before checking its own reply.
                        receipt['stop_reason'] = 'position_delayed'
                        break
                    received_at = time()
                    receipt['max_position_reply_ms'] = max(receipt.get('max_position_reply_ms',0),
                                                           round((received_at-sent_at)*1000))
                    receipt['samples'].append(dict(sent_at=sent_at,received_at=received_at,position=position))
                    if not self._within_envelope(position):
                        raise ArmStop('steering_travel_envelope')
                    del receipt['samples'][1:-95]
                    if now-wire_window >= 20:
                        self.received,self.frames = len(self.buffer),0
                        del self.rows[:-128]
                        del self.tracking_faults[:-32]
                        wire_window = now
                    sample_due = self.now()+.045
                self.steering.wait(.012)
            else:
                receipt['stop_reason'] = self.steering.read()[1] or 'controller_cancelled'
        finally:
            if last is not None:
                try:
                    self._steering_command(last[0],0,'stop')
                except (ArmStop, OSError):
                    receipt['stop_reply_unavailable'] = True
                    recovered_position = self._recover_stopped_position()
                    if recovered_position is None:
                        raise
                else:
                    receipt['stop_acknowledged'] = True
        receipt['stop_received_at'] = self.steering.stop_received_at
        if recovered_position is None:
            for _ in range(3):
                sent_at = time()
                position=self._horizontal_position(timeout=.65)
                receipt['samples'].append(dict(sent_at=sent_at,received_at=time(),position=position,after_stop=True))
                self.stop.wait(.065)
            receipt['after'] = self._settled_position()
        else:
            receipt['after'] = recovered_position
            receipt['stop_evidence'] = 'two_fresh_native_position_readbacks'
        receipt['stationary_verified'] = True
        self.progress(dict(phase='steering_stopped',steering=receipt))

    def _recover_stopped_position(self):
        """An ambiguous native zero can be reconciled by fresh signed reads."""
        # Wait out the requested lease before observing. Time alone is never
        # stop evidence, even if the device accepted a timed movement.
        if self.stop.wait(PULSE_SECONDS+.1):
            return None

        def observe():
            operation = NativeArmOperation(self.target, self.signer, socket_factory=self.factory,
                                           stop=self.stop, event_recorder=self.event_recorder)
            # A separate status session has a short limit. It has no movement
            # capability and does not reopen or adopt the original gesture.
            operation.MAX_SECONDS = 3
            return operation.observe(authorization=OBSERVATION_AUTHORIZATION,
                                     arm_recovery=True, arm_position=True)

        reading = read_stationary_arm_recovery(observe, dict(close=False, tracking=False, equ_mode=False),
                                               self.stop.wait, intervals=(.45,))
        position = reading.get('mount_position')
        if (reading['stationary_samples'] == 2 and not reading['tracking_faults']
                and position and self._within_envelope(position)):
            return position
        return None

    def _steering_command(self, angle, speed, kind):
        receipt = self.steering_receipt
        row = dict(angle=angle,speed=speed,kind=kind,dispatch_at=time())
        receipt['commands'].append(row)
        del receipt['commands'][1:-95]
        interrupt = self.pending_rpc if speed==0 else None
        # Dispatch Stop immediately. A busy firmware read can delay its reply
        # beyond a motion pulse's response budget even while zero takes effect.
        self._exchange('scope_speed_move',dict(angle=angle,speed=speed,dur_sec=PULSE_SECONDS),interrupt,
                       timeout=.65 if speed==0 else .25)
        row['acknowledged_at'] = time()

    def _preview_receipt(self):
        return dict(steering=self.steering_receipt)


class SteeringSlot:
    """One input owner at a time on the existing native Live View worker pipe."""

    def __init__(self):
        self.lock = Lock()
        self.intent = None

    def arm(self):
        with self.lock:
            if self.intent is None:
                self.intent = SteeringIntent()

    def current(self):
        with self.lock:
            return self.intent

    def clear(self):
        with self.lock:
            self.intent = None


class NativeLiveSteering(NativeScenerySteeringProbe):
    MAX_SECONDS = NativeSceneryLive.MAX_SECONDS

    def __init__(self, *args, slot, steering_origin=None, **kwargs):
        super().__init__(*args, steering=None, **kwargs)
        self.slot = slot
        self.steering_origin = steering_origin
        self.origin_reported = False
        self.steering_history = []

    def _preview_iteration(self):
        intent = self.slot.current()
        if self.steering_origin is None:
            self.steering_origin = self._stationary_position(self.preview_device_readback[0])
        if not self.origin_reported:
            self.progress(dict(phase='scenery_steering_origin',position=self.steering_origin))
            self.origin_reported = True
        if intent is None:
            return NativeSceneryLive._preview_iteration(self)
        self.steering = intent
        self.steering_receipt = None
        try:
            if intent.read()[1] is None:
                # The native loop has just checked Scenery and device state.
                # Previous gestures and steps complete only after verified Stop.
                baseline = self._stationary_position(self.preview_device_readback[0])
                self._await_steering(baseline)
        finally:
            if self.steering_receipt:
                self.steering_history = (self.steering_history+[self.steering_receipt])[-12:]
            self.slot.clear()
            self.steering = None
            self.progress(dict(phase='steering_disarmed'))

    def _preview_receipt(self):
        return dict(NativeSceneryLive._preview_receipt(self),steering_history=self.steering_history)

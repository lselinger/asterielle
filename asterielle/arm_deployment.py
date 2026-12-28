# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded, encoder-verified physical preparation of the S30 Pro in Alt/Az."""
from threading import Event, Lock, Thread
from time import monotonic

from .alpaca_connection import command_ack
from .alpaca_motion import MotionTransport
from .mount_recovery import UPDATED_MANUAL_DRIVER, stationary_pose, stop_axes, verify_manual_driver
from .survey import AxisPulse, difference, stamp


class ArmDeployment(AxisPulse):
    """Move only the secondary axis from its verified folded position."""

    TARGET = 3.5
    MAX_ALTITUDE = 5.0
    READ_LIMIT = 600
    # Change speed in motion at encoder checkpoints. The last approach
    # retains the previously qualified fine rate and the 5° hard limit.
    SEGMENTS = ((-17., 6.), (-6., 3.), (.5, 1.4), (TARGET, .65))
    ENCODER_TIMEOUT = 1.25
    PROGRESS_TIMEOUT = 2.
    STOP_RESERVE = 2.

    def __init__(self, endpoint, *, stop, owned, progress, connection_context=None):
        super().__init__(endpoint, factory=MotionTransport, stop=stop, progress=progress, connection_context=connection_context)
        self.owned = owned
        self.deadline = monotonic() + 150
        self.moving = False
        self.sample_interval = .1

    def checked(self):
        if not self.owned():
            raise RuntimeError('Mount ownership changed during arm preparation.')

    def get(self,kind,number,member,axis=None):
        try:
            return super().get(kind,number,member,axis)
        except OSError as error:
            self.rows.append(dict(method='GET',member=member,outcome=type(error).__name__))
            # Only a status read can be retried. The independent pulse stop
            # stays on schedule and motion setters are never repeated.
            if self.moving:
                raise
            self.checked()
            return super().get(kind,number,member,axis)

    def checked_pose(self, azimuth=None):
        self.checked()
        pose = {key: self.get('telescope', 0, key) for key in (
            'connected', 'tracking', 'slewing', 'alignmentmode', 'altitude', 'azimuth', 'athome'
        )}
        pose['home'] = pose.pop('athome')
        pose['measured_at'] = stamp()
        if not pose['connected'] or pose['tracking'] or pose['alignmentmode'] != 0:
            raise RuntimeError('Arm preparation requires a connected Alt/Az mount with tracking off.')
        if not -90 <= pose['altitude'] <= self.MAX_ALTITUDE:
            raise RuntimeError('Arm encoder left the preparation range.')
        if azimuth is not None and abs(difference(pose['azimuth'], azimuth)) > .2:
            raise RuntimeError('Unexpected azimuth movement during arm preparation.')
        if any(self.get('camera', number, 'connected') for number in (0, 1)):
            raise RuntimeError('Both cameras must be released during arm movement.')
        return pose

    def stationary(self, azimuth=None):
        pose = self.checked_pose(azimuth)
        if pose['slewing']:
            raise RuntimeError('The mount must be stationary before arm preparation.')
        return pose

    def settled(self, azimuth):
        return stationary_pose(lambda: self.checked_pose(azimuth),
                               deadline=min(self.deadline, monotonic() + 6), altitude_tolerance=.12,
                               error='The arm has not confirmed a stop. Keep clear of the telescope.')

    def lift(self, pose, speeds):
        """Lift through the rate changes with one independent stop watchdog."""
        dispatch = Lock()
        finished = Event()
        expired = Event()
        stop_unconfirmed = Event()
        azimuth = pose['azimuth']
        altitude = pose['altitude']
        active = 0.
        progress_altitude = altitude
        progress_until = self.deadline
        clear_until = self.deadline

        def stop_axis():
            while not finished.is_set():
                if self.stop.wait(.02):
                    break
                if monotonic() >= min(clear_until, progress_until):
                    expired.set()
                    break
            with dispatch:
                if active:
                    if not stop_axes(self.endpoint, (1,), factory=self.factory, owned=self.owned, rows=self.rows, connection_context=self.connection_context):
                        stop_unconfirmed.set()

        self.checked()
        timer = Thread(target=stop_axis, daemon=True, name='arm-deployment-stop')
        timer.start()
        self.moving = True
        interrupted = False
        command_uncertain = False
        try:
            segment = 0
            safety_check = 0.
            next_safety_member = 'azimuth'
            while not (self.stop.is_set() or expired.is_set()):
                self.checked()
                sample_time = monotonic()
                sample = self.get('telescope', 0, 'altitude')
                if not altitude-.12 <= sample <= self.MAX_ALTITUDE:
                    raise RuntimeError('Altitude moved outside the approved lift.')
                altitude = sample
                if altitude - progress_altitude >= .05:
                    progress_until = sample_time + self.PROGRESS_TIMEOUT
                    progress_altitude = altitude
                if altitude >= self.TARGET:
                    break
                if active:
                    clear_until = min(sample_time + self.ENCODER_TIMEOUT, self.deadline,
                                      sample_time + (self.MAX_ALTITUDE - altitude) / active - self.STOP_RESERVE)
                while altitude >= self.SEGMENTS[segment][0]:
                    segment += 1
                rate = speeds[segment]
                # Reserve for an outstanding rate change and for Stop itself.
                # Keep using the current (faster) rate until a slower PUT is confirmed.
                bound = max(active, rate)
                clear_until = min(sample_time + self.ENCODER_TIMEOUT, self.deadline,
                                  sample_time + (self.MAX_ALTITUDE - altitude) / bound - self.STOP_RESERVE)
                with dispatch:
                    if (self.stop.is_set() or expired.is_set()
                            or monotonic() >= min(clear_until, progress_until)):
                        interrupted = True
                        break
                    if rate != active:
                        issued = monotonic()
                        if not active:
                            progress_until = issued + self.PROGRESS_TIMEOUT
                        active = rate
                        try:
                            self.put(1, rate)
                        except (OSError, RuntimeError, ValueError):
                            command_uncertain = True
                            break
                        self.rows[-1].update(altitude=altitude, ack_seconds=round(monotonic()-issued, 3))
                        clear_until = min(sample_time + self.ENCODER_TIMEOUT, self.deadline,
                                          sample_time + (self.MAX_ALTITUDE - altitude) / active - self.STOP_RESERVE)
                self.progress(f"Opening arm · {altitude:.1f}°")
                if self.stop.is_set() or expired.is_set():
                    break
                if monotonic() >= safety_check:
                    measurement = self.get('telescope', 0, next_safety_member)
                    if next_safety_member == 'azimuth':
                        if abs(difference(measurement, azimuth)) > .2:
                            raise RuntimeError('Unexpected azimuth movement during arm preparation.')
                        next_safety_member = 'tracking'
                    else:
                        if measurement:
                            raise RuntimeError('Unexpected tracking during arm preparation.')
                        next_safety_member = 'azimuth'
                    safety_check = monotonic() + .25
                self.stop.wait(self.sample_interval)
        except OSError:
            interrupted = True
        finally:
            finished.set()
            timer.join(4)
            self.moving = False
            if timer.is_alive():
                raise RuntimeError('The stop request is still unresolved. Keep clear of the telescope.')
        if command_uncertain or stop_unconfirmed.is_set():
            # Read verification may establish the stopped position. It does not
            # justify sending another positive rate after ambiguous delivery.
            return 'unconfirmed_command'
        return 'interrupted' if interrupted or expired.is_set() else 'finished'

    def open(self, mark):
        driver = verify_manual_driver(self, verify_identity=True)
        start = self.stationary()
        azimuth = start['azimuth']
        if not start['home'] or not -90 <= start['altitude'] <= -89:
            raise PermissionError('Open Arm requires the verified folded position in Alt/Az.')
        if self.stop.is_set():
            return 'stopped', start
        if self.get('telescope',0,'canmoveaxis',1) is not True:
            raise PermissionError('The onboard driver does not support the arm axis.')
        rates=self.get('telescope',0,'axisrates',1)
        def supported(rate):
            return any(r['Minimum'] <= rate <= r['Maximum'] for r in rates)
        if not all(supported(rate) for rate in (1., .65)):
            raise PermissionError('The approved arm rates are unavailable.')
        if self.get('telescope',0,'atpark'):
            if not self.get('telescope',0,'canunpark'):
                raise PermissionError('The mount cannot release logical Park.')
            mark()
            self.tx += 1
            accepted = command_ack(self.connection_context, 'telescope', 0, lambda:
                self.raw.pointing_command(self.endpoint,'unpark',{},self.tx,2), self.tx)
            if not self.raw.closed or accepted['ErrorNumber'] or self.get('telescope',0,'atpark'):
                raise RuntimeError('Logical Unpark could not be verified.')
            held=self.stationary(azimuth)
            if not held['home'] or abs(held['altitude']-start['altitude'])>.1:
                raise RuntimeError('The arm moved unexpectedly during Unpark.')
        if driver == UPDATED_MANUAL_DRIVER:
            if not stop_axes(self.endpoint, (1,), factory=self.factory, owned=self.owned, rows=self.rows, connection_context=self.connection_context):
                raise PermissionError('Stop could not be verified. The arm was left folded.')
            start = self.settled(azimuth)
            if not start['home'] or not -90 <= start['altitude'] <= -89:
                raise PermissionError('The folded position changed before deployment.')
        speeds = [max(rate for rate in (maximum, 4., 2., 1., .65)
                      if rate <= maximum and supported(rate)) for _, maximum in self.SEGMENTS]
        pose = start
        for attempt in range(3):
            if self.stop.is_set() or pose['altitude'] >= self.TARGET-.25:
                break
            before = pose['altitude']
            mark()
            lift_result = self.lift(pose, speeds)
            pose = self.settled(azimuth)
            if pose['altitude'] < before-.1:
                raise RuntimeError('The arm moved opposite to the commanded direction.')
            if self.stop.is_set() or lift_result == 'finished':
                break
            if lift_result == 'unconfirmed_command' or pose['altitude'] - before < .15 or attempt == 2:
                return 'interrupted', pose
        if self.stop.is_set():
            return 'stopped', pose
        if pose['home'] or not self.TARGET-.25 <= pose['altitude'] <= self.MAX_ALTITUDE:
            raise RuntimeError('The arm did not reach the verified preparation position.')
        return 'open', pose

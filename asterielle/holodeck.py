# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local virtual equipment. This provider has no device transport or live credentials."""
from datetime import datetime, timedelta, timezone
import re
import struct
from threading import RLock
from time import monotonic
from uuid import uuid4

from .preview import Pixels, display_png
from .synthetic_sky import raster, training_nebula
from .holodeck_scene import OPTICS, horizon, scenery

STORAGE_GB = {'s30': 64, 's30-plus': 64, 's30-pro': 128, 's50': 64, 's50-pro': 128}
SCENARIOS = {
    'clear': 'Clear sky', 'clouds': 'Passing clouds', 'connection': 'Transient connection loss',
    'slow': 'Delayed camera response', 'timeout': 'Image transfer timeout',
    'transfer': 'Interrupted image transfer', 'telemetry': 'Interrupted camera readback',
    'stale': 'Camera readback unavailable', 'replacement': 'Completed buffer changed',
    'command': 'Exposure command rejected', 'solve': 'First solve fails', 'focus': 'Poor initial focus',
    'battery': 'Low battery', 'storage': 'Insufficient virtual storage',
}
FILTERS = ('IR Cut', 'LP', 'Dark')
START = datetime(2026, 10, 15, 5, tzinfo=timezone.utc)


SCIENCE_SHAPE = (768, 432)

class VirtualEquipment:
    def __init__(self, model, site, *, clock=monotonic):
        self.lock = RLock()
        self.model, self.site, self.clock = model, {**site, 'elevation_m': 0}, clock
        self.scenario, self.epoch, self.epoch_tick = 'clear', START, self.clock()
        self.scenario_revision = 0
        self.reset()

    def reset(self):
        with self.lock:
            self.last_tick = self.clock()
            self.connected, self.arm, self.tracking = False, 'stowed', False
            self.az, self.alt = 0., 0.
            self.target = self.intent = self.arm_motion = self.slew = None
            self.focus, self.filter, self.heater = 160, FILTERS[0], False
            self.mount_mode, self.sequence = 'Alt/Az', 0
            self.battery, self.used, self.charging = 92., 0, False
            self.triggered = set()
            self.frames = {}
            self.preview_pose = None
            self.exposing = False
            self.camera_readback_available = True
            self.tracking_at = -float('inf')
            self.temperature = self.ambient_temperature
            self.solar_sample = None
            self.polar_error = (1.45, -1.2)
            self.wedge_adjusted = False

    @property
    def environment(self):
        return {'America/Vancouver':'coastal','America/Santiago':'desert'}.get(self.site['timezone'],'prairie')

    @property
    def ambient_temperature(self):
        return {'America/Regina':7.,'America/Vancouver':11.,'America/Santiago':15.}.get(self.site['timezone'],9.)

    @property
    def optics(self):
        return OPTICS[self.model]

    @property
    def wide(self):
        return len(self.optics)==2

    @property
    def capacity(self):
        return STORAGE_GB[self.model] * 10**9

    @property
    def storage_free(self):
        return 0 if self.scenario=='storage' else max(0,self.capacity-self.used)

    def now(self):
        return self.epoch + timedelta(seconds=self.clock() - self.epoch_tick)

    def connect(self):
        with self.lock:
            self.connected = True
            self.last_tick = self.clock()

    def configure(self, scenario, utc, charging):
        with self.lock:
            if scenario not in SCENARIOS or type(charging) is not bool or type(utc) is not str or len(utc) > 32:
                raise ValueError('Choose a Simulator scenario, UTC time and power state.')
            try:
                date = datetime.fromisoformat(utc.replace('Z', '+00:00'))
            except ValueError:
                raise ValueError('Enter a UTC date and time.') from None
            if date.utcoffset() != timedelta(0) or not 2000 <= date.year <= 2050:
                raise ValueError('Choose a UTC date between 2000 and 2050.')
            self.epoch, self.epoch_tick = date, self.clock()
            self.scenario, self.charging = scenario, charging
            self.scenario_revision += 1
            self.triggered.clear()
            self.battery = 3. if scenario == 'battery' else 92.
            self.focus = 140 if scenario == 'focus' else 160
            self.tracking_at = -float('inf')
            self.solar_sample = None

    def once(self, scenario):
        with self.lock:
            if scenario == self.scenario and scenario not in self.triggered:
                self.triggered.add(scenario)
                return True
            return False

    def geometry(self, target):
        from .pointing_parameters import outdoor_geometry

        values = outdoor_geometry(target, {key: value for key, value in self.site.items() if key != 'name'}, self.now())
        az = values['azimuth_degrees']
        values['horizon_degrees'] = horizon(az, self.environment)
        return values

    def tick(self):
        with self.lock:
            now = self.clock()
            dt = max(0., now - self.last_tick)
            if self.connected:
                rate = .003 + .007*self.exposing + .006*self.heater + .004*bool(self.intent or self.slew or self.arm_motion)
                self.battery = min(100., max(0., self.battery + dt * (.08*self.charging-rate)))
            equilibrium = self.ambient_temperature + 3*self.exposing + 5*self.heater
            self.temperature += (equilibrium-self.temperature)*min(1.,dt/24)
            if self.arm_motion:
                started, beginning, destination = self.arm_motion
                progress = min(1., (now - started) / 1.2)
                self.alt = beginning + (destination - beginning) * progress
                if progress == 1.:
                    self.arm = 'stowed' if destination == 0. else 'deployed'
                    self.arm_motion = None
            elif self.slew:
                started, initial, destination = self.slew
                fraction = min(1., (now-started)/.5)
                self.az = (initial[0]+((destination[0]-initial[0]+180)%360-180)*fraction)%360
                self.alt = initial[1]+(destination[1]-initial[1])*fraction
                if fraction == 1.:
                    self.slew = None
            elif self.intent:
                with self.intent.lock:
                    travel = max(0., min(now, self.intent.deadline) - self.last_tick)
                    if not self.intent.ended.is_set():
                        x, y = self.intent.vector
                        self.az = (self.az + 6 * x * travel) % 360
                        self.alt = max(0., min(90., self.alt + 6 * y * travel))
                    if self.intent.ended.is_set() or now >= self.intent.deadline:
                        self.intent = None
            elif self.tracking and self.target and now - self.tracking_at >= 1.:
                pose = self.geometry(self.target)
                self.az, self.alt = pose['azimuth_degrees'], pose['altitude_degrees']
                self.tracking_at = now
            self.last_tick = now

    def move_arm(self, opened):
        with self.lock:
            self.tick()
            self.intent = self.target = self.slew = None
            self.tracking = False
            self.arm_motion = (self.clock(), self.alt, 35. if opened else 0.)
            self.arm = 'opening' if opened else 'closing'

    def steer(self, action, fields):
        with self.lock:
            from .axis_steering import SteeringIntent

            self.tick()
            gesture = fields['gesture']
            if type(gesture) is not str or not re.fullmatch(r'[a-zA-Z0-9-]{1,80}', gesture):
                raise ValueError('Invalid joystick gesture.')
            if action == 'start':
                if self.arm != 'deployed' or self.tracking or self.mount_mode != 'Alt/Az':
                    raise PermissionError('Deploy the virtual arm and stop tracking before manual steering.')
                intent = SteeringIntent(gesture, clock=self.clock)
                intent.update(0, fields.get('x', 0), fields.get('y', 0))
                self.intent = intent
            elif self.intent and self.intent.gesture == gesture:
                if action == 'stop':
                    self.intent = None
                elif not self.intent.update(fields['sequence'], fields['x'], fields['y']):
                    return {'active': False, 'position': self.encoder()}
            return {'active': bool(self.intent and self.intent.gesture == gesture), 'position': self.encoder()}

    def encoder(self):
        return dict(altitude=round(self.alt, 3), azimuth=round(self.az, 3), tracking=self.tracking,
                    alignmentmode=0 if self.mount_mode == 'Alt/Az' else 2, athome=self.arm == 'stowed',
                    atpark=self.arm == 'stowed', slewing=bool(self.intent or self.arm_motion or self.slew), connected=self.connected)

    def report(self):
        with self.lock:
            self.tick()
            return dict(source='synthetic_fixture', connected=self.connected, arm=self.arm,
                        battery_percent=round(self.battery, 1) if self.connected else None,
                        charging=self.charging if self.connected else None, temperature_c=round(self.temperature, 1), ambient_temperature_c=self.ambient_temperature,
                        storage_free_gb=round(self.storage_free/10**9, 3),
                        storage_total_gb=self.capacity//10**9, dew_heater=self.heater,
                        focus_position=self.focus, filter=self.filter, tracking=self.tracking,
                        camera_state=('Readback unavailable' if not self.camera_readback_available else
                                      'Exposing' if self.exposing else 'Idle'), encoder=self.encoder(),
                        camera_count=2 if self.wide else 1, simulated_at=self.now().isoformat(),
                        scenario=self.scenario, scenario_revision=self.scenario_revision, cloud_cover=self.cloud_cover,
                        optics=[dict(width=w,height=h,field_degrees=f) for w,h,f in self.optics],
                        observatory_clock='virtual_utc')

    @property
    def cloud_cover(self):
        return 78 if self.scenario == 'clouds' else 8

    def sunlight(self):
        instant = self.now()
        bucket = int(instant.timestamp()//60)
        if self.solar_sample is None or self.solar_sample[0] != bucket:
            sky_reference = dict(frame='J2000',ra_hours=0.,dec_degrees=0.)
            sun = self.geometry(sky_reference)['sun_altitude_degrees']
            self.solar_sample = bucket, max(.16,min(1., (sun+14)/35))
        return self.solar_sample[1]

    def frame(self, camera, *, clouded=False, preview=False, seconds=.2, science=False):
        self.tick()
        self.sequence += 1
        blur = abs(self.focus-184)/55
        if preview:
            with self.lock:
                azimuth, altitude = self.az, self.alt
                self.preview_pose = dict(azimuth=azimuth, altitude=altitude,
                                         horizon=horizon(azimuth,self.environment))
            return scenery(self.optics[camera], azimuth, altitude, defocus=blur, sky_brightness=self.sunlight(),
                           clouds=self.cloud_cover, seconds=seconds, filter_name=self.filter if camera==0 else 'IR Cut',
                           site=self.environment)
        seed = round(self.target['ra_hours']*10000) if self.target else 4217
        factor = 0. if clouded or self.filter=='Dark' else .85 if self.filter=='LP' else 1.
        shift = ((self.sequence%3)*.5,-(self.sequence%4)*.5)
        blur += 1.05
        frame = raster(self.sequence, camera, shape=SCIENCE_SHAPE, angle=(self.sequence%4)*.2,
                       shift=shift, blur=blur, strength=factor, grid=(7,9), seed=seed,
                       noise=22/max(1,(seconds/10)**.5) if science else 10)
        if science and self.target:
            return training_nebula(frame, self.target['id'], shift, blur, factor*min(1.75,seconds/20))
        return frame

    @staticmethod
    def pixels(frame):
        height, width = frame.shape[:2]
        channels = 1 if frame.ndim==2 else frame.shape[2]
        order = (1,0) if channels==1 else (1,0,2)
        return Pixels(width, height, memoryview(frame.transpose(order).astype('<u2').tobytes()), struct.Struct('<H'), channels)

    def cache_preview(self, pixels, camera):
        identifier = uuid4().hex
        self.frames[identifier] = (pixels, display_png(pixels, lambda: None, display_side=480), camera)
        if len(self.frames) > 8:
            del self.frames[next(iter(self.frames))]
        return identifier

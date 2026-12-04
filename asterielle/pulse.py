# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared read-only Pulse collector and diagnostic event allowlist."""

from collections import deque
from math import isfinite
from pathlib import Path
from threading import Condition, Thread
from time import monotonic, time
import json
import platform
import os

from .branding import MILESTONE
from .pulse_linux import LinuxSampler
from .pulse_wire import WIRE

SAMPLES = 120
EVENTS = 160
LEASE_SECONDS = 8
MAX_VIEWERS = 32
PHASES = {
    'connecting': 'Connecting observation source', 'ready': 'Observation source ready',
    'preparing': 'Preparing observation', 'acquiring': 'Acquiring target',
    'focusing': 'Focusing', 'imaging': 'Imaging', 'stopping': 'Stopping observation',
    'stopped': 'Observation ended', 'failed': 'Observation needs attention',
    'disconnected': 'Observation source disconnected', 'action_required': 'Operator action required',
    'disconnecting': 'Disconnecting observation source', 'aligning': 'Checking mount alignment',
    'tracking': 'Tracking target', 'acquired': 'Target acquired', 'recovering': 'Recovering observation',
}
SOURCES = {'alpaca':'Onboard Alpaca', 'archived-rehearsal':'Archived camera rehearsal', 'recorded':'Recorded Sky', 'simulator':'Simulator', 'indoor':'Indoor Hybrid',
           'native':'Native telescope', 'hybrid':'Indoor Hybrid', 'telescope':'Native telescope'}
CODES = {
    'startup': ('info', 'Application', 'Observatory process started'),
    'field-start': ('info','Acquisition','Independent camera acquisition started'),
    'field-completed': ('info','Acquisition','Independent camera acquisition complete'),
    'field-stopped': ('info','Acquisition','Independent camera acquisition stopped'),
    'field-failed': ('error','Acquisition','Independent camera acquisition failed'),
    'recorded-start': ('info', 'Acquisition', 'Recorded Sky replay started'),
    'recorded-completed': ('info', 'Acquisition', 'Recorded Sky replay complete'),
    'recorded-stopped': ('info', 'Acquisition', 'Recorded Sky replay stopped'),
    'recorded-failed': ('error', 'Acquisition', 'Recorded Sky replay failed'),
    'frame-accepted': ('info', 'Stacking', 'Frame registered and integrated'),
    'frame-rejected': ('warning', 'Stacking', 'Frame excluded from integration'),
    'frame-registration': ('warning', 'Stacking', 'Frame excluded · too few matching stars'),
    'frame-quality': ('warning', 'Stacking', 'Frame excluded · outside star quality limits'),
    'frame-streak': ('warning', 'Stacking', 'Independent exposure excluded · significant linear streak'),
    'frame-cloud': ('warning', 'Stacking', 'Independent exposure excluded · possible cloud'),
    'frame-overlap': ('warning', 'Stacking', 'Frame excluded · insufficient overlap'),
    'refinement-complete': ('info', 'Stacking', 'Final integration completed with pixel rejection'),
    'refinement-unavailable': ('warning', 'Stacking', 'Final refinement unavailable; running mean preserved'),
    'preview-failed': ('warning', 'Preview', 'Preview generation failed; keeping the previous preview'),
    'fits-saved': ('info', 'Storage', 'Linear FITS and coverage map written'),
    'sync-started': ('info', 'Storage', 'Native preservation started'),
    'sync-complete': ('info', 'Storage', 'Native files verified and preserved'),
    'sync-failed': ('warning', 'Storage', 'Native preservation needs attention in Storage settings'),
    'sync-deferred': ('info', 'Storage', 'Native preservation deferred · check Storage settings'),
    'save-failed': ('error', 'Storage', 'Could not finish saving recorded products'),
    'hardware-link': ('info', 'Communications', 'Telescope link changed'),
    'hardware-attention': ('warning', 'Communications', 'Telescope requires attention'),
    'wire-failure': ('warning', 'Communications', 'Measured device exchanges failed'),
    'recovery-start': ('warning', 'Recovery', 'Live View recovery started'),
    'recovery-end': ('info', 'Recovery', 'Live View recovery ended'),
    'sampling-gap': ('warning', 'Application', 'A host telemetry sample was unavailable'),
}
DETAILS = {'frame', 'speed', 'integration_seconds', 'processing_ms', 'wait_ms', 'rms_px',
           'matches', 'overlap', 'bytes', 'failures', 'timeouts', 'accepted', 'rejected',
           'rejected_pixel_samples', 'rejection_fraction', 'integration_processing_seconds',
           'trail_check_ms', 'transparency_vs_recent', 'background_rise_adu'}
PLOT_HOST = ('cpu_percent','used_bytes','rx_bps','tx_bps','disk_read_bps','disk_write_bps','temperature_c')
PLOT_APP = ('cpu_percent','rss_bytes','scheduler_delay_ms')
PLOT_PHOTON = ('queue_depth','processing_ms','render_ms','publish_wait_ms')


def scalars(data, allowed):
    return {key:data[key] for key in allowed if type(data.get(key)) in (int,float)
            and isfinite(data[key]) and 0 <= data[key] < 2**63}


def rejection_event(reason):
    if not reason:
        return 'frame-accepted'
    if reason == 'Too few consistent star matches to register this exposure.':
        return 'frame-registration'
    if reason in ('Too few measurable stars.', 'Star width exceeds the supported quality limit.'):
        return 'frame-quality'
    if reason == 'Significant linear streak detected.':
        return 'frame-streak'
    if reason == 'Severe star signal loss with a brighter sky (possible cloud).':
        return 'frame-cloud'
    if reason == 'Too little overlap with the reference frame.':
        return 'frame-overlap'
    return 'frame-rejected'


def runtime_version():
    try:
        candidate = json.loads((Path(__file__).resolve().parents[1]/'portable-release.json').read_text())['release']
        if isinstance(candidate,str) and 7 <= len(candidate) <= 40 and all(c in '0123456789abcdef' for c in candidate):
            return candidate
    except (OSError, ValueError, KeyError, TypeError):
        pass
    candidate = os.environ.get('ASTERIELLE_BUILD', '')
    return candidate if 7 <= len(candidate) <= 40 and all(c in '0123456789abcdef' for c in candidate) else None


class Pulse:
    def __init__(self, server, directory, *, sampler=None):
        self.server = server
        self.sampler = sampler or LinuxSampler(directory)
        self.started = monotonic()
        self.version = runtime_version()
        self.condition = Condition()
        self.latest = {}
        self.events = deque(maxlen=EVENTS)
        self.samples = deque(maxlen=SAMPLES)
        self.sequence = self.sample_id = 0
        self.viewers = {}
        self.thread = None
        self.closed = False
        self.protocol_failures = 0
        self.last_link = None
        self.last_recovery = False
        self.recovery_count = 0
        self.decoder_baseline = None
        self.event('startup')

    def event(self, code, details=None, *, source=None):
        if code not in CODES and code not in PHASES:
            return
        severity, subsystem, message = CODES[code] if code in CODES else (
            'error' if code == 'failed' else 'warning' if code == 'action_required' else 'info',
            'Acquisition', PHASES[code])
        entry = dict(at=time(), severity=severity, subsystem=subsystem, message=message)
        if source in SOURCES:
            entry['source'] = SOURCES[source]
        if details and (safe := scalars(details, DETAILS)):
            entry['details'] = safe
        with self.condition:
            self.sequence += 1
            self.events.append(dict(entry, sequence=self.sequence))

    def request(self, viewer, after=0, since=0):
        now = monotonic()
        with self.condition:
            self.viewers = {key:expiry for key, expiry in self.viewers.items() if expiry > now}
            if viewer in self.viewers or len(self.viewers) < MAX_VIEWERS:
                self.viewers[viewer] = now + LEASE_SECONDS
            if self.thread is None:
                self.thread = Thread(target=self.run, daemon=True, name='pulse-sampler')
                self.thread.start()
            self.condition.notify()
            if after > self.sequence:
                after = 0
            if since > self.sample_id:
                since = 0
            return dict(sample=self.latest, history=[row for row in self.samples if row['sample_id'] > since],
                        events=[row for row in self.events if row['sequence'] > after],
                        last_event=self.sequence, last_sample=self.sample_id, viewers=len(self.viewers),
                        version=self.version, milestone=MILESTONE, architecture=platform.machine(),
                        python=platform.python_version())

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()
        if self.thread:
            self.thread.join(timeout=1)

    def run(self):
        due = monotonic()
        while True:
            with self.condition:
                while not self.closed:
                    now = monotonic()
                    if max(self.viewers.values(), default=0) <= now:
                        self.condition.wait()
                        due = monotonic()
                    elif now < due:
                        self.condition.wait(due-now)
                    else:
                        break
                if self.closed:
                    return
            current = monotonic()
            try:
                self.sample(max(0,current-due)*1000)
            except (OSError, ValueError, IndexError):
                if not self.events or self.events[-1]['message'] != CODES['sampling-gap'][2]:
                    self.event('sampling-gap')
            due = current+1

    def sample(self, delay):
        host, app = self.sampler.sample()
        app.update(uptime_seconds=round(monotonic()-self.started,1), scheduler_delay_ms=round(delay,2),
                   http_connections=self.server.pulse_connections())
        if access := getattr(self.server,'access',None):
            with access.lock:
                now = access.clock()
                app['valid_sign_ins'] = sum(expires > now for expires in access.sessions.values())
        observe = getattr(self.server, 'immediate_observing', None)
        photon = observe.pulse_snapshot() if observe else {'phase':'disconnected','worker_active':False}
        if preservation := getattr(self.server,'native_sync',None):
            photon = dict(photon,**preservation.telemetry())
        observatory = self.observatory()
        wire = WIRE.snapshot()
        failures = sum(data['failures'] for data in wire.values())
        if failures > self.protocol_failures:
            self.event('wire-failure', {'failures':failures-self.protocol_failures,
                                       'timeouts':sum(data['timeouts'] for data in wire.values())})
        self.protocol_failures = failures
        with self.condition:
            self.sample_id += 1
            stamp = time()
            self.latest = {'at':stamp, 'host':host, 'app':app, 'photon':photon,
                           'observatory':observatory, 'communications':wire}
            self.samples.append({'sample_id':self.sample_id, 'at':stamp, **scalars(host,PLOT_HOST),
                                 'app':scalars(app,PLOT_APP), 'photon':scalars(photon,PLOT_PHOTON)})

    def observatory(self):
        telescope = getattr(self.server,'telescopes',None)
        if not telescope:
            return {'connection':'Disconnected'}
        if not telescope.lock.acquire(blocking=False):
            return {}
        try:
            key = telescope._store['selected_id']
            profile = telescope._record(key) if key else None
            hud = telescope.hud_snapshot()
            fields = {name:hud[name] for name in ('connection','battery','arm','mount','tracking','camera') if hud.get(name) is not None}
            if fields.get('connection') != self.last_link:
                self.event('hardware-attention' if hud.get('warning') else 'hardware-link')
                self.last_link = fields.get('connection')
            if not profile or profile['source']!='alpaca':
                if profile and profile['source']=='simulated':
                    fields['source']='Simulator'
                return fields
            fields['source']='Native telescope'
            from .telescope_service import MODELS
            if profile.get('model_key') in MODELS:
                fields['model']=MODELS[profile['model_key']]['name']
            live=telescope._scenery_live
            link=telescope._session.view(key)
            if link.get('owned_interfaces') is not None:
                fields['owned_interfaces']=len(link['owned_interfaces'])
            if fields.get('connection')=='Connected':
                if view:=telescope._scenery_live.hud(key):
                    if view.get('phase')=='live':
                        fields['live_viewers']=sum(live._viewer_current(viewer) for viewer in live.viewers)
                        if live.last_frame > 0 and live.frame:
                            fields['frame_age_ms']=round(max(0,monotonic()-live.last_frame)*1000,1)
                if position:=live.position(key):
                    fields.update(altitude=position['altitude'], azimuth=position['azimuth'])
                if live.state.get('profile_id')==key and live.state.get('phase')=='live':
                    if live.state.get('mount_mode') in ('eq','altaz','EQ','Alt/Az'):
                        fields['mount_mode']='EQ' if live.state['mount_mode'].lower()=='eq' else 'Alt/Az'
                    elapsed, sequence = monotonic(), live.state.get('sequence')
                    if type(sequence) is int and live.hud(key).get('fresh'):
                        if self.decoder_baseline:
                            when, last = self.decoder_baseline
                            if sequence >= last and 0 < elapsed-when <= 5:
                                fields['decoder_fps']=round((sequence-last)/(elapsed-when),1)
                        self.decoder_baseline=(elapsed, sequence)
                    else:
                        self.decoder_baseline=None
                wheel=telescope._native_filter.view(profile)
                if wheel.get('fresh') and wheel.get('position') in (1,2):
                    fields['filter']=('IR/CUT' if wheel['position']==1 else 'LP')
            recovering=bool(live.state.get('profile_id')==key and live.state.get('recovering'))
            if recovering!=self.last_recovery:
                self.event('recovery-start' if recovering else 'recovery-end')
                self.recovery_count+=recovering
                self.last_recovery=recovering
            fields['observed_reconnections']=self.recovery_count
            return fields
        finally:
            telescope.lock.release()

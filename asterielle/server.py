# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local-first Observatory HTTP server; explicit authenticated HTTPS for LAN."""

from functools import lru_cache
from datetime import datetime, timezone
from ipaddress import ip_address
from threading import BoundedSemaphore, Lock, RLock
import hmac
import argparse
import json
import hashlib
import logging
import re
import sqlite3
import secrets
import os
import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .branding import NAME, build_metadata, identity as application_identity
from .settings import SettingsStore, Conflict
from .survey_store import LIMIT as SURVEY_LIMIT, SURVEY_ENDPOINT, SurveyStore
from . import catalogue
from .simulator import SCENARIOS
from .adapters import DEVICES, device_snapshot, legacy_snapshot

DEFAULT_SETTINGS = SettingsStore()

WEB = Path(__file__).resolve().parent.parent / "web"
@lru_cache(maxsize=1)
def reference_assets():
    manifest = json.loads((WEB / 'target-image-references.json').read_text())
    return {entry['path']: entry for image in manifest['images'] + manifest.get('alternates', [])
            for entry in (image, image.get('detail')) if entry is not None}

PUBLIC_BRANDING = {
    '/branding/banner.webp': ('branding/banner.webp','image/webp'),
    '/branding/favicon.png': ('branding/favicon.png','image/png'),
    '/branding/starlight.css': ('branding/starlight.css','text/css; charset=utf-8'),
}

ASSETS = {
    '/pulse': ('pulse.html', 'text/html; charset=utf-8'),
    '/pulse.css': ('pulse.css', 'text/css; charset=utf-8'),
    '/pulse.js': ('pulse.js', 'text/javascript; charset=utf-8'),
    '/pulse-opportunity.js': ('pulse-opportunity.js', 'text/javascript; charset=utf-8'),
    '/pulse-page.js': ('pulse-page.js', 'text/javascript; charset=utf-8'),
    '/picture-frame': ('picture-frame.html', 'text/html; charset=utf-8'),
    '/picture-frame.css': ('picture-frame.css', 'text/css; charset=utf-8'),
    '/picture-sources.js': ('picture-sources.js', 'text/javascript; charset=utf-8'),
    '/picture-source-picker.js': ('picture-source-picker.js', 'text/javascript; charset=utf-8'),
    '/picture-frame.js': ('picture-frame.js', 'text/javascript; charset=utf-8'),
    '/picture-frame-page.js': ('picture-frame-page.js', 'text/javascript; charset=utf-8'),
    '/photographic-finish.js': ('photographic-finish.js', 'text/javascript; charset=utf-8'),
    '/stable-preview.js': ('stable-preview.js', 'text/javascript; charset=utf-8'),
    **PUBLIC_BRANDING,
    '/branding/wordmark.webp': ('branding/wordmark.webp','image/webp'),
    '/branding/horizon.webp': ('branding/horizon.webp','image/webp'),
    '/pocket/icon-maskable.png': ('pocket/icon-maskable.png','image/png'),
    '/pocket': ('pocket/index.html','text/html; charset=utf-8'),
    '/pocket/app.js': ('pocket/app.js','text/javascript; charset=utf-8'),
    '/pocket/app.css': ('pocket/app.css','text/css; charset=utf-8'),
    '/pocket/sw.js': ('pocket/sw.js','text/javascript; charset=utf-8'),
    '/pocket/manifest.webmanifest': ('pocket/manifest.webmanifest','application/manifest+json'),
    '/pocket/icon-192.png': ('pocket/icon-192.png','image/png'),
    '/pocket/icon-512.png': ('pocket/icon-512.png','image/png'),

    '/pointing-control.js': ('pointing-control.js','text/javascript; charset=utf-8'),
    '/survey.js': ('survey.js','text/javascript; charset=utf-8'),
    '/clear-horizon.js': ('clear-horizon.js', 'text/javascript; charset=utf-8'),
    '/sky-dome.js': ('sky-dome.js', 'text/javascript; charset=utf-8'),
    '/survey-assistance.js': ('survey-assistance.js', 'text/javascript; charset=utf-8'),
    '/planner-horizon.js': ('planner-horizon.js', 'text/javascript; charset=utf-8'),
    '/planner-horizon.css': ('planner-horizon.css', 'text/css; charset=utf-8'),
    "/image-view.js": ("image-view.js", "text/javascript; charset=utf-8"),
    "/image-view.css": ("image-view.css", "text/css; charset=utf-8"),
    "/browser-session.js": ("browser-session.js", "text/javascript; charset=utf-8"),
    "/image-library.js": ("image-library.js", "text/javascript; charset=utf-8"),
    '/guided-workflows.js': ('guided-workflows.js','text/javascript; charset=utf-8'),
    '/guided-workflows.css': ('guided-workflows.css','text/css; charset=utf-8'),
    '/first-light-experience.js': ('first-light-experience.js','text/javascript; charset=utf-8'),
    '/first-light-experience.css': ('first-light-experience.css','text/css; charset=utf-8'),
    '/task-workspace.js': ('task-workspace.js','text/javascript; charset=utf-8'),
    '/task-workspace.css': ('task-workspace.css','text/css; charset=utf-8'),
    '/circular-control.js': ('circular-control.js','text/javascript; charset=utf-8'),
    '/circular-control.css': ('circular-control.css','text/css; charset=utf-8'),
    '/remote-control.js': ('remote-control.js','text/javascript; charset=utf-8'),
    '/observatory-storage.js': ('observatory-storage.js', 'text/javascript; charset=utf-8'),
    '/status-workbench.js': ('status-workbench.js','text/javascript; charset=utf-8'),
    '/status-workbench.css': ('status-workbench.css','text/css; charset=utf-8'),
    '/observing-weather.js': ('observing-weather.js','text/javascript; charset=utf-8'),
    '/magic': ('magic.html','text/html; charset=utf-8'),
    '/magic.js': ('magic.js','text/javascript; charset=utf-8'),
    '/magic.css': ('magic.css','text/css; charset=utf-8'),
    '/pocket-magic.js': ('pocket-magic.js','text/javascript; charset=utf-8'),
    '/acquisition-budget.js': ('acquisition-budget.js','text/javascript; charset=utf-8'),
    '/night-programme.js': ('night-programme.js','text/javascript; charset=utf-8'),
    '/night-choreographer.js': ('night-choreographer.js','text/javascript; charset=utf-8'),
    '/wish.js': ('wish.js','text/javascript; charset=utf-8'),
    '/planner-weather.js': ('planner-weather.js','text/javascript; charset=utf-8'),
    '/observing-library.js': ('observing-library.js','text/javascript; charset=utf-8'),
    '/target-discovery.js': ('target-discovery.js','text/javascript; charset=utf-8'),
    '/target-pictures.js': ('target-pictures.js','text/javascript; charset=utf-8'),
    '/picture-studio.js': ('picture-studio.js','text/javascript; charset=utf-8'),
    '/picture-studio.css': ('picture-studio.css','text/css; charset=utf-8'),
    '/target-image-references.json': ('target-image-references.json','application/json; charset=utf-8'),
    '/imaging': ('imaging.html', 'text/html; charset=utf-8'),
    '/observe': ('immediate-observing.html', 'text/html; charset=utf-8'),
    '/immediate-observing.js': ('immediate-observing.js', 'text/javascript; charset=utf-8'),
    '/immediate-observing.css': ('immediate-observing.css', 'text/css; charset=utf-8'),
    '/imaging.js': ('imaging.js', 'text/javascript; charset=utf-8'),
    '/imaging-sessions.js': ('imaging-sessions.js', 'text/javascript; charset=utf-8'),
    '/scientific-display.js': ('scientific-display.js', 'text/javascript; charset=utf-8'),
    '/application-shell.js': ('application-shell.js','text/javascript; charset=utf-8'),
    '/observatory-hud.css': ('observatory-hud.css','text/css; charset=utf-8'),
    '/observatory-hud.js': ('observatory-hud.js','text/javascript; charset=utf-8'),
    '/application-shell.css': ('application-shell.css','text/css; charset=utf-8'),
    '/visual/frame-starship-start.svg': ('visual/frame-starship-start.svg','image/svg+xml'),
    '/visual/frame-starship-end.svg': ('visual/frame-starship-end.svg','image/svg+xml'),
    '/panel-frames.css': ('panel-frames.css','text/css; charset=utf-8'),
    '/scientific-media.css': ('scientific-media.css','text/css; charset=utf-8'),
    '/rapier.css': ('rapier.css', 'text/css; charset=utf-8'),
    '/model-artwork.js': ('model-artwork.js', 'text/javascript; charset=utf-8'),
    '/developer-models.js': ('developer-models.js', 'text/javascript; charset=utf-8'),
    '/imaging.css': ('imaging.css', 'text/css; charset=utf-8'),
    "/network-access.css": ("network-access.css", "text/css; charset=utf-8"),
    "/browser-id.js": ("browser-id.js", "text/javascript; charset=utf-8"),
    "/access": ("access.html", "text/html; charset=utf-8"),
    "/mobile-login.js": ("mobile-login.js", "text/javascript; charset=utf-8"),
    "/mobile-login.css": ("mobile-login.css", "text/css; charset=utf-8"),
    "/access.js": ("access.js", "text/javascript; charset=utf-8"),
    "/network-settings.js": ("network-settings.js", "text/javascript; charset=utf-8"),
    "/visual/console-rail-frame.svg": ("visual/console-rail-frame.svg", "image/svg+xml"),
    '/visual-system.css': ('visual-system.css', 'text/css; charset=utf-8'),
    '/visual-system.js': ('visual-system.js', 'text/javascript; charset=utf-8'),
    '/visual/observatory-sky.webp': ('visual/observatory-sky.webp', 'image/webp'),
    '/visual/s30-pro.webp': ('visual/s30-pro.webp', 'image/webp'),
    '/visual/s30.webp': ('visual/s30.webp', 'image/webp'),
    '/visual/s50.webp': ('visual/s50.webp', 'image/webp'),
    '/visual/s50-pro.webp': ('visual/s50-pro.webp', 'image/webp'),
    '/visual/console-frame.svg': ('visual/console-frame.svg', 'image/svg+xml'),
    '/visual/hero-hud.svg': ('visual/hero-hud.svg', 'image/svg+xml'),

    "/equipment-console.css": ("equipment-console.css", "text/css; charset=utf-8"),
    "/equipment-console.js": ("equipment-console.js", "text/javascript; charset=utf-8"),
    "/seestar-models.svg": ("seestar-models.svg", "image/svg+xml"),
    "/model-specs.js": ("model-specs.js", "text/javascript; charset=utf-8"),
    "/welcome": ("welcome.html", "text/html; charset=utf-8"),
    "/welcome.js": ("welcome.js", "text/javascript; charset=utf-8"),
    "/welcome.css": ("welcome.css", "text/css; charset=utf-8"),
    "/ready-screen.js": ("ready-screen.js", "text/javascript; charset=utf-8"),
    "/existing-preview.js": ("existing-preview.js", "text/javascript; charset=utf-8"),
    "/session-presence.js": ("session-presence.js", "text/javascript; charset=utf-8"),
    "/connection-journey.js": ("connection-journey.js", "text/javascript; charset=utf-8"),
    "/observatory-mode.js": ("observatory-mode.js", "text/javascript; charset=utf-8"),
    "/observatory-preferences.js": ("observatory-preferences.js", "text/javascript; charset=utf-8"),
    "/instrument.css": ("instrument.css", "text/css; charset=utf-8"),
    "/instrument.js": ("instrument.js", "text/javascript; charset=utf-8"),
    "/instrument-symbols.svg": ("instrument-symbols.svg", "image/svg+xml"),
    "/observatory-horizon.svg": ("observatory-horizon.svg", "image/svg+xml"),
    "/observatory.css": ("observatory.css", "text/css; charset=utf-8"),
    "/observatory.js": ("observatory.js", "text/javascript; charset=utf-8"),
    "/pulse-telemetry.js": ("pulse-telemetry.js", "text/javascript; charset=utf-8"),
    "/heater-control.js": ("heater-control.js", "text/javascript; charset=utf-8"),
    "/observing-preferences.js": ("observing-preferences.js", "text/javascript; charset=utf-8"),
    "/sample-age.js": ("sample-age.js", "text/javascript; charset=utf-8"),
    "/telescope-setup": ("onboarding.html", "text/html; charset=utf-8"),
    "/onboarding.js": ("onboarding.js", "text/javascript; charset=utf-8"),
    "/onboarding-model.js": ("onboarding-model.js", "text/javascript; charset=utf-8"),
    "/onboarding.css": ("onboarding.css", "text/css; charset=utf-8"),
    "/settings": ("settings.html", "text/html; charset=utf-8"),
    "/native-preservation.js": ("native-preservation.js", "text/javascript; charset=utf-8"),
    "/settings.js": ("settings.js", "text/javascript; charset=utf-8"),
    "/application-model.js": ("application-model.js", "text/javascript; charset=utf-8"),
    "/preferences.js": ("preferences.js", "text/javascript; charset=utf-8"),
    "/theme-boot.js": ("theme-boot.js", "text/javascript; charset=utf-8"),
    "/themes.css": ("themes.css", "text/css; charset=utf-8"),
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/equipment-status.js": ("equipment-status.js", "text/javascript; charset=utf-8"),
    "/live-dashboard.js": ("live-dashboard.js", "text/javascript; charset=utf-8"),
    "/developer-tools.js": ("developer-tools.js", "text/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/synthetic.svg": ("synthetic.svg", "image/svg+xml"),
    "/planner": ("planner.html", "text/html; charset=utf-8"),
    "/plan-navigation.js": ("plan-navigation.js", "text/javascript; charset=utf-8"),
    "/framing": ("framing.html", "text/html; charset=utf-8"),
    "/project-outlook.js": ("project-outlook.js", "text/javascript; charset=utf-8"),
    "/photographic-projects.js": ("photographic-projects.js", "text/javascript; charset=utf-8"),
    "/photographic-projects.css": ("photographic-projects.css", "text/css; charset=utf-8"),
    "/framing.js": ("framing.js", "text/javascript; charset=utf-8"),
    "/framing-geometry.js": ("framing-geometry.js", "text/javascript; charset=utf-8"),
    "/framing-state.js": ("framing-state.js", "text/javascript; charset=utf-8"),
    "/framing-canvas.js": ("framing-canvas.js", "text/javascript; charset=utf-8"),
    "/framing-hips.js": ("framing-hips.js", "text/javascript; charset=utf-8"),
    "/framing-objects.js": ("framing-objects.js", "text/javascript; charset=utf-8"),
    "/framing-mosaic.js": ("framing-mosaic.js", "text/javascript; charset=utf-8"),
    "/framing-sky-worker.js": ("framing-sky-worker.js", "text/javascript; charset=utf-8"),
    "/framing.css": ("framing.css", "text/css; charset=utf-8"),
    "/sky-atlas.js": ("sky-atlas.js", "text/javascript; charset=utf-8"),
    "/sky-atlas.css": ("sky-atlas.css", "text/css; charset=utf-8"),
    "/planner.js": ("planner.js", "text/javascript; charset=utf-8"),
    "/celestial-trajectory.js": ("celestial-trajectory.js", "text/javascript; charset=utf-8"),
    "/whole-night.js": ("whole-night.js", "text/javascript; charset=utf-8"),
    "/smart-intervals.js": ("smart-intervals.js", "text/javascript; charset=utf-8"),
    "/smart-optimize.js": ("smart-optimize.js", "text/javascript; charset=utf-8"),
    "/smart-worker.js": ("smart-worker.js", "text/javascript; charset=utf-8"),
    "/smart-preview.js": ("smart-preview.js", "text/javascript; charset=utf-8"),
    "/whole-night.css": ("whole-night.css", "text/css; charset=utf-8"),
    "/night-timeline.js": ("night-timeline.js", "text/javascript; charset=utf-8"),
    "/night-timeline.css": ("night-timeline.css", "text/css; charset=utf-8"),
    "/planner-window.js": ("planner-window.js", "text/javascript; charset=utf-8"),
    "/planner-visibility.js": ("planner-visibility.js", "text/javascript; charset=utf-8"),
    "/observing-time.js": ("observing-time.js", "text/javascript; charset=utf-8"),
    "/observing-time-data.js": ("observing-time-data.js", "text/javascript; charset=utf-8"),
    "/planner-model.js": ("planner-model.js", "text/javascript; charset=utf-8"),
    "/planner.css": ("planner.css", "text/css; charset=utf-8"),
    "/personal-targets.js": ("personal-targets.js", "text/javascript; charset=utf-8"),
    "/catalogue.json": ("catalogue.json", "application/json; charset=utf-8"),
}

for _file in (WEB/'workbench').rglob('*'):
    if _file.is_file() and _file.suffix in ('.js','.css','.webp'):
        _name=_file.relative_to(WEB).as_posix();ASSETS['/'+_name]=(_name,'image/webp' if _file.suffix=='.webp' else 'text/javascript; charset=utf-8' if _file.suffix=='.js' else 'text/css; charset=utf-8')
for _theme in ('deep-space','mission-control','red-night-vision','starship','holodeck'):
    _filename='workbench/artwork/'+_theme+'-cinematic.webp'
    if (WEB/_filename).is_file():
        ASSETS['/artwork/'+_theme+'-cinematic.webp']=(_filename,'image/webp')
ASSETS['/workbench']=('workbench.html','text/html; charset=utf-8')
ASSETS['/']=('workbench.html','text/html; charset=utf-8')

ASSETS['/shared/themes.css']=('themes.css','text/css; charset=utf-8')
ASSETS['/shared/panel-frames.css']=('panel-frames.css','text/css; charset=utf-8')


CALCULATIONS = BoundedSemaphore(2)
DISPLAY_UPLOAD = BoundedSemaphore(1)
TELESCOPE_SERVICE_LOCK = Lock()

@lru_cache(maxsize=16)
def visibility_response(encoded, personal_targets=None):
    # Cache serialized read-only results, never user plans or execution state.
    from .visibility import calculate
    from .observing_time import version
    request = json.loads(encoded)
    ids = request['target_ids']
    if (not isinstance(ids, list) or len(ids)>20 or any(not isinstance(key,str) for key in ids)
            or len(ids)!=len(set(ids))):
        raise ValueError('Choose at most 20 unique catalogue target IDs')
    targets = catalogue.lookup(ids) if personal_targets is None else json.loads(personal_targets)
    if len(targets)!=len(ids): raise ValueError('Unknown catalogue target')
    result=calculate(request['site'],request['session'],targets,horizon=request.get('horizon'))
    return json.dumps(dict(result,timezone_rules=version()), allow_nan=False).encode()


def wish_geometry(site, session, targets, horizon):
    args = dict(site=site, session=session, horizon=horizon, target_ids=[row['id'] for row in targets])
    return json.loads(visibility_response(json.dumps(args, sort_keys=True, allow_nan=False),
                                           json.dumps(targets, allow_nan=False)))


@lru_cache(maxsize=32)
def observing_response(action, encoded):
    from .observing import resolve_window, solar_events
    from .observing_time import version
    request=json.loads(encoded)
    result=(solar_events(request['site'],request['date']) if action=='solar'
            else resolve_window(request['site'],request['window']))
    return json.dumps(dict(result,timezone_rules=version()),allow_nan=False).encode()


def local_session_conflicts(server):
    """Existing local runners only, checked before entering the telescope controller."""
    reasons=[];active={'running','processing','pause_pending','paused','stopping','interrupted'}
    sessions=getattr(server,'imaging_sessions',None)
    if sessions:
        saved=sessions.snapshot()
        if saved.get('recovery_errors') or any(v.get('state') in active or any(f.get('state')=='unknown' for f in v.get('frames',[])) for v in saved['sessions']):
            reasons.append('Finish or resolve the saved imaging session before manual movement.')
    workspace=getattr(server,'imaging',None)
    if workspace:
        session=workspace.snapshot().get('session') or {}
        if session.get('state') in active:reasons.append('Finish the imaging rehearsal before manual movement.')
    return reasons


def local_imaging_conflicts(server):
    """Cached local state only; never construct/connect a telescope to check safety."""
    reasons=[]
    try:
        sessions=getattr(server,'imaging_sessions',None)
        if sessions:
            saved=sessions.snapshot()
            if saved.get('recovery_errors'):reasons.append('Saved session recovery needs attention.')
            for session in saved['sessions']:
                if session['state'] in ('running','processing','pause_pending','paused','stopping','interrupted') or any(f.get('state')=='unknown' for f in session.get('frames',[])):
                    reasons.append('A saved imaging session is active, paused or unresolved.');break
        devices=getattr(server,'telescopes',None)
        if devices:
            cached=devices.snapshot()
            if cached.get('survey',{}).get('phase','idle') not in ('idle','complete','blocked','stopped'):reasons.append('A manual/survey operation is active or unresolved.')
            if any(cached.get(name,{}).get('state')=='running' for name in ('live_operation','observatory_operation') if cached.get(name)):
                reasons.append('A backend device operation is active.')
            if cached.get('motion',{}).get('phase','idle') not in ('idle','complete','preflight_failed','reconciled'):
                reasons.append('A hardware motion outcome needs attention.')
            for profile in cached['devices']:
                acquisition=profile.get('preview',{}).get('acquisition',{})
                if acquisition.get('running'):reasons.append('A camera acquisition is active.')
                for device in profile.get('hardware_capabilities',{}).get('devices',[]):
                    props=device.get('properties',{})
                    if device.get('connection_state')=='stale' or device.get('connected') is True and not device.get('owned'):
                        reasons.append('An open device has stale or unverified ownership.')
                    if device.get('connected') is True:
                        for key in ('connected','slewing','tracking') if device.get('device_type')=='telescope' else ('connected','camerastate'):
                            prop=props.get(key,{})
                            if prop.get('state')!='supported' or type(prop.get('age_seconds')) not in (int,float) or not 0<=prop['age_seconds']<30:
                                reasons.append('Activity of an open interface cannot be freshly verified.');break
                    for key in ('slewing','tracking','camerastate'):
                        prop=props.get(key,{})
                        if prop.get('state')=='supported' and type(prop.get('age_seconds')) in (int,float) and 0<=prop['age_seconds']<30 and prop.get('value'):
                            reasons.append('Cached device activity conflicts with manual simulation.')
        return list(dict.fromkeys(reasons))
    except Exception:return ['Local operation state cannot be verified.']


class Handler(BaseHTTPRequestHandler):
    def log_request(self, code='-', size='-'):
        try: status=int(code)
        except (TypeError,ValueError):status=0
        if 200<=status<400 and getattr(self.server,'http_log','quiet')!='verbose':return
        reason=getattr(self,'_auth_rejection',None)
        if reason not in ('missing_session_cookie','session_not_accepted'):reason='-'
        logging.getLogger('asterielle.http').log(logging.WARNING if status>=400 else logging.INFO,
            '%s tcp_peer=%s method=%s path=%s status=%s auth_rejection=%s',
            self.log_timestamp(),self.log_peer(),self.log_method(),self.log_path(),status if status else '-',reason)

    @staticmethod
    def log_timestamp():
        return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00','Z')

    def log_peer(self):
        # Socket peer only: no reverse DNS or client-supplied forwarding headers.
        try:
            host,port=self.client_address[:2]
            if not isinstance(host,str) or type(port) is not int or not 0<=port<=65535:return 'unknown'
            address=ip_address(host.split('%',1)[0])
        except (AttributeError,IndexError,TypeError,ValueError):return 'unknown'
        return f'[{address}]:{port}' if address.version==6 else f'{address}:{port}'

    def log_method(self):
        method=getattr(self,'command','HTTP')
        return method if method in ('GET','POST','PUT','PATCH','DELETE','HEAD','OPTIONS') else 'HTTP'

    def log_path(self):
        try:path=urlsplit(getattr(self,'path','')).path
        except ValueError:return '[invalid route]'
        if path in ASSETS or path.startswith('/visual/targets/') or path in ('/api/magic/v1','/api/telescopes/v1','/api/observe/v1','/api/preservation/v1','/api/settings/v1','/api/access/v1','/api/access/v1/logout',
            '/api/onboarding/v1/readiness','/api/developer/v1','/api/network/v1/ca','/api/network/v1/certificates'):
            return path
        if path.startswith('/api/preview/v1/frame/'):return '/api/preview/v1/frame/[id]'
        if path.startswith('/api/catalogue/v1/'):return '/api/catalogue/v1/[operation]'
        return '[other route]'

    def log_error(self, format, *args):
        # BaseHTTPRequestHandler passes raw request/error text here. Never emit it.
        status=args[0] if args and type(args[0]) is int and 100<=args[0]<=599 else '-'
        logging.getLogger('asterielle.http').error(
            '%s tcp_peer=%s method=%s path=%s status=%s reason=protocol_error',
            self.log_timestamp(),self.log_peer(),self.log_method(),self.log_path(),status)

    def developer_enabled(self):
        return bool(getattr(self.server,'development_tools',False)
                    and not getattr(self.server,'access',None)
                    and getattr(self,'client_address',('127.0.0.1',))[0] in ('127.0.0.1','::1'))

    def settings(self):
        return getattr(self.server, "settings", DEFAULT_SETTINGS)

    def certificate_admin(self):
        # A LAN login is never authority to mint certificates or upload private keys.
        listener=getattr(self.server,'listener_config',{'mode':'loopback'})
        return (listener['mode']=='loopback' and not getattr(self.server,'access',None)
                and getattr(self,'client_address',('',))[0] in ('127.0.0.1','::1')
                and self.headers.get('Host') in {f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'}
                and not any(self.headers.get(k) for k in ('Forwarded','X-Forwarded-For','X-Forwarded-Host')))

    def certificates(self):
        with TELESCOPE_SERVICE_LOCK:
            if not hasattr(self.server,'certificates'):
                from .https_certificates import CertificateStore
                self.server.certificates=CertificateStore(self.settings().directory,root=getattr(self.server,'security_directory',None))
            return self.server.certificates

    def network_snapshot(self,saved):
        from .listener import snapshot,required_addresses
        import importlib.util
        result=snapshot(self.server,saved)
        result['certificate_admin']=self.certificate_admin()
        result['generation_available']=importlib.util.find_spec('cryptography') is not None
        try:result['certificate']=self.certificates().describe(saved['certificate_id'],required=getattr(self.server,'certificate_names',None) or required_addresses(saved,result['interfaces']))
        except (ValueError,OSError,TypeError,KeyError):result['certificate']=dict(id=saved['certificate_id'],state='unavailable',valid=False,ca_available=False,reason='Certificate store needs local attention. Existing files are preserved.')
        return result

    def library(self):
        from .personal_targets import LocalLibrary
        return LocalLibrary(self.settings().directory)

    def telescopes(self):
        with TELESCOPE_SERVICE_LOCK:
            if not hasattr(self.server,'telescopes'):
                from .telescope_service import TelescopeService
                self.server.telescopes=TelescopeService(self.settings().directory,experimental_equipment=bool(getattr(self.server,'experimental_equipment',False)),experimental_motion=bool(getattr(self.server,'experimental_motion',False)),session_poll_limit=getattr(self.server,'observatory_poll_limit',None),first_light=getattr(self.server,'first_light',()),first_light_qualification=getattr(self.server,'first_light_qualification',()),first_light_acquisition=getattr(self.server,'first_light_acquisition',False),first_light_acquisition_camera=getattr(self.server,'first_light_acquisition_camera',0),supervised_survey=bool(getattr(self.server,'supervised_survey',False)),supervised_horizontal_test=bool(getattr(self.server,'supervised_horizontal_test',False)),tracked_first_light=bool(getattr(self.server,'tracked_first_light',False)),supervised_pointing=bool(getattr(self.server,'supervised_pointing',False)),indoor_rehearsal=bool(getattr(self.server,'indoor_rehearsal',False)),manual_control=bool(getattr(self.server,'manual_control',False)))
                self.server.telescopes.independent_pointing_proof = bool(getattr(self.server, 'independent_pointing_proof', False))
                self.server.telescopes.indoor_pointing_proof = bool(getattr(self.server, 'indoor_pointing_proof', False))
            return self.server.telescopes

    def image_library_directory(self):
        from .observatory_context import ObservatoryContext, virtual_data_root

        directory = self.settings().directory
        simulated = ObservatoryContext.read_saved(directory)['mode'] == 'simulator'
        return (virtual_data_root(directory) if simulated else directory), simulated

    def captures(self):
        directory, simulated = self.image_library_directory()
        name = 'virtual_captures' if simulated else 'captures'
        with TELESCOPE_SERVICE_LOCK:
            if not hasattr(self.server, name):
                from .captures import CaptureStore
                setattr(self.server, name, CaptureStore(directory))
            return getattr(self.server, name)

    def local_imaging_lock(self):
        with TELESCOPE_SERVICE_LOCK:
            if not hasattr(self.server,'local_imaging_lock'):self.server.local_imaging_lock=RLock()
            return self.server.local_imaging_lock

    def imaging(self):
        with TELESCOPE_SERVICE_LOCK:
            if not hasattr(self.server,'imaging'):
                from .imaging import ImagingWorkspace
                self.server.imaging=ImagingWorkspace(self.settings().directory,conflicts=lambda server=self.server:local_imaging_conflicts(server))
            return self.server.imaging

    def immediate_observing(self):
        telescope, imaging = self.telescopes(), self.imaging()
        with TELESCOPE_SERVICE_LOCK:
            if not hasattr(self.server, 'immediate_observing'):
                from .immediate_observing import ImmediateObserving
                self.server.immediate_observing = ImmediateObserving(
                    telescope, imaging,
                    recorded_datasets=getattr(self.server, 'recorded_datasets', None),
                    pulse=getattr(self.server, 'pulse', None),
                    preservation=getattr(self.server,'native_sync',None))
                telescope.immediate_observing = self.server.immediate_observing
            return self.server.immediate_observing

    def magic(self):
        observing = self.immediate_observing()
        settings = self.settings()
        from .projects_http import service
        projects = service(self)
        with TELESCOPE_SERVICE_LOCK:
            if not hasattr(self.server,'magic'):
                from .magic import Magic
                from .environment import Environment
                if not hasattr(self.server,'environment'):
                    self.server.environment=Environment()
                self.server.magic=Magic(settings.directory,observing,projects,settings,self.server.environment)
            return self.server.magic

    def imaging_sessions(self):
        directory, simulated = self.image_library_directory()
        name = 'virtual_imaging_sessions' if simulated else 'imaging_sessions'
        with TELESCOPE_SERVICE_LOCK:
            if not hasattr(self.server, name):
                from .imaging_sessions import SessionEngine
                setattr(self.server, name, SessionEngine(directory))
            return getattr(self.server, name)

    def scientific_displays(self):
        with TELESCOPE_SERVICE_LOCK:
            if not hasattr(self.server,'scientific_displays'):
                from .scientific_display import DisplayCache
                self.server.scientific_displays=DisplayCache()
            return self.server.scientific_displays

    def reply(self, status, body, content_type="application/json; charset=utf-8"):
        stream=body if hasattr(body,'fileno') and hasattr(body,'read') else None
        if stream is None and not isinstance(body, bytes):
            body = json.dumps(body).encode()
        length=os.fstat(stream.fileno()).st_size if stream is not None else len(body)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if status not in (204,304):self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", getattr(self,"response_headers",{}).get("Cache-Control","no-store"))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        for key,value in getattr(self,"response_headers",{}).items():
            if key!="Cache-Control":self.send_header(key,value)
        # Browser cancellation/navigation may close the peer during header/body
        # emission. Keep serialization and all other failures outside this catch.
        try:
            self.end_headers()
            if stream is not None:
                for block in iter(lambda:stream.read(65536),b''):self.wfile.write(block)
            else:self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
            return False
        finally:
            if stream is not None:stream.close()
        return True

    def serve_reference(self, path):
        row = reference_assets().get(path)
        if row is None:
            self.reply(404, {'error': 'Reference image unavailable'})
            return
        try:
            payload = (WEB / path[1:]).read_bytes()
        except OSError:
            self.reply(404, {'error': 'Reference image unavailable'})
            return
        if hashlib.sha256(payload).hexdigest() != row['sha256']:
            self.reply(409, {'error': 'Reference image integrity check failed'})
            return
        self.reply(200, payload, 'image/jpeg')

    def read_recorded_dataset(self, url):
        from urllib.parse import quote
        from .recorded_sky import open_registered, original_name, original_names, original_preview

        dataset, _, kind = url.path.removeprefix('/api/observe/v1/datasets/').partition('/')
        source = self.immediate_observing().recorded_datasets.get(dataset)
        native = getattr(self.server, 'recorded_native_products', {}).get(dataset, {})
        preservation = getattr(self.server,'native_sync',None)
        registered = next((row for row in preservation.collections() if row['id']==dataset), None) if preservation else None
        if registered:
            if not preservation.mounted():
                self.reply(404, {'error':'The configured capture destination is unavailable.'})
                return
            folder, native = preservation.paths(registered)
            source = (registered['name'],folder)
        try:
            if not source:
                raise FileNotFoundError()
            folder = source[1]
            query = parse_qs(url.query, max_num_fields=1, strict_parsing=True)
            if kind == 'originals' and not query:
                self.reply(200, {'originals':original_names(folder)})
                return
            if kind in ('original', 'original-preview') and set(query) == {'file'} and original_name(query['file'][0]):
                path = folder / query['file'][0]
                mime = 'application/fits'
            elif kind in native and not query:
                path = native[kind]
                mime = 'application/fits' if kind == 'fits' else 'image/jpeg'
            else:
                raise FileNotFoundError()
            stream = open_registered(path)
            if kind == 'original-preview':
                with stream:
                    image = original_preview(stream)
                self.reply(200, image, 'image/jpeg')
                return
        except (OSError, ValueError, RuntimeError, ImportError):
            self.reply(404, {'error':'This recorded source or product is unavailable.'})
            return
        if mime == 'application/fits' or kind=='preview':
            self.response_headers = {'Content-Disposition':"attachment; filename*=UTF-8''"+quote(path.name,safe='')}
        self.reply(200, stream, mime)

    def read_camera_session_original(self, url, session, kind):
        from urllib.parse import quote
        from .recorded_sky import open_registered, original_name, original_names, original_preview, session_originals

        try:
            observing = self.immediate_observing()
            with observing.lock:
                active = observing.state.get('id') if observing.worker and observing.worker.is_alive() else None
                folder = session_originals(observing.product_root() / session,
                                           virtual=observing.telescope._context.saved['mode'] == 'simulator',
                                           active=active)
            query = parse_qs(url.query, max_num_fields=1, strict_parsing=True)
            if kind == 'originals' and not query:
                self.reply(200, {'originals': original_names(folder)})
                return
            if set(query) != {'file'} or not original_name(query['file'][0]) or kind == 'originals':
                raise FileNotFoundError()
            filename = query['file'][0]
            stream = open_registered(folder / filename)
            if kind == 'original-preview':
                with stream:
                    image = original_preview(stream)
                self.reply(200, image, 'image/jpeg')
                return
        except (OSError, ValueError, RuntimeError, ImportError):
            self.reply(404, {'error': 'This camera exposure is unavailable.'})
            return
        self.response_headers = {'Content-Disposition': "attachment; filename*=UTF-8''" + quote(filename, safe='')}
        self.reply(200, stream, 'application/fits')

    def do_GET(self):
        if not self.guard():return
        url = urlsplit(self.path)
        if url.path == '/api/target-gallery/v1' or url.path.startswith('/api/target-gallery/v1/'):
            from .gallery_http import get
            get(self,url)
            return
        if url.path == '/api/magic/v1' and not url.query:
            try:
                self.reply(200,self.magic().snapshot())
            except (ValueError,OSError,RuntimeError,sqlite3.Error):
                self.reply(503,{'error':'MAGIC journal is unavailable. Existing evidence was preserved.'})
            return
        if url.path == '/api/projects/v1':
            from .projects_http import get
            get(self,url)
            return
        if url.path == '/api/framing/v1/personal' or url.path.startswith('/api/framing/v1/personal/'):
            from .personal_sky import get
            get(self,url)
            return
        if url.path == '/api/framing/v1/sky' or url.path.startswith('/api/framing/v1/sky/'):
            from .sky_canvas import get
            get(self, url)
            return
        if url.path in ('/api/framing/v1', '/api/framing/v1/stars', '/api/framing/v1/objects', '/api/framing/v1/mosaic'):
            from .framing_http import get
            get(self, url)
            return
        if url.path == '/api/application/v1' and not url.query:
            self.reply(200, application_identity())
            return
        if url.path == '/api/preservation/v1' and not url.query:
            self.reply(200,self.server.native_sync.snapshot()) if hasattr(self.server,'native_sync') else self.reply(503,{'error':'Native preservation unavailable.'})
            return
        if url.path == '/api/pulse/v1/opportunity' and not url.query:
            from .pulse import weather_opportunity
            try:
                self.reply(200,weather_opportunity(self.settings(),getattr(self.server,'environment',None)))
            except (ValueError, OSError, KeyError, TypeError):
                self.reply(503,{'error':'Weather outlook is unavailable.'})
            return
        if url.path == '/api/pulse/v1':
            import re
            try:
                query = parse_qs(url.query, max_num_fields=3, strict_parsing=True)
                if set(query)-{'viewer','after','since'} or any(len(v)!=1 for v in query.values()):
                    raise ValueError()
                viewer, = query['viewer']
                limits = [query.get(key,['0'])[0] for key in ('after','since')]
                if not re.fullmatch('[0-9a-f]{32}',viewer) or any(not re.fullmatch('[0-9]{1,15}',v) for v in limits):
                    raise ValueError()
            except (ValueError, KeyError):
                self.reply(400, {'error':'Invalid Pulse cursor'})
                return
            pulse = getattr(self.server,'pulse',None)
            self.reply(200, pulse.request(viewer,*map(int,limits))) if pulse else self.reply(503, {'error':'Pulse is unavailable'})
            return
        if url.path in ('/api/observe/v1','/api/observe/v1/library') and not url.query:
            observe = self.immediate_observing()
            library = url.path.endswith('/library')
            snapshot = observe.snapshot(all_recordings=library)
            products = getattr(self.server, 'recorded_native_products', {})
            for row in snapshot.get('recorded_datasets', []):
                if row.get('preserved_native'):
                    continue
                row['available'] = observe.recorded_datasets[row['id']][1].is_dir()
                row['native_metadata'] = getattr(self.server, 'recorded_native_metadata', {}).get(row['id'], {})
                row['native_products'] = [kind for kind, path in products.get(row['id'], {}).items()
                                          if path.is_file() and not path.is_symlink()]
            if library:
                snapshot = {key:snapshot.get(key, []) for key in ('recorded_history', 'recorded_datasets')}
            self.reply(200, snapshot)
            return
        if url.path == '/api/observe/v1/preview' and url.query:
            try:
                query = parse_qs(url.query, max_num_fields=3)
                if set(query)-{'session','revision','mode'} or any(len(v)!=1 for v in query.values()):
                    raise ValueError()
                mode = query.get('mode', ['artistic'])[0]
                if mode not in ('actual','artistic'):
                    raise ValueError()
            except ValueError:
                self.reply(400, {'error':'Invalid observing preview request.'})
                return
            from .captures import ID
            sessions = query.get('session', [])
            if len(sessions)!=1 or not ID.fullmatch(sessions[0]):
                self.reply(400, {'error':'Choose the active observing session.'})
                return
            preview = self.immediate_observing().preview(sessions[0], mode, query.get('revision', [None])[0])
            if preview:
                self.reply(200, *preview)
            else:
                self.reply(404, {'error':'The active stack has no new preview.'})
            return
        if url.path.startswith('/api/observe/v1/datasets/'):
            self.read_recorded_dataset(url)
            return
        if url.path.startswith('/api/observe/v1/recorded/'):
            from .captures import ID
            from .recorded_sky import PRODUCTS, download_name
            session, _, kind = url.path.removeprefix('/api/observe/v1/recorded/').partition('/')
            if ID.fullmatch(session) and kind in ('originals', 'original', 'original-preview'):
                self.read_camera_session_original(url, session, kind)
                return
            if url.query or not ID.fullmatch(session) or kind not in PRODUCTS:
                self.reply(404, {'error':'Recorded stack product unavailable.'})
                return
            filename, mime = PRODUCTS[kind]
            folder = self.immediate_observing().product_root() / session
            try:
                if not (folder / 'session.json').is_file():
                    raise FileNotFoundError()
                stream = (folder / filename).open('rb')
            except OSError:
                self.reply(404, {'error':'Recorded stack product unavailable.'})
                return
            if kind not in ('preview','actual'):
                attachment = download_name(folder,session,filename)
                self.response_headers = {'Content-Disposition':f'attachment; filename="{attachment}"'}
            self.reply(200, stream, mime)
            return
        if url.path.startswith('/visual/targets/'):
            self.serve_reference(url.path)
            return
        if url.path in ('/theme-environments.css','/api/themes/artwork/v1') or url.path.startswith('/visual/') and url.path not in ASSETS:
            from .theme_artwork import build
            artwork=build(WEB)
            if url.query:self.reply(400,{'error':'Artwork queries are not supported'});return
            if url.path=='/theme-environments.css':self.reply(200,artwork['css']+(WEB/'atmosphere.css').read_bytes(),'text/css; charset=utf-8')
            elif url.path=='/api/themes/artwork/v1':self.reply(200,artwork['metadata'])
            elif url.path in artwork['assets']:
                asset=artwork['assets'][url.path];body=(WEB/url.path[1:]).read_bytes()
                if hashlib.sha256(body).hexdigest()!=asset['sha256']:self.reply(409,{'error':'Artwork changed; reload the theme'});return
                etag='"'+asset['sha256']+'"';self.response_headers={'ETag':etag,'Cache-Control':'private, max-age=300, must-revalidate'}
                self.reply(304 if self.headers.get('If-None-Match')==etag else 200,b'' if self.headers.get('If-None-Match')==etag else body,asset['content_type'])
            else:self.reply(404,{'error':'Decorative asset unavailable; material fallback retained'})
            return
        if url.path=='/api/developer/models/v1':
            if url.query or not self.developer_enabled():self.reply(404,{'error':'Developer-only model simulator unavailable'});return
            self.reply(200,dict(schema_version=1,source='synthetic_fixture',models=['s30','s30-pro','s50','s50-pro','unknown'],physical_commands=False,device_discovery=False));return
        if url.path=='/api/access/v1' and not url.query:
            access=getattr(self.server,'access',None)
            self.reply(200,dict(encrypted=bool(getattr(self.server,'tls_enabled',False)),authentication=bool(access),
                                remember_browser=bool(access and access.trusted),
                                signed_in=bool(access and access.allowed(self.headers.get('Cookie')))));return
        if url.path=='/api/network/v1/ca':
            try:
                query=parse_qs(url.query,strict_parsing=True,max_num_fields=1)
                if set(query)!={'id'} or len(query['id'])!=1:raise ValueError()
                if not self.certificate_admin() and not (getattr(self.server,'tls_enabled',False) and getattr(self.server,'access',None)):
                    self.reply(403,{'error':'Download the public CA locally or through authenticated HTTPS, not HTTP LAN'});return
                data=self.certificates().public_ca(query['id'][0])
                self.response_headers={'Content-Disposition':'attachment; filename="Asterielle-local-ca.crt"'}
                self.reply(200,data,'application/x-pem-file');return
            except (ValueError,OSError,TypeError,KeyError):self.reply(404,{'error':'Public CA certificate is not available'});return
        if url.path == '/api/developer/v1' and not url.query:
            if not self.developer_enabled():
                self.reply(404,{'error':'Not found'});return
            from .developer_reset import DeveloperReset
            try:self.reply(200,DeveloperReset(self.settings(),self.telescopes()).status())
            except (ValueError,TypeError,OSError):self.reply(409,{'error':'Developer reset inventory requires recovery; files preserved'})
            return
        if url.path == '/api/pocket/v1':
            from . import pocket
            try:
                params = parse_qs(url.query, keep_blank_values=True)
                if not params:
                    value = pocket.status(self.telescopes())
                    from .magic_http import summary
                    value['magic']=summary(getattr(self.server,'magic',None))
                    environment = getattr(self.server, 'environment', None)
                    if environment and ((value.get('hud') or {}).get('operating_context') or {}).get('mode') == 'live':
                        try:
                            config, _ = self.settings().read()
                            site = next((s for s in config['sites'] if s['id'] == config['active_site_id']), None)
                            if site:
                                forecast = environment.cached(site)
                                value['weather'] = dict(site=site['name'], state=forecast['state'],
                                    current_kind=forecast['current_kind'], source=forecast['source'],
                                    forecast_at=forecast['forecast_at'], values=forecast['values'])
                        except (ValueError, OSError):
                            pass  # Forecast reads cannot interrupt the companion.
                elif set(params) == {'demo', 'tick'} and all(len(items)==1 for items in params.values()):
                    value = pocket.demo(params['demo'][0], int(params['tick'][0]))
                else:
                    raise ValueError()
                self.reply(200, value)
            except (ValueError, TypeError):
                self.reply(400, {'error':'Unsupported companion request'})
            except OSError:
                self.reply(503, {'error':'Observatory status unavailable'})
            return
        if url.path == '/api/observatory/v1/hud' and not url.query:
            try:
                hud = self.telescopes().hud_snapshot()
                owner = getattr(self.server,'immediate_observing',None)
                if owner:
                    observing = owner.snapshot()
                    if observing.get('source') and observing['phase'] in ('preparing','acquiring','focusing','imaging','stopping'):
                        target = (observing.get('observing_target') or {}).get('name')
                        hud['activity'] = ' · '.join(filter(None, (observing.get('status') or observing['phase'].capitalize(),
                                                                   target)))
                    if observing.get('source')=='simulator':
                        hud.update(connection='Simulator',battery=None,tracking=observing.get('tracking'))
                    if observing['phase']=='action_required':
                        hud.update(warning=observing.get('error'),warning_link='observe')
                self.reply(200,hud)
            except (ValueError,OSError):self.reply(503,{'error':'Observatory status unavailable'})
            return
        if url.path == '/api/telescopes/v1' and not url.query:
            try:self.reply(200,self.telescopes().snapshot())
            except (ValueError,OSError):self.reply(503,{'error':'Remembered telescopes unavailable; original file preserved. Check local data directory.'})
            return
        if url.path=='/api/imaging/v1' and not url.query:
            self.reply(200,self.imaging().snapshot());return
        if url.path.startswith('/api/imaging/display/v1/'):
            try:
                from .imaging_sessions import identifier
                from .device_registry import _unique
                parts=url.path.split('/')
                if len(parts)!=7 or parts[6] not in ('metadata','preview','histogram'):raise KeyError()
                key=identifier(parts[5]);query=parse_qs(url.query,keep_blank_values=True,max_num_fields=1)
                if set(query)-{'settings'} or any(len(v)!=1 or len(v[0])>2048 for v in query.values()):raise ValueError()
                value=json.loads(query['settings'][0],object_pairs_hook=_unique) if 'settings' in query else None
                raster=self.scientific_displays().get(key)
                if parts[6]=='metadata':
                    if query:raise ValueError()
                    self.reply(200,raster.summary);return
                png,info=raster.render(value)
                self.reply(200,png if parts[6]=='preview' else info,'image/png' if parts[6]=='preview' else 'application/json; charset=utf-8')
            except KeyError:self.reply(404,{'error':'Display cache expired or unavailable; select the saved FITS again'})
            except (ValueError,TypeError,UnicodeError,RecursionError,RuntimeError):self.reply(409,{'error':'Display settings or scientific samples could not be verified. Scientific FITS is unchanged.'})
            return
        if url.path=='/api/imaging/inputs/v1' or url.path.startswith('/api/imaging/inputs/v1/'):
            try:
                if url.query:raise ValueError('Imported FITS queries are unsupported')
                if url.path=='/api/imaging/inputs/v1':self.reply(200,self.imaging_sessions().inputs.snapshot());return
                from .imaging_sessions import identifier
                parts=url.path.split('/')
                if len(parts)!=6:raise KeyError()
                key=identifier(parts[5]);data=self.imaging_sessions().inputs.bytes(key)
                self.response_headers={'Content-Disposition':f'attachment; filename="Asterielle-input-{key}.fits"'}
                self.reply(200,data,'application/fits')
            except (KeyError,FileNotFoundError):self.reply(404,{'error':'Imported FITS not found'})
            except (ValueError,TypeError,OSError,RuntimeError):self.reply(409,{'error':'Imported FITS could not be verified; original files retained'})
            return
        if url.path=='/api/imaging/sessions/v1' or url.path.startswith('/api/imaging/sessions/v1/'):
            try:
                from .imaging_sessions import identifier
                if url.path=='/api/imaging/sessions/v1' and not url.query:
                    self.reply(200,self.imaging_sessions().snapshot());return
                parts=url.path.split('/')
                if len(parts) not in (6,7,8):raise KeyError()
                key=identifier(parts[5]);kind=parts[6] if len(parts)>6 else 'metadata'
                if kind not in ('metadata','fits','preview','histogram','original') or (len(parts)==8)!=(kind=='original'):raise KeyError()
                query=parse_qs(url.query,keep_blank_values=True,max_num_fields=2)
                allowed={'stretch','product'} if kind in ('preview','histogram') else {'product'} if kind=='fits' else set()
                if not set(query)<=allowed or any(len(v)!=1 for v in query.values()):raise ValueError('Unsupported product query')
                stretch=query.get('stretch',['percentile'])[0]
                data=self.imaging_sessions().asset(key,kind,parts[7] if kind=='original' else None,stretch,query.get('product',[None])[0])
                if kind in ('fits','original','metadata'):
                    suffix='json' if kind=='metadata' else 'fits'
                    self.response_headers={'Content-Disposition':f'attachment; filename="Asterielle-session-{key}{"-"+parts[7] if kind=="original" else ""}.{suffix}"'}
                self.reply(200,data,'application/fits' if kind in ('fits','original') else 'image/png' if kind=='preview' else 'application/json; charset=utf-8')
            except (KeyError,StopIteration,FileNotFoundError):self.reply(404,{'error':'Imaging session or committed product not found'})
            except (ValueError,TypeError,OSError,RuntimeError):self.reply(409,{'error':'Local session or product could not be verified. Originals were preserved; inspect local storage.'})
            return
        if url.path=='/api/captures/v1' or url.path.startswith('/api/captures/v1/'):
            from .captures import CaptureError,ID
            try:
                native = url.query == 'resolution=native' and url.path.endswith('/preview')
                structure = url.query == 'view=structure' and url.path.endswith('/preview')
                if url.query and not (native or structure):raise CaptureError('Capture query parameters are not supported')
                if url.path=='/api/captures/v1':self.reply(200,self.captures().list());return
                parts=url.path.split('/')
                if len(parts)!=6 or not ID.fullmatch(parts[4]) or parts[5] not in ('preview','fits','original','metadata','analysis'):
                    self.reply(404,{'error':'Saved capture not found'});return
                identifier,asset=parts[4:]
                if asset=='analysis':self.reply(200,self.captures().analysis(identifier));return
                if asset=='metadata':
                    self.response_headers={'Content-Disposition':f'attachment; filename="Asterielle-{identifier}.json"'}
                    self.reply(200,self.captures().export_metadata(identifier));return
                if asset=='preview':self.reply(200,self.captures().preview(identifier,native=native,survey_structure=structure),'image/png');return
                stream=self.captures().fits(identifier) if asset=='fits' else self.captures().original(identifier)
                self.response_headers={'Content-Disposition':f'attachment; filename="Asterielle-{identifier}.{ "fits" if asset=="fits" else "pixels"}"'}
                self.reply(200,stream,'application/fits' if asset=='fits' else 'application/octet-stream')
            except FileNotFoundError:self.reply(404,{'error':'Saved capture file is missing; other images are unchanged'})
            except (CaptureError,ValueError,OSError):self.reply(409,{'error':'Saved capture could not be verified or exported. Files were preserved; check storage permissions or original integrity.'})
            return
        if url.path.startswith('/api/preview/v1/frame/'):
            identifier=url.path.rsplit('/',1)[-1]
            if (url.query in ('', 'resolution=native') and url.path=='/api/preview/v1/frame/'+identifier
                    and len(identifier)==32 and all(c in '0123456789abcdef' for c in identifier)):
                service = self.telescopes()
                png = (service._acquisition.native_preview(identifier) if url.query and service._context.saved['mode'] != 'simulator'
                       else service.preview_bytes(identifier))
                if png is not None:
                    self.reply(200,png,'image/png');return
            self.reply(404,{'error':'Preview frame unavailable'});return
        if url.path == '/api/onboarding/v1/readiness' and not url.query:
            from .onboarding import readiness
            self.reply(200,dict(readiness(),csrf_token=self.settings().csrf));return
        if url.path == SURVEY_ENDPOINT and not url.query:
            try:
                survey = SurveyStore(self.settings().directory)
                self.reply(200, dict(survey.snapshot(), csrf_token=self.settings().csrf))
            except (ValueError, OSError, RecursionError):
                self.reply(503, {'error':'Obstruction survey unavailable. Review the profile before recalculating.'})
            return
        if url.path == '/api/settings/v1' and not url.query:
            from .listener import snapshot,validate_listener
            data=self.settings().snapshot()
            saved=validate_listener(data['config']['listener']) if data['config'] else dict(mode='loopback',address='127.0.0.1',port=8765,all_confirmed=False)
            self.reply(200,dict(data,application=application_identity(),application_build='phase-1ak-friendly-lan',onboarding_entry='/welcome',network=self.network_snapshot(saved)));return
        if url.path.startswith("/api/catalogue/v1/"):
            try:
                query = parse_qs(url.query, keep_blank_values=True, max_num_fields=6)
                if any(len(v) != 1 for v in query.values()):
                    raise ValueError("Repeated parameters are not accepted")
                values = {k: v[0] for k, v in query.items()}
                if url.path == "/api/catalogue/v1/manifest" and not values:
                    self.reply(200, self.library().manifest())
                elif url.path == '/api/catalogue/v1/discover' and set(values)<= {'q','limit'}:
                    self.reply(200,self.library().discover(values.get('q',''),int(values.get('limit','8'))))
                elif url.path == "/api/catalogue/v1/objects" and set(values) == {"ids"}:
                    self.reply(200, {"targets": self.library().lookup(values["ids"].split(","))})
                elif url.path == "/api/catalogue/v1/search" and not set(values) - {"q", "types", "page", "page_size", "ids"}:
                    self.reply(200, self.library().search(values.get("q", ""),
                        types=values.get("types", "").split(",") if values.get("types") else (),
                        page=int(values.get("page", "0")), page_size=int(values.get("page_size", "20")),
                        ids=values["ids"].split(",") if values.get("ids") else ([] if "ids" in values else None)))
                else:
                    self.reply(400, {"error": "Unknown catalogue route or parameters"})
            except ValueError as error:
                self.reply(400, {"error": str(error)})
            except (OSError, sqlite3.Error):
                self.reply(503, {"error": "Bundled target library unavailable; saved plans are unchanged"})
        elif url.path == "/api/v1/scenarios":
            self.reply(200, {"source": "simulated", "scenarios": [{"id": key, "label": label} for key, label in SCENARIOS.items()]})
        elif url.path == "/api/v2/devices":
            self.reply(200, {"source": "simulated", "devices": [device.describe() for device in DEVICES.values()]})
        elif url.path in ("/api/v1/snapshot", "/api/v2/snapshot"):
            try:
                query = parse_qs(url.query, keep_blank_values=True, max_num_fields=4)
                is_v2 = url.path == "/api/v2/snapshot"
                allowed = {"scenario", "tick", "device_id"} if is_v2 else {"scenario", "tick"}
                if set(query) - allowed or any(len(v) != 1 for v in query.values()):
                    raise ValueError("Only one device_id, scenario and tick are accepted" if is_v2
                                     else "Only one scenario and tick are accepted")
                scenario = query.get("scenario", ["idle"])[0]
                tick = int(query.get("tick", ["0"])[0])
                if is_v2:
                    device_id = query.get("device_id", [None])[0]
                    if device_id not in DEVICES:
                        self.reply(404, {"error": "Unknown simulated device"})
                        return
                    self.reply(200, device_snapshot(device_id, scenario, tick))
                else:
                    self.reply(200, legacy_snapshot(scenario, tick))
            except ValueError as error:
                self.reply(400, {"error": str(error)})
        elif url.path in ASSETS:
            filename, content_type = ASSETS[url.path]
            if url.path=='/' and parse_qs(url.query).get('classic')==['1']:filename='index.html'
            body=(WEB / filename).read_bytes()
            if url.path=='/instrument-symbols.svg' or url.path.startswith('/visual/') and content_type=='image/webp':
                etag='"'+hashlib.sha256(body).hexdigest()+'"'
                self.response_headers={'ETag':etag,'Cache-Control':'private, max-age=300, must-revalidate'}
                self.reply(304 if self.headers.get('If-None-Match')==etag else 200,
                           b'' if self.headers.get('If-None-Match')==etag else body,content_type)
            else:
                if url.path == '/pocket/sw.js':
                    self.response_headers = {'Service-Worker-Allowed':'/pocket'}
                self.reply(200,body,content_type)
        elif url.path == "/lan-access-guide":
            self.reply(200, (WEB.parent / "docs/lan-access.md").read_bytes(), "text/plain; charset=utf-8")
        elif url.path == "/catalogue-credits":
            self.reply(200, (WEB.parent / "docs/catalogue.md").read_bytes(), "text/plain; charset=utf-8")
        elif url.path == "/catalogue-license":
            self.reply(200, (WEB.parent / "data/licenses/CC-BY-SA-4.0.txt").read_bytes(), "text/plain; charset=utf-8")
        else:
            self.reply(404, {"error": "Not found; simulator routes only"})

    def hosts(self):
        return getattr(self.server,'allowed_hosts',{f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'})

    def same_origin(self,*,required=False):
        host=self.headers.get('Host');origin=self.headers.get('Origin')
        scheme='https' if getattr(self.server,'tls_enabled',False) else 'http'
        return host in self.hosts() and (origin==f'{scheme}://{host}' if origin is not None or required else True)

    def post_authorized(self):
        token=self.headers.get('X-OpenSeestar-CSRF','')
        return self.same_origin(required=True) and token.isascii() and hmac.compare_digest(token,self.settings().csrf)

    def reject_operation_csrf(self, message):
        # This response is sent before reading the command or invoking a handler.
        error = {'error':message}
        if self.same_origin(required=True):
            error['code'] = 'csrf_refresh_required'
        self.reply(403,error)

    def guard(self):
        self._auth_rejection=None  # Per request, including future keep-alive reuse.
        # Exact authority; no forwarded headers, CORS wildcard or private-IP trust.
        if hasattr(self.headers,'get_all') and any(len(self.headers.get_all(k,[]))>1 for k in ('Host','Origin','Content-Length','Cookie','X-OpenSeestar-CSRF')):
            self.reply(400,{'error':'Duplicate security/framing headers refused'});return False
        # QR scanners/external links legitimately navigate to the public login page.
        # This exception allows no API/subresource/iframe access and never skips Host
        # or Origin validation. Redemption still requires a same-origin POST.
        landing=urlsplit(self.path)
        public_login_navigation=(getattr(self,'command',None)=='GET' and (landing.path, landing.query) in
                                 (('/access',''), ('/access','return=/pocket'), ('/pocket','')) and self.headers.get('Sec-Fetch-Mode')=='navigate'
                                 and self.headers.get('Sec-Fetch-Dest')=='document')
        if not self.same_origin() or (self.headers.get('Sec-Fetch-Site')=='cross-site' and not public_login_navigation):
            self.reply(403,{'error':'Exact same-origin Host required'});return False
        if self.headers.get('Transfer-Encoding') is not None:
            self.reply(400,{'error':'Transfer encoding refused'});return False
        access=getattr(self.server,'access',None)
        request_path=urlsplit(self.path).path
        if access and request_path not in ('/access','/access.js','/theme-boot.js','/styles.css','/themes.css') and request_path not in PUBLIC_BRANDING and not access.allowed(self.headers.get('Cookie')):
            if request_path=='/api/access/v1':return True
            self._auth_rejection='missing_session_cookie' if not self.headers.get('Cookie') else 'session_not_accepted'
            if self.path.startswith('/api/'):
                self.reply(401,{'error':'Sign in at /access using the code on the observatory computer'});return False
            self.response_headers={'Location':'/access?return='+request_path if request_path in ('/observe','/pocket','/picture-frame','/pulse') else '/access'};self.reply(303,b'');return False
        return True

    def access_action(self):
        access=getattr(self.server,'access',None)
        if not access or not self.same_origin(required=True):self.reply(403,{'error':'Same-origin authenticated LAN access required'});return
        try:
            size=int(self.headers.get('Content-Length','0'))
            if self.headers.get('Content-Type')!='application/json' or not 0<size<=256:raise ValueError()
            data=json.loads(self.rfile.read(size))
            if type(data) is not dict:raise ValueError()
            if data=={'action':'logout'}:
                if not access.allowed(self.headers.get('Cookie')) or not self.post_authorized():self.reply(403,{'error':'Authenticated CSRF token required'});return
                access.logout(self.headers.get('Cookie'));self.response_headers={'Set-Cookie':access.set_cookie('')};self.reply(200,{'signed_out':True});return
            remember=data.pop('remember_browser',False)
            if type(remember) is not bool:raise ValueError()
            if set(data)=={'mobile_token'}:
                if not getattr(self.server,'tls_enabled',False):self.reply(403,{'error':'Phone login requires HTTPS'});return
                token,error=access.redeem_mobile(data['mobile_token'],'https://'+self.headers.get('Host',''),remember=remember)
            elif set(data)=={'code'}:token,error=access.login(data['code'],remember=remember)
            else:raise ValueError()
            if error in ('trust_limit','trust_unavailable'):
                self.reply(409,{'error':'This browser could not be remembered. Sign in without remembering it.'});return
            if error:self.reply(429 if error in ('rate_limited','session_limit') else 403,{'error':'Access denied or temporarily limited'});return
            self.response_headers={'Set-Cookie':access.set_cookie(token)};self.reply(200,{'signed_in':True})
        except (ValueError,UnicodeError,TypeError):self.reply(400,{'error':'Valid access code required'})
        except OSError:self.reply(503,{'error':'Sign out could not be saved. Try again before sharing this browser.'})

    def mobile_access_action(self):
        access=getattr(self.server,'access',None)
        if not access or not access.allowed(self.headers.get('Cookie')) or not self.post_authorized():
            self.reply(403,{'error':'Authenticated same-origin CSRF-protected session required'});return
        if not getattr(self.server,'tls_enabled',False) or not access.secure:
            self.reply(403,{'error':'Open the authenticated HTTPS LAN/VPN address before connecting a phone'});return
        try:
            size=int(self.headers.get('Content-Length','0'))
            if self.headers.get('Content-Type')!='application/json' or not 0<size<=64:raise ValueError()
            data=json.loads(self.rfile.read(size))
            if data=={'action':'cancel'}:
                if not access.cancel_mobile(self.headers.get('Cookie')):
                    self.reply(403,{'error':'Sign in again to cancel pairing'});return
                self.reply(200,{'cancelled':True});return
            if data!={'action':'issue'}:raise ValueError()
            from .mobile_login import reachable_origin,qr_rows
            origin=reachable_origin(self.headers.get('Host',''))
            token,error=access.issue_mobile(self.headers.get('Cookie'),origin)
            if error:self.reply(429 if error=='rate_limited' else 403,{'error':'Phone link unavailable; wait a minute or sign in again'});return
            link=origin+'/access#phone='+token
            self.reply(200,dict(link=link,qr=qr_rows(link),expires_in_seconds=120,origin=origin))
        except (ValueError,TypeError,UnicodeError):self.reply(400,{'error':'Use the authenticated reachable HTTPS LAN/VPN address, not localhost, to create a phone link'})

    def provision_certificate(self):
        if not self.certificate_admin() or not self.post_authorized():
            self.reply(403,{'error':'Use Settings on this computer in Local Only mode to generate or import certificates'});return
        from .https_certificates import CertificateProblem
        action=None
        try:
            if self.headers.get('Content-Type')!='application/json':raise ValueError('Bounded JSON certificate setup required')
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<=150000:raise ValueError('Certificate setup exceeds the size limit')
            from .device_registry import _unique
            raw=self.rfile.read(size).decode('utf-8')
            value=json.loads(raw,object_pairs_hook=_unique)
            action=value.get('action') if type(value) is dict else None
            from .https_certificates import addresses
            from .listener import interfaces
            selected=addresses(value['addresses']);available={a['address'] for a in interfaces()}
            if not set(selected)<=available:raise CertificateProblem('Choose an address currently assigned to this computer, then generate HTTPS again')
            if set(value)=={'action','addresses','previous_id','new_authority'} and value['action']=='generate':
                result=self.certificates().generate(value['addresses'],previous_id=value['previous_id'],new_authority=value['new_authority'])
            elif set(value)=={'action','addresses','certificate','private_key'} and value['action']=='import':
                result=self.certificates().import_server(value['certificate'],value['private_key'],value['addresses'])
            else:raise ValueError('Choose Generate local HTTPS or Import server certificate')
            self.reply(200,{'certificate':result,'restart_required':True})
        except CertificateProblem as error:self.reply(400,{'error':str(error)+' Existing certificates are preserved.'})
        except RuntimeError:self.reply(409,{'error':'Certificate setup is already running or its interrupted lock needs local review; files are preserved'})
        except (ValueError,UnicodeError,TypeError,KeyError,RecursionError):self.reply(400,{'error':'Local HTTPS could not be prepared. Check your selected address, private storage and complete application package. Existing certificates are preserved.' if action=='generate' else 'Certificate import was not accepted. Use valid, matching, unexpired server files covering the selected local IPs. Existing certificates are preserved.'})
        except OSError:self.reply(409,{'error':'Private certificate storage is unavailable or unsafe. Existing files are preserved; use a private directory outside the repository.'})

    def do_POST(self):
        if not self.guard():return
        if self.path == '/api/recorded-finalization/v1':
            from .finish_http import post_finalization
            post_finalization(self)
            return
        if self.path == '/api/finish/v1':
            from .finish_http import post
            post(self)
            return
        if self.path == '/api/wish/v1':
            from .wish import post
            post(self,CALCULATIONS,wish_geometry)
            return
        if self.path == '/api/magic/v1':
            from .magic_http import post
            post(self,wish_geometry,CALCULATIONS)
            return
        if self.path == '/api/projects/v1':
            from .projects_http import post
            post(self)
            return
        if self.path == '/api/framing/v1/personal':
            from .personal_sky import post
            post(self)
            return
        if self.path == '/api/framing/v1/sky':
            from .sky_canvas import post
            post(self)
            return
        if self.path == '/api/framing/v1':
            from .framing_http import post
            post(self)
            return
        if self.path == '/api/target-gallery/v1':
            from .gallery_http import post
            post(self)
            return
        if self.path == '/api/preservation/v1':
            if not self.post_authorized():
                self.reply(403,{'error':'Sign in before changing Storage settings.'})
                return
            try:
                size = int(self.headers.get('Content-Length','0'))
                if self.headers.get('Content-Type')!='application/json' or not 0<size<=4096:
                    raise ValueError('Invalid Storage request.')
                from .device_registry import _unique
                value = json.loads(self.rfile.read(size),object_pairs_hook=_unique)
                if type(value) is not dict:
                    raise ValueError('Invalid Storage request.')
                if value.get('action') in ('discover','sync'):
                    self.telescopes()
                self.reply(200,self.server.native_sync.action(value))
            except (ValueError,TypeError,RecursionError) as error:
                self.reply(400,{'error':str(error)[:240]})
            except OSError as error:
                self.reply(409,{'error':str(error)[:240] if not error.errno else 'Storage is unavailable or unwritable.'})
            return
        if self.path in ('/api/observe/v1','/api/observe/v1/split-visit'):
            if not self.post_authorized():
                self.reject_operation_csrf('Sign in before controlling the observatory.')
                return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if self.headers.get('Content-Type') != 'application/json' or not 0 < size <= 2048:
                    raise ValueError('Invalid observing request.')
                from .device_registry import _unique
                value = json.loads(self.rfile.read(size), object_pairs_hook=_unique)
                if type(value) is not dict:
                    raise ValueError('Invalid observing request.')
                observe = self.immediate_observing()
                if self.path.endswith('/split-visit'):
                    self.reply(200, observe.split_plan_visit(value))
                else:
                    self.reply(200, observe.action(value))
            except PermissionError as error:
                self.reply(403, {'error':str(error)})
            except (ValueError, TypeError, RecursionError) as error:
                self.reply(400, {'error':str(error)[:240]})
            except sqlite3.Error:
                self.reply(503, {'error':'Visit revision storage unavailable. Retry to verify the operation.'})
            except (RuntimeError, OSError) as error:
                self.reply(409, {'error':str(error)[:240]})
            return
        if self.path == '/api/catalogue/v1/personal':
            if not self.post_authorized():
                self.reply(403, {'error': 'Same-origin CSRF-protected target action required'}); return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if self.headers.get('Content-Type') != 'application/json' or not 0 < size <= 4096:
                    raise ValueError('Bounded JSON target action required')
                from .device_registry import _unique
                value = json.loads(self.rfile.read(size), object_pairs_hook=_unique)
                if type(value) is not dict: raise ValueError('Target action required')
                if value.get('action') in ('search_online', 'review_online', 'save_lookup'):
                    raise ValueError('Online lookup is unavailable. Search the offline catalogue or enter a target manually.')
                if set(value) == {'action', 'target'} and value['action'] == 'add_manual':
                    from .personal_targets import manual
                    self.reply(200, {'target': self.library().add(manual(value['target']))})
                elif set(value) == {'action', 'target', 'parent_id'} and value['action'] == 'add_framing':
                    self.reply(200, {'target': self.library().add_framing(value['parent_id'], value['target'])})
                else: raise ValueError('Unknown personal target action')
            except (ValueError, TypeError, KeyError, UnicodeError, RecursionError) as error:
                self.reply(400, {'error': str(error)[:240]})
            except RuntimeError as error: self.reply(409, {'error': str(error)[:240]})
            except (OSError, TimeoutError):
                self.reply(503, {'error': 'Target lookup or private storage unavailable. Existing targets/plans are unchanged; manual entry works without internet.'})
            return
        if self.path=='/api/imaging/display/v1':
            if not self.post_authorized():self.reply(403,{'error':'Same-origin CSRF-protected offline display required'});return
            if not DISPLAY_UPLOAD.acquire(blocking=False):self.reply(409,{'error':'Another display upload is being prepared; retry after it finishes'});return
            try:
                from .scientific_stack import MAX_PRODUCT_BYTES
                from .imaging_sessions import identifier
                from .device_registry import _unique
                from .stacking import ProcessingError
                size=int(self.headers.get('Content-Length','0'));kind=self.headers.get('Content-Type')
                if kind not in ('application/fits','application/json') or not 0<size<=(MAX_PRODUCT_BYTES if kind=='application/fits' else 256):raise ValueError('Bounded scientific FITS or pinned session required')
                data=self.rfile.read(size)
                if len(data)!=size:raise ValueError('Incomplete display upload')
                if kind=='application/json':
                    value=json.loads(data,object_pairs_hook=_unique)
                    if type(value) is not dict or set(value)!={'session_id','product'}:raise ValueError('Exact pinned session product required')
                    data=self.imaging_sessions().asset(identifier(value['session_id']),'fits',product_id=identifier(value['product']))
                self.reply(200,self.scientific_displays().add(data))
            except (ValueError,TypeError,KeyError,UnicodeError,RecursionError,ProcessingError):self.reply(400,{'error':'Display import rejected. Use a verified Asterielle stack FITS with coverage and provenance; originals are unchanged.'})
            except (RuntimeError,OSError):self.reply(409,{'error':'Display preparation is busy or unavailable. No scientific processing or acquisition was started.'})
            finally:DISPLAY_UPLOAD.release()
            return
        if self.path.startswith('/api/imaging/inputs/v1/'):
            if not self.post_authorized():
                self.reply(403,{'error':'Same-origin CSRF-protected offline FITS import required'});return
            try:
                from .scientific import ROLES,MAX_INPUT_BYTES
                parts=self.path.split('/')
                if len(parts)!=6 or parts[5] not in ROLES:raise ValueError('Choose a supported raw FITS role')
                if self.headers.get('Content-Type')!='application/fits' or self.headers.get('Transfer-Encoding'):raise ValueError('Bounded FITS body required')
                size=int(self.headers.get('Content-Length','0'))
                if not 2880<=size<=MAX_INPUT_BYTES:raise ValueError('FITS import exceeds its size limit')
                data=self.rfile.read(size)
                if len(data)!=size:raise ValueError('Incomplete FITS upload')
                self.reply(200,self.imaging_sessions().inputs.add(parts[5],data))
            except (ValueError,TypeError,UnicodeError,RecursionError) as error:self.reply(400,{'error':'FITS import rejected: '+str(error)[:220]})
            except RuntimeError as error:self.reply(409,{'error':str(error)[:220]})
            except OSError:self.reply(503,{'error':'Offline FITS storage unavailable; existing originals retained'})
            return
        if self.path=='/api/imaging/sessions/v1':
            if not self.post_authorized():
                self.reply(403,{'error':'Same-origin CSRF-protected local session action required'});return
            try:
                if self.headers.get('Content-Type')!='application/json' or self.headers.get('Transfer-Encoding'):raise ValueError('Bounded JSON required')
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=4096:raise ValueError('Session action exceeds 4096 bytes')
                from .device_registry import _unique
                value=json.loads(self.rfile.read(size),object_pairs_hook=_unique)
                with self.local_imaging_lock():
                    workspace=getattr(self.server,'imaging',None)
                    if value.get('action') in ('start','resume') and getattr(self.server,'telescopes',None) and self.server.telescopes._survey.active():raise RuntimeError('Finish or reconcile the manual/survey operation first')
                    if value.get('action') in ('start','resume') and workspace:
                        with workspace.condition:
                            if workspace.remote.state['tracking'] or workspace.remote.state['slewing']:raise RuntimeError('Stop the manual simulator before starting a session')
                    self.reply(200,self.imaging_sessions().action(value))
            except (ValueError,UnicodeError,TypeError,AttributeError,RecursionError) as error:self.reply(400,{'error':'Invalid local session action: '+str(error)[:200]})
            except KeyError:self.reply(404,{'error':'Imaging session not found'})
            except RuntimeError as error:self.reply(409,{'error':str(error)[:240]})
            except OSError:self.reply(503,{'error':'Local session storage unavailable. Originals and previous products are preserved.'})
            return
        if self.path=='/api/imaging/v1':
            if not self.post_authorized():
                self.reply(403,{'error':'Same-origin CSRF-protected imaging action required'});return
            from .imaging import SyntheticOnlyError
            try:
                if self.headers.get('Content-Type')!='application/json' or self.headers.get('Transfer-Encoding'):raise ValueError('Bounded JSON required')
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=4096:raise ValueError('Imaging action exceeds 4096 bytes')
                from .device_registry import _unique
                value=json.loads(self.rfile.read(size),object_pairs_hook=_unique)
                if type(value) is not dict:raise ValueError('Imaging action object required')
                if value.get('action')=='review_hardware':
                    if set(value)!={'action','profile_id','plan'}:raise ValueError('Exact hardware plan fields required')
                    profile=next((d for d in self.telescopes().snapshot()['devices'] if d['id']==value['profile_id'] and d['source']=='alpaca'),None)
                    if not profile:raise ValueError('Choose a remembered Alpaca telescope')
                    from .imaging import review
                    self.reply(200,dict(review=review(value['plan'],profile['hardware_capabilities'],max_frames=8640,directory=self.settings().directory),source='cached_device_readings',hardware_execution_enabled=False));return
                if (value.get('action') != 'review' and
                        self.telescopes()._context.saved['mode'] == 'simulator'):
                    raise RuntimeError('Use Observe or Workbench to operate the shared Simulator.')
                with self.local_imaging_lock():self.reply(200,self.imaging().action(value))
            except SyntheticOnlyError:self.reply(403,{'error':'Only an explicitly synthetic observing workflow is permitted'})
            except (ValueError,UnicodeError,TypeError,KeyError,AttributeError,RecursionError) as error:self.reply(400,{'error':'Invalid imaging plan or action: '+str(error)[:240]})
            except RuntimeError as error:self.reply(409,{'error':str(error)})
            except OSError:self.reply(503,{'error':'Local imaging storage unavailable; existing captures preserved'})
            return
        if self.path=='/api/access/v1/mobile':self.mobile_access_action();return
        if self.path=='/api/access/v1':self.access_action();return
        if self.path=='/api/network/v1':self.provision_certificate();return
        if self.path=='/api/environment/v1':
            if not self.post_authorized():
                self.reply(403,{'error':'Sign in to use local weather tools.'});return
            from .environment import Environment, WeatherChanged, planning_limits, site_binding
            try:
                if self.headers.get('Content-Type')!='application/json' or self.headers.get('Transfer-Encoding'):raise ValueError()
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=1024:raise ValueError()
                from .device_registry import _unique
                value=json.loads(self.rfile.read(length), object_pairs_hook=_unique)
                if type(value) is not dict:raise ValueError()
                config,_=self.settings().read();site=next((s for s in config['sites'] if s['id']==value['site_id']),None)
                if not site:
                    raise WeatherChanged('This plan needs a saved observatory site for weather. Review Site & skyline.')
                with TELESCOPE_SERVICE_LOCK:
                    if not hasattr(self.server,'environment'):self.server.environment=Environment()
                environment=self.server.environment
                action=value.get('action')
                fields=set(value)
                if action=='weather' and fields=={'action','site_id','consent'}:
                    self.reply(200,environment.weather(site,value['consent']))
                elif action in ('preferences', 'save_preferences'):
                    from .weather_preferences import WeatherPreferences
                    expected = {'action', 'site_id', 'site'}
                    if action == 'save_preferences':
                        expected.add('limits')
                    if fields != expected:
                        raise ValueError()
                    if value['site'] != site_binding(site):
                        raise WeatherChanged('The observing site changed. Review its preferences again.')
                    preferences = WeatherPreferences(self.settings().directory)
                    result = (preferences.preferences(site) if action == 'preferences'
                              else preferences.set_preferences(site, value['limits']))
                    self.reply(200, result)
                elif action in ('outlook','verify','plan_forecast'):
                    expected={'action','site_id','site','limits'}
                    if action=='verify':expected.add('revision')
                    if action=='plan_forecast':expected.add('consent')
                    if fields!=expected:raise ValueError()
                    if value['site']!=site_binding(site):
                        raise WeatherChanged('The configured observing site changed. Select its current settings before using weather.')
                    revision=value.get('revision')
                    if action=='verify' and (not isinstance(revision,str) or not re.fullmatch('[0-9a-f]{32}',revision)):
                        raise ValueError()
                    if action=='plan_forecast':
                        planning_limits(value['limits'])
                        environment.weather(site,value['consent'])
                    self.reply(200,environment.outlook(site,value['limits'],revision))
                else:raise ValueError()
            except PermissionError:self.reply(403,{'error':'Site-sharing consent required'})
            except WeatherChanged as error:self.reply(409,{'error':str(error),'code':'weather_changed'})
            except (ValueError,KeyError,TypeError,AttributeError,RecursionError):self.reply(400,{'error':'Check the saved observing site and weather preferences.'})
            except OSError:self.reply(503,{'error':'Weather settings unavailable. Geometry-only planning is available.'})
            return
        if self.path=='/api/developer/v1':
            if not self.developer_enabled():
                self.reply(404,{'error':'Not found'});return
            host=self.headers.get('Host');token=self.headers.get('X-OpenSeestar-CSRF','')
            if not self.post_authorized():
                self.reply(403,{'error':'Same-origin CSRF-protected developer action required'});return
            try:
                if self.headers.get('Content-Type')!='application/json' or self.headers.get('Transfer-Encoding'):
                    raise ValueError('Bounded JSON developer action required')
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=4096:raise ValueError('Developer action exceeds 4096 bytes')
                from .device_registry import _unique
                from .developer_reset import DeveloperReset
                value=json.loads(self.rfile.read(size),object_pairs_hook=_unique)
                if type(value) is not dict:raise ValueError('Developer action object required')
                reset=DeveloperReset(self.settings(),self.telescopes())
                if value=={'action':'export'}:result=reset.export()
                elif set(value)=={'action','scope','confirmation'} and value['action']=='reset':
                    result=reset.reset(value['scope'],value['confirmation'])
                    if hasattr(self.server,'environment'):self.server.environment.reset()
                elif set(value)=={'action','ticket'} and value['action']=='acknowledge':result=reset.acknowledge(value['ticket'])
                else:raise ValueError('Unsupported developer action or fields')
                self.reply(200,result)
            except (ValueError,UnicodeError,TypeError):self.reply(400,{'error':'Invalid reset scope, confirmation, inventory or journal; originals preserved where possible'})
            except RuntimeError as error:self.reply(409,{'error':str(error)})
            except OSError:self.reply(409,{'error':'Reset incomplete or unsafe filesystem path. Files preserved; inspect Developer Tools and retry recovery.'})
            return
        if self.path == '/api/pocket/v1/stop':
            from .pocket import stop
            from .device_registry import _unique
            if not self.post_authorized():
                self.reply(403, {'error':'Same-origin CSRF-protected imaging action required'});return
            try:
                size = int(self.headers.get('Content-Length','0'))
                if self.headers.get('Content-Type') != 'application/json' or not 0 < size <= 256:
                    raise ValueError()
                value = json.loads(self.rfile.read(size), object_pairs_hook=_unique)
                if type(value) is not dict or set(value) != {'session'}:
                    raise ValueError()
                magic=getattr(self.server,'magic',None)
                if magic and magic.lease:
                    from .magic_http import summary
                    run=summary(magic)
                    if not run or run['session']!=value['session']:
                        raise PermissionError('That MAGIC session is no longer current.')
                    magic.command('stop',run['id'])
                else:
                    stop(self.telescopes(), value['session'])
                self.reply(200, {'requested':True})
            except (ValueError, TypeError, RecursionError):
                self.reply(400, {'error':'Invalid Stop Imaging request'})
            except (PermissionError, RuntimeError):
                self.reply(409, {'error':'That astronomical imaging session is no longer active'})
            except OSError:
                self.reply(503, {'error':'Stop could not be verified. Check observatory state'})
            return
        if self.path=='/api/telescopes/v1':
            host=self.headers.get('Host');port=self.server.server_port
            token=self.headers.get('X-OpenSeestar-CSRF','')
            if not self.post_authorized():
                self.reject_operation_csrf('Same-origin CSRF-protected action required');return
            if self.headers.get('Content-Type')!='application/json':
                self.reply(415,{'error':'JSON required'});return
            try:
                if self.headers.get('Transfer-Encoding') is not None:raise ValueError('Transfer encoding not supported')
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=4096:raise ValueError('Action must be 1–4096 bytes')
                from .device_registry import _unique
                value=json.loads(self.rfile.read(size),object_pairs_hook=_unique)
                if type(value) is dict and value.get('action')=='manual_step':
                    with self.local_imaging_lock():
                        conflicts=local_session_conflicts(self.server)
                        if conflicts:raise PermissionError(' '.join(conflicts))
                        self.reply(200,self.telescopes().action(value))
                else:self.reply(200,self.telescopes().action(value))
            except PermissionError as error:self.reply(403,{'error':str(error)})
            except (ValueError,UnicodeError,TypeError,AttributeError,RecursionError):self.reply(400,{'error':'Invalid telescope action or fields. Use a numeric IP, supported model and printable name; no credentials accepted.'})
            except RuntimeError as error:self.reply(409,{'error':str(error)})
            except OSError:self.reply(503,{'error':'Remembered telescope write unavailable; original data preserved. Reload before retrying.'})
            return
        if self.path=='/api/onboarding/v1/discover':
            host=self.headers.get('Host');port=self.server.server_port
            token=self.headers.get('X-OpenSeestar-CSRF','')
            if not self.post_authorized():
                self.reply(403,{'state':'blocked','devices':[],'reason':'Same-origin CSRF-protected action required'});return
            from .onboarding import blocked_discovery
            self.reply(403,blocked_discovery());return
        if self.path == SURVEY_ENDPOINT + '/dome':
            if not self.post_authorized():
                self.reject_operation_csrf('Same-origin survey review and CSRF token required')
                return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if (self.headers.get('Content-Type') != 'application/json'
                        or self.headers.get('Transfer-Encoding') or not 0 < size <= 2048):
                    raise ValueError('Sky Dome review requires bounded JSON.')
                from .sky_dome import sky_dome
                survey = SurveyStore(self.settings().directory)
                self.reply(200, sky_dome(survey, json.loads(self.rfile.read(size))))
            except Conflict as error:
                self.reply(409, {'error':str(error),'code':'survey_changed'})
            except (ValueError, TypeError, RecursionError) as error:
                self.reply(400, {'error':str(error)[:240]})
            except OSError:
                self.reply(503, {'error':'Survey data unavailable. Refresh before reviewing.'})
            return
        if self.path == SURVEY_ENDPOINT + '/optics':
            if not self.post_authorized():
                self.reject_operation_csrf('Same-origin optical review and CSRF token required')
                return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if (self.headers.get('Content-Type') != 'application/json'
                        or self.headers.get('Transfer-Encoding') or not 0 < size <= 16384):
                    raise ValueError('Optical review requires bounded JSON.')
                from .survey_optics import review
                self.reply(200, review(json.loads(self.rfile.read(size))))
            except (ValueError, TypeError, OverflowError, RecursionError) as error:
                self.reply(400, {'error':str(error)[:240]})
            return
        if self.path == SURVEY_ENDPOINT:
            if not self.post_authorized():
                self.reject_operation_csrf('Same-origin survey request and CSRF token required')
                return
            from .device_registry import _unique
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if self.headers.get('Content-Type') != 'application/json' or not 0 < size <= SURVEY_LIMIT + 64:
                    raise ValueError('Survey update requires bounded JSON.')
                survey = SurveyStore(self.settings().directory)
                request = json.loads(self.rfile.read(size), object_pairs_hook=_unique)
                self.reply(200, survey.save(request))
            except Conflict as error:
                self.reply(409, {'error':str(error)})
            except (ValueError, TypeError, RecursionError) as error:
                self.reply(400, {'error':str(error)})
            except OSError:
                self.reply(503, {'error':'Survey write could not be confirmed. Refresh and review before retrying.'})
            return
        if self.path=='/api/settings/v1':
            port=self.server.server_port
            host=self.headers.get('Host')
            if not self.post_authorized():
                self.reply(403,{'error':'Same-origin settings request and CSRF token required'});return
            if self.headers.get('Content-Type')!='application/json':
                self.reply(415,{'error':'JSON required'});return
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=65536:raise ValueError('Settings body must be 1–65536 bytes')
                from .device_registry import _unique
                candidate=json.loads(self.rfile.read(size),object_pairs_hook=_unique)
                from .listener import validate_listener,interfaces
                desired=validate_listener(candidate['listener'])
                if desired['mode']=='interface' and desired['address'] not in {a['address'] for a in interfaces()}:raise ValueError('Choose a currently assigned local address')
                previous,_=self.settings().read()
                if desired['protocol']=='https' and desired['certificate_id'] is not None:
                    from .listener import required_addresses
                    if not self.certificates().describe(desired['certificate_id'],required=getattr(self.server,'certificate_names',None) or required_addresses(desired))['valid']:raise ValueError('Generate or renew HTTPS for the selected addresses first')
                elif desired['protocol']=='https' and desired!=previous['listener']:
                    raise ValueError('Generate or import an HTTPS certificate in local Settings before saving')
                value=self.settings().save(candidate)
                self.reply(200,{'config':value,'physical_control':False})
            except Conflict as error:self.reply(409,{'error':str(error)})
            except (ValueError,UnicodeError,KeyError,TypeError) as error:self.reply(400,{'error':str(error)})
            except OSError:self.reply(503,{'error':'Settings write did not complete cleanly; reload before retrying. Check data-directory permissions and preserved backups.'})
            return
        action = self.path.removeprefix('/api/visibility/v1/')
        if self.path not in {f'/api/visibility/v1/{name}' for name in ('calculate','solar','window')}:
            self.reply(405, {"error": "Read-only simulator API"}); return
        if not self.same_origin(required=bool(getattr(self.server,'access',None))):
            self.reply(403, {'error':'Same-origin access and authenticated CSRF required'}); return
        if self.headers.get('Content-Type') != 'application/json':
            self.reply(415, {'error':'JSON required'}); return
        acquired = False
        try:
            size = int(self.headers.get('Content-Length','0'))
            if not 0 < size <= 32768: raise ValueError('Calculation request must be 1–32768 bytes')
            request = json.loads(self.rfile.read(size))
            fields={'calculate':{'site','session','target_ids'},'solar':{'site','date'},'window':{'site','window'}}[action]
            extra={'horizon','survey_revision','survey_scope'} if action=='calculate' else set()
            if not isinstance(request,dict) or not fields<=set(request) or set(request)-fields-extra:
                raise ValueError('Invalid calculation fields: '+', '.join(sorted(fields)))
            if action=='calculate':
                ids=request['target_ids']
                if not isinstance(ids,list) or len(ids)>20 or any(not isinstance(i,str) for i in ids):
                    raise ValueError('At most 20 target IDs accepted')
            # Timezone arithmetic is cheap; only astronomy jobs consume slots.
            acquired = action!='window' and CALCULATIONS.acquire(blocking=False)
            if action!='window' and not acquired:
                self.reply(503, {'error':'Calculation service busy. Use Refresh observing windows to retry.','code':'calculation_busy'}); return
            survey = None
            if 'survey_revision' in request or 'survey_scope' in request:
                if 'survey_revision' not in request or 'survey_scope' not in request:
                    raise ValueError('Survey revision and site scope are required together.')
                survey = SurveyStore(self.settings().directory)
                revision = request.pop('survey_revision')
                selected_scope = request.pop('survey_scope')
                from .clear_horizon import is_survey
                skyline = request.get('horizon')
                if is_survey(skyline):
                    raise ValueError('Use the profile survey rather than an uploaded survey in planner requests.')
                request['horizon'] = survey.horizon(revision, selected_scope, skyline)
            encoded=json.dumps(request,sort_keys=True,allow_nan=False)
            response = (visibility_response(encoded, json.dumps(self.library().lookup(request['target_ids']), allow_nan=False))
                        if action=='calculate' else observing_response(action,encoded))
            if survey:
                survey.check(revision)
            self.reply(200, response)
        except Conflict as error:
            self.reply(409, {'error':str(error), 'code':'survey_changed'})
        except (ValueError, UnicodeError, RecursionError) as error:
            self.reply(400, {'error':str(error)})
        except (ImportError, OSError, sqlite3.Error):
            self.reply(503, {'error':'Offline astronomy dependencies/data unavailable; use the project environment'})
        finally:
            if acquired: CALCULATIONS.release()

    def do_mutation(self):
        if not self.guard():return
        self.reply(405, {"error": "Read-only simulator API"})

    do_PUT = do_mutation
    do_DELETE = do_mutation
    do_PATCH = do_mutation


class ObservatoryHTTPServer(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,*args,tls_context=None,**kwargs):
        self.tls_context=tls_context;self.slots=BoundedSemaphore(16)
        self.pulse_http_lock=Lock()
        self.pulse_http_active=0
        self.management_lock=Lock()
        self.management_pending=0
        self.management_stopping=False
        super().__init__(*args,**kwargs)
    def pulse_connections(self):
        with self.pulse_http_lock:
            return self.pulse_http_active
    def process_request(self,request,address):
        with self.management_lock:
            if self.management_stopping or not self.slots.acquire(blocking=False):
                request.close()
                return
            self.management_pending+=1
        try:
            super().process_request(request,address)
        except Exception:
            # During shutdown, a request thread may have started before the
            # listener receives KeyboardInterrupt. Let the worker release its slot.
            self.release_request()
            raise

    def release_request(self):
        with self.management_lock:
            self.management_pending-=1
            self.slots.release()
    def process_request_thread(self,request,address):
        with self.pulse_http_lock:
            self.pulse_http_active+=1
        try:
            request.settimeout(10)
            if self.tls_context:request=self.tls_context.wrap_socket(request,server_side=True)
            super().process_request_thread(request,address)
        except (OSError,ssl.SSLError):request.close()
        finally:
            with self.pulse_http_lock:
                self.pulse_http_active-=1
            self.release_request()


def argument_parser(*, prog=None):
    parser = argparse.ArgumentParser(prog=prog, description="Asterielle Observatory; localhost by default, guided authenticated LAN access and native Alpaca sessions")
    parser.add_argument('--version',action='version',version=f'{NAME} {build_metadata()[2]}')
    parser.add_argument("--port", type=int, help="Override saved TCP port (1024–65535)")
    parser.add_argument('--bind',help='Override saved numeric local IPv4 address; default localhost')
    parser.add_argument('--allow-all-interfaces',action='store_true',help='Explicitly confirm --bind 0.0.0.0')
    parser.add_argument('--lan-http',action='store_true',help='Explicitly choose unencrypted LAN HTTP')
    parser.add_argument('--acknowledge-http-risk',action='store_true',help='Acknowledge that HTTP LAN exposes authentication, sessions and device requests')
    parser.add_argument('--security-dir',type=Path,help='Dedicated private certificate directory outside the repository; default private XDG user data')
    parser.add_argument('--tls-cert',type=Path,help='Operator-provisioned PEM TLS certificate chain for LAN HTTPS')
    parser.add_argument('--tls-key',type=Path,help='Operator-provisioned PEM TLS private key; never returned by the API')
    parser.add_argument("--data-dir", "--config-dir", dest="data_dir", type=Path, help="Explicit configuration directory; preserve existing checkout data, otherwise XDG")
    parser.add_argument("--hostname",action="append",default=[],help="Serve HTTPS using this certificate-covered DNS hostname instead of advertising an IP URL")
    parser.add_argument('--development-tools',action='store_true',help='Enable hidden loopback-only developer reset tools')
    parser.add_argument('--experimental-equipment',action='store_true',help='Expose supervised equipment interface connections (unqualified on hardware)')
    parser.add_argument('--experimental-motion',action='store_true',help='Expose guarded Stage B Park/Unpark preparation; requires supervised approval')
    parser.add_argument('--observatory-poll-limit',type=int,choices=range(21),metavar='0–20',help='Supervised validation: cap automatic read-only cycles per deliberate observatory Connect (default: continuous while visible and owned)')
    parser.add_argument('--first-light-receipt',action='append',type=Path,default=[],help='Explicitly permit existing-image reads for one locally qualified camera; repeat for the other')
    parser.add_argument('--first-light-qualification-camera',action='append',type=int,choices=(0,1),default=[],help='One separately approved supervised image-qualification attempt for this camera in the current owner session')
    parser.add_argument('--first-light-acquisition',action='store_true',help='One separately authorized Camera 0 exposure up to one second and one bounded image transfer; no connection or parameter setters')
    parser.add_argument('--first-light-acquisition-camera',type=int,choices=(0,1),help='Explicitly arm one supervised exposure for this camera only; default off, requires separate operator approval')
    parser.add_argument('--supervised-pointing',action='store_true',help='Separately approved attended outdoor qualification: one catalogue GoTo, explicit tracking on/off and bounded AbortSlew; requires experimental motion, no automatic operation')
    parser.add_argument('--independent-pointing-proof',action='store_true',
                        help='Isolated attended S30 Pro cold-start Alpaca pointing proof; requires --supervised-pointing')
    parser.add_argument('--indoor-pointing-proof',action='store_true',
                        help='Limit an independent pointing proof to a bounded indoor encoder check')
    parser.add_argument('--tracked-first-light-camera',type=int,choices=(0,1),help='Separately authorize one exposure up to one second with fresh connected/tracking-on owned mount; does not enable tracking or GoTo')
    parser.add_argument('--supervised-survey',action='store_true',help='Explicitly arm one three-position indoor Camera 1 survey; requires experimental motion and Camera 1 acquisition flags plus attended authorization')
    parser.add_argument('--horizontal-movement-test','--supervised-horizontal-test',dest='supervised_horizontal_test',action='store_true',help='Arm one owner-authorized axis-0 test at 0.25 deg/s for at most 40 seconds; telemetry-only verification, no acquisition or automatic movement')
    parser.add_argument('--manual-control',action='store_true',help='Arm attended finite manual Alt/Az control; requires experimental motion, no automatic movement or acquisition')
    parser.add_argument('--indoor-rehearsal',action='store_true',help='Explicit Camera 1 indoor qualification: seven manually initiated exposures, short qualification before up to 30 s; no celestial acquisition')
    parser.add_argument('--recorded-sky-config', type=Path, help='Private JSON list of named, read-only FITS replay directories')
    parser.add_argument('--http-log',choices=('quiet','verbose'),default='quiet',help='HTTP access logging: errors only by default; verbose includes successful requests')
    parser.add_argument('--debug',action='store_true',help='Enable detailed application and HTTP request logging')
    return parser


def main():
    parser = argument_parser()
    args = parser.parse_args()
    recorded_datasets = {}
    recorded_native_products = {}
    if args.recorded_sky_config:
        from .recorded_sky import datasets, supported
        try:
            recorded_datasets = datasets(args.recorded_sky_config, recorded_native_products)
        except (ValueError, OSError, TypeError) as error:
            parser.error(f'Could not read Recorded Sky configuration: {error}')
        if recorded_datasets and not supported():
            parser.error('Recorded Sky requires compatible Astropy, NumPy and OpenCV in the application Python environment.')
    if args.indoor_rehearsal and (args.first_light_acquisition_camera!=1 or args.supervised_pointing or args.tracked_first_light_camera is not None or args.supervised_survey):parser.error('Indoor rehearsal requires --first-light-acquisition-camera 1 and excludes pointing/tracking/automated-survey gates')
    if args.first_light_acquisition and args.first_light_acquisition_camera is not None:parser.error('Choose one camera-specific gate or the legacy Camera 0 gate')
    if args.indoor_pointing_proof and not args.independent_pointing_proof:
        parser.error('Indoor pointing proof requires independent pointing proof')
    if args.independent_pointing_proof and not args.supervised_pointing:
        parser.error('Independent pointing proof requires supervised pointing')
    if args.supervised_pointing and (not args.experimental_motion or args.supervised_horizontal_test or args.supervised_survey or args.first_light_acquisition or args.first_light_acquisition_camera is not None):parser.error('Attended pointing requires --experimental-motion and excludes indoor acquisition/survey/horizontal-test gates')
    if args.tracked_first_light_camera is not None and (args.first_light_acquisition or args.first_light_acquisition_camera is not None or args.supervised_survey or args.supervised_horizontal_test):parser.error('Tracked First Light excludes indoor acquisition, survey and horizontal-test gates')
    if args.supervised_survey and (not args.experimental_motion or args.first_light_acquisition_camera!=1):parser.error('Supervised survey requires --experimental-motion --first-light-acquisition-camera 1')
    if args.supervised_horizontal_test and (not args.experimental_motion or args.supervised_survey or args.first_light_acquisition or args.first_light_acquisition_camera is not None and not args.indoor_rehearsal or args.first_light_receipt or args.first_light_qualification_camera):parser.error('Horizontal test requires --experimental-motion and excludes survey/camera arming')
    if args.manual_control and (not args.experimental_motion or args.supervised_survey or args.supervised_horizontal_test or args.supervised_pointing or args.indoor_rehearsal or args.first_light_acquisition or args.first_light_acquisition_camera is not None or args.tracked_first_light_camera is not None or args.first_light_receipt or args.first_light_qualification_camera):parser.error('Manual control requires --experimental-motion and excludes other acquisition/survey/pointing gates')
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,format='%(levelname)s %(name)s: %(message)s')
    from .first_light import load_receipt
    try:
        if len(args.first_light_receipt)>2 or len(args.first_light_qualification_camera)!=len(set(args.first_light_qualification_camera)):raise ValueError()
        first_light=tuple(load_receipt(path) for path in args.first_light_receipt)
        if len({(q.endpoint,q.camera) for q in first_light})!=len(first_light):raise ValueError()
    except (ValueError,OSError,TypeError,RecursionError):parser.error('Invalid, duplicate or inaccessible private First Light receipt')
    from .listener import validate_listener,startup_listener,interfaces,Access,required_addresses
    store=SettingsStore(args.data_dir)
    try:
        config,_=store.read();
        from .https_certificates import identities
        import re
        names=identities(args.hostname) if args.hostname else []
        if any(re.fullmatch(r'[0-9.]+',n) for n in names):raise ValueError('--hostname requires DNS names')
        listener=validate_listener(config['listener'])
        if args.bind is not None:
            if listener['mode']=='loopback' and args.bind!='127.0.0.1':listener.update(protocol='https',http_acknowledged=False)
            listener.update(address=args.bind,mode='all' if args.bind=='0.0.0.0' else 'loopback' if args.bind=='127.0.0.1' else 'interface',all_confirmed=args.allow_all_interfaces)
            if args.bind=='127.0.0.1':listener.update(protocol='http')
        if args.lan_http:
            if not args.acknowledge_http_risk:raise ValueError('--lan-http also requires --acknowledge-http-risk')
            listener.update(protocol='http',http_acknowledged=True)
        elif args.acknowledge_http_risk:raise ValueError('HTTP acknowledgement requires an explicit --lan-http choice')
        if args.port is not None:listener['port']=args.port
        if bool(args.tls_cert)!=bool(args.tls_key):raise ValueError('Supply both --tls-cert and --tls-key')
        from .https_certificates import CertificateStore
        from .storage import Paths
        paths=Paths.read(store.directory)
        certificates=CertificateStore(store.directory,root=args.security_dir or paths.security)
        tls_context=None
        if args.tls_cert:
            if args.lan_http:raise ValueError('Choose explicit HTTP or HTTPS, not both')
            listener.update(protocol='https',certificate_id=None)
            tls_context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls_context.minimum_version=ssl.TLSVersion.TLSv1_2
            tls_context.load_cert_chain(args.tls_cert,args.tls_key,password=lambda: (_ for _ in ()).throw(ValueError('Encrypted key requires separate operator provisioning')))
        if listener['protocol']=='https' and tls_context is None and listener['certificate_id'] is not None:
            tls_context=certificates.tls_context(listener['certificate_id'],names or required_addresses(listener))
        if names and not tls_context:raise ValueError('DNS endpoints require configured HTTPS')
        if args.tls_cert and names:
            from .https_certificates import crypto, covers
            if not covers(crypto()[0].load_pem_x509_certificate(args.tls_cert.read_bytes()),names):raise ValueError('Certificate does not cover the selected hostnames')
        listener=startup_listener(listener,tls=tls_context is not None)
        if args.independent_pointing_proof and (listener['mode']!='loopback' or args.data_dir is None
                or store.directory.resolve() == SettingsStore().directory.resolve()):
            raise ValueError('Observing qualification requires loopback and a separate explicit configuration directory')
    except (ValueError,OSError,ssl.SSLError) as error:parser.error(str(error))
    from .instance_lock import single_instance
    with single_instance(store.directory), ObservatoryHTTPServer((listener['address'], listener['port']), Handler,tls_context=tls_context) as server:
        server.settings = store;server.listener_config=listener;server.tls_enabled=tls_context is not None;server.certificates=certificates;server.security_directory=args.security_dir
        addresses=interfaces()
        permitted={'127.0.0.1','localhost'}|({a['address'] for a in addresses} if listener['mode']=='all' else {listener['address']})
        server.certificate_names=names
        server.accessible_hosts=names or [a for a in permitted if a not in ('0.0.0.0','localhost')]
        server.allowed_hosts={f'{address}:{server.server_port}' for address in (names or permitted) if address!='0.0.0.0'}
        server.access=None
        code=None
        if listener['mode']!='loopback':
            code=secrets.token_urlsafe(24);server.access=Access(code,secure=server.tls_enabled,port=server.server_port,trust_directory=store.directory)
            print('Retrieve the private browser code with asterielle access-code.',flush=True)
        server.development_tools = args.development_tools
        server.experimental_equipment=args.experimental_equipment
        server.experimental_motion=args.experimental_motion
        server.manual_control=args.manual_control
        server.supervised_survey=args.supervised_survey
        server.supervised_horizontal_test=args.supervised_horizontal_test
        server.supervised_pointing=args.supervised_pointing
        server.independent_pointing_proof=args.independent_pointing_proof
        server.indoor_pointing_proof=args.indoor_pointing_proof
        server.observatory_poll_limit=args.observatory_poll_limit
        server.http_log='verbose' if args.debug else args.http_log
        server.indoor_rehearsal=args.indoor_rehearsal
        server.recorded_datasets=recorded_datasets
        server.recorded_native_products=recorded_native_products
        if recorded_native_products:
            from .recorded_sky import native_stack_info
            server.recorded_native_metadata = {key:native_stack_info(paths['fits'])
                                               for key, paths in recorded_native_products.items() if 'fits' in paths}
        from .pulse import Pulse
        from .pulse_wire import WIRE
        server.pulse = Pulse(server, store.directory)
        WIRE.enabled = True
        from .native_sync import NativeSync
        def selected_native_profile():
            service = getattr(server,'telescopes',None)
            if service:
                with service.lock:
                    key = service._store['selected_id']
                    if key:
                        return dict(service._record(key))
            return None
        server.native_sync = NativeSync(store.directory,selected_native_profile,server.pulse)
        server.tracked_first_light=args.tracked_first_light_camera is not None
        server.first_light=first_light;server.first_light_qualification=tuple(args.first_light_qualification_camera);server.first_light_acquisition=args.first_light_acquisition or args.first_light_acquisition_camera is not None or server.tracked_first_light;server.first_light_acquisition_camera=args.tracked_first_light_camera if server.tracked_first_light else args.first_light_acquisition_camera if args.first_light_acquisition_camera is not None else 0
        from .listener import snapshot
        urls=snapshot(server,listener)['urls']
        for url in urls:print(f"Asterielle · {url} · Ctrl+C to stop",flush=True)
        if listener['mode']!='loopback':print('LAN HTTPS enabled. Trust the public CA on your clients.' if server.tls_enabled else 'Explicit LAN HTTP: authentication, sessions and telescope requests are UNENCRYPTED. Use a trusted private network only.',flush=True)
        from .management import local_manager
        try:
            with local_manager(server,store.directory,code,urls):
                if listener['mode']=='loopback' and os.environ.get('ASTERIELLE_OPEN_LOCAL_BROWSER')=='1':
                    from threading import Thread
                    import webbrowser
                    Thread(target=webbrowser.open_new_tab,args=(f'http://127.0.0.1:{server.server_port}/',),daemon=True).start()
                server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if hasattr(server,'magic'):server.magic.close()
            server.native_sync.close()
            server.pulse.close()
            WIRE.enabled = False
            if hasattr(server,'immediate_observing'):server.immediate_observing.shutdown()
            if hasattr(server,'imaging'):server.imaging.shutdown()
            for name in ('imaging_sessions', 'virtual_imaging_sessions'):
                sessions = getattr(server, name, None)
                if sessions is not None:
                    sessions.shutdown()
            if hasattr(server,"telescopes"):server.telescopes.shutdown()


if __name__ == "__main__":
    main()

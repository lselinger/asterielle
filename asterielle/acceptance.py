# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Isolated, loopback-only human acceptance launcher. Never a live controller.

Backend data AND Chromium storage are isolated. Reuses the real application and
services; the small telescope-service boundary permits local fixture actions only.
"""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

from .server import Handler, ObservatoryHTTPServer, TELESCOPE_SERVICE_LOCK
from .settings import ROOT, SettingsStore
from .telescope_service import TelescopeService

PROFILE_ROOT=ROOT/'.acceptance-profiles'
BLOCKED='Offline acceptance profile: telescope networking is disabled. Use simulation; qualify hardware separately.'


class OfflineTelescopes(TelescopeService):
    def action(self,value):
        # Fail closed before workers, discovery, transports or ownership operations.
        if type(value) is not dict:raise ValueError('Action object required')
        action=value.get('action')
        if action not in ('discover','manual','select','rename','forget','connect','disconnect'):
            raise PermissionError(BLOCKED)
        if action=='discover' and value.get('mode')!='simulated':raise PermissionError(BLOCKED)
        if action in ('connect','disconnect'):
            with self.lock:
                if self._record(value.get('id'))['source']!='simulated':raise PermissionError(BLOCKED)
        return super().action(value)


class AcceptanceHandler(Handler):
    def telescopes(self):
        with TELESCOPE_SERVICE_LOCK:
            if not hasattr(self.server,'telescopes'):
                self.server.telescopes=OfflineTelescopes(self.settings().directory,session_scheduler=False)
            return self.server.telescopes

    def do_POST(self):
        # These actions are outside an offline acceptance exercise. Never touch
        # global certificates or send the optional site's coordinates externally.
        if self.path in ('/api/environment/v1','/api/network/v1'):
            if not self.guard():return
            self.reply(403,dict(error='Offline acceptance profile: weather and certificate provisioning are disabled.'));return
        return super().do_POST()


def new_profile(*,developer=False,port=None,root=PROFILE_ROOT):
    root=Path(root)
    if root.is_symlink():raise ValueError('Acceptance profile root must not be a symlink')
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    profile=root/(datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(4))
    profile.mkdir(mode=0o700)
    for folder in ('data','browser','security','fixtures','downloads'):(profile/folder).mkdir(mode=0o700)
    value=dict(schema_version=1,kind='offline-human-acceptance',developer=developer,port=port or (8877 if developer else 8876))
    with (profile/'profile.json').open('x') as stream:json.dump(value,stream,indent=2);stream.write('\n')
    os.chmod(profile/'profile.json',0o600)
    return profile,value


def load_profile(path,*,root=PROFILE_ROOT):
    profile=Path(path).absolute();root=Path(root).absolute()
    if root.is_symlink() or profile.is_symlink() or profile.parent!=root or profile.resolve().parent!=root.resolve():
        raise ValueError('Resume only a launcher-created directory directly inside .acceptance-profiles')
    marker=profile/'profile.json'
    if marker.is_symlink() or not marker.is_file() or marker.stat().st_size>1024:raise ValueError('Acceptance profile marker unavailable')
    value=json.loads(marker.read_text())
    if (type(value) is not dict or set(value)!={'schema_version','kind','developer','port'} or
            type(value['schema_version']) is not int or value['schema_version']!=1 or value['kind']!='offline-human-acceptance' or
            type(value['developer']) is not bool or type(value['port']) is not int or not 1024<=value['port']<=65535):raise ValueError('Invalid acceptance profile marker')
    for name in ('data','browser','security','fixtures','downloads'):
        folder=profile/name
        if folder.is_symlink() or not folder.is_dir():raise ValueError('Acceptance directories must be real, separate directories')
    return profile,value


@contextmanager
def profile_lock(profile):
    fd=os.open(profile/'launcher.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise ValueError('This acceptance profile already has a running launcher') from None
        yield
    finally:os.close(fd)


def make_server(profile,value):
    server=ObservatoryHTTPServer(('127.0.0.1',value['port']),AcceptanceHandler)
    server.settings=SettingsStore(profile/'data');server.access=None;server.tls_enabled=False
    server.listener_config=dict(mode='loopback',address='127.0.0.1',port=server.server_port,all_confirmed=False,protocol='http',http_acknowledged=False,certificate_id=None)
    server.allowed_hosts={f'127.0.0.1:{server.server_port}',f'localhost:{server.server_port}'}
    server.security_directory=profile/'security';server.development_tools=value['developer'];server.http_log='quiet'
    return server


def browser_command(profile,url,*,which=shutil.which):
    chrome=next((p for name in ('google-chrome','chromium','chromium-browser') if (p:=which(name))),None)
    if not chrome:raise ValueError('Existing Chrome/Chromium required for isolated browser launch; nothing is installed. Use --no-browser only with an independently isolated browser profile.')
    # Keep downloads away from the Human's normal Downloads folder as well.
    prefs=profile/'browser/Default/Preferences'
    if prefs.parent.is_symlink() or prefs.is_symlink():raise ValueError('Test browser preferences must not be symlinks')
    # Resumed test profiles may contain Chromium preferences from an older run.
    # Retain every unrelated preference, but always isolate this profile's downloads.
    try:
        value=json.loads(prefs.read_text()) if prefs.exists() else {}
        if not isinstance(value,dict) or not isinstance(value.get('download',{}),dict):raise ValueError()
    except (ValueError,OSError):raise ValueError('Acceptance browser preferences are unreadable; use a new isolated profile. Existing preferences were preserved.') from None
    value.setdefault('download',{}).update(default_directory=str((profile/'downloads').resolve()),prompt_for_download=True)
    prefs.parent.mkdir(mode=0o700,exist_ok=True)
    temporary=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',dir=prefs.parent,delete=False) as stream:
            temporary=Path(stream.name);json.dump(value,stream);stream.write('\n')
        os.replace(temporary,prefs)
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)
    return [chrome,f'--user-data-dir={profile / "browser"}','--no-first-run','--disable-sync','--disable-background-networking','--disable-component-update','--new-window',url]


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--resume',type=Path,help='Resume the printed acceptance profile, including browser storage')
    parser.add_argument('--developer',action='store_true',help='Create a separate developer simulator profile on port 8877')
    parser.add_argument('--port',type=int,help='New-profile loopback port; default 8876, developer 8877')
    parser.add_argument('--no-browser',action='store_true',help='Serve only; the operator must use a separate browser profile')
    parser.add_argument('--fixtures',action='store_true',help='Create small labelled synthetic FITS/invalid-import fixtures, then exit (requires --resume)')
    args=parser.parse_args(argv)
    if args.resume and (args.developer or args.port is not None):parser.error('Resume retains its original mode and port')
    if args.fixtures and not args.resume:parser.error('Create a profile first, then use --resume PATH --fixtures')
    if args.port is not None and not 1024<=args.port<=65535:parser.error('Port must be 1024–65535')
    try:
        profile,value=load_profile(args.resume) if args.resume else new_profile(developer=args.developer,port=args.port)
        if args.fixtures:
            from .acceptance_fixtures import create
            create(profile/'fixtures');print('Synthetic test inputs: '+str(profile/'fixtures'));return 0
        with profile_lock(profile),make_server(profile,value) as server:
            url=f'http://127.0.0.1:{server.server_port}/'
            command=None if args.no_browser else browser_command(profile,url)
            print('OpenSeestar · '+('DEVELOPER SIMULATOR' if value['developer'] else 'FRESH / ISOLATED ACCEPTANCE')+' · OFFLINE ONLY',flush=True)
            print('Profile: '+str(profile),flush=True);print('Open: '+url,flush=True)
            print('Local-only HTTP; no access code, certificate changes or telescope networking. This is separate from the normal HTTPS backend.',flush=True)
            print('Resume: ./scripts/acceptance.sh --resume '+str(profile),flush=True)
            print('Close this test browser before Ctrl+C / resume. All profile files are retained; no reset or cleanup occurs.',flush=True)
            if command:subprocess.Popen(command,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
            try:server.serve_forever()
            except KeyboardInterrupt:pass
            finally:
                for name in ('imaging','imaging_sessions','telescopes'):
                    if hasattr(server,name):getattr(server,name).shutdown()
    except (ValueError,OSError,json.JSONDecodeError) as error:
        print('Acceptance launch stopped: '+str(error)+'. Existing profiles retained.',file=sys.stderr);return 1
    return 0


if __name__=='__main__':raise SystemExit(main())

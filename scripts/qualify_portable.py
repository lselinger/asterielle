#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Native release check. Drive the shipped server from outside the application."""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import platform
import re
import socket
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve()
HOST = 'http://127.0.0.1:8765'
SETUP = '/api/telescopes/v1'
OBSERVE = '/api/observe/v1'
MOUNT, CAMERA = 'telescope/0', 'camera/0'
NAMES = {MOUNT: 'Telescope', CAMERA: 'Telephoto Camera', 'camera/1': 'Wide Angle Camera',
         'focuser/0': 'Telephoto Focuser', 'focuser/1': 'Wide Angle Focuser',
         'filterwheel/0': 'Filter Wheel', 'switch/0': 'Switch'}
EXPECTED = [[MOUNT, True], [CAMERA, True], [CAMERA, False], [MOUNT, False],
            [CAMERA, True], [CAMERA, False]]
ARCHES = ('x86_64', 'aarch64')


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


class Endpoint(BaseHTTPRequestHandler):
    """Only loopback management, telemetry and Connected writes are modelled."""
    def log_message(self, *_):
        pass

    def reply(self, fields, **payload):
        tx = int(fields.get('ClientTransactionID', ['0'])[0])
        body = json.dumps(dict(ClientTransactionID=tx, ServerTransactionID=1,
                               ErrorNumber=0 if payload.get('Value', True) is not None else 1024,
                               ErrorMessage='', **payload)).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlsplit(self.path)
        fields = parse_qs(url.query)
        rig = self.server
        if url.path.startswith('/management/'):
            devices = [dict(DeviceType=key.split('/')[0], DeviceNumber=int(key[-1]),
                            DeviceName='Seestar S30 Pro ' + label) for key, label in NAMES.items()]
            value = {'apiversions': [1], 'description': dict(ServerName='Loopback',
                     Manufacturer='Test', ManufacturerVersion='1.3.4'),
                     'configureddevices': devices}[url.path.split('/')[-1]]
        else:
            role, number, member = url.path.split('/')[-3:]
            key = role + '/' + number
            if member == 'tracking' and rig.interrupted:
                rig.misses += 1
                return
            values = dict(connected=key in rig.opened, interfaceversion=3, driverversion='1.3.4',
                          tracking=False, slewing=False, athome=True, atpark=False, azimuth=0.,
                          alignmentmode=0, altitude=-89.8, equatorialsystem=1, rightascension=3.,
                          declination=48., canslewasync=True, cansettracking=True, canpark=True,
                          canpulseguide=True, camerastate=0, imageready=False, ccdtemperature=13.,
                          cameraxsize=2160, cameraysize=3840, sensorname='Test', supportedactions=[])
            value = values.get(member)
            if member == 'connected':
                rig.readbacks.add((len(rig.writes), key, value))
        self.reply(fields, Value=value)

    def do_PUT(self):
        rig = self.server
        size = int(self.headers['Content-Length'])
        body = self.rfile.read(size)
        fields = parse_qs(body.decode(), strict_parsing=True)
        key = self.path.removeprefix('/api/v1/').removesuffix('/connected')
        require(key in (MOUNT, CAMERA) and self.path == f'/api/v1/{key}/connected'
                and len(body) == size and fields.get('Connected') in (['true'], ['false'])
                and int(fields['ClientID'][0]) > 0 and int(fields['ClientTransactionID'][0]) > 0,
                'Unexpected command or incomplete connection form')
        value = fields['Connected'] == ['true']
        rig.writes.append([key, value])
        print('peer received', key, value, flush=True)
        require(rig.writes == EXPECTED[:len(rig.writes)], 'Unexpected command order')
        require((key in rig.opened) != value, 'Redundant connection setter')
        if value:
            rig.opened.add(key)
        else:
            rig.opened.remove(key)
            if len(rig.writes) == 3:
                # Apply one release and close without its acknowledgement.
                return
        self.reply(fields)


class Peer(ThreadingHTTPServer):
    def handle_error(self, request, address):
        self.failed = True
        super().handle_error(request, address)


def exercise(rig, server):
    def api(path, **action):
        headers = {'Origin': HOST, 'Content-Type': 'application/json'}
        if action:
            headers['X-OpenSeestar-CSRF'] = csrf
        body = json.dumps(action).encode() if action else None
        with urlopen(Request(HOST + path, data=body, headers=headers), timeout=10) as reply:
            return json.load(reply)

    def wait(path, done):
        end = monotonic() + 40
        while monotonic() < end and server.poll() is None:
            try:
                state = api(path)
            except OSError:
                if path != '/api/onboarding/v1/readiness':
                    raise
            else:
                if done(state):
                    return state
            sleep(.1)
        raise RuntimeError(f'No timely completion of {path}')

    csrf = wait('/api/onboarding/v1/readiness', lambda s: 'csrf_token' in s)['csrf_token']
    api(SETUP, action='verify_alpaca', ip='127.0.0.1', port=rig.server_port)
    setup = wait(SETUP, lambda s: s['alpaca_setup']['state'] == 'complete')['alpaca_setup']
    require(not setup['error'], f"Management failed with {setup['error']}")
    candidate, = setup['results']
    key = api(SETUP, action='remember_alpaca', name='Transport check',
              candidate_id=candidate['candidate_id'])['selected_id']

    def observe(action, phase, **kwargs):
        api(OBSERVE, action=action, **kwargs)
        view = wait(OBSERVE, lambda s: not s['busy'])
        print(action, view['phase'], view.get('error'), 'writes', len(rig.writes), flush=True)
        require(view['phase'] == phase, f'{action} did not reach {phase}')
        return view

    def equipment():
        device, = [d for d in api(SETUP)['devices'] if d['id'] == key]
        return device['observatory']

    observe('connect', 'ready', source='alpaca', profile_id=key)
    require(rig.writes == EXPECTED[:2] and set(equipment()['owned_interfaces']) ==
            {'telescope:0', 'camera:0'}, 'No verified guided ownership')
    rig.interrupted = True
    stale = observe('field_check', 'ready')
    health = equipment()['readiness']
    require(rig.misses and stale['mount_link'] == 'stale' and health['mount']['device_connected'] is True
            and not health['mount']['responding'] and not health['ready_for_control'],
            'Silent tracking treated as healthy')
    rig.interrupted = False
    fresh = observe('field_check', 'ready')
    require(fresh['mount_link'] == 'verified' and equipment()['readiness']['ready_for_control']
            and rig.writes == EXPECTED[:2],
            'A read-only restoration must preserve current links')
    observe('disconnect', 'disconnected')
    require(rig.writes == EXPECTED[:4] and not rig.opened and not equipment()['owned_interfaces'],
            'Lost camera release acknowledgement was not reconciled')
    for action, owned in [('session_camera_connect', ['camera:0']), ('session_disconnect', [])]:
        api(SETUP, action=action, id=key)
        job = wait(SETUP, lambda s: s['observatory_operation']['state'] == 'complete')['observatory_operation']
        require(job['action'] == action and not job['error'] and equipment()['owned_interfaces'] == owned,
                f"{action} failed with {job.get('error')}")
    require(not rig.failed and not rig.opened and rig.writes == EXPECTED, 'Production writes incomplete')
    for index, (device, value) in enumerate(EXPECTED, 1):
        require((index, device, value) in rig.readbacks, f'No matching readback for write {index}')


def isolated():
    require([n for _, n in socket.if_nameindex()] == ['lo'] and Path.cwd() == Path('/app'),
            'Run inside the disposable network namespace')
    subprocess.run(['./launch', '--check'], check=True, timeout=45)
    with Peer(('127.0.0.1', 0), Endpoint) as peer:
        peer.failed = peer.interrupted = False
        peer.opened, peer.readbacks, peer.writes, peer.misses = set(), set(), [], 0
        Thread(target=peer.serve_forever, daemon=True).start()
        with subprocess.Popen(['./launch'], stdout=sys.stderr) as server:
            try:
                exercise(peer, server)
            finally:
                peer.shutdown()
                if server.poll() is None:
                    server.terminate()
        require(server.returncode == 0, 'Launcher shutdown failed')
    print('PASS production dispatch, selective interruption, read-only restoration and release')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def qualify(archive, identity):
    with TemporaryDirectory(prefix='portable-test-') as tmp:
        with tarfile.open(archive) as tar:
            tar.extractall(tmp, filter='data')
        app = Path(tmp) / 'Asterielle'
        manifest = json.loads((app / 'portable-release.json').read_text())
        require((manifest['release'], manifest['version'], manifest['machine']) ==
                (identity['revision'][:12], identity['version'], platform.machine()), 'Wrong release')
        subprocess.run(['bwrap', '--unshare-all', '--die-with-parent', '--new-session',
            '--ro-bind', '/usr', '/usr', '--ro-bind', '/etc', '/etc', '--symlink', 'usr/lib', '/lib',
            '--symlink', 'usr/lib64', '/lib64', '--symlink', 'usr/bin', '/bin', '--dev', '/dev',
            '--proc', '/proc', '--tmpfs', '/tmp', '--tmpfs', '/dev/shm', '--ro-bind', str(app), '/app',
            '--ro-bind', str(HERE), '/test.py', '--chdir', '/app', '--clearenv', '--setenv', 'HOME', '/tmp',
            '--setenv', 'LANG', 'C.UTF-8', '--setenv', 'PATH', '/usr/bin:/bin',
            '--setenv', 'OPENBLAS_NUM_THREADS', '1', '/usr/bin/python3', '-Iu', '/test.py', 'isolated'],
            check=True, timeout=240)
    require(digest(archive) == identity['sha256'], 'Archive changed during test')


def main():
    if sys.argv[1:] == ['isolated']:
        isolated()
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['run', 'pair'])
    parser.add_argument('directory', type=Path)
    parser.add_argument('revision')
    parser.add_argument('version')
    args = parser.parse_args()
    require(re.fullmatch('[0-9a-f]{40}', args.revision) and re.fullmatch(r'v[0-9.]+-alpha\.[0-9.]+', args.version),
            'Supply the full signed commit and the exact Alpha version')
    arches = ARCHES if args.action == 'pair' else [platform.machine()]
    lines = []
    for arch in arches:
        require(arch in ARCHES, 'Unsupported qualification architecture')
        archive = args.directory / f'asterielle-{args.version}-linux-{arch}.tar.gz'
        receipt = archive.with_name(archive.name + '.dispatch.json')
        identity = dict(machine=arch, revision=args.revision, version=args.version,
                        sha256=digest(archive), check_sha256=digest(HERE), writes=EXPECTED)
        if args.action == 'run':
            require(not receipt.exists(), 'Use a fresh test directory for a new native run')
            qualify(archive, identity)
            with receipt.open('x') as output:
                json.dump(identity, output, sort_keys=True)
                output.write('\n')
        else:
            require(json.loads(receipt.read_text()) == identity, f'Stale qualification for {arch}')
        lines.append(f"{identity['sha256']}  {archive.name}")
    print('\n'.join(lines))


if __name__ == '__main__':
    main()

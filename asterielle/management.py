# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local lifecycle control for the current Asterielle profile."""
import argparse
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
import re
from pathlib import Path
from shutil import which
import socket
import struct
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep

from .storage import ROOT, absolute, default_config
from .user_service import UNIT, LEGACY_UNIT


def address(directory):
    profile = str(Path(directory).resolve()).encode()
    return f'\0asterielle-{os.getuid()}-{sha256(profile).hexdigest()}'


def peer_uid(connection):
    return struct.unpack('3i', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


def request(directory, action):
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(4)
        connection.connect(address(directory))
        if peer_uid(connection) != os.getuid():
            raise PermissionError('Unexpected local manager owner')
        connection.sendall(action.encode('ascii') + b'\n')
        with connection.makefile('rb') as reader:
            return json.loads(reader.readline(4096))


def activity(server):
    observing = getattr(server, 'immediate_observing', None)
    if observing:
        with observing.lock:
            state = observing.state
            if (observing.worker and observing.worker.is_alive() or
                    observing.residual_mount() or
                    state.get('source') in ('telescope', 'indoor') and state.get('phase') != 'disconnected'):
                return 'Finish the observation and release telescope control in Observe.'
    for attr in ('native_sync', 'imaging_sessions'):
        worker = getattr(getattr(server, attr, None), 'worker' if attr == 'native_sync' else 'thread', None)
        if worker and worker.is_alive():
            return 'Wait for the background operation to finish.'
    imaging = getattr(server, 'imaging', None)
    if imaging:
        session = imaging.snapshot().get('session') or {}
        if session.get('state') in ('running', 'pause_pending', 'paused', 'stopping', 'unknown'):
            return 'End the imaging rehearsal before stopping Asterielle.'
    telescope = getattr(server, 'telescopes', None)
    if telescope:
        with telescope.lock:
            state = telescope.snapshot()
            if (telescope._hardware_lease or state['live_reset_blocked'] or
                    any(item.get('observatory', {}).get('owned_interfaces') or
                        item.get('observatory', {}).get('state', 'disconnected') != 'disconnected'
                        for item in state['devices'] if item['source'] == 'alpaca')):
                return 'Disconnect or reconcile telescope control in Equipment before stopping.'
    return None


@contextmanager
def local_manager(server, directory, code, urls):
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(address(directory))
        listener.listen(4)
        listener.settimeout(.2)
        events = ['Asterielle started.']
        closing = False

        def serve():
            while not closing:
                try:
                    connection, _ = listener.accept()
                except TimeoutError:
                    continue
                except OSError:
                    return
                with connection:
                    try:
                        connection.settimeout(.5)
                        if peer_uid(connection) != os.getuid():
                            continue
                        with connection.makefile('rb') as reader:
                            action = reader.readline(32).strip()
                        stopping = False
                        if action == b'status':
                            reply = dict(pid=os.getpid(), urls=urls, stopping=server.management_stopping)
                        elif action == b'access-code':
                            reply = dict(code=code) if code else dict(error='Access codes are used for LAN sessions only.')
                        elif action == b'logs':
                            reply = dict(events=events[-60:])
                        elif action == b'stop':
                            with server.management_lock:
                                reason = 'A browser request is still in progress. Retry shortly.' if server.management_pending else activity(server)
                                if reason:
                                    events.append('Stop refused. ' + reason)
                                    del events[:-60]
                                    reply = dict(error=reason)
                                else:
                                    server.management_stopping = stopping = True
                                    reply = dict(stopping=True)
                        else:
                            reply = dict(error='Unknown local management action.')
                        try:
                            connection.sendall(json.dumps(reply).encode() + b'\n')
                        finally:
                            if stopping:
                                server.shutdown()
                    except (OSError, ValueError, RuntimeError):
                        continue

        worker = Thread(target=serve, name='local-management', daemon=True)
        worker.start()
        try:
            yield
        finally:
            closing = True
            worker.join(1)


def ctl(*args):
    return subprocess.run(['systemctl', '--user', *args], capture_output=True, text=True, timeout=35)


def service(selected=None):
    if not which('systemctl'):
        return None, False
    units = (selected,) if selected else (UNIT, LEGACY_UNIT)
    active = [unit for unit in units if ctl('is-active', unit).stdout.strip() in ('active', 'activating')]
    if len(active) > 1:
        raise ValueError('Two Asterielle user services are active. Resolve their ownership before using the CLI.')
    if active:
        return active[0], True
    for unit in units:
        if ctl('show', unit, '-p', 'LoadState', '--value').stdout.strip() == 'loaded':
            return unit, False
    return None, False


def profile_locked(directory):
    try:
        descriptor = os.open(directory/'backend.lock', os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return False
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False
    finally:
        os.close(descriptor)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='asterielle', description='Manage the local Asterielle observatory.')
    parser.add_argument('--config-dir', type=Path, help='Select an explicit profile')
    parser.add_argument('--unit', help='Select its systemd user service')
    parser.add_argument('command', choices=('start', 'stop', 'restart', 'status', 'access-code', 'logs', 'native-signer'))
    parser.add_argument('--key-file', type=Path, help='Register an existing authorized key for native-signer')
    parser.add_argument('--allow-legacy-1024', action='store_true', help='Use legacy compatibility for this explicitly authorized key')
    args = parser.parse_args(argv)
    try:
        directory = absolute(args.config_dir) if args.config_dir else default_config()
        if args.command == 'native-signer':
            from .native_signer import configure_reference, credential_configured, signing_credential

            if args.unit or args.allow_legacy_1024 and args.key_file is None:
                raise ValueError('Use --config-dir for native-signer and select a key explicitly for legacy compatibility.')
            if args.key_file is not None:
                configure_reference(directory, args.key_file.expanduser(), allow_legacy_1024=args.allow_legacy_1024)
                print('Native signer reference saved. Device trust still needs local verification.')
                return 0
            if not credential_configured(directory):
                print('No native signer reference is configured for this profile.')
                return 3
            try:
                signing_credential(directory, portable=True)
            except RuntimeError as error:
                raise ValueError(str(error)) from None
            print('Native signer reference passed local file checks. Device trust is unverified.')
            return 0
        if args.key_file is not None or args.allow_legacy_1024:
            raise ValueError('Signer options require the native-signer command.')
        if args.unit and not re.fullmatch(r'[A-Za-z0-9_.@-]+\.service',args.unit):
            raise ValueError('Use a valid systemd user service name.')
        unit, running = (None, False) if args.config_dir and not args.unit else service(args.unit)
        if args.unit and not unit:
            raise ValueError('The selected systemd user service is unavailable.')
        try:
            status = request(directory, 'status')
        except ConnectionRefusedError:
            status = None
        if not status and (running or profile_locked(directory)):
            if args.command == 'status':
                print('Asterielle owns this profile, but its management interface is unavailable.')
                return 1
            raise ValueError('The selected backend has no matching management endpoint. Check its configured profile and startup.')
        if running and status:
            service_pid = ctl('show', unit, '-p', 'MainPID', '--value').stdout.strip()
            if service_pid != str(status['pid']):
                raise ValueError('The active service and the selected profile belong to different processes.')
        if args.command == 'status':
            if not status:
                print('Asterielle is stopped.')
                return 3
            print('Asterielle ' + ('is stopping' if status['stopping'] else 'is running') + f' (PID {status["pid"]})')
            for url in status['urls']:
                print(url)
        elif args.command in ('access-code', 'logs'):
            reply = request(directory, args.command)
            if 'error' in reply:
                raise ValueError(reply['error'])
            if args.command == 'logs':
                print('\n'.join(reply['events']))
            else:
                print(reply['code'])
        else:
            if args.command == 'restart' and (not unit or status and not running):
                raise ValueError('Restart requires a configured user service. For standalone, use stop and launch again with your original options.')
            if args.command in ('stop', 'restart') and status:
                reply = request(directory, 'stop')
                if 'error' in reply:
                    raise ValueError(reply['error'])
                deadline = monotonic()+30
                while monotonic()<deadline:
                    if not profile_locked(directory) and (not running or ctl('is-active',unit).returncode):
                        break
                    sleep(.15)
                else:
                    raise ValueError('Asterielle is still finishing shutdown.')
            if args.command in ('start', 'restart'):
                if args.command == 'start' and (status or running):
                    raise ValueError('Asterielle is already running.')
                if unit:
                    if ctl('start', unit).returncode:
                        raise ValueError(f'{unit} failed to start. Check the user service configuration.')
                    deadline = monotonic()+35
                    while monotonic()<deadline:
                        try:
                            if request(directory,'status')['pid'] == int(ctl('show',unit,'-p','MainPID','--value').stdout or '0'):
                                break
                        except ConnectionRefusedError:
                            sleep(.2)
                    else:
                        raise ValueError('The service did not become available on the selected profile.')
                else:
                    command = [str(ROOT/'launch'), '--config-dir', str(directory)]
                    if not (ROOT/'launch').is_file():
                        command = [sys.executable, '-m', 'asterielle.server', *command[1:]]
                    os.execv(command[0],command)
    except ConnectionRefusedError:
        print('Asterielle is stopped. Start it before requesting this operation.', file=sys.stderr)
        return 1
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f'Asterielle: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

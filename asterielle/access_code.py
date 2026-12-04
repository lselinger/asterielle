# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Retrieve the browser access code locally without restarting OpenSeestar."""
import argparse
from pathlib import Path
import re
import subprocess
import sys

PATTERN = re.compile(r'^Private browser access code \(changes on restart\):\s*(\S+)\s*$', re.MULTILINE)


def latest(text):
    matches = PATTERN.findall(text)
    if not matches:
        raise ValueError('No browser access code found. Wait for startup to finish; foreground launches print it in their terminal.')
    return matches[-1]


def retrieve(unit):
    if not re.fullmatch(r'[A-Za-z0-9_.@-]+\.service', unit):
        raise ValueError('Invalid user-service name')
    result = subprocess.run(['systemctl', '--user', 'show', unit,
                             '-p', 'ActiveState', '-p', 'InvocationID', '-p', 'StandardOutput'],
                            check=True, capture_output=True, text=True, timeout=10)
    state = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
    if state.get('ActiveState') != 'active' or not re.fullmatch(r'[a-fA-F0-9]{32}', state.get('InvocationID', '')):
        raise ValueError('OpenSeestar user service is not running; no old code was returned.')
    output = state.get('StandardOutput', '')
    if output.startswith('append:'):
        # Appliance services write stdout into their configured private log.
        with Path(output[len('append:'):]).open('rb') as log:
            log.seek(0, 2)
            log.seek(max(0, log.tell() - 1024 * 1024))
            return latest(log.read().decode('utf-8', errors='replace'))
    result = subprocess.run(['journalctl', '--user', '-u', unit,
                             '_SYSTEMD_INVOCATION_ID=' + state['InvocationID'],
                             '--no-pager', '-o', 'cat'],
                            check=True, capture_output=True, text=True, timeout=10)
    return latest(result.stdout)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--unit', default='openseestar.service', help='systemd user service (default: openseestar.service)')
    args = parser.parse_args(argv)
    try:
        print(retrieve(args.unit))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError):
        print('Could not retrieve the current code. Check that the user service is running and startup has finished. '
              'Foreground launches show the code in their terminal. See docs/installation.md.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only native position evidence after Alpaca motion verification fails."""
from pathlib import Path
import json
from subprocess import DEVNULL, PIPE, SubprocessError, run

from .alpaca_connection import utc
from .native_arm_control import provider_command


def native_mount_witness(record, directory):
    """Run the existing local signed worker and return only scoped evidence."""
    if record.get('model_key') != 's30-pro':
        return {'outcome': 'unsupported_telescope'}
    try:
        command = provider_command('mount-readback', record['ip'], directory=directory)
    except (OSError, RuntimeError, ValueError):
        return {'outcome': 'signer_unavailable'}
    try:
        completed = run(command, cwd=Path(__file__).resolve().parent.parent, stdin=DEVNULL,
                        stdout=PIPE, stderr=DEVNULL, text=True, timeout=8, check=True)
        rows = [json.loads(line) for line in completed.stdout.splitlines()]
        responses = [row['result'] for row in rows if isinstance(row, dict) and row.get('type') == 'result']
        reading, = responses
        return _mount_evidence(reading)
    except (KeyError, OSError, SubprocessError, ValueError):
        return {'outcome': 'native_readback_unavailable'}


def _mount_evidence(reading):
    if (type(reading) is not dict or reading.get('outcome') != 'OBSERVED'
            or reading.get('qualified_firmware') is not True or reading.get('socket_closed') is not True
            or type(reading.get('arm_requests')) is not int or reading['arm_requests'] != 0
            or reading.get('tracking_faults')):
        return {'outcome': 'native_readback_unavailable'}
    state = reading.get('native_state')
    if type(state) is not dict or any(type(state.get(key)) is not bool for key in ('close', 'tracking', 'equ_mode')):
        return {'outcome': 'native_readback_unavailable'}
    result = dict(outcome='read', source='native_authenticated_status', observed_at=utc(),
                  folded=state['close'],
                  tracking=state['tracking'], equatorial=state['equ_mode'],
                  stationary_reported=reading.get('mount_stationary') is True)
    position = reading.get('mount_position')
    if (not state['close'] and type(position) is list and len(position) == 2
            and all(type(value) in (int, float) for value in position)
            and -90 <= position[0] <= 90 and 0 <= position[1] <= 360):
        result.update(altitude=position[0], azimuth=position[1])
    return result

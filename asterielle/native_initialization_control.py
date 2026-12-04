# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Private helper lifecycle inside Motion's existing lock, guard and ownership."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
from threading import Timer

from .alpaca import AlpacaError
from .native_arm_control import provider_command


def helper(motion,record,task,*,cancel=False,publish=lambda **v:None):
    """Called only by the already-authorized Motion operation; never opens a socket."""
    factory=motion.native_process_factory or subprocess.Popen
    command=(motion.native_command_factory or
             (lambda op,host:provider_command(op,host,directory=motion.service.directory)))
    process=None;timer=None;result=None;expired=False
    def expire():
        nonlocal expired
        expired=True
        if process is not None:
            try:process.terminate()
            except OSError:pass
    try:
        if not cancel and motion.native_cancel_requested.is_set():
            return dict(outcome='BLOCKED',error='operator_cancelled_before_helper',start_requests=0,
                        settings_requests=0,cancel_requests=0,preview_stop_requests=0,source='native_initialization_rpc')
        operation='initialize-eq' if motion.state.get('equatorial') is True else 'initialize'
        if cancel:operation+='-cancel'
        process=factory(command(operation,record['ip']),
            cwd=Path(__file__).parent.parent,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,text=True)
        if not cancel:motion.native_process=process
        timer=Timer(35 if cancel else 225,expire);timer.daemon=True;timer.start()
        process.stdin.write(json.dumps({'initialization':task})+'\n');process.stdin.flush()
        messages=0
        while True:
            if motion.stopped or motion.service._stopped:
                process.terminate();raise AlpacaError('native_initialization_shutdown_unverified')
            with motion.service.lock:
                if not cancel and motion.native_cancel_requested.is_set() and not motion.native_cancel_delivered:
                    process.stdin.write('{"cancel":true}\n');process.stdin.flush();motion.native_cancel_delivered=True
            line=process.stdout.readline(65537)
            if not line:break
            messages+=1
            if len(line)>65536 or messages>256:raise AlpacaError('native_initialization_helper_limit')
            data=json.loads(line)
            if type(data) is not dict:raise AlpacaError('native_initialization_helper_shape')
            if data.get('type')=='progress' and result is None and type(data.get('value')) is dict:
                value=data['value']
                if set(value)!={'phase','goto_acknowledged','goto_complete_reported','solve_activity_observed'}:
                    raise AlpacaError('native_initialization_progress_shape')
                phases=('preparing_native_settings','starting_native_goto','firmware_goto','solving',
                        'stopping_internal_preview','firmware_target_ready','cancelling_native_view')
                if value['phase'] not in phases or any(type(value[k]) is not bool for k in value if k!='phase'):
                    raise AlpacaError('native_initialization_progress_invalid')
                publish(native_progress=deepcopy(value))
            elif data.get('type')=='result' and result is None and type(data.get('result')) is dict:
                result=data['result']
            else:raise AlpacaError('native_initialization_duplicate_or_invalid_result')
        if expired or process.wait(timeout=5)!=0 or result is None:raise AlpacaError('native_initialization_helper_unverified')
        if result.get('source') not in ('native_initialization_rpc','synthetic_fixture'):
            raise AlpacaError('native_initialization_source_unverified')
        return result
    finally:
        if timer:timer.cancel()
        if not cancel:motion.native_process=None
        if process is not None:
            for stream in (process.stdin,process.stdout):
                if stream:
                    try:stream.close()
                    except (OSError,ValueError):pass
            try:process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:process.wait(timeout=2)
                except subprocess.TimeoutExpired:raise AlpacaError('native_helper_still_active')

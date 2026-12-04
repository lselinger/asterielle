# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Coordinate EQ preparation with the existing observing lease and motion record."""

import json
from pathlib import Path
from select import select
from subprocess import DEVNULL, PIPE, Popen, TimeoutExpired
from time import monotonic

from .native_arm_control import provider_command
from .native_eq import ACTIONS


def native_eq_action(service, record, operation, stop):
    if operation not in ACTIONS:
        raise ValueError('Unsupported EQ operation')
    key=record['id']
    motion=service._motion
    command=provider_command('eq-'+operation,record['ip'],directory=service.directory)
    with service.lock:
        if not service._live.owns(record) or motion.marker.exists() or motion.marker.is_symlink():
            raise PermissionError('EQ needs the current mount owner with no unresolved motion.')
        service._acquire_preview_lease(key,0)
    marked=False
    dispatched=False
    report=None
    try:
        service._native_arm._admission(record,purpose='EQ setup')
        with service.lock:
            if not service._live.owns(record):
                raise PermissionError('The mount connection changed during the EQ check.')
            if operation!='read':
                motion._mark(key,'eq-'+operation)
                marked=True
                motion.state.update(phase='preparing',profile_id=key,command='eq-'+operation,kind='eq',error=None)
        with Popen(command,cwd=Path(__file__).resolve().parent.parent,
                   stdin=PIPE,stdout=PIPE,stderr=DEVNULL,bufsize=0) as worker:
            dispatched=True
            try:
                report=receive_eq_report(worker,stop)
                if worker.wait(timeout=5)!=0:
                    raise RuntimeError('The native EQ worker exited without a verified result.')
            finally:
                if worker.poll() is None:
                    worker.terminate()
                    try:
                        worker.wait(timeout=2)
                    except TimeoutExpired:
                        worker.kill()
        service._native_arm.audit('eq',dict(operation=operation,profile_id=key,result=report))
        if report['outcome'] in ('verified','failed','cancelled'):
            # Also check the independent driver and cameras after the signed result.
            service._native_arm._admission(record,purpose='EQ verification')
        if marked and report['outcome'] in ('verified','failed','cancelled','blocked'):
            if report['outcome']=='blocked' and report.get('requests')!=0:
                raise RuntimeError('EQ dispatch could not be reconciled.')
            with service.lock:
                motion._clear()
                marked=False
                motion.state.update(phase='complete',logical_complete=report['outcome']=='verified',
                                    error=report.get('error'))
        return report
    finally:
        with service.lock:
            if marked and not dispatched:
                motion._clear()
                marked=False
                motion.state.update(phase='preflight_failed')
            if marked:
                motion.state.update(phase='uncertain',error='eq_final_state_unverified')
            service._end_hardware()


def receive_eq_report(worker, stop):
    end=monotonic()+365
    pending=bytearray()
    cancelled=False
    while monotonic()<end:
        if stop.is_set() and not cancelled:
            try:
                worker.stdin.write(b'{"cancel":true}\n')
            except BrokenPipeError:
                pass
            cancelled=True
        if not select([worker.stdout],[],[],.25)[0]:
            continue
        chunk=worker.stdout.read(4096)
        if not chunk:
            break
        pending.extend(chunk)
        if len(pending)>512*1024:
            raise RuntimeError('Native EQ report exceeded the bounded receipt size.')
        while b'\n' in pending:
            line,_,rest=pending.partition(b'\n')
            pending=bytearray(rest)
            message=json.loads(line)
            if message.get('type')=='result':
                report=message['result']
                if report.get('outcome') not in ('observed','verified','failed','cancelled','blocked','uncertain'):
                    raise RuntimeError('The native EQ operation returned an unverified receipt.')
                return report
    raise RuntimeError('No verified EQ completion was received. Check telescope state before moving it.')

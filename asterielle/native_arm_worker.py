# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Private backend helper for an explicitly configured local signing credential.

No automatic invocation, key-material argument, generic command relay or key export.
Uses the provider's existing account; stdout contains bounded state/progress only.
"""
import argparse
import json
import os
from pathlib import Path
from queue import Queue, Empty, Full
import socket
import select
import sys
from threading import Event, Thread
import time

from .native_arm import (NativeArmOperation, AUTHORIZATION, OBSERVATION_AUTHORIZATION)
from .native_transport import NativeTarget
from .rsa_signer import RSASigner
from .native_event_evidence import NativeEventEvidence
from .native_eq import OPERATIONS as EQ_OPERATIONS


def emit(value):
    print(json.dumps(value,allow_nan=False),flush=True)


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False)
    operations=('inspect','arm-recovery-read','mount-readback','focus-read','focus-minus','focus-plus','open','open-altaz','altaz','close-altaz','recover-close','filter-read','filter-ircut','filter-lp','filter-eq-ircut','filter-eq-lp','initialize','initialize-cancel','initialize-eq','initialize-eq-cancel','autofocus','autofocus-check','autofocus-stop','scenery-probe','scenery-readback','scenery-idle-check','scenery-live','scenery-steering-probe','timed-steering','stargazing-check','sky-stage',*EQ_OPERATIONS)
    parser.add_argument('--operation',choices=operations)
    parser.add_argument('--host')
    parser.add_argument('--camera',type=int,choices=(0,1))
    parser.add_argument('--steering-origin',type=float,nargs=2)
    parser.add_argument('--key-path',type=Path)
    parser.add_argument('--allow-legacy-1024',action='store_true')
    parser.add_argument('--approved',action='store_true')
    args=parser.parse_args()
    if not args.approved:
        emit(dict(type='preview',network_attempted=False));return
    if args.operation not in operations or not args.host or args.key_path is None or not args.key_path.is_absolute():
        parser.error('An explicit operation, numeric host and configured absolute key path are required')
    if args.camera is not None and args.operation not in ('scenery-live','scenery-steering-probe'):
        parser.error('Camera selection is reserved for live Scenery')
    if args.steering_origin is not None:
        alt, az = args.steering_origin
        if args.operation != 'scenery-live' or not (-90 <= alt <= 90 and 0 <= az <= 360):
            parser.error('A valid reference position is required for live steering')
    target=NativeTarget(args.host,4700)
    stopped=Event();native_cancel=Event();answers=Queue()
    scenery_jogs=Queue(maxsize=1);scenery_jog_stop=Event();scenery_focus=Event();scenery_control_ready=Event()
    steering = slot = None
    if args.operation=='scenery-steering-probe':
        from .native_steering import NativeScenerySteeringProbe, SteeringIntent
        steering = SteeringIntent()
    elif args.operation=='timed-steering':
        from .native_joystick import JoystickInput
        steering = JoystickInput()
    elif args.operation=='scenery-live':
        from .native_steering import NativeLiveSteering, SteeringSlot
        slot = SteeringSlot()
    def end_inputs():
        if steering is not None:
            steering.stop('pipe_lost')
            native_cancel.set()
        elif args.operation in ('scenery-live','stargazing-check','sky-stage',*EQ_OPERATIONS):
            intent=slot.current() if slot else None
            if intent:intent.stop('pipe_lost')
            scenery_jog_stop.set()
            native_cancel.set();scenery_control_ready.set()
        elif args.operation not in ('scenery-idle-check','scenery-readback','mount-readback'):
            stopped.set()
    def inputs():
        pending=bytearray();fd=sys.stdin.fileno()
        while not stopped.is_set():
            # Never hold BufferedReader's lock across interpreter shutdown.
            # The parent intentionally keeps stdin open until it receives result.
            if not select.select([fd],[],[],.2)[0]:continue
            chunk=os.read(fd,1025)
            if not chunk:
                end_inputs();return
            pending.extend(chunk)
            if len(pending)>1024:
                end_inputs();return
            while b'\n' in pending:
                line,_,rest=pending.partition(b'\n');pending=bytearray(rest)
                try:
                    value=json.loads(line)
                    if steering is not None:
                        if type(value) is dict and set(value)=={'steer'}:
                            steering.set(value['steer'])
                        elif type(value) is dict and set(value)=={'steering_stop'} and value['steering_stop'] in ('release','emergency'):
                            steering.stop(value['steering_stop'])
                        else:
                            raise ValueError('Unrecognized steering probe input')
                        continue
                    if slot is not None and value=={'steering_arm':True}:
                        slot.arm();scenery_control_ready.set();continue
                    if slot is not None and type(value) is dict and set(value) in ({'steer'},{'steering_stop'}):
                        intent=slot.current()
                        if intent and 'steer' in value:
                            intent.set(value['steer'])
                        elif intent and value.get('steering_stop') in ('release','emergency','viewer_lost','video_lost'):
                            intent.stop(value['steering_stop'])
                        continue
                    if value=={'cancel':True}:
                        if args.operation=='scenery-live':
                            intent=slot.current() if slot else None
                            if intent:intent.stop('controller_cancelled')
                            scenery_jog_stop.set();scenery_control_ready.set()
                        if args.operation in ('initialize','initialize-cancel','initialize-eq','initialize-eq-cancel','autofocus','autofocus-check','autofocus-stop','scenery-probe','scenery-readback','scenery-idle-check','scenery-live','scenery-steering-probe','timed-steering','stargazing-check','sky-stage',*EQ_OPERATIONS):native_cancel.set();continue
                        stopped.set();return
                    if args.operation=='scenery-live' and value=={'stop_jog':True}:
                        scenery_jog_stop.set()
                    elif args.operation=='scenery-live' and args.camera==0 and value=={'focus':True}:
                        scenery_focus.set();scenery_control_ready.set()
                    elif (args.operation=='scenery-live' and type(value) is dict and set(value)=={'jog','step'}
                            and value['jog'] in ('left','right','up','down') and value['step'] in ('medium','wide')):
                        scenery_jog_stop.clear()
                        scenery_jogs.put_nowait((value['jog'],value['step']));scenery_control_ready.set()
                    elif (args.operation in ('initialize','initialize-cancel','initialize-eq','initialize-eq-cancel','sky-stage') and type(value) is dict
                            and set(value)=={'initialization'} and type(value['initialization']) is dict):
                        answers.put(value['initialization'])
                    elif type(value) is dict and set(value)=={'confirmation'} and type(value['confirmation']) is str:
                        answers.put(value['confirmation'])
                    else:
                        raise ValueError('Unrecognized operator request')
                except (ValueError,TypeError,Full):
                    end_inputs();return
    reader=Thread(target=inputs,daemon=True);reader.start()
    def confirmation(question,seconds,stop):
        emit(dict(type='physical_confirmation'))
        end=time.monotonic()+seconds
        while not stop.is_set() and time.monotonic()<end:
            try:return answers.get(timeout=min(.2,max(.001,end-time.monotonic())))
            except Empty:pass
        return None
    signer=None
    evidence=NativeEventEvidence()
    try:
        from .onboarding import crypto_readiness
        if not crypto_readiness()['ready']:raise RuntimeError('Project-local crypto unavailable')
        signer=RSASigner.from_pem_path(args.key_path,allow_legacy_1024=args.allow_legacy_1024)
        operation_type=NativeArmOperation
        if args.operation in ('initialize','initialize-cancel','initialize-eq','initialize-eq-cancel'):
            from .native_initialization import NativeInitializationOperation
            operation_type=NativeInitializationOperation
        if args.operation in ('focus-minus','focus-plus'):
            from .native_focus import NativeFocusOperation
            operation_type=NativeFocusOperation
        if args.operation in ('autofocus','autofocus-check','autofocus-stop'):
            from .native_autofocus import NativeAutofocusOperation
            operation_type=NativeAutofocusOperation
        if args.operation=='stargazing-check':
            from .native_stargazing import NativeStargazingCheck
            operation_type=NativeStargazingCheck
        if args.operation in EQ_OPERATIONS:
            from .native_eq import NativeEquatorial
            operation_type=NativeEquatorial
        if args.operation=='sky-stage':
            from .native_sky_session import NativeSkySession
            operation_type=NativeSkySession
        if args.operation=='scenery-readback':
            from .native_scenery import NativeSceneryReadback
            operation_type=NativeSceneryReadback
        if args.operation in ('scenery-probe','scenery-live','scenery-idle-check'):
            from .native_scenery import NativeSceneryLive,NativeSceneryProbe
            operation_type=NativeSceneryLive if args.operation=='scenery-live' else NativeSceneryProbe
        if args.operation.startswith('filter-'):
            from .native_filter import NativeFilterOperation
            operation_type=NativeFilterOperation
        if args.operation in ('altaz','close-altaz','recover-close'):
            from .native_altaz import NativeAltAzDiagnostic,NativeAltAzCloseDiagnostic,NativeControlRecovery
            operation_type={'altaz':NativeAltAzDiagnostic,'close-altaz':NativeAltAzCloseDiagnostic,
                            'recover-close':NativeControlRecovery}[args.operation]
        if args.operation=='timed-steering':
            from .native_joystick import NativeJoystick
            operation_type=NativeJoystick
        elif steering is not None:operation_type=NativeScenerySteeringProbe
        if slot is not None:operation_type=NativeLiveSteering
        options=dict(cancel_requested=native_cancel,progress=lambda value:emit(dict(type='progress',value=value))) if args.operation in ('initialize','initialize-cancel','initialize-eq','initialize-eq-cancel','autofocus','autofocus-check','autofocus-stop','scenery-probe','scenery-readback','scenery-idle-check','scenery-live','scenery-steering-probe','timed-steering','stargazing-check','sky-stage',*EQ_OPERATIONS) else {}
        if args.operation=='scenery-live':
            options.update(jog_requests=scenery_jogs,jog_stop=scenery_jog_stop,focus_request=scenery_focus,control_ready=scenery_control_ready)
        if steering is not None:options.update(steering=steering)
        if slot is not None:options.update(slot=slot,steering_origin=args.steering_origin)
        operation=operation_type(target,signer,socket_factory=socket.socket,stop=stopped,
            prompt=confirmation,announce=lambda text:emit(dict(type='dispatch_prepared')),
            event_recorder=evidence,
            expected_equ_mode=args.operation in ('initialize-eq','initialize-eq-cancel') or args.operation not in ('open-altaz','close-altaz','recover-close','initialize','initialize-cancel','initialize-eq','initialize-eq-cancel','autofocus','autofocus-check','autofocus-stop','scenery-probe','scenery-readback','scenery-idle-check','scenery-live','scenery-steering-probe','timed-steering','stargazing-check'),**options)
        if args.operation in ('initialize','initialize-cancel','initialize-eq','initialize-eq-cancel'):
            task=answers.get(timeout=5)
            result=(operation.run_initialization(task,approved=True) if args.operation in ('initialize','initialize-eq')
                    else operation.run_cancel(task,approved=True))
        elif args.operation=='scenery-idle-check':
            result=operation.check_idle()
        elif args.operation=='scenery-readback':
            result=operation.run_readback()
        elif args.operation=='stargazing-check':
            result=operation.run_check(approved=True)
        elif args.operation in EQ_OPERATIONS:
            result=operation.run_eq(args.operation.removeprefix('eq-'))
        elif args.operation=='sky-stage':
            from .native_sky_session import sky_task
            try:
                task = sky_task(answers.get(timeout=5))
            except (Empty, ValueError):
                # No telescope connection is opened until the exact stage arrives.
                result = dict(outcome='BLOCKED', starts=0, error='sky_task_unavailable')
            else:
                result = operation.run_stage(task)
        elif args.operation=='timed-steering':
            result=operation.run_joystick()
        elif steering is not None:
            result=operation.run_probe(approved=True,live=True,camera=1 if args.camera is None else args.camera)
        elif args.operation in ('scenery-probe','scenery-live'):
            result=operation.run_probe(approved=True,live=args.operation=='scenery-live',
                                       camera=1 if args.camera is None else args.camera)
        elif args.operation in ('autofocus','autofocus-check','autofocus-stop'):
            result=operation.run_autofocus(approved=True,check_only=args.operation=='autofocus-check',stop_preview_only=args.operation=='autofocus-stop',prepare_preview=False)
        elif args.operation in ('focus-minus','focus-plus'):
            result=operation.run_focus(args.operation,approved=True)
        elif args.operation.startswith('filter-'):
            result=operation.run_filter(args.operation,approved=True)
        elif args.operation=='arm-recovery-read':
            from .native_arm import read_stationary_arm_recovery
            def read_pose():
                observer=NativeArmOperation(target,signer,socket_factory=socket.socket,stop=stopped,event_recorder=evidence)
                return observer.observe(authorization=OBSERVATION_AUTHORIZATION,arm_recovery=True,arm_position=True)
            result=read_stationary_arm_recovery(read_pose,None,stopped.wait)
        elif args.operation == 'mount-readback':
            result = operation.observe(authorization=OBSERVATION_AUTHORIZATION, arm_recovery=True, arm_position=True)
        elif args.operation in ('inspect','focus-read'):
            result=operation.observe(authorization=OBSERVATION_AUTHORIZATION,**({'include_focus':True,'include_autofocus':True} if args.operation=='focus-read' else {}))
        elif args.operation in ('altaz','close-altaz','recover-close'):
            result=operation.run(authorization=operation.authorization,operator_upright_clear=True,
                                 no_other_controller=True,alpaca_idle_verified=True)
        else:
            result=operation.run(authorization=AUTHORIZATION,operator_stowed_clear=True,
                                  no_other_controller=True,alpaca_idle_verified=True)
        if args.operation in ('open','open-altaz','close-altaz','recover-close') and not stopped.is_set():
            from .native_arm import recover_missing_arm_receipt, read_stationary_arm_recovery
            def read_pose():
                observer=NativeArmOperation(target,signer,socket_factory=socket.socket,stop=stopped,event_recorder=evidence)
                return observer.observe(authorization=OBSERVATION_AUTHORIZATION,arm_recovery=True,arm_position=args.operation=='open-altaz')
            expected=dict(close=args.operation in ('close-altaz','recover-close'),tracking=False,equ_mode=args.operation=='open')
            # The firmware can close the command socket while an accepted stow is
            # still moving. Verify its final pose without repeating the command.
            intervals = (.45, .45, 2, 2, 2, 2, 2, 2) if expected['close'] else (.45, .45)
            expected_recovery = None if args.operation == 'open-altaz' else expected
            result = recover_missing_arm_receipt(
                result, lambda:read_stationary_arm_recovery(
                    read_pose, expected_recovery, stopped.wait, intervals=intervals,
                    retry_transport=expected['close']))
    except BaseException as error:
        result=dict(outcome='BLOCKED',arm_requests=0,error=getattr(error,'reason',type(error).__name__))
    finally:
        stopped.set();reader.join(.5)
        if signer is not None:signer.close()
    result['private_event_evidence']=evidence.receipt()
    emit(dict(type='result',result=result))


if __name__=='__main__':main()

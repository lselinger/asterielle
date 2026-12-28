# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded server adapter for the same SMART modules used by Night Choreographer."""
import os
import json
import re
import subprocess

from .storage import ROOT
from .observing_time import zone_names

MODULES = (
    ('browser-id', ('newBrowserId',)),
    ('acquisition-budget', ('acquisitionCadence', 'acquisitionCapacity', 'acquisitionWall')),
    ('planner-model', ('continuousIntervals', 'intersectIntervals', 'scheduleIntervals', 'scheduleStart')),
    ('smart-intervals', ('MIN_BLOCK', 'solveIntervals')),
    ('night-programme', ('optimizeProgramme',)),
)
INPUT_LIMIT = 2 * 1024 * 1024


def modules():
    parts = ['const observingZoneNames=new Set('+json.dumps(zone_names())+');',
             'const hasSiteZone=zone=>observingZoneNames.has(zone);']
    for name, exports in MODULES:
        script = (ROOT/'web'/(name+'.js')).read_text()
        script = re.sub(r'^import .+;\s*$', '', script, flags=re.MULTILINE)
        script = re.sub(r'^export (?=(?:async )?function |const )', '', script, flags=re.MULTILINE)
        names = ','.join(exports)
        parts.append('const {'+names+'}=(()=>{\n'+script+'\nreturn {'+names+'};})();')
    return '\n'.join(parts)


def runtime():
    path = ROOT / 'runtime/bin/asterielle-smart'
    return path if path.is_file() and os.access(path, os.X_OK) else None


def evaluate(script):
    worker = runtime()
    if worker is None:
        raise RuntimeError('The portable SMART worker is unavailable. Review a fixed programme.')
    try:
        result = subprocess.run([worker], input=script.encode(), capture_output=True, timeout=20,
                                check=False, cwd=ROOT, env={'LC_ALL':'C', 'TZ':'UTC'})
    except subprocess.TimeoutExpired as failure:
        raise RuntimeError('SMART reassessment reached its time limit.') from failure
    if result.returncode != 0 or len(result.stdout) > INPUT_LIMIT:
        raise RuntimeError('Server SMART reassessment is unavailable. Review the programme in Night Choreographer.')
    return json.loads(result.stdout)


def probe():
    # Exercise the real linked worker and shared modules before launching a portable bundle.
    result = evaluate(modules() + "\nJSON.stringify([typeof optimizeProgramme, typeof require, typeof fetch])")
    if result != ['function', 'undefined', 'undefined']:
        raise ValueError('The bundled SMART worker failed its startup check.')


def allocate(assessment, selected, estimates, prepared=None, default_filter=None):
    payload = json.dumps([assessment, selected, estimates, prepared, default_filter], allow_nan=False)
    if len(payload.encode()) > INPUT_LIMIT:
        raise ValueError('The SMART reassessment exceeds the input limit.')
    # The only JavaScript source is our shipped modules. Programme data is a JSON string.
    return evaluate(modules() + '\nJSON.stringify(optimizeProgramme(...JSON.parse(' + json.dumps(payload) + ')))')

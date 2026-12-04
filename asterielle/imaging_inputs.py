# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Immutable local FITS imports, using the existing anchored session owner."""
from copy import deepcopy
import hashlib
import json
import re
from uuid import uuid4
from . import scientific as science

ID=re.compile('[0-9a-f]{32}\\Z')


def record_hash(value):
    return hashlib.sha256(json.dumps({k:v for k,v in value.items() if k!='record_sha256'},sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


class Inputs:
    def __init__(self,owner):self.owner=owner;self.items={};self.errors=0

    def recover(self):
        for name in sorted(__import__('os').listdir(self.owner.fd)):
            if not name.endswith('.input.json') or not ID.fullmatch(name[:-11]):continue
            try:
                from .device_registry import _unique
                value=json.loads(self.owner._read(name,16384),object_pairs_hook=_unique)
                if (type(value) is not dict or value.get('id')!=name[:-11] or value.get('role') not in science.ROLES
                        or not re.fullmatch('[0-9a-f]{64}',value['sha256']) or type(value.get('metadata')) is not dict):raise ValueError()
                if (not re.fullmatch('[0-9a-f]{64}',value['pixel_sha256']) or type(value.get('cfa')) is not dict
                        or value['cfa'].get('state') not in ('unknown','mono','verified')
                        or any(type(value.get(k)) is not int or not 16<=value[k]<=8192 for k in ('width','height'))
                        or type(value.get('bytes')) is not int or not 2880<=value['bytes']<=science.MAX_INPUT_BYTES):raise ValueError()
                json.dumps(value,allow_nan=False);self.items[value['id']]=value
                if value.get('record_sha256')!=record_hash(value):
                    self.items.pop(value['id']);raise ValueError('Imported metadata integrity failed')
            except (ValueError,KeyError,TypeError,OSError,RecursionError):self.errors+=1
        if len(self.items)>128:raise RuntimeError('Local FITS input limit exceeded')

    def snapshot(self):return dict(schema_version=1,inputs=deepcopy(list(self.items.values())),recovery_errors=self.errors)

    def add(self,role,data):
        sensor=science.read_sensor(data,role=role)
        with self.owner.condition:
            for prior in self.items.values():
                if prior['role']==role and prior['sha256']==sensor.sha256:return deepcopy(prior)
            if len(self.items)>=128:raise RuntimeError('128 immutable imported inputs already saved')
            key=uuid4().hex
            item=dict(schema_version=1,id=key,role=role,sha256=sensor.sha256,pixel_sha256=sensor.pixel_sha256,
                      bytes=len(data),width=sensor.pixels.shape[1],height=sensor.pixels.shape[0],metadata=sensor.metadata,cfa=sensor.cfa)
            item['record_sha256']=record_hash(item)
            self.owner._write(key+'.input.fits',data)
            self.owner._write(key+'.input.json',json.dumps(item,allow_nan=False,separators=(',',':')).encode())
            self.items[key]=item;return deepcopy(item)

    def bytes(self,key,role=None):
        if type(key) is not str or not ID.fullmatch(key):raise ValueError('Invalid imported FITS identity')
        item=self.items[key]
        if role is not None and item['role']!=role:raise ValueError('Imported FITS has a different calibration role')
        data=self.owner._read(key+'.input.fits',science.MAX_INPUT_BYTES)
        if hashlib.sha256(data).hexdigest()!=item['sha256']:raise ValueError('Imported FITS integrity failed')
        return data

    def master(self,key,role):return science.read_sensor(self.bytes(key,role),role=role)

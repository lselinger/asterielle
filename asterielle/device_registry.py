# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline inventory, explicit candidate selection and credential-free persistence.

No discovery, pairing, connection or production adapter integration.
"""
from dataclasses import asdict, dataclass, replace
from enum import Enum
import json
import os
from pathlib import Path
import tempfile
from .protocol_profiles import ProfileID, candidate

MAX_STORE_BYTES = 262144
MAX_DEVICES = 128


class Provenance(str, Enum):
    UNKNOWN = 'unknown'
    OPERATOR = 'operator_reported'
    SOURCE = 'source_research'
    SYNTHETIC = 'synthetic'
    DEVICE = 'device_observed'


class Capability(str, Enum):
    UNKNOWN = 'unknown'
    UNSUPPORTED = 'unsupported'
    AVAILABLE = 'available'


class Onboarding(str, Enum):
    DISCOVERED = 'discovered'
    PAIRING_REQUIRED = 'pairing_required'
    COMPATIBLE = 'compatible_candidate'
    UNSUPPORTED = 'unsupported'
    READY = 'ready_offline_fixture'


def _text(value, limit=100, optional=False):
    return ((optional and value is None) or
            (type(value) is str and 0 < len(value) <= limit and value.isprintable()))


@dataclass(frozen=True)
class Device:
    id: str
    model: str
    model_provenance: Provenance
    firmware_display: str | None = None
    display_provenance: Provenance = Provenance.UNKNOWN
    firmware_integer: int | None = None
    integer_provenance: Provenance = Provenance.UNKNOWN
    status_capability: Capability = Capability.UNKNOWN
    camera_capability: Capability = Capability.UNKNOWN
    profile: ProfileID = ProfileID.UNKNOWN
    selection_evidence: str | None = None

    def __post_init__(self):
        if (not _text(self.id) or not self.id.startswith(('fixture:', 'device:'))
                or len(self.id.split(':',1)[1]) == 0
                or not all(c.isascii() and (c.isalnum() or c in ':_-') for c in self.id)
                or not _text(self.model) or type(self.profile) is not ProfileID
                or any(type(p) is not Provenance for p in
                       (self.model_provenance,self.display_provenance,self.integer_provenance))
                or type(self.status_capability) is not Capability
                or type(self.camera_capability) is not Capability
                or not _text(self.firmware_display,40,optional=True)
                or (self.firmware_integer is not None and
                    (type(self.firmware_integer) is not int or not 1 <= self.firmware_integer <= 2**31-1))
                or not _text(self.selection_evidence,200,optional=True)):
            raise ValueError('Invalid inventory record')
        for value, provenance in ((self.firmware_display,self.display_provenance),
                                  (self.firmware_integer,self.integer_provenance)):
            if (value is None) != (provenance is Provenance.UNKNOWN):
                raise ValueError('Firmware value and provenance must agree')
        if self.profile is not ProfileID.UNKNOWN and self.selection_evidence is None:
            raise ValueError('Candidate selection requires evidence reference')

    @property
    def state(self):
        if self.profile is ProfileID.UNKNOWN:
            return Onboarding.DISCOVERED if self.selection_evidence is None else Onboarding.UNSUPPORTED
        profile = candidate(self.profile)
        if profile.authentication:
            return Onboarding.PAIRING_REQUIRED
        if not profile.constructible or self.status_capability is Capability.UNSUPPORTED:
            return Onboarding.UNSUPPORTED
        if self.status_capability is not Capability.AVAILABLE:
            return Onboarding.DISCOVERED
        if (self.id.startswith('fixture:') and self.model_provenance is Provenance.SYNTHETIC
                and self.display_provenance in (Provenance.UNKNOWN,Provenance.SYNTHETIC)
                and self.integer_provenance in (Provenance.UNKNOWN,Provenance.SYNTHETIC)):
            return Onboarding.READY
        return Onboarding.COMPATIBLE


def _unique(pairs):
    result = {}
    for key,value in pairs:
        if key in result:
            raise ValueError('Duplicate configuration key')
        result[key] = value
    return result


class Registry:
    def __init__(self):
        self._devices = {}
        self._selected = None

    @property
    def devices(self):
        return tuple(self._devices.values())

    @property
    def selected(self):
        return self._devices.get(self._selected)

    def add(self, device):
        if type(device) is not Device or device.id in self._devices or len(self._devices) >= MAX_DEVICES:
            raise ValueError('Invalid, duplicate or excessive devices')
        self._devices[device.id] = device

    def choose(self, device_id):
        if device_id not in self._devices:
            raise ValueError('Unknown device')
        self._selected = device_id

    def choose_profile(self, device_id, profile, evidence):
        if device_id not in self._devices or type(profile) is not ProfileID or not _text(evidence,200):
            raise ValueError('Explicit device, profile and evidence required')
        self._devices[device_id] = replace(self._devices[device_id], profile=profile, selection_evidence=evidence)

    def dumps(self):
        data = {'schema_version': 1, 'selected': self._selected,
                'devices': [asdict(device) for device in self.devices]}
        text = json.dumps(data, sort_keys=True, separators=(',', ':'), allow_nan=False)
        if len(text.encode('utf-8')) > MAX_STORE_BYTES:
            raise ValueError('Inventory too large')
        return text

    @classmethod
    def loads(cls, text):
        if type(text) is not str or len(text.encode('utf-8')) > MAX_STORE_BYTES:
            raise ValueError('Invalid inventory size')
        try:
            data = json.loads(text,object_pairs_hook=_unique)
            if (type(data) is not dict or set(data) != {'schema_version','selected','devices'}
                    or type(data['schema_version']) is not int or data['schema_version'] != 1
                    or type(data['devices']) is not list or len(data['devices']) > MAX_DEVICES
                    or (data['selected'] is not None and type(data['selected']) is not str)):
                raise ValueError('Unknown inventory schema')
            registry = cls()
            fields = set(Device.__dataclass_fields__)
            for raw in data['devices']:
                if type(raw) is not dict or set(raw) != fields:
                    raise ValueError('Unknown inventory fields')
                values = dict(raw)
                for key in ('model_provenance','display_provenance','integer_provenance'):
                    values[key] = Provenance(values[key])
                for key in ('status_capability','camera_capability'):
                    values[key] = Capability(values[key])
                values['profile'] = ProfileID(values['profile'])
                registry.add(Device(**values))
            if data['selected'] is not None:
                registry.choose(data['selected'])
            return registry
        except (ValueError,TypeError,KeyError,RecursionError):
            raise ValueError('Invalid inventory; existing settings were not changed') from None

    def save(self, path):
        """Explicit caller path only, atomic replace; no default home/config access."""
        text = self.dumps()
        path = Path(path)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,
                                             prefix='.inventory-',delete=False) as stream:
                temporary = Path(stream.name)  # mkstemp mode 0600, no secrets stored.
                stream.write(text); stream.flush(); os.fsync(stream.fileno())
            os.replace(temporary,path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    @classmethod
    def load(cls, path):
        with Path(path).open('rb') as stream:
            data = stream.read(MAX_STORE_BYTES + 1)
        if len(data) > MAX_STORE_BYTES:
            raise ValueError('Inventory too large')
        try:
            return cls.loads(data.decode('utf-8'))
        except UnicodeError:
            raise ValueError('Invalid inventory encoding') from None

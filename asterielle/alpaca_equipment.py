# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Advertised interface owners sharing the validated Connected lifecycle."""
from copy import deepcopy
import re

from .alpaca_connection import LiveDashboard, ConnectionTransport

KINDS = ('camera', 'focuser', 'filterwheel', 'switch')
MARKER = re.compile(r'equipment-(camera|focuser|filterwheel|switch)-([0-9]{1,3})-session.json\Z')


class Equipment:
    def __init__(self, service, *, transport_factory=ConnectionTransport):
        self.service, self.factory = service, transport_factory
        self.owners = {}
        # Recover uncertainty even when the experimental flag is currently disabled.
        if service.directory.is_dir():
            for path in service.directory.iterdir():
                match = MARKER.fullmatch(path.name)
                if match and int(match[2]) <= 255:self.owner(match[1], int(match[2]))

    def owner(self, kind, number):
        if kind not in KINDS or type(number) is not int or not 0 <= number <= 255:
            raise ValueError('Unsupported equipment interface')
        identity = (kind, number)
        # Construction reads the filesystem. A simultaneous dashboard
        # snapshot and recovery must retain the same object and lease table.
        with self.service.lock:
            if identity not in self.owners:
                self.owners[identity] = LiveDashboard(self.service, transport_factory=self.factory,
                                                    kind=kind, number=number)
            return self.owners[identity]

    def unsafe(self):
        return any(owner.unsafe() for owner in self.owners.values())

    def busy(self):
        return any(owner.busy() for owner in self.owners.values())

    def conflict(self, key, *, ignore_mount=False, observe_core=False):
        owners = [self.service._live,*self.owners.values()]
        for owner in owners:
            for record in self.service._store['devices']:
                if record['source']=='alpaca':owner.expire(record)
        return any(link['intent'] in ('uncertain','external') or link['phase'] in ('unknown','safety_stop')
                   or (profile != key and owner.unsafe())
                   for owner in owners for profile,link in owner.links.items()
                   if not (ignore_mount and owner is self.service._live and profile==key)
                   and not (observe_core and profile==key
                            and (owner.kind,owner.number) in (('telescope',0),('camera',0))
                            and (link['intent'] in ('none','external')
                                 or link['intent']=='uncertain' and self.service._session.wide_core_observation_current(key))
                            and link['phase']!='safety_stop'))

    def view(self, record):
        groups = []
        for device in record['alpaca']['interfaces']:
            if device['device_type'] not in KINDS or device['number'] > 255:continue
            owner = self.owner(device['device_type'],device['number'])
            data = owner.view(record['id'])
            groups.append(dict(device_type=device['device_type'], number=device['number'], name=device['name'],
                               **data))
        return dict(enabled=self.service.experimental_equipment, groups=groups)

    def action(self, value):
        if set(value) != {'action','id','device_type','number'} or value['action'] not in (
                'equipment_connect','equipment_disconnect','equipment_reconcile','equipment_refresh','equipment_stop'):
            raise ValueError('Exact equipment action required')
        with self.service.lock:
            record = self.service._record(value['id'])
            if record['source'] != 'alpaca' or not any(d['device_type']==value['device_type'] and d['number']==value['number']
                    for d in record['alpaca']['interfaces']):
                raise PermissionError('An advertised equipment interface is required')
            owner = self.owner(value['device_type'],value['number'])
            # Disabled experimental flags still permit read-only reconciliation of old uncertainty.
            if not self.service.experimental_equipment and value['action'] not in ('equipment_reconcile','equipment_refresh','equipment_stop'):
                raise PermissionError('Experimental equipment workflow disabled')
            return owner.action(dict(action=value['action'].replace('equipment_','live_',1),id=value['id']))

    def operation(self):
        return next((deepcopy(o.job) for o in self.owners.values() if o.busy()), None)

    def shutdown(self):
        for owner in self.owners.values():owner.shutdown()

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Short owned filter/focus operations for the S30 Pro camera."""
from contextlib import contextmanager
from time import monotonic, sleep
from urllib.parse import urlencode

from .alpaca import AlpacaEndpoint, AlpacaError, HTTPTransport, COMMON, PROPERTIES, S30_ALPACA_DRIVERS, _envelope, _property
from .alpaca_connection import ack
from .first_light import DRIVER
from .immediate_observing import ObservingCancelled


class Accessory:
    def __init__(self, camera, kind):
        if kind not in ('filterwheel','focuser'):
            raise ValueError('Choose a camera accessory.')
        self.camera = camera
        self.service = camera.service
        self.kind = kind
        record = camera.record
        self.endpoint = AlpacaEndpoint(record['ip'],record['port'])
        self.owner = self.service._equipment.owner(kind,0)
        self.core_leases = None

    def bind_session(self, stop):
        """Capture the operation's equipment context under the service lock."""
        self.core_leases = self.camera.core_leases(self.camera.record)
        self.tracked = self.camera.tracked
        self.stop = stop

    def transaction(self):
        self.tx += 1
        if self.tx>40 or monotonic()>=self.deadline:
            raise RuntimeError('Accessory verification deadline reached.')
        if not self.owner.owns(self.camera.record):
            raise RuntimeError('Accessory ownership expired.')
        return self.tx

    def get(self, kind, number, member):
        tx = self.transaction()
        raw = HTTPTransport()
        path = f'/api/v1/{kind}/{number}/{member}?'+urlencode({'ClientID':41021,'ClientTransactionID':tx})
        value = _envelope(raw.get(self.endpoint,path,3),tx)
        if not raw.closed or value['ErrorNumber']:
            raise AlpacaError(f'Accessory reading unavailable for {member} (driver {value["ErrorNumber"]}).')
        prop = (COMMON|PROPERTIES[kind]).get(member)
        return _property(value['Value'],prop)

    def stationary(self, mount_connected):
        tracked = getattr(self.camera, 'tracked', False)
        for kind, n, prop, expected in (
                ('camera',0,'connected',True),('camera',0,'camerastate',0),('camera',1,'connected',False),
                ('telescope',0,'connected',mount_connected),('telescope',0,'tracking',tracked),('telescope',0,'slewing',False),
                (self.kind,0,'connected',True)):
            if self.get(kind,n,prop)!=expected:
                raise RuntimeError('Accessory operation requires an owned idle camera and stationary mount.')

    def read(self):
        if self.kind=='filterwheel':
            names=self.get(self.kind,0,'names')
            index=self.get(self.kind,0,'position')
            if not 0<=index<len(names):
                raise RuntimeError('Filter movement or position is unverified.')
            return {'names':list(names),'index':index,'name':names[index]}
        if self.get(self.kind,0,'ismoving') or not self.get(self.kind,0,'absolute'):
            raise RuntimeError('A stationary absolute focuser is required.')
        return {'position':self.get(self.kind,0,'position')}

    def focus_limits(self):
        if self.get(self.kind,0,'tempcompavailable') and self.get(self.kind,0,'tempcomp'):
            return None
        return self.get(self.kind,0,'maxstep'), self.get(self.kind,0,'maxincrement')

    @staticmethod
    def focus_position(position, requested, limits):
        maximum, increment = limits
        target = position + requested
        if 0 <= position <= maximum and abs(requested) <= increment and 0 <= target <= maximum:
            return target
        return None

    def choose(self, before, requested, *, focus_scan=False, limits=None):
        if self.kind=='filterwheel':
            if requested not in before['names'] or before['names'].count(requested)!=1:
                raise ValueError('Select a filter from the current telescope readback.')
            return 'position',before['names'].index(requested),before['index']
        if type(requested) is not int or (abs(requested) > 40 if focus_scan else requested not in (-10,10)):
            raise ValueError('Select a ten-step focus adjustment.')
        if limits is None:
            limits = self.focus_limits()
        if limits is None:
            raise RuntimeError('The telescope is already controlling focus.')
        position = self.focus_position(before['position'], requested, limits)
        if position is None:
            raise ValueError('The requested position exceeds the reported focuser limits.')
        return 'move',position,before['position']

    def manual_focus(self, before, requested):
        # A position can be readable without usable movement limits.
        try:
            limits = self.focus_limits()
        except AlpacaError:
            if requested is not None:
                raise
            return {**before, 'manual_steps': [], 'manual_focus_status': 'Focus limits unavailable.'}
        if limits is None:
            if requested is not None:
                raise RuntimeError('The telescope is already controlling focus.')
            return {**before, 'manual_steps': [], 'manual_focus_status': 'The telescope is already controlling focus.'}
        if requested is not None:
            member, target, _ = self.choose(before, requested, limits=limits)
            self.move(member, target)
            return self.manual_focus(self.read(), None)
        steps = [step for step in (-10, 10) if self.focus_position(before['position'], step, limits) is not None]
        status = '' if steps else 'No ten-step movement within the reported limits.'
        return {**before, 'manual_steps': steps, 'manual_focus_status': status}

    def check_focus_stop(self):
        observing = self.camera.observing
        if observing.closed or observing.stop is not self.stop or self.stop.is_set():
            raise ObservingCancelled()

    def check_focus_session(self, record):
        self.check_focus_stop()
        if (self.camera.observing.adapter is not self.camera or self.camera.tracked != self.tracked
                or not self.camera.owns_core(record, self.core_leases)):
            raise PermissionError('Focus equipment ownership changed. Check Equipment before adjusting focus.')

    @contextmanager
    def focus_write_guard(self):
        # The socket is connected. Serialize the bounded request write with
        # Stop and lease changes, then verify settlement without those locks.
        service = self.service
        with service.lock:
            record = self.camera.record
            self.check_focus_session(record)
            if (service._hardware_lease is not self.operation_lease or not self.owner.owns(record)
                    or self.owner._leases[record['id']] is not self.focus_lease
                    or self.camera.unsafe(accessory_owner=self.owner)):
                raise PermissionError('Focus ownership changed before dispatch. Check Equipment.')
            deadline = min(self.deadline, self.focus_lease['expires_at'],
                           *(lease['expires_at'] for lease in self.core_leases))
            with self.stop.dispatch:
                self.check_focus_stop()
                if monotonic() >= deadline:
                    raise PermissionError('Focus command or equipment ownership expired before dispatch.')
                yield deadline

    def mark_sent(self, prepare_write):
        prepare_write()
        self.sent = True

    def move(self, member, target):
        tx=self.transaction()
        raw=HTTPTransport()
        path=f'/api/v1/{self.kind}/0/{member}'
        body=urlencode({'ClientID':41021,'ClientTransactionID':tx,'Position':target})
        if self.kind == 'focuser':
            reply = ack(raw._exchange(self.endpoint, 'PUT', path, 3, body,
                                      before_send=self.mark_sent, write_guard=self.focus_write_guard), tx)
        else:
            self.sent=True
            reply=ack(raw._exchange(self.endpoint,'PUT',path,3,body),tx)
        if reply['ErrorNumber'] or not raw.closed:
            raise RuntimeError('Accessory command result unverified. Inspect Equipment.')
        for _ in range(10):
            if (self.kind!='focuser' or not self.get(self.kind,0,'ismoving')) and self.get(self.kind,0,'position')==target:
                self.settled=True
                return
            sleep(.3)
        raise RuntimeError('Accessory did not confirm the requested position.')

    def link(self, action):
        self.owner.action({'action':action,'id':self.camera.key},field_accessory=self.camera)
        self.owner.thread.join(47)
        if self.owner.thread.is_alive() or self.owner.owns(self.camera.record)!=(action=='live_connect'):
            reason=self.owner.links.get(self.camera.key,{}).get('error') or 'readback unavailable'
            raise RuntimeError('Could not verify accessory connection or release: '+reason)
        link=self.owner.links.get(self.camera.key,{})
        if link.get('connected') is not (action=='live_connect'):
            raise RuntimeError('Accessory connection readback is unavailable.')

    def refresh_management(self):
        service = self.service
        setup = service._setup
        record = service._record(self.camera.key)
        if setup.management_fresh(record):
            return
        # Extend an existing session with read-only revalidation of this
        # saved endpoint. Ownership and actual idle state still gate the
        # normal accessory link and any setter below.
        setup.action({'action':'reverify_alpaca','id':self.camera.key}, preserve_inventory=True)
        thread = setup.thread
        thread.join(24)
        if thread.is_alive():
            setup.cancel.set()
            raise RuntimeError('Telescope identity did not refresh within the operation deadline.')
        if setup.job.get('error') or not setup.management_fresh(service._record(self.camera.key)):
            raise RuntimeError(setup.job.get('guidance') or 'Telescope identity could not be reverified.')
        if self.kind != 'focuser' and self.camera.observing.stop.is_set():
            raise RuntimeError('Accessory operation stopped before connecting.')

    def run(self, requested=None, *, focus_scan=False):
        service = self.service
        self.tx = 0
        self.sent = self.settled = False
        with service.lock:
            record = self.camera.record
            if self.core_leases is None:
                self.bind_session(self.camera.observing.stop)
            if self.kind == 'focuser':
                self.check_focus_session(record)
            elif not self.camera.owns_core(record, self.core_leases) or self.tracked != self.camera.tracked:
                raise PermissionError('Connect the independent camera and resolve equipment ownership first.')
            if self.camera.unsafe() or focus_scan and (self.kind != 'focuser' or not self.tracked):
                raise PermissionError('Connect the independent camera and resolve equipment ownership first.')
        self.refresh_management()
        if self.kind == 'focuser':
            with service.lock:
                self.check_focus_session(self.camera.record)
        self.link('live_connect')
        try:
            with service.lock:
                service._begin_hardware()
                if self.kind == 'focuser':
                    self.operation_lease = service._hardware_lease
                    self.focus_lease = self.owner._leases.get(self.camera.key)
            try:
                self.deadline=monotonic()+35
                self.stationary(len(self.core_leases) == 2)
                driver = self.get(self.kind,0,'driverversion')
                expected = 4 if self.kind == 'focuser' else 3
                if driver != DRIVER and (driver not in S30_ALPACA_DRIVERS
                        or self.get(self.kind,0,'interfaceversion') != expected):
                    raise RuntimeError('The accessory driver is outside the qualified version.')
                before=self.read()
                if self.kind == 'focuser' and not focus_scan:
                    return self.manual_focus(before, requested)
                if focus_scan and requested is None:
                    before.update(max_step=self.get('focuser',0,'maxstep'),
                                  max_increment=self.get('focuser',0,'maxincrement'))
                if requested is not None:
                    member,target,current=self.choose(before,requested,focus_scan=focus_scan)
                    if target!=current:
                        self.move(member,target)
                    result=self.read()
                else:
                    result=before
                return result
            finally:
                with service.lock:service._end_hardware()
        finally:
            if self.sent and not self.settled:
                service._session.safety=True
            elif self.owner.owns(self.camera.record):
                self.link('live_disconnect')

# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Controlled switch and photographic-intent regressions. No physical equipment."""
from time import monotonic
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import test_onboard_accessories as fixtures
from asterielle.alpaca import HTTPTransport
from asterielle.alpaca_observing import AlpacaCamera
from asterielle.immediate_observing import ImmediateObserving, ObservingCancelled
from asterielle.onboard_accessories import Accessory, DewHeater, select_observing_filter
from asterielle.physical_visit import PhysicalVisit
from asterielle.pocket import observe_status


class HeaterTests(TestCase):
    def setUp(self):
        fixture = fixtures.ManualFocusTests()
        fixture.setUp()
        self.camera = fixture.focus.camera
        self.heater = DewHeater(self.camera)
        self.heater.refresh_management = Mock()
        self.heater.stationary = Mock()
        self.heater.link = Mock()
        self.state = False
        self.readings = dict(getswitchname='Dew heater',canwrite=True,
            minswitchvalue=0,maxswitchvalue=1,switchstep=1)
        self.heater.get = Mock(side_effect=lambda k,n,m:dict(
            interfaceversion=3,driverversion='0.4',maxswitch=1)[m])
        self.heater.read_channel = Mock(side_effect=self.read)
        self.writes = []
        self.fail_ack = False
        self.fail_read = False

    def read(self, member):
        if member in ('getswitch','getswitchvalue'):
            if self.fail_read and self.writes:
                raise RuntimeError('Synthetic missing state response')
            return self.state if member=='getswitch' else int(self.state)
        return self.readings[member]

    def exchange(self, raw, endpoint, method, path, timeout, body, **options):
        from urllib.parse import parse_qs
        value = parse_qs(body)
        with options['write_guard']():
            options['before_send'](lambda: None)
            self.state = value['State']==['true']
            self.writes.append(self.state)
        raw.closed = True
        if self.fail_ack:
            raise TimeoutError('Synthetic lost acknowledgement')
        import json
        return json.dumps(dict(Value=None, ErrorNumber=0, ErrorMessage='',
            ClientTransactionID=int(value['ClientTransactionID'][0]),ServerTransactionID=1)).encode()

    def run_heater(self, selection=None):
        test = self
        def send(raw,*args,**kwargs):
            return test.exchange(raw,*args,**kwargs)
        with patch.object(HTTPTransport,'_exchange',send):
            return self.heater.run(selection)

    def test_read_and_two_explicit_states_then_disconnect(self):
        self.assertEqual(self.run_heater(),dict(enabled=False,level=0))
        self.assertEqual(self.writes,[])
        self.assertEqual(self.run_heater(True),dict(enabled=True,level=1))
        self.assertEqual(self.run_heater(False),dict(enabled=False,level=0))
        self.assertEqual(self.writes,[True,False])
        self.assertEqual(self.heater.link.call_args.args,('live_disconnect',))

    def test_channel_get_uses_the_existing_bounded_transport_contract(self):
        self.heater.tx=0
        self.heater.deadline=monotonic()+10
        self.heater.owner.owns.return_value=True
        import json
        def response(raw,endpoint,method,path,timeout,*args,**kw):
            self.assertEqual(method,'GET')
            self.assertTrue(path.endswith('&Id=0'))
            raw.closed=True
            return json.dumps(dict(Value=False,ErrorNumber=0,ErrorMessage='',
                ClientTransactionID=1,ServerTransactionID=1)).encode()
        with patch.object(HTTPTransport,'_exchange',response):
            self.assertIs(self.heater.read_channel('getswitch'),False)

    def test_failed_hardware_admission_releases_only_the_acquired_switch(self):
        self.camera.service._begin_hardware.side_effect=RuntimeError('Synthetic hardware contention')
        with self.assertRaises(RuntimeError):
            self.run_heater(True)
        self.assertEqual(self.writes,[])
        self.assertEqual(self.heater.link.call_args_list[-1].args,('live_disconnect',))

    def test_unchanged_request_reads_without_a_redundant_setter(self):
        self.run_heater(False)
        self.assertEqual(self.writes,[])

    def test_unsupported_channel_is_not_used_as_a_heater(self):
        for member,value in [('getswitchname','Auxiliary output'),('canwrite',False),
                             ('maxswitchvalue',255),('switchstep',.1)]:
            with self.subTest(member=member):
                old=self.readings[member]
                self.readings[member]=value
                with self.assertRaises(PermissionError):
                    self.run_heater(True)
                self.assertEqual(self.writes,[])
                self.readings[member]=old

    def test_invalid_selection_and_failed_read_send_nothing(self):
        for value in ('on',1,{},[]):
            with self.assertRaises(ValueError):
                self.run_heater(value)
        with patch.object(self.heater,'read',side_effect=RuntimeError('missing')):
            with self.assertRaises(RuntimeError):
                self.run_heater(True)
        self.assertEqual(self.writes,[])

    def test_lost_ack_is_reconciled_by_device_readback_without_retry(self):
        self.fail_ack=True
        self.assertEqual(self.run_heater(True),dict(enabled=True,level=1))
        self.assertEqual(self.writes,[True])

    def test_unreadable_sent_command_keeps_uncertainty_and_ownership(self):
        self.fail_ack=self.fail_read=True
        with self.assertRaises(RuntimeError):
            self.run_heater(True)
        self.assertEqual(self.writes,[True])
        self.assertTrue(self.camera.service._session.safety)
        self.assertNotIn(('live_disconnect',),[call.args for call in self.heater.link.call_args_list])

    def test_pending_write_does_not_adopt_stop_or_replaced_leases(self):
        for change in ('stop','camera','switch','hardware','tracked'):
            with self.subTest(change=change):
                self.setUp()
                original=HeaterTests.exchange.__get__(self)
                def delayed(raw,*args,**kwargs):
                    if change=='stop':self.camera.observing.stop.set()
                    elif change=='camera':self.camera.owns_core.return_value=False
                    elif change=='switch':
                        self.heater.owner._leases['fixture']=dict(expires_at=monotonic()+60)
                    elif change=='hardware':self.camera.service._hardware_lease=object()
                    elif change=='tracked':self.camera.tracked=True
                    return original(raw,*args,**kwargs)
                self.exchange=delayed
                with self.assertRaises((PermissionError,ObservingCancelled)):
                    self.run_heater(True)
                self.assertEqual(self.writes,[])

    def test_readback_expires_and_is_invalidated_by_ownership(self):
        cam=self.camera
        cam.heater_snapshot=lambda:AlpacaCamera.heater_snapshot(cam)
        cam.unsafe=Mock(return_value=False)
        cam.owns_core=Mock(return_value=True)
        cam.tracked=False
        cam.heater_readback=(dict(enabled=True,level=1),('original lease',),False,monotonic())
        self.assertEqual(cam.heater_snapshot()['state'],'available')
        cam.heater_readback=(*cam.heater_readback[:3],monotonic()-31)
        self.assertEqual(cam.heater_snapshot()['state'],'stale')
        cam.owns_core.return_value=False
        self.assertIsNone(cam.heater_snapshot())
        self.assertIsNone(cam.heater_readback)


class FilterIntentTests(TestCase):
    def setUp(self):
        fixture=fixtures.ManualFocusTests();fixture.setUp();self.camera=fixture.focus.camera
    def test_explicit_lp_is_applied_and_read_back(self):
        before=dict(names=['IR/CUT','LP','Dark'],name='IR/CUT',index=0)
        after=dict(before,name='LP',index=1)
        with patch.object(Accessory,'run',side_effect=[before,after]) as run:
            self.assertEqual(select_observing_filter(self.camera,'lp'),after)
            self.assertEqual([c.args for c in run.call_args_list],[(),('LP',)])

    def test_explicit_broadband_and_unchanged_selection_are_preserved(self):
        wheel=dict(names=['IR/CUT','LP','Dark'],name='IR/CUT',index=0)
        with patch.object(Accessory,'run',return_value=wheel) as run:
            self.assertEqual(select_observing_filter(self.camera,'ircut'),wheel)
            self.assertEqual(run.call_count,1)

    def test_missing_ambiguous_or_unverified_filter_is_not_substituted(self):
        for names in (['IR/CUT'],['IR/CUT','LP','LP']):
            with patch.object(Accessory,'run',return_value=dict(names=names,name='IR/CUT')):
                with self.assertRaises(ValueError):
                    select_observing_filter(self.camera,'lp')
        before=dict(names=['IR/CUT','LP'],name='IR/CUT')
        with patch.object(Accessory,'run',side_effect=[before,before]):
            with self.assertRaises(ValueError):
                select_observing_filter(self.camera,'lp')

    def test_manual_filter_cannot_override_an_authorized_physical_visit(self):
        observe=ImmediateObserving.__new__(ImmediateObserving)
        adapter=AlpacaCamera.__new__(AlpacaCamera)
        adapter.unsafe=Mock(return_value=False)
        adapter.tracked=False
        observe.adapter=adapter
        observe.state={'phase':'ready'}
        with patch('asterielle.recorded_sky.supported',return_value=True):
            with self.assertRaisesRegex(PermissionError,'authorized programme'):
                observe.start_field(10,1,requested_filter='ircut',
                    physical_visit=SimpleNamespace(link={'filter':'lp'}))
            for value in (True,'Dark','oxygen',1):
                with self.assertRaises(ValueError):
                    observe.start_field(10,1,requested_filter=value)

    def test_physical_programme_uses_same_selector_with_its_exact_filter(self):
        visit=PhysicalVisit.__new__(PhysicalVisit)
        visit.link={'filter':'lp'}
        with patch('asterielle.onboard_accessories.select_observing_filter',return_value={'name':'LP'}) as select:
            adapter=object()
            self.assertEqual(visit.select_filter(adapter),{'name':'LP'})
            select.assert_called_once_with(adapter,'lp')


class PocketHeaterTests(TestCase):
    def test_real_readback_is_retained_and_recorded_sources_do_not_inherit_it(self):
        reading=dict(enabled=False,level=0,state='available',age_seconds=1,source='device_readback')
        value=observe_status(dict(phase='stopped',source='alpaca',stats=None,heater=reading),{})
        self.assertEqual(value['heater'],reading)
        value=observe_status(dict(phase='disconnected',source='simulator',stats=None,heater=reading),{})
        self.assertNotIn('heater',value)

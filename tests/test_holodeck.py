# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from astropy.io import fits

from asterielle.holodeck import VirtualEquipment
from asterielle.imaging import ImagingWorkspace
from asterielle.immediate_observing import ImmediateObserving
from asterielle.observatory_context import SIMULATOR_SITES
from asterielle.telescope_service import TelescopeService


TARGET = dict(id='NGC7023', name='Iris Nebula', frame='J2000', ra_hours=21.023,
              dec_degrees=68.17)
SETTINGS = dict(seconds=30, minutes=1, filter='ircut', focus=True, save_subs=True)


def observing_progress(observing):
    if not observing.lock.acquire(blocking=False):
        return None
    try:
        state = observing.state
        stats = state.get('stats') or {}
        return (state['phase'], state.get('status'),
                stats.get('accepted'), stats.get('rejected'))
    finally:
        observing.lock.release()


class HolodeckDeadlineTest(TestCase):
    def fixture(self, *, lock_available=True, completion=None, error=None):
        self.now = 0
        probe = HolodeckTest()
        def join(seconds):
            self.now += seconds
        state = dict(phase='imaging', error=error, stats=dict(accepted=0))
        probe.observing = SimpleNamespace(
            lock=SimpleNamespace(acquire=lambda **_: lock_available, release=lambda: None),
            state=state, worker=SimpleNamespace(join=join,
                is_alive=lambda: completion is None or self.now < completion))
        self.enterContext(patch(__name__ + '.monotonic', lambda: self.now))
        return probe

    def test_join_deadline_survives_contested_diagnostics(self):
        probe = self.fixture(lock_available=False, completion=.3)
        with self.assertRaisesRegex(AssertionError, 'observing lock unavailable'):
            probe.wait(.02)
        self.assertEqual(self.now, .02)

    def test_unavailable_progress_uses_inactivity_budget(self):
        probe = self.fixture(lock_available=False, completion=21.5)
        with self.assertRaisesRegex(AssertionError, 'observing lock unavailable'):
            probe.wait_for_image()
        self.assertAlmostEqual(self.now, 20)

    def test_first_read_after_lock_hold_only_establishes_baseline(self):
        probe = self.fixture(completion=20.5)
        probe.observing.lock.acquire = lambda **_: self.now >= 19.6
        with self.assertRaisesRegex(AssertionError, 'timed out'):
            probe.wait_for_image()
        self.assertAlmostEqual(self.now, 20)

    def test_late_progress_does_not_reset_expired_deadline(self):
        probe = self.fixture()
        def overdue_sample(_):
            self.now = 21.5
            return ('imaging', 'late status', 1, 0)
        with patch(__name__ + '.observing_progress', overdue_sample):
            with self.assertRaisesRegex(AssertionError, 'timed out'):
                probe.wait_for_image()

    def test_progress_never_extends_overall_deadline(self):
        probe = self.fixture()
        join = probe.observing.worker.join
        def advancing(seconds):
            join(seconds)
            probe.observing.state['stats']['accepted'] += 1
        probe.observing.worker.join = advancing
        with self.assertRaisesRegex(AssertionError, 'timed out'):
            probe.wait_for_image()
        self.assertAlmostEqual(self.now, 90)

    def test_short_lock_hold_allows_worker_exit(self):
        probe = self.fixture(completion=.4)
        probe.observing.lock.acquire = lambda **_: self.now >= .2
        probe.wait_for_image()

    def test_worker_error_still_fails(self):
        probe = self.fixture(completion=.4, error='worker error')
        with self.assertRaisesRegex(AssertionError, 'worker error'):
            probe.wait_for_image()

    def test_late_ready_preview_is_a_timeout(self):
        probe = self.fixture()
        probe.service = SimpleNamespace(snapshot=lambda: {'observe_control': dict(
            preview_active=True, phase='preview', camera_preview={'frame_count': 1}, encoder={})})
        def ready(_):
            self.now = 13
            return True
        with self.assertRaisesRegex(AssertionError, 'preview timed out'):
            probe.wait_for_preview(ready, 'preview')


class HolodeckTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.service = TelescopeService(self.root)
        self.observing = ImmediateObserving(self.service, ImagingWorkspace(self.root))
        self.service.immediate_observing = self.observing
        self.addCleanup(self.service.shutdown)
        self.addCleanup(self.observing.shutdown)
        self.observing.action(dict(action='operating_mode', mode='simulator'))
        self.observing.action(dict(action='connect', source='simulator', profile_id=None))
        self.wait()

    def wait(self, limit=20):
        worker = self.observing.worker
        deadline = monotonic() + limit
        worker.join(limit)
        if monotonic() >= deadline or worker.is_alive():
            progress = observing_progress(self.observing)
            diagnostic = 'observing lock unavailable' if progress is None else repr(progress)
            self.fail(f'Holodeck worker did not finish within {limit}s: {diagnostic}')
        self.assertIsNone(self.observing.state.get('error'))

    def wait_for_image(self, *, error=None):
        # A contested diagnostic lock consumes the same budget as unchanged
        # progress. A sample or worker exit observed after a deadline cannot
        # turn an expired wait back into a pass.
        worker = self.observing.worker
        start = monotonic()
        idle_limit = 20
        deadline, idle = start + 90, start + idle_limit
        previous = None
        while True:
            progress = observing_progress(self.observing)
            alive = worker.is_alive()
            now = monotonic()
            if now >= min(deadline, idle):
                state = f'last progress {previous!r}'
                if progress is None:
                    state += ', observing lock unavailable'
                self.fail(f'Holodeck worker timed out: {state}')
            if not alive:
                break
            if progress is not None:
                if previous is not None and progress != previous:
                    idle = now + idle_limit
                previous = progress
            worker.join(min(.2, min(deadline, idle) - now))
        self.assertEqual(self.observing.state.get('error'), error)

    def wait_for_preview(self, ready, description):
        deadline = monotonic() + 12
        while True:
            state = self.service.snapshot()['observe_control']
            self.assertTrue(state['preview_active'], state.get('error') or state['phase'])
            is_ready = ready(state)
            if monotonic() >= deadline:
                preview = state.get('camera_preview')
                self.fail(f'{description} timed out: {preview!r}, encoder {state["encoder"]!r}')
            if is_ready:
                return state
            sleep(.1)

    def test_shared_observation_with_recovery_and_isolated_products(self):
        self.observing.action(dict(action='simulator_environment', scenario='connection',
                                   utc='2026-10-15T05:00:00Z', charging=False))
        with patch.object(self.observing, 'target', return_value=TARGET):
            self.observing.action(dict(action='target', target_id='NGC7023'))
        visit = dict(plan=str(uuid4()), entry=str(uuid4()),
                     field=[TARGET[key] for key in ('id', 'ra_hours', 'dec_degrees', 'frame')])
        with patch('asterielle.config_paths.HardwareLease', side_effect=AssertionError('Physical lease')):
            with self.assertRaisesRegex(ValueError, 'centre or plan visit changed'):
                self.observing.action(dict(action='image', settings=SETTINGS, setup_confirmed=False,
                                           plan_visit={**visit, 'field': ['OTHER', *visit['field'][1:]]}))
            receipt = self.observing.action(dict(action='image', settings=SETTINGS, setup_confirmed=False,
                                                plan_visit=visit))
            self.assertIsNone(receipt['plan_visit'])
            self.assertTrue(self.observing.visit_started(visit['plan'], visit['entry']))
            self.assertFalse(self.observing.visit_started(visit['plan'], str(uuid4())))
            self.wait_for_image()
        observation = self.observing.snapshot()
        association = {**visit, 'filter':'ircut', 'mode':'simulator', 'seconds':30, 'session':observation['id']}
        self.assertEqual(observation['plan_visit'], association)
        from asterielle.recorded_sky import history
        self.assertEqual(history(self.observing.product_root())[0]['plan_visit'], association)
        self.assertEqual(observation['stats']['accepted'], 2)
        self.assertEqual(observation['simulated_recovery'], 'Recovered the same virtual exposure')
        self.assertEqual(observation['recorded_outcome'], 'completed')
        self.assertTrue(observation['image_transfer_retry_verified'])
        self.assertEqual(self.observing.adapter.camera_peer.receipt()['starts'],2)
        self.assertEqual(self.observing.adapter.camera_peer.receipt()['transfers'],3)
        self.assertEqual(observation['focus_evidence']['source'], 'synthetic_fixture')
        self.assertFalse((self.root/'captures').exists())
        self.assertFalse(self.observing.recorded_root.exists())
        root = self.observing.product_root() / observation['id']
        for image in [*root.glob('exposures/*.fits'), root/'integrated.fits']:
            hdr = fits.getheader(image)
            self.assertEqual((hdr['ORIGSRC'],hdr['EXPSRC'],hdr['TIMESRC']),
                             ('SYNTHETIC','SIMULATED','SIMULATED'))
        self.assertEqual(len(list((root/'exposures').glob('*.fits'))), 2)
        self.assertEqual(observation['field_solution']['source'], 'synthetic_fixture')
        self.assertGreater(observation['field_solution']['initial_offset_arcmin'], 3)
        self.assertLess(observation['field_solution']['offset_arcmin'], .1)
        self.observing.action(dict(action='operating_mode', mode='live'))
        self.assertEqual(self.observing.snapshot()['phase'], 'disconnected')
        self.assertEqual(self.observing.product_root(), self.observing.recorded_root)
        self.assertTrue(self.observing.visit_started(visit['plan'], visit['entry']))
        self.assertFalse(self.observing.visit_started(str(uuid4()), visit['entry']))

    def test_preview_steering_and_stow_share_one_owner(self):
        self.service.action(dict(action='session_open_arm', id='simulator', attended=False))
        self.wait()
        self.observing.action(dict(action='field_preview_start', camera=1, seconds=.05, clear_of_sun=False))
        before = self.wait_for_preview(lambda state: state['camera_preview']['frame_count'] > 0,
                                       'First preview frame')
        vector = dict(id='simulator', gesture='test', x=.6, y=-.6)
        self.service.action(dict(action='session_steering_start', **vector))
        sequence = 0

        def advanced(state):
            nonlocal sequence
            sequence += 1
            # Keep the test gesture alive as a browser would while a fresh
            # frame is rendered. The separate expiry test covers lost input.
            reply = self.service.action(dict(action='session_steering_update', sequence=sequence, **vector))
            self.assertTrue(reply['active'], f'Gesture expired before a fresh preview: {state!r}')
            return (state['camera_preview']['frame_count'] > before['camera_preview']['frame_count']
                    and state['encoder']['azimuth'] > before['encoder']['azimuth']
                    and state['encoder']['altitude'] > before['encoder']['altitude'])

        try:
            during = self.wait_for_preview(advanced, 'Steering with live preview')
        finally:
            self.service.action(dict(action='session_steering_stop', id='simulator', gesture='test'))
        frame = during['terrestrial_snapshot']
        self.assertEqual(frame['camera'],1)
        saved = self.observing.action(dict(action='field_preview_save',frame_id=frame['capture_id']))
        from asterielle.captures import CaptureStore
        with CaptureStore(self.observing.virtual_root).fits(saved['capture_id']) as output:
            self.assertEqual(fits.getheader(output)['ORIGSRC'],'SYNTHETIC')
        self.service.action(dict(action='session_close_arm', id='simulator', attended=False))
        self.wait()
        end = self.service.snapshot()['observe_control']
        self.assertTrue(end['encoder']['athome'])
        self.assertFalse(end['preview_active'])
        with self.assertRaises(PermissionError):
            self.service.action(dict(action='session_open_arm', id='physical', attended=True))

    def test_virtual_environment_is_deterministic_and_model_aware(self):
        first = VirtualEquipment('s50', SIMULATOR_SITES['prairie'], clock=lambda: 12.)
        second = VirtualEquipment('s50', SIMULATOR_SITES['prairie'], clock=lambda: 12.)
        self.assertFalse(first.wide)
        self.assertEqual(first.now(), second.now())
        self.assertEqual(first.frame(0).tobytes(), second.frame(0).tobytes())

    def test_low_resources_are_recoverable_without_acquisition(self):
        for scenario, notice in (('battery','battery is low'),('storage','storage is full')):
            self.observing.action(dict(action='simulator_environment', scenario=scenario,
                                       utc='2026-10-15T05:00:00Z', charging=False))
            with patch.object(self.observing, 'target', return_value=TARGET):
                self.observing.action(dict(action='target', target_id='NGC7023'))
            self.observing.action(dict(action='image', settings=SETTINGS, setup_confirmed=False))
            self.observing.worker.join(5)
            self.assertIn(notice,self.observing.snapshot()['error'])
            self.assertFalse(self.observing.product_root().exists())

    def test_virtual_steering_expires_even_if_browser_vanishes(self):
        moment = [12.]
        rig = VirtualEquipment('s30-pro', SIMULATOR_SITES['prairie'], clock=lambda: moment[0])
        rig.connect()
        rig.move_arm(True)
        moment[0] += 1.3
        rig.tick()
        rig.steer('start', dict(gesture='dropped',x=1,y=0))
        moment[0] += 2.
        rig.tick()
        self.assertAlmostEqual(rig.az,4.8,places=2)
        self.assertFalse(rig.encoder()['slewing'])
        moment[0] += 2.
        rig.tick()
        self.assertAlmostEqual(rig.az,4.8,places=2)

    def test_unsolved_synthetic_field_runs_bounded_search(self):
        self.observing.action(dict(action='simulator_environment', scenario='solve',
                                   utc='2026-10-15T05:00:00Z', charging=False))
        with patch.object(self.observing, 'target', return_value=TARGET):
            self.observing.action(dict(action='target', target_id='NGC7023'))
        self.observing.action(dict(action='goto', settings=SETTINGS, setup_confirmed=False))
        self.wait()
        state = self.observing.snapshot()
        self.assertEqual(state['simulated_recovery'], 'Fresh pointing frame')
        self.assertLess(state['field_solution']['offset_arcmin'], .1)
        self.assertTrue(state['tracking'])

    def test_finalization_storage_error_keeps_saved_subs(self):
        import json
        from asterielle.observatory_storage import FinalizationSpaceError
        from asterielle.recorded_sky import session_originals

        self.observing.action(dict(action='simulator_environment', scenario='clear',
                                   utc='2026-10-15T05:00:00Z', charging=False))
        with patch.object(self.observing, 'target', return_value=TARGET):
            self.observing.action(dict(action='target', target_id='NGC7023'))
        message = 'Free storage before processing the retained FITS.'
        with patch('asterielle.recorded_sky.save_integration', side_effect=FinalizationSpaceError(message)):
            self.observing.action(dict(action='image', settings={**SETTINGS, 'focus':False},
                                       setup_confirmed=False))
            self.wait_for_image(error=message)
        state = self.observing.snapshot()
        self.assertEqual((state['phase'], state['error']), ('failed', message))
        folder = self.observing.product_root() / state['id']
        report = json.loads((folder / 'session.json').read_text())
        self.assertEqual((report['outcome'], report['products']), ('failed', ['report','frames']))
        originals = list(session_originals(folder).glob('*.fits'))
        self.assertEqual(len(originals), 2)
        self.assertTrue(all(fits.getheader(path)['ORIGSRC'] == 'SYNTHETIC' for path in originals))

    def test_clouded_exposure_is_rejected_then_session_completes(self):
        self.observing.action(dict(action='simulator_environment', scenario='clouds',
                                   utc='2026-10-15T05:00:00Z', charging=False))
        with patch.object(self.observing, 'target', return_value=TARGET):
            self.observing.action(dict(action='target', target_id='NGC7023'))
        self.observing.action(dict(action='image', settings={**SETTINGS, 'focus':False, 'save_subs':False},
                                   setup_confirmed=False))
        self.wait_for_image()
        state = self.observing.snapshot()
        self.assertEqual((state['stats']['accepted'],state['stats']['rejected']),(2,1))
        self.assertFalse((self.observing.product_root()/state['id']/'exposures').exists())

    def test_eq_requires_wedge_adjustment_and_a_fresh_measurement(self):
        self.observing.action(dict(action='mount_mode', mode='EQ', setup_confirmed=False))
        self.wait()
        self.observing.action(dict(action='polar_align', recheck=False, setup_confirmed=False))
        self.wait()
        self.assertFalse(self.observing.snapshot()['alignment']['ready'])
        self.observing.action(dict(action='polar_align', recheck=True, setup_confirmed=False))
        self.wait()
        self.assertFalse(self.observing.snapshot()['alignment']['ready'])
        self.observing.action(dict(action='simulator_wedge'))
        self.assertFalse(self.observing.snapshot()['alignment']['ready'])
        self.observing.action(dict(action='polar_align', recheck=True, setup_confirmed=False))
        self.wait()
        self.assertTrue(self.observing.snapshot()['alignment']['ready'])

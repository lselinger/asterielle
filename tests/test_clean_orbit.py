# SPDX-License-Identifier: GPL-3.0-or-later
"""Lifecycle regressions. Every writer uses a disposable profile."""
import errno
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import numpy as np

from asterielle import recorded_sky, visit_revisions
from asterielle.imaging_sessions import SessionEngine
from asterielle.immediate_observing import ImmediateObserving
from asterielle.observatory_storage import (FinalizationSpaceError, ObservatoryStorage, camera_finalization_budget,
                                             integration_budget, require_capacity)
from asterielle.server import ObservatoryHTTPServer
from asterielle.settings import Conflict, SettingsStore
from scripts.build_portable import prune_runtime_files, verify_runtime_links


class LifecycleTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_settings_backup_short_write_and_retry(self):
        store = SettingsStore(self.root)
        current = store.save(store.read()[0])
        original = store.path.read_bytes()
        with patch('asterielle.settings.os.fsync', side_effect=OSError(errno.ENOSPC, 'injected flush failure')):
            with self.assertRaises(OSError):
                store.save(dict(current, observatory_name='Next'))
        self.assertEqual(store.path.read_bytes(), original)
        self.assertEqual({p.name for p in self.root.iterdir()}, {'config.json'})
        saved = SettingsStore(self.root).save(dict(current, observatory_name='Next'))
        self.assertEqual(saved['revision'], 2)
        self.assertEqual((self.root / 'config.revision-1.json').read_bytes(), original)
        with self.assertRaisesRegex(Conflict, 'changed elsewhere'):
            store.save(current)

    def test_settings_process_exit_before_replace_and_legacy_partial(self):
        store = SettingsStore(self.root)
        current = store.save(store.read()[0])
        original = store.path.read_bytes()
        partial = self.root / 'config.revision-1.json'
        partial.write_bytes(original[:25])
        code = """
import os, sys
from unittest.mock import patch
from asterielle.settings import SettingsStore
store = SettingsStore(sys.argv[1])
with patch('asterielle.settings.os.replace', side_effect=lambda *a, **kw: os._exit(76)):
    store.save(store.read()[0])
"""
        self.assertEqual(subprocess.run([sys.executable, '-B', '-c', code, str(self.root)],
                                        check=False, timeout=10).returncode, 76)
        self.assertEqual(store.path.read_bytes(), original)
        self.assertEqual(partial.read_bytes(), original[:25])
        self.assertEqual((self.root / 'config.revision-1.recovered.json').read_bytes(), original)
        self.assertTrue((self.root / '.settings-save.pending').exists())
        self.assertEqual(SettingsStore(self.root).save(current)['revision'], 2)
        self.assertFalse((self.root / '.settings-save.pending').exists())
        self.assertEqual(partial.read_bytes(), original[:25])

    def test_settings_concurrent_writer_and_legacy_guard(self):
        store = SettingsStore(self.root)
        with store.writer():
            with self.assertRaisesRegex(Conflict, 'in progress'):
                SettingsStore(self.root).save(store.read()[0])
        marker = self.root / 'settings.lock'
        marker.touch()
        with self.assertRaisesRegex(Conflict, 'legacy settings lock'):
            store.save(store.read()[0])
        self.assertTrue(marker.exists())

    def test_unrecognized_settings_staging_is_preserved(self):
        store = SettingsStore(self.root)
        stale = store.read()[0]
        current = store.save(stale)
        original = store.path.read_bytes()
        stage = self.root / store.stage
        stage.write_bytes(b'Existing observer sentinel; non-application data')
        stage.chmod(0o600)
        with self.assertRaisesRegex(Conflict, 'changed elsewhere'):
            store.save(stale)
        with self.assertRaisesRegex(Conflict, 'ownership could not be verified'):
            store.save(current)
        self.assertEqual(stage.read_bytes(), b'Existing observer sentinel; non-application data')
        self.assertEqual(store.path.read_bytes(), original)
        stage.rename(self.root / 'preserved-sentinel')
        self.assertEqual(store.save(current)['revision'], 2)

    def test_settings_crash_after_rename_preserves_publication(self):
        store = SettingsStore(self.root)
        current = store.save(store.read()[0])
        code = """
import os, sys
from unittest.mock import patch
from asterielle.settings import SettingsStore
store = SettingsStore(sys.argv[1])
replace = os.replace
def interrupted(source, target, **kwargs):
    replace(source, target, **kwargs)
    os._exit(76)
with patch('asterielle.settings.os.replace', side_effect=interrupted):
    store.save(dict(store.read()[0], observatory_name='Published'))
"""
        self.assertEqual(subprocess.run([sys.executable, '-B', '-c', code, str(self.root)],
                                        check=False, timeout=10).returncode, 76)
        self.assertFalse((self.root / store.stage).exists())
        self.assertEqual((self.root / store.stage_owner).stat().st_ino, store.path.stat().st_ino)
        saved = SettingsStore(self.root)
        self.assertEqual(saved.read()[0]['observatory_name'], 'Published')
        self.assertEqual(saved.save(saved.read()[0])['revision'], 3)
        self.assertFalse((self.root / store.stage_owner).exists())

    def test_interrupted_virtual_history_and_split_control(self):
        root = self.root / 'holodeck'
        root.mkdir(mode=0o700)
        product_root = root / 'recorded-sky'
        folder = product_root / ('a' * 32)
        directory = folder / 'exposures'
        directory.mkdir(parents=True)
        original = directory / 'Simulated-preserved.fits'
        original.write_bytes(b'standin for already preserved samples')
        (folder / 'frames.jsonl').write_text('{}\\n')
        key = visit_revisions.visit_key(str(uuid4()), str(uuid4()))
        linked = visit_revisions.visit_key(key[0], str(uuid4()))
        visit_revisions.admit_start(root, linked)
        # The same split used by Mission Control, with new service state.
        def restart():
            observation = SimpleNamespace(lock=threading.RLock(), state={}, worker=None,
                                          closed=False, virtual_root=root)
            observation.visit_started = lambda *args: ImmediateObserving.visit_started(observation, *args)
            return observation
        request = dict(plan=key[0], entry=key[1], revision=None, total=30, first=15)
        receipt = ImmediateObserving.split_plan_visit(restart(), request)
        self.assertEqual(ImmediateObserving.split_plan_visit(restart(), request), receipt)
        self.assertEqual(recorded_sky.history(product_root), [])
        row, = recorded_sky.history(product_root, virtual=True)
        self.assertEqual(row['outcome'], 'interrupted')
        self.assertTrue(row['association_unknown'])
        self.assertFalse(row['products'])
        self.assertEqual(recorded_sky.history(product_root, virtual=True, active=folder.name), [])
        self.assertEqual(recorded_sky.session_originals(folder, virtual=True), directory)
        with self.assertRaises(FileNotFoundError):
            recorded_sky.session_originals(folder)
        with self.assertRaisesRegex(RuntimeError, 'already started'):
            ImmediateObserving.split_plan_visit(restart(), dict(request, entry=linked[1]))
        intent = dict(id=folder.name, source='synthetic_fixture', dataset={'name':'M31'},
                      visit={'plan':key[0], 'entry':str(uuid4())})
        recorded_sky._replace(folder / recorded_sky.INTENT, json.dumps(intent).encode())
        self.assertTrue(restart().visit_started(key[0], intent['visit']['entry']))
        self.assertTrue(original.read_bytes().startswith(b'standin'))
        self.assertFalse((folder / 'session.json').exists())

    def test_interrupted_camera_originals_require_durable_ownership(self):
        folder = self.root / ('c' * 32)
        originals = folder / 'exposures'
        originals.mkdir(parents=True)
        (originals / 'camera.fits').write_bytes(b'camera fixture')
        self.assertEqual(recorded_sky.history(self.root), [])
        with self.assertRaises(FileNotFoundError):
            recorded_sky.session_originals(folder)
        intent = dict(id=folder.name, source='alpaca', dataset={'name':'Saved field'}, visit=None)
        recorded_sky._replace(folder / recorded_sky.INTENT, json.dumps(intent).encode())
        self.assertEqual(recorded_sky.history(self.root, active=folder.name), [])
        row, = recorded_sky.history(self.root)
        self.assertEqual((row['source'], row['outcome'], row['products']), ('alpaca', 'interrupted', []))
        self.assertNotIn('plan_visit', row)
        self.assertEqual(recorded_sky.session_originals(folder), originals)
        with self.assertRaises(ValueError):
            recorded_sky.session_originals(folder, virtual=True)

    def test_storage_displays_the_existing_finalization_budget(self):
        usage = dict(total_bytes=1024**3, available_bytes=900*1024**2,
                     used_bytes=124*1024**2, reserved_bytes=0, free_inodes=100)
        monitor = ObservatoryStorage(self.root, self.root)
        with patch.object(monitor, '_volumes', return_value=((1, usage), (1, usage))):
            state = monitor.snapshot(None, 'fixture', {})
        self.assertEqual(state['observatory']['finalization_allowance_bytes'], camera_finalization_budget())
        self.assertFalse(state['observatory']['low'])
        usage['available_bytes'] = camera_finalization_budget()-1
        monitor.sample = None
        with patch.object(monitor, '_volumes', return_value=((1, usage), (1, usage))):
            self.assertTrue(monitor.snapshot(None, 'fixture', {})['observatory']['low'])

    def test_camera_estimate_and_admission_agree_across_destination_pools(self):
        from asterielle.observatory_storage import camera_reservation

        capture = dict(total_bytes=512*1024**2, available_bytes=512*1024**2,
                       used_bytes=0, reserved_bytes=0, free_inodes=20)
        product = dict(capture, total_bytes=288*1024**2)
        monitor = ObservatoryStorage(self.root, self.root)
        pools = ((1, capture), (2, product))
        reservation = camera_reservation(*pools)
        min_products = reservation[1][1] + reservation[1][2] * 4096
        min_combined = min_products + reservation[0][1] + reservation[0][2] * 4096
        for shared, available, slots, expected in (
                (False, 90*1024**2, 20, False), (False, 172*1024**2, 20, False),
                (False, min_products-1, 20, False), (False, min_products, 5, False),
                (False, min_products, 6, True), (True, min_combined-1, 20, False),
                (True, min_combined, 8, False), (True, min_combined, 9, True),
                (False, 280*1024**2, 20, True)):
            with self.subTest(shared=shared, bytes=available, slots=slots):
                product.update(available_bytes=available, free_inodes=slots)
                volumes = ((1, capture), (1 if shared else 2, product))
                monitor.note_frame('fixture', 0, 10, 16588800, 16591680)
                with patch.object(monitor, '_volumes', return_value=volumes):
                    view = monitor.snapshot(None, 'fixture', {'seconds':10})['observatory']
                with patch('asterielle.observatory_storage.volume', side_effect=volumes):
                    if expected:
                        monitor.require_camera_integration_space(self.root)
                    else:
                        with self.assertRaises(FinalizationSpaceError):
                            monitor.require_camera_integration_space(self.root)
                self.assertEqual(view['low'], not expected)
                self.assertEqual(view['remaining_frames'] > 0, expected)
        monitor.sample = None
        with patch.object(monitor, '_volumes', side_effect=FileNotFoundError):
            self.assertEqual(monitor.snapshot(None, 'fixture', {})['observatory']['state'], 'unavailable')

    def test_finalization_capacity_and_failed_publication(self):
        estimate = integration_budget(3840, 2160, rejection_map=True)
        self.assertGreater(estimate, 141016320)
        usage = dict(available_bytes=90 * 1024**2, free_inodes=20)
        with patch('asterielle.observatory_storage.volume', return_value=(1, usage)):
            with self.assertRaisesRegex(FinalizationSpaceError, '90.0 MiB free'):
                require_capacity((self.root, estimate, 4))
        with patch('asterielle.observatory_storage.volume',
                   side_effect=[(1, dict(available_bytes=estimate, free_inodes=5)),
                                (1, dict(available_bytes=estimate, free_inodes=5))]):
            with self.assertRaisesRegex(FinalizationSpaceError, '6 free file slots'):
                require_capacity((self.root, estimate // 2, 3), (self.root, estimate // 2, 3))
        original = self.root / 'original.fits'
        original.write_bytes(b'original')
        stack = SimpleNamespace(coverage=np.zeros((100, 100)), pixel_rejection=None, accepted=1,
                                save=lambda stream, *args, **kw: stream.write(b'staged science'))
        with patch('asterielle.recorded_sky.os.link', side_effect=OSError(errno.ENOSPC, 'injected publish failure')):
            with self.assertRaises(OSError):
                recorded_sky.save_integration(stack, self.root, 'M31', None, source='recorded')
        self.assertEqual(original.read_bytes(), b'original')
        self.assertEqual((self.root / 'integrated.fits.partial').read_bytes(), b'staged science')
        self.assertFalse((self.root / 'integrated.fits').exists())
        retry = self.root / 'retry'
        retry.mkdir()
        recorded_sky.save_integration(stack, retry, 'M31', None, source='recorded')
        self.assertEqual((retry / 'integrated.fits').read_bytes(), b'staged science')
        self.assertEqual(original.read_bytes(), b'original')

    def test_request_slot_cleanup_does_not_swallow_shutdown(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from unittest.mock import sentinel

        with ObservatoryHTTPServer(('127.0.0.1', 0), BaseHTTPRequestHandler, bind_and_activate=False) as server:
            for worker_finished in (False, True):
                with self.subTest(worker_finished=worker_finished):
                    def interrupted_start(*_):
                        if worker_finished:
                            server.release_request()
                        raise KeyboardInterrupt()

                    with patch.object(ThreadingHTTPServer, 'process_request', side_effect=interrupted_start):
                        with self.assertRaises(KeyboardInterrupt):
                            server.process_request(sentinel.socket, sentinel.address)
                    if not worker_finished:
                        self.assertEqual(server.management_pending, 1)
                        server.release_request()
                    self.assertEqual(server.management_pending, 0)

            with patch.object(ThreadingHTTPServer, 'process_request', side_effect=RuntimeError('cannot start thread')):
                with self.assertRaisesRegex(RuntimeError, 'cannot start thread'):
                    server.process_request(sentinel.socket, sentinel.address)
            self.assertEqual(server.management_pending, 0)

    def test_portable_removes_unused_links_in_either_walk_order(self):
        for target_first in (False, True):
            with self.subTest(target_first=target_first):
                runtime = self.root / str(target_first)
                folder = runtime / 'bin'
                folder.mkdir(parents=True)
                for name in ('python3.14', 'idle3.14', 'python3.14-config'):
                    (folder / name).touch()
                for name, target in (('idle3', 'idle3.14'), ('pydoc3', 'pydoc3.14'),
                                     ('python3-config', 'python3.14-config'),
                                     ('python3', 'python3.14')):
                    (folder / name).symlink_to(target)
                order = sorted(folder.iterdir(), reverse=target_first)
                with patch.object(Path, 'rglob', return_value=iter(order)):
                    prune_runtime_files(runtime)
                verify_runtime_links(runtime)
                self.assertEqual({p.name for p in folder.iterdir()}, {'python3', 'python3.14'})
                (folder / 'python-dangling').symlink_to('absent')
                prune_runtime_files(runtime)
                with self.assertRaises(FileNotFoundError):
                    verify_runtime_links(runtime)


class ProcessingLifecycleTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.area = self.root / 'imaging_sessions'
        self.engine = SessionEngine(self.root, pace=lambda _: .01)
        self.addCleanup(lambda: self.engine.shutdown())
        self.id = self.engine.action(dict(action='create_simulation', confirmed_simulation=True,
                                         request_id=str(uuid4()), plan={'camera':0, 'duration_seconds':.05,
                                         'gain':None, 'count':8, 'mode':'terrestrial', 'target_id':None}))['id']

    def run_job(self, action):
        self.engine.action(dict(action=action, session_id=self.id))
        self.engine.thread.join(30)
        self.assertFalse(self.engine.thread.is_alive())

    def digest_files(self, pattern):
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.area.glob(pattern)}

    def restart(self):
        self.engine.shutdown()
        self.engine = SessionEngine(self.root)

    def test_eight_frames_three_reprocesses_keep_one_fits(self):
        self.run_job('start')
        first = self.engine.get(self.id)
        self.assertEqual(first['state'], 'complete')
        self.assertFalse(self.engine.integration)
        fits = self.digest_files('*.fits')
        self.assertEqual(len(fits), 9)
        self.assertEqual(self.digest_files('*.png'), {})
        for _ in range(3):
            self.run_job('process')
            self.assertEqual(self.engine.get(self.id)['product']['id'], first['product']['id'])
        self.restart()
        self.assertEqual(self.digest_files('*.fits'), fits)
        self.assertEqual(self.engine.get(self.id)['counts']['accepted'], first['counts']['accepted'])
        self.assertTrue(self.engine.asset(self.id, 'preview', product_id=first['product']['id']))

    def test_publication_failure_and_recovery_preserve_prior_result(self):
        self.run_job('start')
        old = self.engine.get(self.id)['product']
        retained = self.digest_files('*.fits')
        # Force a genuinely different generation without changing any originals.
        session = self.engine.sessions[self.id]
        data = self.engine.asset(self.id, 'fits') + b'different fixture output'
        new = dict(old, id=uuid4().hex, sha256=hashlib.sha256(data).hexdigest())
        new['processing'] = dict(old['processing'], sha256=new['sha256'])
        self.engine.preview_product = (self.id, new, data)
        publish = self.engine._save_product_receipt
        with patch.object(self.engine, '_save_product_receipt', side_effect=OSError(errno.ENOSPC, 'receipt not durable')):
            with self.assertRaises(OSError):
                self.engine._commit_preview(session)
        self.assertEqual(session['product']['id'], old['id'])
        self.restart()
        self.assertEqual(self.engine.get(self.id)['product']['id'], new['id'])
        self.assertTrue(all(self.digest_files('*.fits')[key] == value for key, value in retained.items()))
        self.assertIn(old['id'], {p['id'] for p in self.engine.sessions[self.id]['retained_products']})

    def test_interrupted_partial_product_is_reclaimed_by_its_owner(self):
        self.run_job('start')
        session = self.engine.sessions[self.id]
        old = session['product']
        new = dict(old, id=uuid4().hex)
        stage = self.area / self.engine._product_stage(new)
        session['pending_product'] = new
        self.engine._save(session)
        stage.write_bytes(b'incomplete regenerable scratch')
        stage.chmod(0o600)
        legacy = self.area / (uuid4().hex + '.fits')
        legacy.write_bytes(b'unclassified prior scientific artifact')
        self.restart()
        self.assertEqual(self.engine.get(self.id)['product']['id'], old['id'])
        self.assertFalse(stage.exists())
        self.assertEqual(legacy.read_bytes(), b'unclassified prior scientific artifact')
        self.assertIn('interrupted', self.engine.get(self.id)['processing_error'])

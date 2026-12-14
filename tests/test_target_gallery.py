"""Qualification for private picture storage and the catalogue rendition."""
from pathlib import Path
import tempfile
from unittest import TestCase

import numpy as np

from asterielle.target_gallery import GalleryChanged, TargetGallery, decode, render

TARGET = 'NGC7023'


class PictureGalleryTests(TestCase):
    def setUp(self):
        import cv2
        self.cv2 = cv2
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.gallery = TargetGallery(self.root)
        self.rgb = np.zeros((860, 1440, 3), np.uint8)
        self.rgb[:, :720] = (15, 32, 190)
        self.rgb[:, 720:] = (70, 140, 20)
        self.png = cv2.imencode('.png', self.rgb)[1].tobytes()

    def upload(self, revision=0, original=b'', target=TARGET):
        return self.gallery.mutate(target, dict(action='import', revision=revision, select=True,
                                 fields={'title':'Test colour chart'}), render(self.png, original, 92))

    def test_rendition_thumbnail_and_original(self):
        self.assertEqual(self.gallery.gallery(TARGET)['photo_limit'], 5)
        self.assertEqual(self.gallery.selections(), {})
        self.assertFalse((self.root/'target-gallery').exists())
        item = self.upload(original=self.png)['photos'][0]
        self.assertEqual((item['width'], item['height']), (1440, 860))
        raw,kind = self.gallery.download(item['id'], 'image')
        self.assertEqual(kind, 'image/jpeg')
        self.assertNotIn(b'Exif', raw)
        self.assertTrue(np.max(np.abs(decode(raw)[1][400, 300].astype(int)-[15,32,190]))<=3)
        thumb,_ = self.gallery.download(item['id'], 'thumb')
        self.assertEqual(decode(thumb)[1].shape[:2], (251,420))
        self.assertEqual(self.gallery.download(item['id'], 'original'), (self.png, 'image/png'))
        self.assertEqual(self.gallery.selections()[TARGET]['photos'][0]['id'], item['id'])

    def test_replace_metadata_limits_and_no_source_side_effects(self):
        state = self.upload(original=self.png)
        image, = state['photos']
        self.gallery.mutate(TARGET, dict(action='limit',revision=1,limit=1))
        with self.assertRaisesRegex(ValueError,'limit'):
            self.upload(revision=2)
        with self.assertRaises(GalleryChanged):
            self.gallery.mutate(TARGET, dict(action='delete',revision=1,id=image['id']))
        changed = self.gallery.mutate(TARGET, dict(action='replace',revision=2,id=image['id'],
            fields={'photographer':'Owner','integration':'2 h'}), render(self.png,b'',80))
        updated, = changed['photos']
        self.assertEqual(updated['id'],image['id'])
        self.assertFalse(updated['has_original'])
        self.assertIsNone(self.gallery.download(image['id'],'original'))
        self.assertEqual(changed['preferred'],image['id'])
        self.assertEqual(updated['fields']['integration'],'2 h')
        empty = self.gallery.mutate(TARGET,dict(action='delete',revision=3,id=image['id']))
        self.assertEqual((empty['mode'],empty['photos']),('none',[]))
        self.assertIsNone(self.gallery.download(image['id'],'image'))

    def test_random_reference_saved_receipts_and_identity_isolation(self):
        data = self.upload()
        receipt = dict(kind='stack',id='1'*32,product='3'*32,sha256='2'*64,synthetic=True)
        result = self.gallery.mutate(TARGET,dict(action='associate',revision=data['revision'],receipt=receipt))
        preferred = self.gallery.selections()[TARGET]
        self.assertEqual(preferred['preferred'], data['preferred'])
        self.assertEqual(len(preferred['photos']), 2)
        self.gallery.mutate(TARGET,dict(action='choose',revision=result['revision'],mode='random'))
        self.assertEqual(len(self.gallery.selections()[TARGET]['photos']),2)
        custom='CUSTOM:'+'9'*32
        independent=self.upload(target=custom)
        self.assertEqual(len(independent['photos']),1)
        self.assertNotEqual(independent['photos'][0]['id'],data['photos'][0]['id'])
        chosen=self.gallery.mutate(TARGET,dict(action='choose',revision=3,mode='reference'))
        self.assertEqual(chosen['mode'],'reference')
        self.assertEqual(chosen['photos'][1]['receipt'],receipt)
        browsable = self.gallery.selections()[TARGET]
        self.assertEqual(browsable['mode'], 'reference')
        self.assertEqual(len(browsable['photos']), 2)
        self.gallery.mutate(TARGET,dict(action='choose',revision=4,mode='none'))
        self.assertEqual(self.gallery.selections()[TARGET]['photos'],[])

    def test_stale_confirmation_preserves_replacement_and_retained_original(self):
        target = 'IC0080 NED01'
        initial = self.upload(original=self.png,target=target)
        photo, = initial['photos']
        original = self.cv2.imencode('.png', self.rgb[:, ::-1])[1].tobytes()
        new = self.gallery.mutate(target, dict(action='replace',revision=initial['revision'],id=photo['id']),
                                  render(original,original,92))
        stale = dict(action='delete',revision=initial['revision'],id=photo['id'])
        for _ in range(2):
            with self.assertRaises(GalleryChanged):
                self.gallery.mutate(target, stale)
        self.assertEqual(self.gallery.download(photo['id'],'original'), (original,'image/png'))
        self.assertNotEqual(new['photos'][0]['sha256'], photo['sha256'])
        confirmed = dict(stale,revision=new['revision'])
        self.assertEqual(self.gallery.mutate(target, confirmed)['photos'], [])
        with self.assertRaises(GalleryChanged):
            self.gallery.mutate(target, confirmed)
        for bad in ('../IC0080', 'IC0080/NED01', 'IC0080\\NED01', 'IC0080 NED01\n', 'IC0080 NED01 '):
            with self.assertRaises(ValueError):
                self.gallery.mutate(bad, dict(action='choose',revision=0,mode='none'))

    def test_selection_snapshot_during_concurrent_import(self):
        from contextlib import contextmanager

        original = self.upload(original=self.png)
        # WAL lets the second writer commit between the reader's SELECTs.
        with self.gallery.database(write=True) as db:
            self.assertEqual(db.execute('PRAGMA journal_mode=WAL').fetchone()[0], 'wal')
        writer = self

        class ConcurrentReader(TargetGallery):
            @contextmanager
            def database(self):
                with super().database() as db:
                    class Reader:
                        def execute(self, query):
                            if 'FROM photos JOIN choices' in query:
                                writer.upload(target='NGC0224')
                            return db.execute(query)
                    yield Reader()

        before = ConcurrentReader(self.root).selections()
        self.assertEqual(set(before), {TARGET})
        after = self.gallery.selections()
        self.assertEqual(set(after), {TARGET, 'NGC0224'})
        self.assertEqual(before[TARGET], after[TARGET])
        self.assertEqual(after[TARGET]['preferred'], original['preferred'])
        self.assertEqual(self.gallery.download(original['preferred'], 'original')[0], self.png)

    def test_reject_malformed_oversized_and_symlink_storage(self):
        with self.assertRaises(ValueError):
            decode(b'<html>')
        with self.assertRaises(ValueError):
            decode(self.png+b'trailing')
        oversize=bytearray(self.png)
        oversize[16:20]=(100_000).to_bytes(4,'big')
        with self.assertRaisesRegex(ValueError,'megapixels'):
            decode(bytes(oversize))
        with self.assertRaisesRegex(ValueError,'still PNG'):
            decode(self.png[:33]+b'\0\0\0\0acTL\0\0\0\0'+self.png[33:])
        (self.root/'target-gallery').symlink_to(self.root)
        with self.assertRaises(OSError):
            self.gallery.gallery(TARGET)
        self.assertFalse((self.root/'photos.sqlite3').exists())

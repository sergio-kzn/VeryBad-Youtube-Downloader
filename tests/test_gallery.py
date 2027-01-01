import base64
import io
import shutil
import subprocess
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from PIL import Image

import app_paths
from downloader import DownloadEngine
from site_limit import site_limiter
from webapp_bridge import Api
from webapp_cache import cache_filename, thumbnail_cache_key


BASE = 'https://i.ytimg.com/vi/fixture/'


def jpeg(width, height):
    stream = io.BytesIO()
    Image.new('RGB', (width, height)).save(stream, 'JPEG')
    return stream.getvalue()


class GalleryTest(unittest.TestCase):
    def setUp(self):
        cache = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(app_paths, 'THUMB_CACHE_DIR', cache))
        self.original = self.enterContext(patch('urllib.request.urlopen'))
        self.small = jpeg(120, 90)
        self.original.return_value.__enter__.return_value.read.return_value = self.small
        self.task = SimpleNamespace(thumbnail='cover')
        self.engine = DownloadEngine.__new__(DownloadEngine)
        self.engine._lock = threading.Lock()
        self.engine.tasks = {'video': self.task}
        self.engine.config = Mock()
        self.engine.save_state = Mock()
        self.request = self.engine.config.request
        self.api = Api(Mock(_engine=self.engine))
        self.api._thumb_mem = {}

    def fetch(self, url, width=120, height=90):
        self.task.thumbnail_variants = self.engine._extract_thumbnail_variants({
            'thumbnails': [{'url': url, 'width': width, 'height': height}]})
        return self.api.get_thumbnail_variant('video', 0)

    def pixels(self, result):
        self.assertTrue(result['ok'])
        return base64.b64decode(result['data_url'].split(',', 1)[1])

    def test_larger_frame_selected_and_cached_without_changing_original(self):
        large = jpeg(1280, 720)
        observed = []

        def respond(*args, **kwargs):
            observed.append((self.engine._lock.locked(), site_limiter.active))
            return Mock(status_code=200, content=large)

        self.request.side_effect = respond
        active = site_limiter.active
        result = self.fetch(BASE + '1.jpg')
        self.assertEqual(observed, [(False, active + 1)])
        self.assertEqual(site_limiter.active, active)
        self.assertEqual(self.pixels(result), large)
        self.assertEqual(self.task.thumbnail, 'cover')
        self.assertEqual(self.task.thumbnail_variants[0]['url'], BASE + '1.jpg')
        self.assertFalse(self.api.set_thumbnail_variant('video', 0, BASE + 'hq2.jpg')['ok'])
        self.assertTrue(self.api.set_thumbnail_variant('video', 0, result['larger_url'])['ok'])
        self.assertEqual(self.task.thumbnail, BASE + 'maxres1.jpg')
        self.api._thumb_mem.clear()
        self.assertEqual(self.pixels(self.api.get_thumbnail('video')), large)
        self.assertEqual(self.pixels(self.api.get_thumbnail_variant('video', 0)), large)
        self.request.assert_called_once_with('GET', BASE + 'maxres1.jpg', timeout=5)
        self.original.assert_not_called()

    def test_stale_small_frame_in_cache_is_replaced_for_gallery_and_selection(self):
        large = jpeg(1280, 720)
        self.request.return_value = Mock(status_code=200, content=large)
        for variant in ('1', ''):
            key = thumbnail_cache_key('video', BASE + 'maxres1.jpg', variant)
            (app_paths.THUMB_CACHE_DIR / cache_filename(key)).write_bytes(self.small)
        result = self.fetch(BASE + '1.jpg')
        self.assertEqual(self.pixels(result), large)
        self.api.set_thumbnail_variant('video', 0, result['larger_url'])
        self.api._thumb_mem.clear()
        self.assertEqual(self.pixels(self.api.get_thumbnail('video')), large)
        self.request.assert_called_once()

    def test_webp_with_missing_size_and_small_placeholder_uses_hq(self):
        hq = jpeg(480, 360)
        self.request.side_effect = [Mock(status_code=200, content=self.small),
                                    Mock(status_code=200, content=hq)]
        result = self.fetch('https://i.ytimg.com/vi_webp/fixture/2.webp', 0, 0)
        self.assertEqual(self.pixels(result), hq)
        self.assertEqual(self.request.call_args_list, [
            call('GET', BASE + 'maxres2.jpg', timeout=5),
            call('GET', BASE + 'hq2.jpg', timeout=5)])
        self.original.assert_not_called()

    def test_missing_broken_or_unreachable_candidates_keep_original_and_retry(self):
        url = BASE + '3.jpg?size=small'
        self.request.side_effect = [Mock(status_code=404), TimeoutError(),
                                    Mock(status_code=200, content=b'bad'), Mock(status_code=404),
                                    Mock(status_code=200, content=jpeg(1280, 720))]
        for _ in range(2):
            result = self.fetch(url)
            self.assertEqual(self.pixels(result), self.small)
            self.assertNotIn('larger_url', result)
        self.assertEqual(self.original.call_args.args[0].full_url, url)
        self.assertEqual(self.fetch(url)['larger_url'], BASE + 'maxres3.jpg')

    def test_busy_connections_do_not_block_original(self):
        with patch('webapp_bridge.site_limiter') as limiter:
            limiter.acquire.return_value = False
            self.assertEqual(self.pixels(self.fetch(BASE + '1.jpg')), self.small)
            limiter.release.assert_not_called()
        self.request.assert_not_called()

    def test_no_downgrade_or_probes_for_unrelated_images(self):
        for url in (BASE + 'default.jpg', BASE + 'hq720.webp', BASE + 'maxres1.jpg',
                    'https://example.invalid/vi/fixture/1.jpg'):
            self.assertTrue(self.fetch(url)['ok'])
        self.fetch(BASE + '2.jpg', 1280, 720)
        self.request.assert_not_called()
        self.request.return_value.status_code = 404
        self.fetch(BASE + 'sd3.jpg', 640, 480)
        self.request.assert_called_once_with('GET', BASE + 'maxres3.jpg', timeout=5)

    @unittest.skipUnless(shutil.which('node'), 'node is unavailable')
    def test_gallery_displays_and_selects_returned_image(self):
        subprocess.run(['node', 'tests/gallery.js'], cwd=Path(__file__).resolve().parents[1],
                       check=True, timeout=10)

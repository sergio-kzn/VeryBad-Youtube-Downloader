import json
import shutil
import subprocess
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from downloader import DownloadTask
from webapp_bridge import Api


class SubtitleMenuTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('youtube_auth2.cookies_present', return_value=False))
        self.task = DownloadTask('fixture', 'https://example.invalid', 'Title',
                                 'Channel', 90, '', [], status='completed')
        self.engine = SimpleNamespace(_lock=threading.RLock(), config={},
                                      tasks={'fixture': self.task})
        self.api = Api(SimpleNamespace(_engine=self.engine))

    def menu(self):
        items = self.api.get_context_menu('fixture')['items']
        return {item['id']: item for item in items if not item['separator']}

    def save(self, code, ext, text):
        path = self.root / f'fixture.{code}.{ext}'
        path.write_text(text, encoding='utf-8-sig' if text else 'utf-8')
        self.task.downloaded_subtitles[code] = str(path)
        return path

    def test_visible_even_without_tracks_and_independent_of_vot(self):
        menu = self.menu()
        self.assertFalse(menu['show_subtitles']['enabled'])
        self.assertFalse(menu['download_subtitles']['enabled'])
        self.assertTrue(menu['vot_subtitles']['enabled'])
        self.engine.config['subtitles.vot.enabled'] = False
        self.task.available_subtitles = [{'code': 'en-GB', 'auto': True}]
        menu = self.menu()
        self.assertNotIn('vot_subtitles', menu)
        self.assertFalse(menu['show_subtitles']['enabled'])
        self.assertTrue(menu['download_subtitles']['enabled'])
        self.assertEqual(menu['download_subtitles']['languages'][0]['code'], 'en-GB')
        self.task.status = 'fetching'
        self.assertFalse(self.menu()['download_subtitles']['enabled'])
        self.task.subtitles_only = True
        self.assertNotIn('download_subtitles', self.menu())

    def test_local_only_files_and_stale_menu(self):
        path = self.save('ru', 'vot.srt', '1\n00:00:00,000 --> 00:00:01,000\nТекст')
        self.save('de', 'vtt', '')
        self.save('fr', 'txt', 'not a subtitle')
        menu = self.menu()
        self.assertTrue(menu['show_subtitles']['enabled'])
        self.assertFalse(menu['download_subtitles']['enabled'])
        self.assertNotIn(str(self.root), str(menu))
        self.assertEqual([o['code'] for o in menu['show_subtitles']['languages']], ['ru'])
        self.assertEqual(self.api.get_subtitle_text('fixture', 'ru')['text'], 'Текст')
        self.assertFalse(self.api.get_subtitle_text('fixture', str(path))['ok'])
        self.assertFalse(self.api.get_subtitle_text('other', 'ru')['ok'])
        path.unlink()
        self.assertFalse(self.api.get_subtitle_text('fixture', 'ru')['ok'])
        self.assertFalse(self.menu()['show_subtitles']['enabled'])

    def test_language_choices_and_text_formats(self):
        self.task.available_subtitles = [{'code': 'ru-orig', 'auto': True},
                                         {'code': 'ru'}, {'code': 'en-GB', 'auto': True}]
        for code, ext, content, expected in [
            ('ru', 'vtt', 'WEBVTT\n\n00:00.000 --> 00:01.000\n<c>А &amp; Б</c>\n\n'
                          '00:01.000 --> 00:02.000\nВ', 'А & Б\nВ'),
            ('fr', 'ass', r'Dialogue: 0,1,2,3,4,5,6,7,8,{\i1}A, B\NC', 'A, B\nC'),
            ('de', 'ttml', '<tt><p>Ein<br/>Test</p></tt>', 'Ein\nTest'),
            ('es', 'json3', '{"events":[{"segs":[{"utf8":"Hola"}]}]}', 'Hola'),
        ]:
            with self.subTest(ext=ext):
                self.save(code, ext, content)
                self.assertEqual(self.api.get_subtitle_text('fixture', code)['text'], expected)
        menu = self.menu()
        self.assertEqual(len(menu['show_subtitles']['languages']), 4)
        options = menu['download_subtitles']['languages']
        self.assertEqual([o['code'] for o in options], ['ru', 'en-GB'])
        self.assertEqual([o['downloaded'] for o in options], [True, False])
        self.save('es', 'json3', 'broken')
        self.assertFalse(self.api.get_subtitle_text('fixture', 'es')['ok'])

    @unittest.skipUnless(shutil.which('node'), 'node is unavailable')
    def test_menu_clicks_use_selected_language(self):
        cases = []
        for lang in (None, 'en', 'ru'):
            if lang:
                self.task.available_subtitles.append({'code': lang})
                self.save(lang, 'srt', '1\n00:00:00,000 --> 00:00:01,000\nTest')
            menu = self.menu()
            cases.append([menu['show_subtitles'], menu['download_subtitles']])
        root = Path(__file__).parents[1]
        subprocess.run(['node', 'tests/subtitle_menu.js'], cwd=root,
                       input=json.dumps(cases), text=True, check=True)

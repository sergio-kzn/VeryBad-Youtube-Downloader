import json
import shutil
import subprocess
import sys
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from yt_dlp.utils import DownloadError

import app_paths
from config import Config
from download_state import DownloadStateStore
from downloader import (
    DownloadEngine, DownloadTask, Downloader, _is_age_restricted_error,
    _is_fatal_download_error, _get_system_date_format,
    build_download_filename, subtitle_language_options,
    resolve_subtitle_language,
)
from webapp_bridge import Api, Bridge, _task_to_dict


class IsolatedWebEngineTest(unittest.TestCase):
    def setUp(self):
        self.state_path = app_paths.STATE_PATH
        before = self._state_info()
        self.addCleanup(lambda: self.assertEqual(before, self._state_info()))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.patches = []
        for name in ("DATA_DIR", "CONFIG_PATH", "STATE_PATH", "ARCHIVE_PATH",
                     "NOTIFICATIONS_PATH", "THUMB_CACHE_DIR", "AVATAR_CACHE_DIR",
                     "SUBTITLES_DIR"):
            path = self.root if name == "DATA_DIR" else self.root / getattr(app_paths, name).name
            item = patch.object(app_paths, name, path)
            item.start()
            self.patches.append(item)
            self.addCleanup(item.stop)
        self.config = Config()
        self.config.set("download_dir", str(self.root / "videos"))
        self.config.save()

    def _state_info(self):
        if not self.state_path.exists():
            return None
        st = self.state_path.stat()
        return st.st_mtime_ns, st.st_size

    @staticmethod
    def task(title="Episode", video_id="BaW_jenozKc", status="pending"):
        return DownloadTask(video_id,
                            f"https://www.youtube.com/watch?v={video_id}",
                            title, "Channel", 90, "", [], status=status)

    def test_probe_result_is_serialized_with_file_identity(self):
        task = self.task(status="completed")
        file_path = self.root / "probe.mp4"
        file_path.write_bytes(b"fixture")
        stat = file_path.stat()
        task.file_path = str(file_path)
        task.probe_state = "error"
        task.probe_text = "video damaged"
        task.probe_repairable = True
        task.probe_repair_kind = "video"
        task.probe_file_identity = {"path": str(file_path), "size": stat.st_size,
                                    "mtime_ns": stat.st_mtime_ns}
        engine = DownloadEngine(self.config)
        engine.tasks[task.video_id] = task
        engine.save_state()
        saved = DownloadStateStore(app_paths.STATE_PATH).load()[0]
        self.assertEqual(saved["probe_state"], "error")
        self.assertEqual(saved["probe_file_identity"]["mtime_ns"], stat.st_mtime_ns)
        restored = DownloadEngine(self.config)
        with patch.object(restored, "start_worker"):
            restored.restore_state()
        self.assertEqual(restored.tasks[task.video_id].probe_state, "error")
        self.assertTrue(restored.tasks[task.video_id].probe_repairable)

    def test_engine_events_use_callback_listeners(self):
        engine = DownloadEngine(self.config)
        received = []
        engine.add_listener("task_completed", lambda name, payload:
                            received.append((name, payload)))
        engine.emit("task_completed", {"video_id": "vid", "status": "completed"})
        self.assertEqual(received, [(
            "task_completed", {"video_id": "vid", "status": "completed"})])

    def test_state_restores_valid_tasks_and_ignores_invalid_records(self):
        good = self.task()
        app_paths.STATE_PATH.write_text(json.dumps({"tasks": [
            {"video_id": "bad", "url": "bad", "progress": {"invalid": True}},
            {"video_id": good.video_id, "url": good.url, "title": good.title,
             "progress": None},
        ]}), encoding="utf-8")
        engine = DownloadEngine(self.config)
        with patch.object(engine, "start_worker"):
            engine.restore_state()
        self.assertEqual(list(engine.tasks), [good.video_id])
        self.assertEqual(engine.tasks[good.video_id].progress, 0)

    def test_overlapping_state_saves_keep_the_latest_snapshot(self):
        engine = DownloadEngine(self.config)
        task = self.task()
        engine.tasks[task.video_id] = task
        first_write = threading.Event()
        release = threading.Event()
        store = engine._state_store
        write = store._write_atomic

        def delayed(payload):
            if payload["tasks"]:
                first_write.set()
                self.assertTrue(release.wait(2))
            write(payload)

        with patch.object(store, "_write_atomic", side_effect=delayed):
            first = threading.Thread(target=engine.save_state)
            first.start()
            try:
                self.assertTrue(first_write.wait(2))
                with engine._lock:
                    engine.tasks.clear()
                second = threading.Thread(target=engine.save_state)
                second.start()
            finally:
                release.set()
            first.join(2)
            second.join(2)
        self.assertFalse(first.is_alive() or second.is_alive())
        self.assertEqual(store.load(), [])

    def test_restored_live_task_and_retry_wake_the_worker(self):
        task = self.task(status="waiting_live")
        task.is_live = True
        DownloadStateStore().save({task.video_id: task})
        engine = DownloadEngine(self.config)
        with patch.object(engine, "start_worker") as start:
            engine.restore_state()
            start.assert_called_once()
            restored = engine.tasks[task.video_id]
            with patch.object(engine, "_fetch_video_info",
                              return_value=(restored.video_id, {})):
                engine._check_live_thread(restored)
            self.assertEqual(restored.status, "pending")
            self.assertFalse(restored.queued)
            restored.status = "error"
            restored.qualities = [{"quality": "1080p"}]
            start.reset_mock()
            self.assertTrue(engine.retry_task(restored.video_id))
            start.assert_called_once()

    def test_shutdown_preserves_pause_and_live_queue_intent(self):
        paused = self.task()
        paused.pause()
        paused._thread = Mock()
        paused._thread.is_alive.return_value = True
        live = self.task(video_id="aqz-KE-bpKQ", status="waiting_live")
        live.is_live = live.queued = True
        engine = DownloadEngine(self.config)
        engine.tasks = {task.video_id: task for task in (paused, live)}
        engine.begin_shutdown()
        self.assertFalse(paused._stop_event.is_set())
        engine.save_state()
        restored = DownloadEngine(self.config)
        with patch.object(restored, "start_worker"):
            restored.restore_state()
        self.assertEqual(restored.tasks[paused.video_id].status, "paused")
        self.assertTrue(restored.tasks[live.video_id].queued)

    def test_config_migration_preserves_user_fields_and_validates_proxy(self):
        app_paths.CONFIG_PATH.write_text(
            '{"_schema_version":null,"proxy":null,"extra":123}',
            encoding="utf-8")
        config = Config()
        self.assertEqual(config.get("extra"), 123)
        self.assertEqual(config.get_proxy_args(), "")
        config.set("proxy.mode", "custom")
        config.set("proxy.address", "localhost")
        config.set("proxy.port", "nope")
        self.assertIsNone(config.get_proxy_url())
        config.set("proxy.port", "8080")
        config.set("proxy.auth", True)
        config.set("proxy.username", "user@example.com")
        config.set("proxy.password", "test:/#")
        self.assertIn("user%40example.com:test%3A%2F%23@", config.get_proxy_url())

    def test_filename_template_fields_and_local_date_format(self):
        task = self.task("Episode: 10%")
        task.selected_quality = "1080p"
        self.config.set("filename_template", "{video_id}-{quality}-{height}-{title}")
        self.assertEqual(build_download_filename(task, self.config),
                         "BaW_jenozKc-1080p-1080-Episode_ 10%.mp4")
        with patch("downloader._get_system_date_format", return_value="%d.%m.%Y"):
            localized = self.task("Localized")
        from datetime import datetime
        self.assertEqual(localized.filename_date,
                         datetime.now().strftime("%d.%m.%Y"))
        self.assertTrue(_get_system_date_format())

    def test_integrity_purge_removes_only_the_current_result(self):
        download = Downloader(self.task(), self.config, None)
        videos = self.root / "videos"
        current = videos / "Episode.mp4"
        foreign = videos / "Episode.notes.txt"
        old = videos / "Episode.webm"
        for path in (current, foreign, old):
            path.write_bytes(b"fixture")
        self.assertFalse(download._purge_failed_download(
            old, {old.name.casefold()}))
        self.assertTrue(download._purge_failed_download(current, set()))
        self.assertTrue(foreign.exists() and old.exists())
        self.assertFalse(current.exists())

    def test_cookie_copy_is_removed_after_completion(self):
        import youtube_auth2

        cookie_path = self.root / "youtube_cookies.txt"
        cookie_path.write_text("synthetic", encoding="utf-8")
        finished = Mock()
        download = Downloader(self.task(), self.config, finished)

        def run_impl():
            self.assertIsNotNone(download._cookie_copy)
            self.assertTrue(download._cookie_copy.is_file())

        with patch.object(youtube_auth2, "cookies_present", return_value=True), \
                patch.object(download, "_run_impl", side_effect=run_impl):
            download.run()
        finished.assert_called_once_with(download.task)
        self.assertEqual(list(self.root.glob("ytdl_cookies_*.txt")), [])

    def test_preempted_download_returns_to_queue(self):
        task = self.task(status="downloading")
        task.preempt_to_queue = True
        task.stop()
        Downloader(task, self.config, None)._finalize_cancelled()
        self.assertTrue(task.queued)
        self.assertFalse(task._stop_event.is_set())

    def test_local_media_download_saves_the_produced_file_and_archive(self):
        class QuietHandler(SimpleHTTPRequestHandler):
            def log_message(self, *_args):
                pass

        fixture_dir = Path(__file__).parents[1] / "resources" / "ffmpeg"
        handler = partial(QuietHandler, directory=str(fixture_dir))
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                task = self.task("Local fixture")
                task.url = (f"http://127.0.0.1:{server.server_port}/"
                            "probe_test.mp4")
                task.status = "downloading"
                finished = Mock()
                Downloader(task, self.config, finished).run()
                self.assertEqual(task.status, "completed", task.error_message)
                self.assertEqual(Path(task.file_path).name,
                                 "Channel - Local fixture.mp4")
                self.assertEqual(Path(task.file_path).read_bytes(),
                                 (fixture_dir / "probe_test.mp4").read_bytes())
                self.assertIn("generic probe_test",
                              app_paths.ARCHIVE_PATH.read_text(encoding="utf-8"))
                finished.assert_called_once_with(task)
            finally:
                server.shutdown()
                thread.join(2)

    def test_scheduler_rejects_duplicate_launch_and_bad_output_directory(self):
        engine = DownloadEngine(self.config, max_concurrent=2)
        task = self.task()
        task.queued = True
        engine.tasks[task.video_id] = task
        with patch("downloader.Downloader", side_effect=FileExistsError("bad directory")):
            engine._start_download(task)
        self.assertEqual(task.status, "error")
        self.assertEqual(engine._active_count, 0)
        task.status = "pending"
        task._thread = Mock()
        task._thread.is_alive.return_value = True
        with patch("downloader.Downloader") as downloader:
            self.assertFalse(engine.start_now(task.video_id))
            engine._start_download(task)
        downloader.assert_not_called()

    def test_failed_youtube_access_pauses_queue_with_resumable_parts(self):
        engine = DownloadEngine(self.config)
        failing = self.task(status="downloading")
        waiting = self.task(video_id="07e7mt4NWg8")
        waiting.queued = True
        engine.tasks.update({failing.video_id: failing, waiting.video_id: waiting})
        download = Downloader(failing, self.config, engine._on_complete,
                              pause_queue=engine.pause_all)
        part = download._download_dir / "video.f399.mp4.part"
        part.write_bytes(b"partial")
        with patch.object(download, "_get_ydl_opts",
                          side_effect=DownloadError("HTTP Error 429: Too Many Requests")):
            download.run()
        self.assertEqual(engine.pause_reason, "youtube_rate_limit")
        self.assertTrue(engine.global_paused)
        self.assertEqual(failing.status, "paused")
        self.assertEqual(waiting.status, "pending")
        self.assertEqual(part.read_bytes(), b"partial")

    def test_startup_cleanup_only_removes_known_temporary_files(self):
        legacy = self.root / "system-temp"
        legacy.mkdir()
        abandoned = [self.root / "ytdl_cookies_abcd_123.txt",
                     self.root / "config_abcd_123.tmp",
                     self.root / "dlstate_abcd_123.tmp",
                     self.root / "archive_abcd_123.tmp",
                     legacy / "ytdl_cookies_abcd_123.txt"]
        keep = [self.root / "youtube_cookies.txt",
                self.root / "Episode.mp4.part",
                self.root / "ytdl_cookies_backup.txt",
                legacy / "config_abcd_123.tmp"]
        for path in abandoned + keep:
            path.write_bytes(b"fixture")
        self.assertEqual(app_paths.cleanup_abandoned_temporary_files(
            legacy_directory=legacy), 5)
        self.assertTrue(all(not path.exists() for path in abandoned))
        self.assertTrue(all(path.exists() for path in keep))

    def test_repair_retry_restores_queue_and_rate_limit(self):
        engine = DownloadEngine(self.config)
        source = self.task(status="completed")
        source.file_path = str(self.root / "source.mp4")
        Path(source.file_path).write_bytes(b"source")
        engine.tasks[source.video_id] = source
        with patch.object(engine, "start_worker"):
            engine.repair_task(source.video_id, "video")
            task = engine.tasks[source.video_id + "::repair"]
            for status in ("cancelled", "pending"):
                task.cancel()
                task.status = status
                task.queued = False
                self.assertTrue(engine.repair_task(source.video_id, "video"))
                self.assertTrue(task.queued)
                self.assertFalse(task._stop_event.is_set())
        task.status = "downloading"
        task.media_stage = "checking"
        worker = Downloader(task, self.config, None, pause_queue=engine.pause_all)
        with patch.object(worker, "_repair_video", side_effect=DownloadError("HTTP Error 429")):
            worker.run()
        self.assertEqual(engine.pause_reason, "youtube_rate_limit")
        self.assertEqual(task.status, "paused")
        self.assertEqual(task.media_stage, "")

    def test_removed_repair_cannot_publish(self):
        engine = DownloadEngine(self.config)
        source = self.task(status="completed")
        source.file_path = str(self.root / "source.mp4")
        original = Path(source.file_path)
        original.write_bytes(b"source")
        engine.tasks[source.video_id] = source
        with patch.object(engine, "start_worker"):
            engine.repair_task(source.video_id, "video")
        task = engine.tasks.pop(source.video_id + "::repair")
        result = self.root / "result.mp4"
        result.write_bytes(b"candidate")
        with self.assertRaises(OSError):
            engine._publish_repair(task, source, result, original)
        self.assertEqual(original.read_bytes(), b"source")

    def test_failed_repair_is_requeued_using_same_task(self):
        engine = DownloadEngine(self.config)
        source = self.task(status="completed")
        source_path = self.root / "source.mp4"
        source_path.write_bytes(b"source")
        source.file_path = str(source_path)
        source.repair_feedback_code = "repair_failed"
        engine.tasks[source.video_id] = source
        key = source.video_id + "::repair"
        donor = self.task(video_id=key, status="error")
        donor.download_base = "repair-base"
        donor.download_directory = str(self.root / "videos")
        repair_part = self.root / "videos" / "repair-base.f137.mp4.part"
        repair_part.parent.mkdir(parents=True, exist_ok=True)
        repair_part.write_bytes(b"repair-partial")
        donor.error_message = "previous failure"
        engine.tasks[key] = donor
        with patch.object(engine, "start_worker"):
            self.assertTrue(engine.repair_task(source.video_id, "video"))
        self.assertIs(engine.tasks[key], donor)
        self.assertEqual(donor.status, "pending")
        self.assertTrue(donor.queued)
        self.assertEqual(donor.download_base, "repair-base")
        self.assertEqual(source.repair_feedback_code, "")
        repair_downloader = Downloader(donor, self.config, None)
        options = repair_downloader._get_ydl_opts("auto")
        self.assertTrue(options.get("continuedl"))
        self.assertIn("bestvideo", options["format"])
        self.assertNotIn("bestaudio", options["format"])
        self.assertNotIn("download_archive", options)
        self.assertEqual(repair_part.read_bytes(), b"repair-partial")

    def test_mark_and_delete_failure_shows_localized_toast_and_keeps_task(self):
        engine = DownloadEngine(self.config)
        task = self.task(status="completed")
        task.file_path = str(self.root / "missing.mp4")
        engine.tasks[task.video_id] = task
        engine.save_state = Mock()
        bridge = SimpleNamespace(
            _engine=engine, _deletion_after_mark={task.video_id},
            _deletion_snapshots={}, _notifications=SimpleNamespace(notify=Mock()),
            _js_call=Mock(), _push_snapshot=Mock(), _queue_status_meta=Mock(),
            _marker2=None,
        )
        api = Api(bridge)
        with patch.object(engine, "remove_archive_entry") as remove_archive:
            api._yt2_finished(task.video_id, True, "", "test-account")
        self.assertTrue(task.watched_on_youtube)
        self.assertIn(task.video_id, engine.tasks)
        remove_archive.assert_not_called()
        engine.save_state.assert_called_once()
        bridge._push_snapshot.assert_called_once_with(force=True)
        self.assertTrue(any("Dialogs.toast" in call.args[0]
                            for call in bridge._js_call.call_args_list))
        locales = json.loads((Path(__file__).parents[1] / "locales/en.json")
                             .read_text(encoding="utf-8"))
        self.assertIn("Отмечено просмотренным, но файл не удалось удалить.",
                      locales)

    def test_mark_and_delete_success_removes_file_without_failure_toast(self):
        engine = DownloadEngine(self.config)
        task = self.task(status="completed")
        file_path = self.root / "completed.mp4"
        file_path.write_bytes(b"fixture")
        task.file_path = str(file_path)
        engine.tasks[task.video_id] = task
        engine.save_state = Mock()
        bridge = SimpleNamespace(
            _engine=engine, _deletion_after_mark={task.video_id},
            _deletion_snapshots={}, _notifications=SimpleNamespace(notify=Mock()),
            _js_call=Mock(), _push_snapshot=Mock(), _queue_status_meta=Mock(),
            _marker2=None,
        )
        api = Api(bridge)
        with patch.object(engine, "remove_archive_entry") as remove_archive:
            api._yt2_finished(task.video_id, True, "", "test-account")
        self.assertFalse(file_path.exists())
        self.assertNotIn(task.video_id, engine.tasks)
        remove_archive.assert_called_once_with(task.video_id)
        self.assertEqual(engine.save_state.call_count, 2)
        self.assertFalse(any("Dialogs.toast" in item.args[0]
                             for item in bridge._js_call.call_args_list))

    def test_delete_files_preserves_task_and_archive_when_target_missing(self):
        engine = DownloadEngine(self.config)
        task = self.task(status="completed")
        task.file_path = str(self.root / "missing.mp4")
        engine.tasks[task.video_id] = task
        api = Api(SimpleNamespace(_engine=engine))
        with patch.object(engine, "remove_archive_entry") as remove_archive:
            result = api._delete_files([task.video_id])
        self.assertFalse(result["ok"])
        self.assertIn(task.video_id, engine.tasks)
        remove_archive.assert_not_called()

    def test_probe_repair_refusal_returns_stable_actionable_code(self):
        task = self.task(status="completed")
        task.file_path = str(self.root / "missing.mp4")
        task.probe_state = "error"
        task.probe_repairable = True
        task.probe_repair_kind = "video"
        engine = SimpleNamespace(
            _lock=threading.RLock(), tasks={task.video_id: task},
            config=SimpleNamespace(get=lambda _key, default=None: default),
            repair_task=Mock(return_value=True),
            re_download_task=Mock(return_value=True),
        )
        api = Api(SimpleNamespace(_engine=engine))
        result = api.context_action(task.video_id, "probe_repair_go", kind="video")
        self.assertEqual(result, {"ok": False, "code": "repair_source_missing"})
        engine.repair_task.assert_not_called()

    def test_background_repair_error_is_copied_to_source_snapshot(self):
        source = self.task(status="completed")
        service = self.task(video_id=source.video_id + "::repair", status="error")
        service.repair_source_id = source.video_id
        engine = SimpleNamespace(
            _lock=threading.RLock(), tasks={source.video_id: source,
                                            service.video_id: service},
            save_state=Mock(),
        )
        bridge = SimpleNamespace(
            _engine=engine, _push_snapshot=Mock(),
            _notifications=SimpleNamespace(notify=Mock()),
        )
        Bridge._on_task_completed(bridge, "task_completed",
                                  {"video_id": service.video_id, "status": "error"})
        self.assertEqual(source.repair_feedback_code, "repair_failed")
        self.assertEqual(_task_to_dict(source)["repair_feedback_code"], "repair_failed")
        bridge._push_snapshot.assert_called_once_with(force=True)

    def test_repair_feedback_survives_state_round_trip(self):
        task = self.task(status="completed")
        file_path = self.root / "completed.mp4"
        file_path.write_bytes(b"fixture")
        task.file_path = str(file_path)
        task.repair_feedback_code = "repair_failed"
        engine = DownloadEngine(self.config)
        engine.tasks[task.video_id] = task
        engine.save_state()
        saved = DownloadStateStore(app_paths.STATE_PATH).load()[0]
        self.assertEqual(saved["repair_feedback_code"], "repair_failed")
        restored = DownloadEngine(self.config)
        with patch.object(restored, "start_worker"):
            restored.restore_state()
        self.assertEqual(restored.tasks[task.video_id].repair_feedback_code,
                         "repair_failed")

    def test_repair_feedback_has_visible_localized_table_and_card_renderers(self):
        root = Path(__file__).parents[1]
        table = (root / "webapp/js/table.js").read_text(encoding="utf-8")
        cards = (root / "webapp/js/cards.js").read_text(encoding="utf-8")
        locales = json.loads((root / "locales/en.json").read_text(encoding="utf-8"))
        message = "Исправление не завершилось. Повторите «Исправить»: задача ремонта сохранена для повтора."
        self.assertIn("t.repair_feedback_code === 'repair_failed'", table)
        self.assertIn("task.repair_feedback_code === 'repair_failed'", cards)
        self.assertIn(message, table)
        self.assertIn(message, cards)
        self.assertIn(message, locales)

    def test_probe_repair_menu_and_execution_require_current_repairable_file(self):
        task = self.task(status="completed")
        file_path = self.root / "probe.mp4"
        file_path.write_bytes(b"fixture")
        task.file_path = str(file_path)
        task.probe_state = "error"
        task.probe_repairable = True
        task.probe_repair_kind = "video"
        engine = SimpleNamespace(
            _lock=threading.RLock(), tasks={task.video_id: task},
            config=SimpleNamespace(get=lambda _key, default=None: default),
            repair_task=Mock(return_value=True),
            re_download_task=Mock(return_value=True),
        )
        api = Api(SimpleNamespace(_engine=engine))
        with patch("youtube_auth2.cookies_present", return_value=False):
            items = api.get_context_menu(task.video_id)["items"]
        self.assertIn("probe_repair", [item.get("id") for item in items])
        task.probe_repairable = False
        self.assertFalse(api.context_action(task.video_id, "probe_repair")["ok"])
        self.assertFalse(api.context_action(
            task.video_id, "probe_repair_go", kind="video")["ok"])
        engine.repair_task.assert_not_called()
        task.probe_repairable = True
        self.assertEqual(api.context_action(task.video_id, "probe_repair")["kind"],
                         "video")
        self.assertTrue(api.context_action(
            task.video_id, "probe_repair_go", kind="video")["ok"])
        engine.repair_task.assert_called_once_with(task.video_id, "video")
        file_path.unlink()
        self.assertFalse(api.context_action(task.video_id, "probe_repair")["ok"])

    def test_subtitle_language_choices_and_resolution(self):
        available = [{"code": "ru-orig", "auto": True},
                     {"code": "ru", "auto": False},
                     {"code": "en-GB", "auto": True}]
        options = subtitle_language_options(available)
        self.assertEqual([item["code"] for item in options], ["ru", "en-GB"])
        self.assertEqual(resolve_subtitle_language(available, "en"), "en-GB")
        self.assertEqual(resolve_subtitle_language(available, "de"), "")

    def test_fatal_error_classification_does_not_match_network_errors(self):
        self.assertTrue(_is_fatal_download_error(
            "This video is age-restricted and only available on YouTube"))
        self.assertTrue(_is_age_restricted_error("confirm your age"))
        self.assertFalse(_is_fatal_download_error("HTTP Error 503"))

    def test_filter_module_keeps_probe_checks_in_active_and_completed(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is unavailable")
        script = """
const Filter = require(process.argv[1]);
const checking = {status:'completed', probe_state:'checking'};
const failed = {status:'completed', probe_state:'error'};
console.log(JSON.stringify([Filter.memberships(checking), Filter.memberships(failed)]));
"""
        filter_path = Path(__file__).parents[1] / "webapp/js/filter.js"
        result = subprocess.run([node, "-e", script, str(filter_path)],
                                capture_output=True, text=True, check=True)
        memberships = json.loads(result.stdout)
        self.assertEqual(set(memberships[0]), {"all", "active", "completed"})
        self.assertEqual(set(memberships[1]), {"all", "completed", "error"})

    def test_application_modules_import_without_pyside(self):
        script = """
import sys
sys.modules['PySide6'] = None
import downloader, notifications2, theme, tray, webapp_bridge, webview_app, youtube_auth2
print('web-only imports ok')
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True, text=True, check=True,
        )
        self.assertIn("web-only imports ok", result.stdout)


if __name__ == "__main__":
    unittest.main()

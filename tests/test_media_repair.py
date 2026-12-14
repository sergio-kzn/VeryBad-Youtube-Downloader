import io
import struct
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import media_repair as media
from media_repair import fetch_range, RepairError


class RangeTest(unittest.TestCase):
    def test_only_exact_range_is_accepted(self):
        fmt = dict(url="https://example.org/v", filesize=100)
        for status, header in [(200, ""), (206, "bytes 0-2/100"), (206, "bytes 1-3/101"),
                               (206, "bytes 1-3/100")]:
            response = io.BytesIO(b"abc")
            response.status = status
            response.headers = {"Content-Range": header}
            client = Mock()
            client.urlopen.return_value = response
            charge = Mock()
            if status == 206 and header == "bytes 1-3/100":
                self.assertEqual(fetch_range(client, fmt, 1, 4, charge), b"abc")
                charge.assert_called_once_with(3)
            else:
                with self.assertRaises(RepairError):
                    fetch_range(client, fmt, 1, 4, charge)
                charge.assert_not_called()

class MediaTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.src = self.root / "src.mp4"
        self.video = self.root / "video.mp4"
        self.ff("-f", "lavfi", "-i", "testsrc2=s=96x64:r=10:d=4", "-c:v",
                "libaom-av1", "-cpu-used", "8", "-g", "10", self.video)

    def ff(self, *args):
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *args], check=True)

    def mux(self, video):
        self.ff("-i", video, "-f", "lavfi", "-i", "sine=d=4", "-c:v", "copy",
                "-c:a", "aac", "-movflags", "+faststart", self.src)

    def test_index_repair(self):
        self.mux(self.video)
        data = bytearray(self.src.read_bytes())
        original = media.video_index(self.src)
        packets = [original.packet(self.src, i) for i in range(40)]
        struct.pack_into(">I", data, data.index(b"stsz")+16+11*4, 0xbebbb1b7)
        self.src.write_bytes(data)
        idx = media.video_index(self.src)
        self.assertEqual(idx.damage, (11, 11))
        out = self.root / "out.mp4"
        idx.patch(self.src, out, 10, packets[10:20])
        self.assertEqual(self.src.read_bytes(), data)
        self.assertEqual(media.video_index(out).packet(out, 11), packets[11])
        media.verify(out, 4, 40)
        packets[10] = b"other video"
        with self.assertRaises(RepairError):
            idx.patch(self.src, self.root / "wrong.mp4", 10, packets[10:20])

    def test_fragment_boundaries_and_packets(self):
        self.mux(self.video)
        idx = media.video_index(self.src)
        frag = self.root / "fragments.mp4"
        self.ff("-i", self.video, "-c", "copy", "-movflags", "+dash+global_sidx", frag)
        data = frag.read_bytes()
        init, segments = media.segments(data, idx, len(data))
        self.assertEqual(len(segments), 4)
        first, count, start, end = segments[1]
        self.assertEqual((first, count), (10, 10))
        self.assertEqual(media.packets(data[start:end], idx, first, count),
                         [idx.packet(self.src, i) for i in range(10,20)])

    def test_queue_button_refuses_without_matching_video(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from config import Config
        from downloader import DownloadEngine, DownloadTask
        from webapp_bridge import Api
        self.mux(self.video)
        data = bytearray(self.src.read_bytes())
        struct.pack_into(">I", data, data.index(b"stsz")+16+11*4, 0xbebbb1b7)
        self.src.write_bytes(data)
        cfg = Config(self.root / "config.json")
        cfg.set("download_dir", str(self.root))
        engine = DownloadEngine(cfg)
        task = DownloadTask("BaW_jenozKc", "https://youtu.be/BaW_jenozKc", "test",
                            "test", 4, "", [], status="completed")
        task.file_path = str(self.src)
        engine.tasks[task.video_id] = task
        bridge = SimpleNamespace(_engine=engine, _push_snapshot=Mock(), _js_call=Mock())
        api = Api(bridge)
        task.probe_state = "checking"
        bridge._probe_token = api._make_probe_token(task)
        with patch.object(engine, "save_state"), patch.object(engine, "start_worker"):
            api._probe_run(task.video_id, task.file_path)
            self.assertEqual(task.probe_repair_kind, "video")
            self.assertTrue(api.context_action(task.video_id, "probe_repair_go", kind="video")["ok"])
        from downloader import Downloader
        repair = engine.tasks[task.video_id+"::repair"]
        with patch("downloader._ArchiveYoutubeDL") as ydl, patch("downloader._make_cookie_copy", return_value=None):
            client = ydl.return_value.__enter__.return_value
            client.extract_info.return_value = {"id": task.video_id, "formats": []}
            Downloader(repair, cfg, None).run()
            client.download.assert_not_called()
            self.assertEqual(repair.status, "error")
        self.assertEqual(self.src.read_bytes(), data)

    def test_before_merge_rejects_short_stream_even_with_matching_filesize(self):
        from config import Config
        from downloader import DownloadTask, Downloader
        task = DownloadTask("BaW_jenozKc", "https://youtu.be/BaW_jenozKc", "test",
                            "test", 4, "", [])
        cfg = Config(self.root / "config.json")
        cfg.set("download_dir", str(self.root))
        worker = Downloader(task, cfg, None)
        short = self.root / "short.mp4"
        audio = self.root / "audio.m4a"
        self.ff("-i", self.video, "-frames:v", "20", "-c", "copy", short)
        self.ff("-f", "lavfi", "-i", "sine=d=4", audio)
        from downloader import _ArchiveYoutubeDL
        from yt_dlp.postprocessor.ffmpeg import FFmpegMergerPP
        ydl = self.enterContext(_ArchiveYoutubeDL(worker._get_ydl_opts("auto")))
        merger = FFmpegMergerPP(ydl)
        result = self.root / "merged.mp4"

        def start(video):
            merger.run({"__files_to_merge": [str(video), str(audio)], "duration": 4,
                        "filepath": str(result), "ext": "mp4", "vcodec": "av01",
                        "acodec": "aac", "requested_formats": [
                            dict(vcodec="av01", acodec="none", filesize=video.stat().st_size),
                            dict(vcodec="none", acodec="aac", protocol="https")]})

        task.download_base = "original"
        with self.assertRaises(RepairError):
            start(short)
        self.assertNotEqual(task.download_base, "original")
        self.assertFalse(task.is_merging)
        self.assertTrue(short.exists() and audio.exists())
        self.assertFalse(result.exists())
        start(self.video)
        self.assertFalse(task.is_merging)
        self.assertTrue(result.is_file())
        self.assertEqual(task.merge_progress, 100)

    def test_short_video_and_resume_owned_ranges(self):
        short = self.root / "short.mp4"
        self.ff("-i", self.video, "-frames:v", "24", "-c", "copy", short)
        self.mux(short)
        original = self.src.read_bytes()
        idx = media.video_index(self.src)
        self.assertEqual(idx.count, 24)
        with self.assertRaises(RepairError):
            media.verify(self.src, 4, 40)
        remote = self.root / "remote.mp4"
        self.ff("-i", self.video, "-c", "copy", "-movflags", "+dash+global_sidx", remote)
        data = remote.read_bytes()
        fmt = dict(height=64, protocol="https", vcodec="av01", acodec="none",
                   ext="mp4", filesize=len(data), url="https://example.org/v?lmt=123",
                   format_id="test")
        info = dict(id="example", formats=[fmt])
        calls = []
        def respond(request):
            header = request.headers["Range"]
            start, end = map(int, header.split("=")[1].split("-"))
            calls.append(start)
            if len(calls) == 3:
                raise OSError("interrupted")
            response = io.BytesIO(data[start:end+1])
            response.status = 206
            response.headers = {"Content-Range": f"bytes {start}-{end}/{len(data)}"}
            return response
        client = Mock()
        client.urlopen.side_effect = respond
        plan = Mock()
        work = self.root / "work"
        work.mkdir()
        def prepare():
            return media.prepare(client, info, self.src, idx, work, Mock(), plan, 4)
        with self.assertRaises(OSError):
            prepare()
        self.assertEqual(self.src.read_bytes(), original)
        from webapp_bridge import Api
        from types import SimpleNamespace
        import threading
        cfg = SimpleNamespace(get_download_dir=lambda: self.root)
        engine = SimpleNamespace(config=cfg, _lock=threading.RLock(), tasks={})
        api = Api(SimpleNamespace(_engine=engine))
        self.assertEqual(api.cleanup_temp_files()["removed"], 0)
        part = next(self.root.rglob("*.mp4.part"))
        # Simulate interruption between appending data and committing the digest.
        with part.open("ab") as f:
            f.write(b"uncommitted")
        frames, assemble = prepare()
        self.assertTrue(plan.call_args.args[1])
        self.assertEqual(calls[2], calls[-1])
        self.assertEqual(calls.count(calls[1]), 1)
        self.assertGreater(calls[1], len(data)//3)
        out = work / "result.mp4"
        assemble(out)
        media.verify(out, 4, frames)
        self.assertEqual(frames, 40)
        self.assertEqual(self.src.read_bytes(), original)
        def track_hash(file, kind):
            return subprocess.check_output(["ffmpeg", "-v", "error", "-i", file,
                "-map", "0:"+kind, "-c", "copy", "-f", "hash", "-"])
        self.assertEqual(track_hash(out,"a"), track_hash(self.src,"a"))
        self.assertEqual(track_hash(out,"v"), track_hash(self.video,"v"))
        # A crash may leave a hard link in the previous temporary directory.
        # A complete checkpoint can still be validated without opening for write.
        calls.clear()
        prepare()
        self.assertEqual(calls, [0])
        part.unlink()
        part.write_bytes(b"0"*len(data))
        with self.assertRaises(RepairError):
            prepare()
        self.assertEqual(self.src.read_bytes(), original)

    def test_real_yt_dlp_ranges_and_atomic_commit(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        from unittest.mock import patch
        from config import Config
        from downloader import DownloadTask, Downloader, _ArchiveYoutubeDL
        from webapp_bridge import Bridge
        from types import SimpleNamespace
        self.mux(self.video)
        remote = self.root / "remote.mp4"
        self.ff("-i", self.video, "-c", "copy", "-movflags", "+dash+global_sidx", remote)
        data = remote.read_bytes()
        requests = []
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                start, end = map(int, self.headers["Range"].split("=")[1].split("-"))
                requests.append((start, end))
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
                self.send_header("Content-Length", str(end-start+1))
                self.end_headers()
                self.wfile.write(data[start:end+1])

        http = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.shutdown)
        fmt = dict(height=64, protocol="https", vcodec="av01", acodec="none",
                   ext="mp4", filesize=len(data), url=f"http://127.0.0.1:{http.server_port}/v")
        good = self.src.read_bytes()
        original = bytearray(good)
        struct.pack_into(">I", original, original.index(b"stsz")+16+11*4, 0xbebbb1b7)
        self.src.write_bytes(original)
        cfg = Config(self.root / "config.json")
        cfg.set("download_dir", str(self.root))
        source = DownloadTask("BaW_jenozKc", "https://youtu.be/BaW_jenozKc", "test",
                              "test", 4, "", [], status="completed")
        source.file_path = str(self.src)
        task = DownloadTask(source.video_id+"::repair", source.url, "test", "test", 4, "", [])
        task.repair_video_only = True
        task.repair_source_path = str(self.src)
        task.repair_identity = media.local_identity(self.src)
        speed = Mock()
        signal = Mock()
        worker = Downloader(task, cfg, None, speed_controller=speed, task_completed=signal)
        with patch.object(_ArchiveYoutubeDL, "extract_info",
                          return_value=dict(id=source.video_id, formats=[fmt])), \
                patch("downloader._make_cookie_copy", return_value=None):
            with patch.object(media, "verify", side_effect=RepairError("bad audio")):
                worker.run()
            self.assertEqual(task.status, "error")
            self.assertEqual(self.src.read_bytes(), original)
            self.assertEqual(task.error_message, "bad audio")
            task.status = "downloading"
            worker.run()
        signal.emit.assert_called_with(task.video_id, "repair_done")
        self.assertEqual(len(requests), 4)
        self.assertLess(sum(end-start+1 for start,end in requests), len(data))
        self.assertEqual(sum(call.args[0] for call in speed.on_bytes.call_args_list),
                         sum(end-start+1 for start,end in requests))
        self.assertFalse(media.damaged_index(self.src))
        self.assertEqual(self.src.read_bytes()[good.index(b"mdat"):len(good)],
                         good[good.index(b"mdat"):])
        engine = SimpleNamespace(_lock=threading.RLock(), tasks={source.video_id:source,
                                 task.video_id:task}, save_state=Mock())
        bridge = SimpleNamespace(_engine=engine, _push_snapshot=Mock())
        Bridge._on_task_completed(bridge, "task_completed",
                                  dict(video_id=task.video_id, status="repair_done"))
        self.assertEqual(source.probe_state, "ok")
        self.assertNotIn(task.video_id, engine.tasks)

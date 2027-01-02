"""Юнит-тесты обновлятора: сравнение версий, парсинг релиза, staging,
конфиг updates.* и подтверждение обновления. Без сети — fake config.request.
"""
import hashlib
import io
import json
import os
import subprocess
import sys
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import app_paths
import updater
from config import Config


class _FakeResponse:
    def __init__(self, *, status_code=200, json_data=None, text="", content=b"", url=""):
        self.status_code = status_code
        self._json = json_data
        self.text = text if text else content.decode("utf-8", "replace")
        self.content = content
        self.url = url

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("HTTP {}".format(self.status_code))

    def json(self):
        return self._json

    def iter_content(self, chunk_size=1):
        view = io.BytesIO(self.content)
        while True:
            chunk = view.read(chunk_size)
            if not chunk:
                break
            yield chunk


def _make_zip_bytes(version="2.2.0"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("VeryBadYoutubeDownloader.exe", b"MZfake")
        zf.writestr("_internal/CHANGELOG.md",
                    "# Changelog\n\n## [{}] — 2026-12-13\n\n- test\n".format(version))
        zf.writestr("_internal/webapp/index.html", b"<html></html>")
    return buf.getvalue()


class _FakeConfig:
    """Config-фейк: отвечает на запросы по URL и хранит updates.* в памяти."""

    def __init__(self, api_response, assets=None, urls=None):
        self.data = {"updates": {"mode": "startup", "last_check": 0,
                                 "last_seen_version": ""}}
        self.api_response = api_response
        self.assets = assets or {}
        self.urls = urls or {}
        self.saved = 0

    def request(self, method, url, **kwargs):
        if url.endswith("/releases/latest"):
            return self.api_response
        name = url.rsplit("/", 1)[-1]
        if name in self.assets:
            return _FakeResponse(content=self.assets[name],
                                 url=self.urls.get(name, ""))
        return _FakeResponse(status_code=404)

    def get(self, key, default=None):
        value = self.data
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return default
            value = value[part]
        return value

    def set(self, key, value):
        parts = key.split(".")
        node = self.data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    def save(self):
        self.saved += 1


class CompareVersionsTest(unittest.TestCase):
    def test_ordering(self):
        self.assertEqual(updater.compare_versions("2.0.0", "2.0.0"), 0)
        self.assertEqual(updater.compare_versions("2.0.0", "2.2.0"), -1)
        self.assertEqual(updater.compare_versions("2.2.0", "2.0.0"), 1)
        self.assertEqual(updater.compare_versions("2.10.0", "2.9.0"), 1)
        self.assertEqual(updater.compare_versions("10.0.0", "9.99.99"), 1)

    def test_garbage_rejected(self):
        for bad in ("", "2.0", "v2.0.0", "2.0.0.1", None, "ab"):
            with self.assertRaises(ValueError):
                updater.compare_versions(bad, "2.0.0")


class ParseReleaseTest(unittest.TestCase):
    def _asset_base(self, tag="v2.2.0"):
        return "https://github.com/{}/releases/download/{}/".format(
            updater.GITHUB_REPO, tag)

    def _payload(self, with_sha=True):
        base = self._asset_base()
        assets = [
            {"name": "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip",
             "browser_download_url": base + "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip"},
            {"name": "VeryBadYoutubeDownloader-v2.2.0-ffmpeg-source.zip",
             "browser_download_url": base + "VeryBadYoutubeDownloader-v2.2.0-ffmpeg-source.zip"},
        ]
        if with_sha:
            assets.append({
                "name": "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256",
                "browser_download_url": base + "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256"})
        return {"tag_name": "v2.2.0", "assets": assets}

    def test_selects_windows_zip_and_sha_skips_ffmpeg(self):
        info = updater.parse_release(self._payload())
        self.assertEqual(info["tag"], "v2.2.0")
        self.assertEqual(info["version"], "2.2.0")
        self.assertTrue(info["zip_url"].endswith("zip"))
        self.assertNotIn("ffmpeg", info["zip_url"])
        self.assertTrue(info["sha256_url"].endswith(".sha256"))
        self.assertTrue(info["zip_url"].startswith(
            "https://github.com/{}/releases/download/v2.2.0/".format(
                updater.GITHUB_REPO)))

    def test_foreign_asset_host_rejected(self):
        payload = self._payload()
        for asset in payload["assets"]:
            if asset["name"].endswith(".zip") and not asset["name"].endswith(".sha256"):
                asset["browser_download_url"] = \
                    "https://evil.example/VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip"
        with self.assertRaises(ValueError):
            updater.parse_release(payload)

    def test_wrong_tag_in_url_rejected(self):
        payload = self._payload()
        base = self._asset_base("v9.9.9")
        for asset in payload["assets"]:
            asset["browser_download_url"] = \
                base + asset["name"]
        with self.assertRaises(ValueError):
            updater.parse_release(payload)

    def test_wrong_sha_filename_rejected(self):
        payload = self._payload()
        base = self._asset_base()
        for asset in payload["assets"]:
            if asset["name"].endswith(".sha256"):
                asset["browser_download_url"] = base + "other.sha256"
        with self.assertRaises(ValueError):
            updater.parse_release(payload)

    def test_missing_sha_rejected(self):
        with self.assertRaises(ValueError):
            updater.parse_release(self._payload(with_sha=False))

    def test_no_assets_rejected(self):
        with self.assertRaises(ValueError):
            updater.parse_release({"tag_name": "v2.2.0", "assets": []})

    def test_bad_tag_rejected(self):
        with self.assertRaises(ValueError):
            updater.parse_release({"tag_name": "release-2", "assets": []})


class ReleaseNotesHtmlTest(unittest.TestCase):
    def test_flat_body_matches(self):
        text = updater._release_notes_from_html(
            '<div data-testid="release-body"><p>Fix &amp; improve</p></div>')
        self.assertEqual(text, "Fix & improve")

    def test_nested_divs_not_truncated(self):
        body = (
            '<div data-testid="release-body">'
            '<div class="markdown-alert"><p>Security note</p></div>'
            '<p>Fix &amp; improve</p>'
            '<ul><li>one</li><li>two</li></ul>'
            '</div><div class="footer">footer junk</div>')
        text = updater._release_notes_from_html(body)
        self.assertIn("Security note", text)
        self.assertIn("Fix & improve", text)
        self.assertIn("one", text)
        self.assertIn("two", text)
        self.assertNotIn("footer", text)

    def test_empty_and_bodyless_page(self):
        self.assertEqual(updater._release_notes_from_html(""), "")
        self.assertEqual(
            updater._release_notes_from_html("<p>нет блока заметок</p>"), "")


class CheckReleaseTest(unittest.TestCase):
    def setUp(self):
        self._old_dir = app_paths.DATA_DIR
        self._tmp = TemporaryDirectory()
        app_paths.DATA_DIR = Path(self._tmp.name) / "data"
        updater._set_state(status="idle", available=False, latest="",
                           error="", staged_version="")

    def tearDown(self):
        app_paths.DATA_DIR = self._old_dir
        self._tmp.cleanup()
        updater._set_state(status="idle", available=False, latest="",
                           error="", staged_version="")

    def test_newer_release_marks_available(self):
        base = "https://github.com/{}/releases/download/v3.0.0/".format(
            updater.GITHUB_REPO)
        config = _FakeConfig(_FakeResponse(json_data={
            "tag_name": "v3.0.0",
            "assets": [
                {"name": "VeryBadYoutubeDownloader-v3.0.0-windows-x64.zip",
                 "browser_download_url": base + "VeryBadYoutubeDownloader-v3.0.0-windows-x64.zip"},
                {"name": "VeryBadYoutubeDownloader-v3.0.0-windows-x64.zip.sha256",
                 "browser_download_url": base + "VeryBadYoutubeDownloader-v3.0.0-windows-x64.zip.sha256"},
            ]}))
        state = updater.check_release(config)
        self.assertTrue(state["available"])
        self.assertEqual(state["latest"], "3.0.0")
        self.assertGreater(config.data["updates"]["last_check"], 0)

    def test_same_or_older_not_available(self):
        for remote in ("1.0.0", "2.0.0"):
            base = "https://github.com/{}/releases/download/v{}/".format(
                updater.GITHUB_REPO, remote)
            config = _FakeConfig(_FakeResponse(json_data={
                "tag_name": "v" + remote, "assets": [
                    {"name": "VeryBadYoutubeDownloader-v{}-windows-x64.zip".format(remote),
                     "browser_download_url": base + "VeryBadYoutubeDownloader-v{}-windows-x64.zip".format(remote)},
                    {"name": "VeryBadYoutubeDownloader-v{}-windows-x64.zip.sha256".format(remote),
                     "browser_download_url": base + "VeryBadYoutubeDownloader-v{}-windows-x64.zip.sha256".format(remote)}]}))
            state = updater.check_release(config)
            self.assertFalse(state["available"], remote)

    def test_no_releases_is_idle_not_error(self):
        config = _FakeConfig(_FakeResponse(status_code=404))
        state = updater.check_release(config)
        self.assertFalse(state["available"])
        self.assertEqual(state["status"], "idle")

    def test_network_error_sets_error_state(self):
        config = _FakeConfig(_FakeResponse(status_code=500))
        state = updater.check_release(config)
        self.assertEqual(state["status"], "error")
        self.assertTrue(state["error"])

    def test_rate_limit_uses_validated_github_release_redirect(self):
        config = _FakeConfig(_FakeResponse(status_code=403, text="API rate limit exceeded"))
        page = _FakeResponse(url="https://github.com/{}/releases/tag/v3.2.1".format(
            updater.GITHUB_REPO),
            text='<div data-testid="release-body"><p>Fix &amp; improve</p></div>')
        requests = []
        def fake_request(method, url, **kwargs):
            requests.append((url, kwargs.get("use_proxy")))
            return page if url == updater._RELEASES_PAGE else config.api_response
        config.request = fake_request
        config.set("updates.use_proxy", False)
        state = updater.check_release(config)
        self.assertTrue(state["available"])
        self.assertEqual(state["latest"], "3.2.1")
        self.assertEqual(state["release_notes"], "Fix & improve")
        self.assertEqual(requests, [(updater._RELEASES_LATEST, False),
                                    (updater._RELEASES_PAGE, False)])

    def test_should_autostart_check_gates(self):
        config = _FakeConfig(_FakeResponse(status_code=404))
        config.set("updates.mode", "manual")
        self.assertFalse(updater.should_autostart_check(config))
        config.set("updates.mode", "startup")
        config.set("updates.last_check", updater.__dict__["time"].time())
        self.assertFalse(updater.should_autostart_check(config))
        config.set("updates.last_check", 0)
        self.assertTrue(updater.should_autostart_check(config))


class DownloadAndStageTest(unittest.TestCase):
    def setUp(self):
        self._old_dir = app_paths.DATA_DIR
        self._tmp = TemporaryDirectory()
        app_paths.DATA_DIR = Path(self._tmp.name) / "data"
        updater._set_state(status="idle", available=False, latest="",
                           error="", staged_version="")

    def tearDown(self):
        app_paths.DATA_DIR = self._old_dir
        self._tmp.cleanup()
        updater._set_state(status="idle", available=False, latest="",
                           error="", staged_version="")

    def test_download_verify_stage(self):
        import hashlib
        zip_bytes = _make_zip_bytes("2.2.0")
        digest = hashlib.sha256(zip_bytes).hexdigest()
        sha_text = "{}  VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip\n".format(digest)
        config = _FakeConfig(_FakeResponse(json_data={
            "tag_name": "v2.2.0",
            "assets": [
                {"name": "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip",
                 "browser_download_url": "https://github.com/{}/releases/download/v2.2.0/VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip".format(updater.GITHUB_REPO)},
                {"name": "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256",
                 "browser_download_url": "https://github.com/{}/releases/download/v2.2.0/VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256".format(updater.GITHUB_REPO)},
            ]}),
            assets={"VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256": sha_text.encode(),
                    "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip": zip_bytes})
        state = updater.download_and_stage(config, "", "")
        self.assertEqual(state["status"], "staged")
        manifest = updater.staged_manifest()
        self.assertIsNotNone(manifest)
        self.assertEqual(manifest["version"], "2.2.0")
        staged = Path(manifest["dir"])
        self.assertTrue((staged / "VeryBadYoutubeDownloader.exe").is_file())
        self.assertTrue((staged / "_internal" / "CHANGELOG.md").is_file())
        # data/ и logs/ из архива не распаковываются
        self.assertFalse((staged / "data").exists())

    def test_sha_mismatch_rejected(self):
        zip_bytes = _make_zip_bytes("2.2.0")
        sha_text = "{}  VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip\n".format(
            "0" * 64)
        config = _FakeConfig(_FakeResponse(json_data={
            "tag_name": "v2.2.0",
            "assets": [
                {"name": "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip",
                 "browser_download_url": "https://github.com/{}/releases/download/v2.2.0/VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip".format(updater.GITHUB_REPO)},
                {"name": "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256",
                 "browser_download_url": "https://github.com/{}/releases/download/v2.2.0/VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256".format(updater.GITHUB_REPO)},
            ]}),
            assets={"VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256": sha_text.encode(),
                    "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip": zip_bytes})
        state = updater.download_and_stage(config, "", "")
        self.assertEqual(state["status"], "error")
        self.assertIn("SHA256", state["error"])

    def test_foreign_redirect_rejected(self):
        zip_bytes = _make_zip_bytes("2.2.0")
        digest = hashlib.sha256(zip_bytes).hexdigest()
        sha_text = "{}  VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip\n".format(digest)
        base = "https://github.com/{}/releases/download/v2.2.0/".format(
            updater.GITHUB_REPO)
        config = _FakeConfig(_FakeResponse(json_data={
            "tag_name": "v2.2.0",
            "assets": [
                {"name": "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip",
                 "browser_download_url": base + "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip"},
                {"name": "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256",
                 "browser_download_url": base + "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256"},
            ]}),
            assets={"VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256": sha_text.encode(),
                    "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip": zip_bytes},
            # Редирект увёл zip на сторонний хост — загрузка отвергается.
            urls={"VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip":
                  "https://evil.example/payload.zip"})
        state = updater.download_and_stage(config, "", "")
        self.assertEqual(state["status"], "error")
        self.assertIn("недоверенный", state["error"])

    def test_github_cdn_redirect_allowed(self):
        zip_bytes = _make_zip_bytes("2.2.0")
        digest = hashlib.sha256(zip_bytes).hexdigest()
        sha_text = "{}  VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip\n".format(digest)
        base = "https://github.com/{}/releases/download/v2.2.0/".format(
            updater.GITHUB_REPO)
        config = _FakeConfig(_FakeResponse(json_data={
            "tag_name": "v2.2.0",
            "assets": [
                {"name": "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip",
                 "browser_download_url": base + "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip"},
                {"name": "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256",
                 "browser_download_url": base + "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256"},
            ]}),
            assets={"VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256": sha_text.encode(),
                    "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip": zip_bytes},
            # Новый CDN должен приниматься и для ZIP, и для SHA256.
            urls={"VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip":
                  "https://release-assets.githubusercontent.com/github-production-release-asset/x?sig=abc",
                  "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256":
                  "https://release-assets.githubusercontent.com/github-production-release-asset/y?sig=def"})
        state = updater.download_and_stage(config, "", "")
        self.assertEqual(state["status"], "staged")

    def test_old_github_cdn_remains_allowed(self):
        updater._assert_trusted_download_url(
            "https://objects.githubusercontent.com/github-production-release-asset/x")

    def test_http_and_lookalike_asset_hosts_rejected(self):
        for url in (
                "http://release-assets.githubusercontent.com/payload.zip",
                "https://release-assets.githubusercontent.com.evil.example/payload.zip",
                "https://notrelease-assets.githubusercontent.com/payload.zip"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                updater._assert_trusted_download_url(url)

    def test_zip_slip_rejected(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("../evil.txt", b"bad")
        digest = hashlib.sha256(buf.getvalue()).hexdigest()
        sha_text = "{}  VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip\n".format(digest)
        config = _FakeConfig(_FakeResponse(json_data={
            "tag_name": "v2.2.0",
            "assets": [
                {"name": "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip",
                 "browser_download_url": "https://github.com/{}/releases/download/v2.2.0/VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip".format(updater.GITHUB_REPO)},
                {"name": "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256",
                 "browser_download_url": "https://github.com/{}/releases/download/v2.2.0/VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256".format(updater.GITHUB_REPO)},
            ]}),
            assets={"VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip.sha256": sha_text.encode(),
                    "VeryBadYoutubeDownloader-v2.2.0-windows-x64.zip": buf.getvalue()})
        state = updater.download_and_stage(config, "", "")
        self.assertEqual(state["status"], "error")
        self.assertIn("zip-slip", state["error"])


class UpdaterPathsTest(unittest.TestCase):
    def setUp(self):
        self._old_dir = app_paths.DATA_DIR
        self._tmp = TemporaryDirectory()
        app_paths.DATA_DIR = Path(self._tmp.name) / "data"

    def tearDown(self):
        app_paths.DATA_DIR = self._old_dir
        self._tmp.cleanup()

    def test_handoff_without_staged_is_safe_noop(self):
        self.assertFalse(updater.handoff())

    @unittest.skipUnless(sys.platform == "win32", "Windows PowerShell")
    def test_handoff_runs_script_even_if_breakaway_denied(self):
        # Успешный Popen сам по себе не означает, что PowerShell исполнил -File.
        script = Path(self._tmp.name) / "probe.ps1"
        script.write_text(
            "param($Staged, $Install, $AppPid, $Version)\n"
            "Set-Content -LiteralPath (Join-Path $PSScriptRoot 'started') "
            "-Value \"$AppPid $Version\" -Encoding ascii\n", encoding="ascii")
        manifest = {"dir": self._tmp.name, "version": "2.2.0"}
        popen = subprocess.Popen
        children = []

        def launch(*args, **kwargs):
            flags = kwargs["creationflags"]
            self.assertTrue(flags & subprocess.CREATE_NO_WINDOW)
            self.assertFalse(flags & subprocess.DETACHED_PROCESS)
            if flags & subprocess.CREATE_BREAKAWAY_FROM_JOB:
                raise PermissionError("breakaway denied")
            children.append(popen(*args, **kwargs))
            return children[-1]

        with (patch.object(sys, "frozen", True, create=True),
              patch.object(updater, "staged_manifest", return_value=manifest),
              patch.object(updater, "updater_script_path", return_value=script),
              patch.object(updater, "_set_state"),
              patch.object(subprocess, "Popen", side_effect=launch) as start):
            self.assertTrue(updater.handoff())
        with children[0] as child:
            self.assertEqual(child.wait(timeout=30), 0)
        self.assertEqual(start.call_count, 2)
        marker = updater.updates_dir() / "started"
        self.assertEqual(marker.read_text(encoding="ascii").strip(),
                         f"{os.getpid()} 2.2.0")

    def test_updater_script_exists_in_repo(self):
        self.assertIsNotNone(updater.updater_script_path())
        self.assertEqual(updater.updater_script_path().name,
                         "self_update.ps1")

    def test_staged_manifest_requires_exe(self):
        base = app_paths.DATA_DIR / "updates"
        staging = base / "staged-2.2.0"
        staging.mkdir(parents=True)
        (staging / "manifest.json").write_text(
            json.dumps({"version": "2.2.0"}), encoding="utf-8")
        self.assertIsNone(updater.staged_manifest())
        (staging / "VeryBadYoutubeDownloader.exe").write_bytes(b"MZ")
        manifest = updater.staged_manifest()
        self.assertIsNotNone(manifest)
        self.assertEqual(manifest["version"], "2.2.0")

    def test_persisted_staging_is_installable_after_restart(self):
        staging = app_paths.DATA_DIR / "updates" / "staged-2.2.0"
        staging.mkdir(parents=True)
        (staging / "VeryBadYoutubeDownloader.exe").write_bytes(b"MZ")
        (staging / "manifest.json").write_text(
            json.dumps({"version": "2.2.0"}), encoding="utf-8")
        updater._set_state(status="idle", available=True, latest="2.2.0")
        state = updater.state()
        self.assertTrue(state["staged"])
        self.assertEqual(state["status"], "staged")
        self.assertEqual(state["latest"], "2.2.0")

    def test_installing_status_wins_over_existing_staged_manifest(self):
        staging = app_paths.DATA_DIR / "updates" / "staged-2.2.0"
        staging.mkdir(parents=True)
        (staging / "VeryBadYoutubeDownloader.exe").write_bytes(b"MZ")
        (staging / "manifest.json").write_text(
            json.dumps({"version": "2.2.0"}), encoding="utf-8")
        updater._set_state(status="installing", available=True, latest="2.2.0")

        state = updater.state()

        self.assertTrue(state["staged"])
        self.assertEqual(state["status"], "installing")
        self.assertEqual(state["latest"], "2.2.0")

    def test_mark_updated_ok_requires_matching_pending(self):
        base = app_paths.DATA_DIR / "updates"
        base.mkdir(parents=True, exist_ok=True)
        import version as version_module
        # Чужая версия — маркер не пишется
        (base / ".updated_pending").write_text("9.9.9", encoding="utf-8")
        updater.mark_updated_ok()
        self.assertFalse((base / ".updated_ok").exists())
        # Текущая версия — подтверждение пишется, pending удалён
        (base / ".updated_pending").write_text(
            version_module.__version__, encoding="utf-8")
        updater.mark_updated_ok()
        self.assertTrue((base / ".updated_ok").exists())
        self.assertFalse((base / ".updated_pending").exists())


class InstallApiIdempotencyTest(unittest.TestCase):
    def _install_fakes(self, webview_app):
        import threading

        class Engine:
            _lock = threading.RLock()
            tasks = {}

        return patch.multiple(
            webview_app,
            _engine=Engine(),
            _config=None,
            _update_install_requested=False,
        )

    def test_install_api_schedules_force_quit_only_once(self):
        import webview_app

        with patch.object(webview_app.sys, "frozen", True, create=True), \
                self._install_fakes(webview_app), \
                patch.object(webview_app, "_force_quit_api", return_value={"ok": True}) as quit_api, \
                patch.object(updater, "staged_manifest", return_value={"version": "2.2.0"}), \
                patch.dict(updater._state):
            first = webview_app._updates_install_api()
            second = webview_app._updates_install_api()

        self.assertTrue(first["ok"])
        self.assertTrue(second["ok"])
        self.assertTrue(second["already_requested"])
        quit_api.assert_called_once_with()

    def test_rejected_force_quit_releases_guard(self):
        import webview_app

        with patch.object(webview_app.sys, "frozen", True, create=True), \
                self._install_fakes(webview_app), \
                patch.object(webview_app, "_force_quit_api",
                             side_effect=[{"ok": False}, {"ok": True}]) as quit_api, \
                patch.object(updater, "staged_manifest", return_value={"version": "2.2.0"}), \
                patch.dict(updater._state):
            rejected = webview_app._updates_install_api()
            accepted = webview_app._updates_install_api()

        self.assertFalse(rejected["ok"])
        self.assertTrue(accepted["ok"])
        self.assertEqual(quit_api.call_count, 2)


class ConfigUpdatesTest(unittest.TestCase):
    def test_deep_merge_fills_updates_into_old_config(self):
        with TemporaryDirectory() as temp_dir:
            old = {"_schema_version": 3, "language": "ru"}
            config_path = Path(temp_dir) / "config.json"
            config_path.write_text(json.dumps(old), encoding="utf-8")
            config = Config(config_path)
            self.assertEqual(config.get("updates.mode"), "startup")
            self.assertEqual(config.get("updates.last_check"), 0)
            self.assertEqual(config.get("updates.last_seen_version"), "")
            self.assertTrue(config.get("updates.use_proxy"))
            self.assertFalse(config.get("updates.auto_install"))

    def test_settings_validation_roundtrip_updates_mode(self):
        import webapp_bridge
        with TemporaryDirectory() as temp_dir:
            config = Config(Path(temp_dir) / "config.json")
            clean, errors, _warnings = webapp_bridge._validate_settings_values(
                config, {"updates.mode": "manual"})
            self.assertEqual(errors, {})
            self.assertEqual(clean.get("updates.mode"), "manual")
            clean_updates, update_errors, _ = webapp_bridge._validate_settings_values(
                config, {"updates.use_proxy": False, "updates.auto_install": True})
            self.assertFalse(update_errors)
            self.assertEqual(clean_updates, {"updates.use_proxy": False,
                                             "updates.auto_install": True})
            clean2, errors2, _w2 = webapp_bridge._validate_settings_values(
                config, {"updates.mode": "hourly"})
            self.assertIn("updates.mode", errors2)
            self.assertNotIn("updates.mode", clean2)

    def test_settings_get_includes_updates_mode(self):
        import webapp_bridge
        with TemporaryDirectory() as temp_dir:
            config = Config(Path(temp_dir) / "config.json")

            class _Engine:
                pass

            engine = _Engine()
            engine.config = config
            values = webapp_bridge.Api.__dict__  # sanity: метод существует
            self.assertIn("updates_state", values)
            self.assertIn("updates_check", values)
            self.assertIn("updates_apply", values)
            self.assertIn("updates_install", values)
            self.assertIn("updates_mark_seen", values)


if __name__ == "__main__":
    unittest.main()

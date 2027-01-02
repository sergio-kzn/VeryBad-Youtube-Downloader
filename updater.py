"""Проверка и установка обновлений через GitHub Releases.

Без UI: мост (webapp_bridge) вызывает check/apply, состояние читают
статус-бар и «О программе». Пользовательские данные (data/) апдейтер
не трогает — замена касается только exe и _internal/, сам swap делает
scripts/self_update.ps1 уже ПОСЛЕ выхода приложения.
"""
import json
import logging
import os
import re
import sys
import threading
import time
import zipfile
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

import app_paths

logger = logging.getLogger(__name__)

# Репозиторий релизов этого приложения (публичный GitHub).
GITHUB_REPO = "sergio-kzn/VeryBad-Youtube-Downloader"
_RELEASES_LATEST = "https://api.github.com/repos/{}/releases/latest".format(
    GITHUB_REPO)
_RELEASES_PAGE = "https://github.com/{}/releases/latest".format(GITHUB_REPO)
# Ассет сборки Windows: имя задаёт release.yml (ffmpeg-source исключаем).
_ASSET_RE = re.compile(
    r"^VeryBadYoutubeDownloader-v\d+\.\d+\.\d+-windows-x64\.zip$")
CHECK_TIMEOUT = 10          # сек, API-запрос
CHECK_THROTTLE = 3600       # автопроверка при запуске не чаще раза в час

# Хосты, на которые может вести загрузка ассета после редиректов:
# сам github.com и его CDN релизных ассетов. Всё остальное — подмена.
_ALLOWED_ASSET_HOSTS = {
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}

_update_lock = threading.Lock()
_state = {
    "status": "idle",       # idle | checking | downloading | staged | error
    "available": False,
    "current": "",
    "latest": "",
    "error": "",
    "release_notes": "",
}


def updates_dir() -> Path:
    return Path(app_paths.DATA_DIR) / "updates"


def _set_state(**kwargs) -> None:
    with _update_lock:
        if "status" in kwargs:
            _state.pop("error_stage", None)
        _state.update(kwargs)


@lru_cache(maxsize=4)
def _local_notes(root: Path, release: str) -> str:
    try:
        text = (root / 'CHANGELOG.md').read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        return ''
    for section in re.split(r'(?m)^## ', text)[1:]:
        if section.startswith(f'[{release}]'):
            return section.partition('\n')[2].strip()
    return ''


def state() -> dict:
    """Снимок состояния обновлятора для статус-бара/«О программе» (JS)."""
    with _update_lock:
        snapshot = dict(_state)
    import version
    snapshot["current"] = version.__version__
    manifest = staged_manifest()
    if (manifest and snapshot.get("available") and snapshot.get("latest")
            and compare_versions(snapshot["latest"], manifest["version"]) > 0):
        manifest = None
    snapshot["staged"] = bool(manifest)
    if manifest:
        if snapshot["status"] in ("idle", "staged"):
            snapshot["status"] = "staged"
        if snapshot["latest"] != manifest["version"]:
            snapshot["release_notes"] = ""
        snapshot["latest"] = manifest["version"]
        snapshot["release_notes"] = (snapshot["release_notes"] or manifest.get("release_notes")
                                     or _local_notes(Path(manifest["dir"]) / "_internal", manifest["version"]))
    elif snapshot["status"] == "staged":
        snapshot["status"] = "idle"
    if not manifest and not snapshot["available"]:
        snapshot["release_notes"] = _local_notes(Path(__file__).parent, version.__version__)
    return snapshot


def compare_versions(a: str, b: str) -> int:
    """Строгое сравнение X.Y.Z: -1 (a<b), 0, 1 (a>b). Мусор — ValueError."""
    def parse(v: str):
        if not isinstance(v, str) or not re.fullmatch(r"\d+\.\d+\.\d+", v.strip()):
            raise ValueError("bad version: {!r}".format(v))
        return tuple(int(p) for p in v.strip().split("."))
    pa, pb = parse(a), parse(b)
    return (pa > pb) - (pa < pb)


def _trusted_release_asset_url(url: str, tag: str, filename: str) -> str:
    """Разрешить только доверенный URL ассета релиза.

    Ровно https://github.com/<repo>/releases/download/<tag>/<filename>:
    чужой хост, другой путь/тег или имя файла означают подмену ответа API
    (актуально при use_proxy через недоверенный прокси) — Integrity хэша
    не спасает, если подменён и сам .sha256.
    """
    expected = "https://github.com/{}/releases/download/{}/{}".format(
        GITHUB_REPO, tag, filename)
    if str(url or "") != expected:
        raise ValueError("недоверенный URL ассета: {!r}".format(url))
    return expected


def _assert_trusted_download_url(url: str) -> None:
    """Финальный URL после редиректов остаётся https и на доверенном хосте."""
    parts = urlsplit(str(url or ""))
    if parts.scheme != "https" or (parts.hostname or "").lower() \
            not in _ALLOWED_ASSET_HOSTS:
        raise ValueError(
            "редирект увёл загрузку на недоверенный адрес: {!r}".format(url))


def parse_release(payload: dict) -> dict:
    """Из JSON releases/latest: тег, версия и URL ассетов сборки Windows.

    Возвращает {tag, version, zip_url, sha256_url}; релиза сборки нет —
    ValueError (включая случай, когда zip есть, а .sha256 рядом нет:
    апдейтер не ставит исполняемый код без проверки целостности).
    URL каждого ассета проверяется на доверенный путь этого релиза.
    """
    if not isinstance(payload, dict) or not payload.get("tag_name"):
        raise ValueError("release payload без tag_name")
    tag = str(payload["tag_name"])
    m = re.fullmatch(r"v(\d+\.\d+\.\d+)", tag)
    if not m:
        raise ValueError("неожиданный формат тега: {!r}".format(tag))
    version = m.group(1)
    assets = payload.get("assets") or []
    zip_name = zip_url = sha_url = ""
    for asset in assets:
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if not url:
            continue
        if _ASSET_RE.fullmatch(name):
            zip_name = name
            zip_url = _trusted_release_asset_url(url, tag, name)
    if not zip_name:
        raise ValueError("в релизе {} нет ассета сборки Windows".format(tag))
    for asset in assets:
        if str(asset.get("name") or "") == zip_name + ".sha256":
            sha_url = _trusted_release_asset_url(
                str(asset.get("browser_download_url") or ""),
                tag, zip_name + ".sha256")
    if not sha_url:
        raise ValueError("в релизе {} нет .sha256 для zip".format(tag))
    return {"tag": tag, "version": version,
            "zip_url": zip_url, "sha256_url": sha_url,
            "release_notes": str(payload.get("body") or "")}


class _ReleaseNotesParser(HTMLParser):
    """Текст release-body с учётом вложенности: блоки → переносы строк."""

    _BLOCK_TAGS = {"br", "p", "li", "div", "tr",
                   "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0      # 0 — вне release-body, иначе текущая глубина div
        self.chunks = []

    def handle_starttag(self, tag, attrs):
        if self.depth:
            if tag == "div":
                self.depth += 1
            if tag in self._BLOCK_TAGS:
                self.chunks.append("\n")
            return
        # Начало блока заметок (GitHub: <div data-testid="release-body">).
        if tag == "div" and ("data-testid", "release-body") in attrs:
            self.depth = 1

    def handle_startendtag(self, tag, attrs):
        if self.depth and tag in self._BLOCK_TAGS:
            self.chunks.append("\n")

    def handle_endtag(self, tag):
        if not self.depth:
            return
        if tag == "div":
            self.depth -= 1
        elif tag in self._BLOCK_TAGS:
            self.chunks.append("\n")

    def handle_data(self, data):
        if self.depth:
            self.chunks.append(data)


def _release_notes_from_html(content: str) -> str:
    """Извлечь читаемый текст заметок; UI всё равно выводит его как text.

    HTMLParser, а не regex: внутри release-body есть вложенные <div>
    (markdown-alert и т.п.), и матч до первого </div> обрезал заметки.
    """
    parser = _ReleaseNotesParser()
    try:
        parser.feed(str(content or ""))
        parser.close()
    except Exception:
        return ""
    text = "".join(parser.chunks)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    return "\n".join(line for line in lines if line).strip()


def check_release(config, *, manual: bool = True) -> dict:
    """Запросить последний релиз и обновить состояние.

    Всегда пишет updates.last_check (троттлинг автопроверки). Возвращает
    state(); сетевые ошибки — status='error', не исключение.
    """
    import version
    current = version.__version__
    _set_state(status="checking", error="", current=current, available=False)
    try:
        use_proxy = bool(config.get("updates.use_proxy", True))
        resp = config.request(
            "GET", _RELEASES_LATEST, timeout=CHECK_TIMEOUT,
            use_proxy=use_proxy,
            headers={"Accept": "application/vnd.github+json",
                     "User-Agent": "VeryBadYoutubeDownloader-updater"})
        if resp.status_code == 404:
            # Релизов ещё нет — не ошибка, просто нечего ставить.
            _set_state(status="idle", available=False, latest="")
            result = state()
            _remember_check(config)
            return result
        if resp.status_code == 403 and "rate limit" in str(getattr(resp, "text", "")).lower():
            # GitHub latest-release redirect is public and does not spend REST quota.
            page = config.request("GET", _RELEASES_PAGE, timeout=CHECK_TIMEOUT,
                                  use_proxy=bool(config.get("updates.use_proxy", True)),
                                  allow_redirects=True,
                                  headers={"User-Agent": "VeryBadYoutubeDownloader-updater"})
            page.raise_for_status()
            final_url = str(getattr(page, "url", "") or "")
            match = re.fullmatch(r"https://github\.com/" +
                                 re.escape(GITHUB_REPO) + r"/releases/tag/(v\d+\.\d+\.\d+)/?", final_url)
            if not match:
                raise ValueError("GitHub ограничил API; не удалось определить версию по странице релиза")
            tag = match.group(1)
            version = tag[1:]
            filename = "VeryBadYoutubeDownloader-{}-windows-x64.zip".format(tag)
            base = "https://github.com/{}/releases/download/{}/".format(GITHUB_REPO, tag)
            info = {"tag": tag, "version": version,
                    "zip_url": base + filename,
                    "sha256_url": base + filename + ".sha256",
                    "release_notes": _release_notes_from_html(getattr(page, "text", ""))}
        else:
            resp.raise_for_status()
            info = parse_release(resp.json())
    except Exception as exc:
        logger.warning("Проверка обновлений не удалась: %s", exc)
        _set_state(status="error", error_stage="check", error=str(exc), available=False, latest="")
        result = state()
        _remember_check(config)
        return result
    try:
        newer = compare_versions(info["version"], current) > 0
    except ValueError as exc:
        logger.warning("Сравнение версий не удалось: %s", exc)
        newer = False
    _set_state(status="staged" if staged_manifest() else "idle",
               available=newer, latest=info["version"],
               zip_url=info["zip_url"], sha256_url=info["sha256_url"],
               release_notes=info.get("release_notes", ""),
               error="")
    result = state()
    _remember_check(config)
    return result


def _remember_check(config) -> None:
    try:
        config.set("updates.last_check", int(time.time()))
        config.save()
    except Exception as exc:
        logger.warning("updates.last_check не сохранён: %s", exc)


def should_autostart_check(config) -> bool:
    """Автопроверка при запуске: режим startup и прошло > CHECK_THROTTLE."""
    if str(config.get("updates.mode", "startup")) != "startup":
        return False
    try:
        last = int(config.get("updates.last_check", 0) or 0)
    except (TypeError, ValueError):
        last = 0
    return time.time() - last > CHECK_THROTTLE


def _read_sha256_file(text: str, zip_name: str) -> str:
    """Достать digest zip из содержимого .sha256 ('<hex>  <name>')."""
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].strip().lower() == zip_name.lower():
            digest = parts[0].strip().lower()
            if re.fullmatch(r"[0-9a-f]{64}", digest):
                return digest
    raise ValueError(".sha256 не содержит ожидаемого файла")


def download_and_stage(config, zip_url: str, sha256_url: str, *, release=None,
                       speed_controller=None) -> dict:
    """Скачать zip, проверить SHA256 и распаковать в data/updates/staged-*.

    Пользовательские данные не затрагиваются: из zip берутся только
    exe/_internal/прочие файлы сборки (data/ и logs/ отбрасываются).
    """
    _set_state(status="downloading", error="", downloaded=0, total=0)
    try:
        if release is None:
            info = check_release(config)
            if info.get("status") == "error":
                return info
        else:
            # Повтор скачивания использует ссылки из последней успешной проверки.
            info = release
        if not info.get("available"):
            raise ValueError("устанавливать нечего: новой версии нет")
        zip_url = info.get("zip_url") or zip_url
        sha256_url = info.get("sha256_url") or sha256_url
        if not zip_url or not sha256_url:
            raise ValueError("нет ссылок на ассеты релиза")
        _set_state(status="downloading", available=True,
                   latest=info.get("latest") or info.get("version", ""))

        base = updates_dir()
        base.mkdir(parents=True, exist_ok=True)
        # Имя zip строим из проверенной версии, а не из сегмента URL:
        # валидация ниже допускает только доверенный путь этого релиза
        # (github.com/<repo>/releases/download/v<version>/<имя>), так что
        # ни '..'-escape, ни чужой файл в data/updates не пройдут.
        release_version = str(info.get("latest") or info.get("version") or "")
        if not re.fullmatch(r"\d+\.\d+\.\d+", release_version):
            raise ValueError(
                "некорректная версия релиза: {!r}".format(release_version))
        zip_name = "VeryBadYoutubeDownloader-v{}-windows-x64.zip".format(
            release_version)
        zip_url = _trusted_release_asset_url(
            zip_url, "v" + release_version, zip_name)
        sha256_url = _trusted_release_asset_url(
            sha256_url, "v" + release_version, zip_name + ".sha256")

        resp = config.request("GET", sha256_url, timeout=CHECK_TIMEOUT,
                              use_proxy=bool(config.get("updates.use_proxy", True)))
        resp.raise_for_status()
        _assert_trusted_download_url(
            str(getattr(resp, "url", "") or sha256_url))
        expected = _read_sha256_file(resp.text, zip_name)

        zip_path = base / zip_name
        _download_file(config, zip_url, zip_path, speed_controller)
        _set_state(status="preparing")
        digest = _sha256_of(zip_path)
        if digest != expected:
            raise ValueError(
                "SHA256 zip не совпал: ожидалось {}, получено {}".format(
                    expected, digest))

        staging = base / "staged-{}".format(info["latest"])
        _extract_staging(zip_path, staging)
        if not (staging / "VeryBadYoutubeDownloader.exe").is_file():
            raise ValueError("В архиве нет VeryBadYoutubeDownloader.exe")
        manifest = {
            "version": info["latest"],
            "release_notes": info.get("release_notes", ""),
            "sha256": digest,
            "zip": zip_name,
            "staged_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        (staging / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8")
        _cleanup_stale_staging(base, keep=staging)
        _set_state(status="staged", staged_version=info["latest"], error="")
        return state()
    except Exception as exc:
        logger.warning("Скачивание/распаковка обновления не удались: %s", exc)
        _set_state(status="error", error_stage="download", error=str(exc))
        return state()


def _download_file(config, url: str, dest: Path, speed_controller=None) -> None:
    """Потоковая загрузка в temp рядом с целью, затем атомарный replace.

    URL перед вызовом уже проверен на доверенный путь релиза; здесь
    проверяем ФИНАЛЬНЫЙ адрес после редиректов — он не должен увести
    zip на сторонний хост.
    """
    tmp = dest.with_name(dest.name + ".part")
    resp = config.request("GET", url, timeout=CHECK_TIMEOUT, stream=True,
                          use_proxy=bool(config.get("updates.use_proxy", True)))
    try:
        resp.raise_for_status()
        _assert_trusted_download_url(str(getattr(resp, "url", "") or url))
        headers = getattr(resp, "headers", {})
        total = int(headers.get("Content-Length") or 0) if not headers.get("Content-Encoding") else 0
        received = 0
        _set_state(total=total, downloaded=0)
        with open(tmp, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=32 * 1024):
                if chunk:
                    if speed_controller is not None:
                        speed_controller.on_bytes(len(chunk))
                    fh.write(chunk)
                    received += len(chunk)
                    _set_state(downloaded=received)
            if total and received != total:
                raise ValueError("Обновление скачано не полностью")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, dest)
    finally:
        if hasattr(resp, "close"):
            resp.close()
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _sha256_of(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


_STAGING_EXCLUDE_DIRS = {"data", "logs"}


def _extract_staging(zip_path: Path, staging: Path) -> None:
    """Распаковка сборки без data//logs//выхода за пределы (zip-slip)."""
    staging_root = staging.resolve()
    if staging.exists():
        import shutil
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    with zipfile.ZipFile(zip_path) as zf:
        for entry in zf.infolist():
            name = entry.filename.replace("\\", "/")
            parts = [p for p in name.split("/") if p not in ("", ".")]
            if not parts:
                continue
            if any(p == ".." for p in parts):
                raise ValueError("zip-slip в архиве: {!r}".format(name))
            if parts[0].lower() in _STAGING_EXCLUDE_DIRS:
                continue
            target = (staging_root.joinpath(*parts)).resolve()
            if not str(target).startswith(str(staging_root) + os.sep) \
                    and target != staging_root:
                raise ValueError("zip-slip в архиве: {!r}".format(name))
            if entry.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(entry) as src, open(target, "wb") as dst:
                    while True:
                        chunk = src.read(1024 * 1024)
                        if not chunk:
                            break
                        dst.write(chunk)


def _cleanup_stale_staging(base: Path, keep: Path) -> None:
    """Оставить один staged-* (последний выигрыш) и старые zip убрать."""
    import shutil
    for entry in base.glob("staged-*"):
        if entry != keep:
            shutil.rmtree(entry, ignore_errors=True)
    current_tag = "v{}".format(keep.name[len("staged-"):]) \
        if keep.name.startswith("staged-") else None
    for zip_file in base.glob("VeryBadYoutubeDownloader-*.zip"):
        if current_tag and current_tag not in zip_file.name:
            try:
                zip_file.unlink()
            except OSError:
                pass


def staged_manifest() -> dict | None:
    """Манифест подготовленной установки, если staged-каталог цел."""
    base = updates_dir()
    if not base.is_dir():
        return None
    import version
    best = None
    for staging in base.glob("staged-*"):
        manifest_path = staging / "manifest.json"
        try:
            manifest = json.loads(
                manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(manifest, dict) or not manifest.get("version"):
            continue
        target = manifest["version"]
        try:
            if (staging.name != f"staged-{target}" or
                    compare_versions(target, best["version"] if best else version.__version__) <= 0):
                continue
        except ValueError:
            continue
        if not (staging / "VeryBadYoutubeDownloader.exe").is_file():
            continue
        manifest = dict(manifest)
        manifest["dir"] = str(staging)
        best = manifest
    return best


def updater_script_path() -> Path | None:
    """self_update.ps1: в frozen — _internal/scripts, иначе — scripts/."""
    if getattr(sys, "frozen", False):
        candidate = Path(sys._MEIPASS) / "scripts" / "self_update.ps1"
    else:
        candidate = Path(__file__).resolve().parent / "scripts" \
            / "self_update.ps1"
    return candidate if candidate.is_file() else None


def handoff() -> bool:
    """Запустить self_update.ps1 без окна: он дождётся смерти процесса,
    сделает swap с бэкапом и перезапустит приложение. Вызывается при
    выходе, когда состояние 'staged' и пользователь подтвердил установку.
    """
    if not getattr(sys, "frozen", False):
        logger.warning("handoff: обновление доступно только в установленной сборке")
        return False
    manifest = staged_manifest()
    if not manifest:
        logger.warning("handoff: подготовленной установки нет")
        return False
    base = updates_dir()
    base.mkdir(parents=True, exist_ok=True)
    # Скрипт не должен запускаться из _internal: каталог заменяется им самим.
    script = base / "self_update.ps1"
    try:
        import shutil
        shutil.copy2(updater_script_path(), script)
    except OSError as exc:
        logger.error("handoff: не удалось подготовить скрипт обновления: %s", exc)
        return False
    # update.log пишет только PowerShell в UTF-8. Отдельно сохраняем ошибки запуска.
    log_path = base / "powershell.log"
    import subprocess
    flags = 0
    if sys.platform == "win32":
        # Windows PowerShell может завершиться с кодом 0 до выполнения
        # -File при DETACHED_PROCESS. Нужна собственная невидимая консоль.
        flags = (subprocess.CREATE_NO_WINDOW
                 | subprocess.CREATE_NEW_PROCESS_GROUP
                 | subprocess.CREATE_BREAKAWAY_FROM_JOB)
    cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
           "-File", str(script),
           "-Staged", manifest["dir"],
           "-Install", str(Path(sys.executable).resolve().parent
                           if getattr(sys, "frozen", False)
                           else app_paths.BASE_DIR),
           "-AppPid", str(os.getpid()),
           "-Version", str(manifest["version"])]
    try:
        with open(log_path, "ab", buffering=0) as log_file:
            subprocess.Popen(
                cmd, creationflags=flags or 0, cwd=str(base),
                stdout=log_file, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, close_fds=True)
    except OSError as exc:
        # Breakaway может запретить job-объект — повтор без него.
        if sys.platform == "win32":
            flags &= ~subprocess.CREATE_BREAKAWAY_FROM_JOB
            try:
                with open(log_path, "ab", buffering=0) as log_file:
                    subprocess.Popen(
                        cmd, creationflags=flags, cwd=str(base),
                        stdout=log_file, stderr=subprocess.STDOUT,
                        stdin=subprocess.DEVNULL, close_fds=True)
            except OSError as exc2:
                logger.error("handoff: запуск апдейтера не удался: %s", exc2)
                return False
        else:
            logger.error("handoff: запуск апдейтера не удался: %s", exc)
            return False
    logger.info("handoff: апдейтер запущен (версия %s)", manifest["version"])
    _set_state(status="installing", error="", latest=manifest["version"])
    return True


def mark_updated_ok() -> None:
    """Старт после обновления: ps1 ждёт .updated_ok, чтобы убрать бэкапы.

    Маркер пишем только если .updated_pending (оставлен апдейтером) несёт
    ТЕКУЩУЮ версию — значит swap прошёл и приложение живо.
    """
    pending = updates_dir() / ".updated_pending"
    try:
        expected = pending.read_text(encoding="utf-8").strip()
    except OSError:
        return
    import version
    if expected != version.__version__:
        logger.warning("updated_pending несёт %s, запущено %s",
                       expected, version.__version__)
        return
    (updates_dir() / ".updated_ok").write_text(
        version.__version__, encoding="utf-8")
    try:
        pending.unlink()
    except OSError:
        pass
    logger.info("Обновление до %s подтверждено", version.__version__)


def reset_error() -> None:
    _set_state(status="staged" if staged_manifest() else "idle", error="")

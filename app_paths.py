"""Пути данных приложения (портативный режим).

Все служебные файлы — конфиг, состояние загрузок, история уведомлений,
кеш превью и аватаров, архив yt-dlp — хранятся рядом с программой,
в папке ``data/``: приложение можно переносить целиком одной папкой.
Скачанные видео и файлы .part по-прежнему кладутся в выбранную
пользователем директорию.

"""
import logging
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

# В замороженном приложении (PyInstaller) — данные рядом с exe.
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
LOGS_DIR = BASE_DIR / "logs"

CONFIG_PATH = DATA_DIR / "config.json"
STATE_PATH = DATA_DIR / "downloads_state.json"
NOTIFICATIONS_PATH = DATA_DIR / "notifications.json"
THUMB_CACHE_DIR = DATA_DIR / "thumb_cache"
AVATAR_CACHE_DIR = DATA_DIR / "avatar_cache"
# Архив yt-dlp «что уже скачано» — в data/, а не в папке видео.
ARCHIVE_PATH = DATA_DIR / ".download_archive.txt"
# Субтитры (при режиме хранения «В папке программы»).
SUBTITLES_DIR = DATA_DIR / "subtitles"

# data/ создаётся при импорте — до первого чтения конфига.
try:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SUBTITLES_DIR.mkdir(parents=True, exist_ok=True)
except OSError:
    pass


_COOKIE_TEMP_NAME = re.compile(r"ytdl_cookies_[a-z0-9_]{8}\.txt")
_ATOMIC_TEMP_NAME = re.compile(r"(?:archive_|config_|dlstate_)[a-z0-9_]{8}\.tmp")


def cleanup_abandoned_temporary_files(*, legacy_directory: Path | None = None) -> int:
    """Убрать временные файлы после получения блокировки экземпляра."""
    legacy_directory = legacy_directory if legacy_directory is not None else Path(tempfile.gettempdir())
    removed = 0
    for directory, patterns in (
            (DATA_DIR, (_COOKIE_TEMP_NAME, _ATOMIC_TEMP_NAME)),
            (legacy_directory, (_COOKIE_TEMP_NAME,))):
        try:
            for path in directory.iterdir():
                if any(pattern.fullmatch(path.name) for pattern in patterns):
                    try:
                        if path.is_file() and not path.is_symlink():
                            path.unlink()
                            removed += 1
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        logging.getLogger(__name__).warning("Не удалось удалить временный файл: %s", exc)
        except FileNotFoundError:
            continue
        except OSError as exc:
            logging.getLogger(__name__).warning("Не удалось прочитать каталог временных файлов: %s", exc)
    return removed


def ffmpeg_executable() -> str:
    bundled = Path(__file__).resolve().parent / "resources" / "ffmpeg" / "ffmpeg.exe"
    if bundled.is_file():
        return str(bundled)
    if not getattr(sys, "frozen", False):
        configured = os.environ.get("VERYBAD_FFMPEG_DIR")
        for directory in (configured, BASE_DIR / "build" / "ffmpeg-essentials", BASE_DIR / "build" / "release-ffmpeg", BASE_DIR / "build" / "local-ffmpeg"):
            if directory is not None:
                executable = Path(directory) / "ffmpeg.exe"
                if executable.is_file():
                    return str(executable.resolve())
    return shutil.which("ffmpeg") or "ffmpeg"

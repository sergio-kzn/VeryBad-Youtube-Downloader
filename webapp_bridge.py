"""Мост между движком загрузок и веб-интерфейсом pywebview.

Единственный поток, вызывающий evaluate_js — dispatch-поток Bridge:
evaluate_js блокирует вызывающего, поэтому из слушателей движка и
_progress_hook его звать нельзя.
"""
import base64
import ctypes
import io

import http.cookiejar
import json
import logging
import os
import queue
import re
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

import app_paths
import media_repair
import theme as app_theme
import notifications2
from config import Config, FILENAME_TEMPLATE_VARIABLES
from downloader import (ENGINE_EVENTS, NotAVideoUrlError, _youtube_video_id,
                        audio_language_display, subtitle_language_options)
from notifications2 import NotificationCenter2, set_activation_callback
from paste_links import MAX_MULTI_PASTE, parse_paste_links
from site_limit import site_limiter
from subtitle_viewer import existing_subtitles, read_subtitle_text
from webapp_cache import cache_filename, clear_cache, directory_size, thumbnail_cache_key
logger = logging.getLogger(__name__)


def _update_state_snapshot() -> dict:
    """Снимок состояния обновлятора для meta статус-бара (без падений)."""
    try:
        import updater
        return updater.state()
    except Exception as exc:
        logger.debug("updater недоступен: %s", exc)
        return {"status": "idle", "available": False, "current": "",
                "latest": "", "error": ""}

SNAPSHOT_INTERVAL = 0.2      # снимки задач не чаще 5 Гц
MAX_EVENTS_PER_FLUSH = 50    # лимит событий на один проход dispatch

_SNAPSHOT_FIELDS = (
    "video_id", "url", "title", "author", "duration", "thumbnail", "status",
    "progress", "speed", "downloaded_bytes", "total_bytes", "eta_seconds",
    "error_message", "file_path", "queued", "queue_position",
    "selected_quality", "audio_only", "audio_only_lang",
    "segment_current", "segment_count", "segment_progress",
    "is_merging", "merge_progress", "retry_attempt", "retry_phase",
    "retry_waiting_until", "live_status", "is_live", "live_check_at",
    "watched_on_youtube", "marking_youtube", "marking_left", "marking_stage",
    "mark_error",
    "session_expired", "age_restricted", "file_missing",
    "quality_refresh_pending", "copy_of", "download_directory",
    "deletion_queued",
    "media_stage", "probe_state", "probe_text", "mark_cancelled", "repair_feedback_code",
    # Волна 3b: таблица и контекстное меню
    "channel_url", "extra_info_loaded",
    "view_count", "probe_repairable", "probe_repair_kind", "subtitles_only",
    # Канал: аватар и подписчики; доп. информация для тултипа
    "subscriber_count", "channel_avatar_url",
    "like_count", "comment_count", "description",
    "thumbnail_variants", "selected_thumbnail_variant",
    # Качество/аудио: сырые списки для диалогов выбора
    "qualities", "audio_tracks", "selected_audio_language", "audio_auto_lang",
    # Расширенный прогресс: попытки, сегменты, последняя ошибка
    "attempt_count", "segment_downloaded", "segment_total", "last_error",
    # Задача 4: гейт «Получить (VOT)» в ячейке субтитров
    "vot_enabled",
)


def _read_clipboard_text(retries: int = 5) -> str:
    """Текст буфера обмена через user32 (CF_UNICODETEXT)."""
    CF_UNICODETEXT = 13
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    # На Win64 дескрипторы 64-битные: без явных сигнатур ctypes усекает
    # их до 32-бит int, и c_wchar_p(ptr) падает в access violation.
    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.restype = ctypes.c_int
    user32.GetClipboardData.argtypes = [ctypes.c_uint]
    user32.GetClipboardData.restype = ctypes.c_void_p
    user32.CloseClipboard.restype = ctypes.c_int
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = ctypes.c_int
    for attempt in range(retries):
        if not user32.OpenClipboard(0):
            time.sleep(0.05 * (attempt + 1))
            continue
        try:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return ""
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return ""
            try:
                return ctypes.c_wchar_p(ptr).value or ""
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()
    return ""


def _fmt_elapsed(sec: float) -> str:
    """Формат времени: «ч:мм:сс» (часы без ведущего нуля)."""
    total = max(0, int(sec))
    minutes, seconds = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}"


# --- Серверный расчёт колонки «Качество / Аудио» ---------------------------
# Тексты и подсказки для этой колонки собираются на стороне Python.

_SELECTABLE_STATUSES = ("fetching", "pending", "paused", "error", "cancelled")

_TIP_REFRESHING = ("Обновляю данные о качестве и аудио…\n"
                   "Списки появятся по завершении.")
_TIP_QUALITY_UNKNOWN = ("Качества неизвестны. Нажмите\n"
                        "«Обновить», чтобы загрузить их.")
_TIP_TRACKS_UNKNOWN = ("Дорожки неизвестны. Нажмите\n"
                       "«Обновить», чтобы загрузить их.")


def _task_audio_display(task) -> str:
    """Суффикс языка дорожки или пустая строка."""
    explicit = str(getattr(task, "selected_audio_language", "") or "")
    lang = explicit or str(getattr(task, "audio_auto_lang", "") or "")
    if not lang:
        return ""
    tracks = getattr(task, "audio_tracks", None) or []
    if len(tracks) <= 1:
        return ""
    entry = next((t for t in tracks if t.get("code") == lang), None)
    if entry is None:
        return ""
    if not explicit and entry.get("original"):
        return ""
    return str(entry.get("name") or lang)


def _audio_only_track_text(task) -> str:
    """Название выбранной дорожки для задачи только с аудио."""
    from downloader import audio_language_display
    shown = _task_audio_display(task)
    if shown:
        return shown
    lang = str(getattr(task, "audio_only_lang", "") or "")
    if lang:
        return audio_language_display(lang)
    import i18n
    return i18n.tr("Оригинальная дорожка")


def _quality_row_text(task) -> str:
    """Текст качества с учётом статуса обновления."""
    import i18n
    tr = i18n.tr
    if getattr(task, "quality_refresh_pending", False):
        return tr("Только аудио") if getattr(task, "audio_only", False) else "..."
    if getattr(task, "audio_only", False):
        return tr("Только аудио")
    if task.selected_quality:
        return task.selected_quality
    if task.status == "fetching":
        return "..."
    if getattr(task, "qualities", None) or []:
        return tr("Лучшее доступное")
    return "—"


def _audio_row_text(task) -> str:
    """Текст аудиодорожки с учётом доступных метаданных."""
    import i18n
    tr = i18n.tr
    tracks = getattr(task, "audio_tracks", None) or []
    if task.status == "fetching":
        return "..."
    if not tracks:
        return tr("Дорожки неизвестны")
    if len(tracks) == 1:
        t0 = tracks[0]
        audio = str(t0.get("name") or t0.get("code") or tr("Одна дорожка"))
        if t0.get("original"):
            audio += tr(" (оригинал)")
        return audio
    if getattr(task, "audio_only", False):
        return _audio_only_track_text(task) or tr("Дорожка по умолчанию")
    return _task_audio_display(task) or tr("Дорожка по умолчанию")


def _quality_clickable(task) -> bool:
    if getattr(task, "quality_refresh_pending", False):
        return False
    return task.status in _SELECTABLE_STATUSES


def _audio_clickable(task) -> bool:
    """Аудиодорожку можно выбирать только до завершения загрузки."""
    if getattr(task, "quality_refresh_pending", False):
        return False
    tracks = getattr(task, "audio_tracks", None) or []
    if len(tracks) <= 1:
        return False
    return task.status in _SELECTABLE_STATUSES


def _fmt_size_approx(b) -> str:
    """Порт QualityAudioDelegate._fmt_size: «~142.5 МБ» ('' если неизвестен)."""
    import i18n
    tr = i18n.tr
    try:
        b = int(b or 0)
    except (TypeError, ValueError):
        return ""
    if b <= 0:
        return ""
    if b < 1024:
        return tr("~{} Б").format(b)
    if b < 1024 ** 2:
        return tr("~{:.1f} КБ").format(b / 1024)
    if b < 1024 ** 3:
        return tr("~{:.1f} МБ").format(b / 1024 ** 2)
    return tr("~{:.1f} ГБ").format(b / 1024 ** 3)


def _quality_size_text(q) -> str:
    """Суффикс « · ~142.5 МБ» (порт _quality_size_text:2900-2918)."""
    try:
        size = int(q.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    if size <= 0:
        sizes = q.get("sizes") or []
        try:
            size = max((int(s) for s in sizes), default=0)
        except (TypeError, ValueError):
            size = 0
    s = _fmt_size_approx(size)
    return f" · {s}" if s else ""


def _quality_list_lines(task, marker: str) -> list:
    """Порт _quality_list_lines: качества от лучшего к худшему с размерами."""
    qualities = getattr(task, "qualities", None) or []
    current = str(getattr(task, "selected_quality", "") or "")
    lines = []
    for q in qualities:
        text = "  " + str(q.get("quality") or "")
        text += _quality_size_text(q)
        if current and str(q.get("quality")) == current:
            text += f" ← {marker}"
        lines.append(text)
    return lines


def _audio_list_lines(task, marker: str) -> list:
    """Порт _audio_list_lines: дорожки с пометкой текущей."""
    import i18n
    tr = i18n.tr
    tracks = getattr(task, "audio_tracks", None) or []
    explicit = str(getattr(task, "selected_audio_language", "") or "")
    lang = explicit or str(getattr(task, "audio_auto_lang", "") or "")
    if getattr(task, "audio_only", False) and not explicit:
        lang = str(getattr(task, "audio_only_lang", "") or "")
    current = next((t for t in tracks
                    if str(t.get("code")) == lang), None)
    if current is None and not lang:
        current = next((t for t in tracks if t.get("original")), None)
    lines = []
    for t in tracks:
        name = str(t.get("name") or t.get("code") or "—")
        if t.get("original"):
            name += tr(" (оригинал)")
        line = "  " + name
        if current is not None and t is current:
            line += f" ← {marker}"
        lines.append(line)
    return lines


def _quality_tip(task) -> str:
    """Порт _quality_tip/_completed_quality_tip: список качеств + подсказка."""
    import i18n
    tr = i18n.tr
    if getattr(task, "quality_refresh_pending", False):
        return tr(_TIP_REFRESHING)
    if task.status == "completed":
        lines = _quality_list_lines(task, tr("скачано"))
        if not lines:
            return tr(_TIP_QUALITY_UNKNOWN)
        return (tr("Доступные качества:\n") + "\n".join(lines) + tr("\n\n"
                "Чтобы поменять качество, нажмите:\n"
                "«Скачать заново»"))
    if getattr(task, "audio_only", False):
        # Строка-заглушка «Только аудио»: список дорожек вместо качеств
        lines = _audio_list_lines(task, tr("скачано")) \
            if task.status == "completed" else []
        if lines:
            tip = (tr("Скачано: только аудио (без видеодорожки).\n"
                      "Доступные дорожки:\n") + "\n".join(lines))
            if len(getattr(task, "audio_tracks", None) or []) > 1:
                tip += tr("\n\nКлик — выбрать другую дорожку")
            return tip
        return tr("Только аудио (без видеодорожки) — качество видео неприменимо.")
    lines = _quality_list_lines(task, tr("выбрано"))
    if getattr(task, "selected_quality", "") or not lines:
        return tr(_TIP_QUALITY_UNKNOWN) if not lines else \
            tr("Доступные качества:\n") + "\n".join(lines)
    return tr("Доступные качества:\n") + "\n".join(lines)


def _audio_tip(task) -> str:
    """Порт _audio_tip: список дорожек + что произойдёт по клику."""
    import i18n
    tr = i18n.tr
    if getattr(task, "quality_refresh_pending", False):
        return tr(_TIP_REFRESHING)
    if getattr(task, "audio_only", False):
        tip = (tr("Скачано: только аудио (без видеодорожки).\n"
                  "Доступные дорожки:\n")
               + "\n".join(_audio_list_lines(task, tr("скачано"))))
        if task.status == "completed":
            tip += tr("\n\nЧтобы выбрать другую дорожку, добавьте ссылку ещё раз.")
        else:
            tip += tr("\n\nКлик — выбрать другую дорожку")
        return tip
    tip = tr("Выбрать аудиодорожку")
    lines = _audio_list_lines(
        task, tr("скачано") if task.status == "completed" else tr("выбрано"))
    if lines:
        tip += ":\n" + "\n".join(lines)
    if task.status == "completed":
        tip = tr("Доступные дорожки:") + ("\n" + "\n".join(
            _audio_list_lines(task, tr("скачано"))) if lines else "")
        tip += tr("\n\nЧтобы выбрать другую дорожку, добавьте ссылку ещё раз.")
    return tip


def _fmt_speed(bps: int) -> str:
    # КБ/с / МБ/с с одной десятичной цифрой.
    kb = bps / 1024.0
    if kb >= 1024:
        return "{:.1f} МБ/с".format(kb / 1024.0)
    return "{:.1f} КБ/с".format(kb)


def _file_size_on_disk(task) -> int:
    """Размер файла на диске; 0, если файл отсутствует."""
    path = getattr(task, "file_path", "") or ""
    if not path:
        return 0
    try:
        return os.path.getsize(path) if os.path.isfile(path) else 0
    except OSError:
        return 0


def _task_to_dict(task, vot_enabled: bool = True) -> dict:
    """Снимок задачи для JS: только отображаемые поля."""
    data = {}
    for name in _SNAPSHOT_FIELDS:
        value = getattr(task, name, None)
        if isinstance(value, float):
            value = round(value, 3)
        data[name] = value
    data["file_size"] = _file_size_on_disk(task)
    # Задача 4: гейт ссылки «Получить (VOT)» в ячейке субтитров
    data["vot_enabled"] = bool(vot_enabled)
    data["log_count"] = len(getattr(task, "download_log", ()) or ())
    # Субтитры в 3b — текстом: счётчики вместо словарей/списков
    data["subtitles_downloaded"] = len(getattr(task, "downloaded_subtitles", {}) or {})
    data["subtitles_available"] = len(getattr(task, "available_subtitles", []) or [])
    # В снапшот попадает краткий фрагмент описания.
    desc = getattr(task, "description", None) or ""
    data["description"] = desc[:300]
    data["description_preview"] = desc[:420]
    # Задача 6: колонка «Качество / Аудио» — тексты и тултипы считает сервер
    from download_statuses import is_metadata_missing
    if is_metadata_missing(task):
        data["quality_display"] = ""
        data["audio_display"] = ""
        data["quality_clickable"] = False
        data["audio_clickable"] = False
        data["quality_tip"] = ""
        data["audio_tip"] = ""
    else:
        data["quality_display"] = _quality_row_text(task)
        data["audio_display"] = _audio_row_text(task)
        data["quality_clickable"] = _quality_clickable(task)
        data["audio_clickable"] = _audio_clickable(task)
        data["quality_tip"] = _quality_tip(task)
        data["audio_tip"] = _audio_tip(task)
    # Задача 7: живое время загрузки (округляем до 0.1 с)
    try:
        data["elapsed"] = round(task.timer_elapsed(), 1)
    except Exception:
        data["elapsed"] = 0.0
    return data


def _signature(data: dict) -> tuple:
    """Кортеж отображаемых полей с округлением — отсекает шум перерисовки."""
    return (
        data.get("status"), data.get("queued"), data.get("queue_position"),
        round(data.get("progress") or 0, 1),
        round((data.get("speed") or 0) / 1024),
        data.get("eta_seconds"), data.get("error_message"),
        data.get("title"), data.get("author"), data.get("thumbnail"),
        data.get("segment_current"), data.get("segment_count"),
        data.get("is_merging"), data.get("merge_progress"),
        data.get("retry_attempt"), data.get("retry_phase"),
        data.get("live_status"), data.get("is_live"),
        data.get("file_missing"), data.get("session_expired"),
        data.get("age_restricted"),
        data.get("mark_error"),
        data.get("marking_youtube"), data.get("marking_left"),
        data.get("marking_stage"), data.get("mark_cancelled"),
        data.get("watched_on_youtube"),
        data.get("quality_refresh_pending"), data.get("log_count"),
        data.get("downloaded_bytes"), data.get("total_bytes"),
        data.get("selected_quality"), data.get("file_path"),
        round((data.get("file_size") or 0) / (1024 * 1024)),
        data.get("channel_url"), data.get("extra_info_loaded"),
        data.get("view_count"),
        data.get("media_stage"), data.get("probe_state"), data.get("probe_text"),
        data.get("probe_repairable"), data.get("probe_repair_kind"),
        data.get("repair_feedback_code"),
        data.get("subtitles_downloaded"), data.get("subtitles_available"),
        data.get("subscriber_count"), data.get("channel_avatar_url"),
        data.get("like_count"), data.get("comment_count"),
        data.get("description"),
        data.get("description_preview"), data.get("thumbnail_variants"),
        data.get("selected_thumbnail_variant"),
        # Задачи 6-7: перерисовка качества/аудио и расширенного прогресса
        data.get("quality_display"), data.get("audio_display"),
        data.get("quality_tip"), data.get("audio_tip"),
        data.get("selected_audio_language"),
        data.get("attempt_count"), round(data.get("elapsed") or 0),
        data.get("segment_downloaded"), data.get("segment_total"),
        data.get("last_error"),
        # Задача 4: гейт VOT в ячейке субтитров
        data.get("vot_enabled"),
    )


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


# --- Волна 4a: страница настроек --------------------------------------------
# Спека ключей (аналитический план 1.1): тип / диапазоны / enum / кастом.
# Ключи DEFAULT_CONFIG вне диалога не обслуживаются (план «не переносить»;
# proxy.enabled синхронизирует set_settings как mode == 'custom').
_SETTINGS_EXCLUDED = (
    "_schema_version", "view_mode", "table_columns", "table_sort",
    "table_thumb_size",
    "youtube_auth.browser", "global_speed_limit", "speed_limit_mode",
    "auto_download", "audio_only_mode", "proxy.enabled",
    "subtitles.vot.enabled", "subtitles.vot.use_proxy",
    "subtitles.vot.worker_host",
)
# Секреты: в get_settings не отдаются; в set_settings пустая строка
# означает «оставить прежнее значение из конфига».
_SETTINGS_SECRETS = ("proxy.username", "proxy.password")

MAX_SPEED_BPS = 1000 * 1024 * 1024
# Список языков, поддерживаемых настройками предпочтений.
_PREFERRED_LANGUAGES = (
    "ru", "en", "uk", "de", "fr", "es", "it", "pt", "pl", "nl",
    "tr", "ar", "hi", "ja", "ko", "zh", "sv", "cs", "ro", "el",
    "th", "vi", "id", "ms",
)
_PROXY_MODES = ("none", "system", "custom")
_SUBTITLE_STORAGE_MODES = ("data", "video", "custom")

_SETTINGS_SPEC = {
    # Общие
    "minimizeToTrayOnClose": {"t": "bool"},
    "minimizeToTrayOnMinimize": {"t": "bool"},
    "paste_on_hotkey": {"t": "bool"},
    "debug_logging": {"t": "bool"},
    "theme": {"t": "enum", "values": lambda: [k for k, _ in
                                              app_theme.THEME_CHOICES]},
    "language": {"t": "enum", "values": lambda: list(
        _available_languages())},
    "connection.check_interval_seconds": {"t": "int", "min": 3, "max": 600},
    "prevent_sleep": {"t": "bool"},
    # Загрузки
    "max_concurrent_downloads": {"t": "int", "min": 1, "max": 10},
    "max_site_connections": {"t": "int", "min": 1, "max": 30},
    "global_speed_limit_bps": {"t": "speed"},
    "temporary_speed_limit_bps": {"t": "speed"},
    "retry_count": {"t": "int", "min": 0, "max": 999},
    "retry_delay_seconds": {"t": "int", "min": 1, "max": 600},
    "download_all_thumbnails": {"t": "bool"},
    "extra_info_autoload": {"t": "bool"},
    "live_check_interval_minutes": {"t": "int", "min": 1, "max": 60},
    # Видео
    "max_resolution": {"t": "enum", "values": ("720p", "1080p", "1440p",
                                               "2160p")},
    "download_dir": {"t": "str"},
    "audio_language.preferred": {"t": "enum", "values": _PREFERRED_LANGUAGES},
    "audio_language.auto_dub": {"t": "bool"},
    "subtitles.auto_download": {"t": "bool"},
    "subtitles.vot.auto_fallback": {"t": "bool"},
    "subtitles.preferred_language": {"t": "subs_lang"},
    "subtitles.storage_mode": {"t": "enum",
                               "values": _SUBTITLE_STORAGE_MODES},
    "subtitles.custom_dir": {"t": "str"},
    # Прокси
    "proxy.mode": {"t": "enum", "values": _PROXY_MODES},
    "proxy.type": {"t": "proxy_type"},
    "proxy.address": {"t": "proxy_address"},
    "proxy.port": {"t": "proxy_port"},
    "proxy.auth": {"t": "bool"},
    "proxy.username": {"t": "str"},
    "proxy.password": {"t": "str"},
    # Файлы
    "filename_template": {"t": "template"},
    "remove_emojis": {"t": "bool"},
    "format": {"t": "enum", "values": ("mp4", "mkv", "webm")},
    # Уведомления
    "notifications.enabled": {"t": "bool"},
    "notifications.on_started": {"t": "bool"},
    "notifications.on_link_added": {"t": "bool"},
    "notifications.on_watched_marked": {"t": "bool"},
    "notifications.on_watched_mark_error": {"t": "bool"},
    "notifications.on_success": {"t": "bool"},
    "notifications.on_error": {"t": "bool"},
    "notifications.on_warning": {"t": "bool"},
    "notifications.on_info": {"t": "bool"},
    # Аккаунт YouTube (кнопки входа — фаза 6; поля конфига работают)
    "youtube_auth.auto_mark": {"t": "bool"},
    "youtube_auth.show_browser_window": {"t": "bool"},
    "youtube_auth.mark_tail_seconds": {"t": "int", "min": 1, "max": 300},
    "youtube_auth.mark_settle_seconds": {"t": "int", "min": 1, "max": 120},
    # Обновления (last_check/last_seen_version — служебные, вне формы)
    "updates.mode": {"t": "enum", "values": ("startup", "manual")},
    "updates.use_proxy": {"t": "bool"},
    "updates.auto_install": {"t": "bool"},
}

_DEFAULTS = {
    "theme": "auto", "language": "ru",
    "connection.check_interval_seconds": 10,
    "max_concurrent_downloads": 1, "max_site_connections": 10,
    "global_speed_limit_bps": 0, "temporary_speed_limit_bps": 500 * 1024,
    "retry_count": 3, "retry_delay_seconds": 10,
    "download_all_thumbnails": True, "extra_info_autoload": True,
    "live_check_interval_minutes": 5, "max_resolution": "1080p",
    "audio_language.preferred": "ru", "audio_language.auto_dub": True,
    "subtitles.preferred_language": "ru", "subtitles.storage_mode": "data",
    "proxy.mode": "none", "proxy.type": "https",
    "filename_template": "{author} - {title}", "remove_emojis": True,
    "format": "mp4", "prevent_sleep": True,
    "youtube_auth.mark_tail_seconds": 25,
    "youtube_auth.mark_settle_seconds": 10,
}


def _available_languages():
    import i18n
    return i18n.get_available_languages().keys()


def _default_for(key: str):
    from config import DEFAULT_CONFIG
    value = DEFAULT_CONFIG
    for part in key.split("."):
        if not isinstance(value, dict) or part not in value:
            return _DEFAULTS.get(key)
        value = value[part]
    return value


def _fake_proxy_config(mode, ptype, address, port, auth,
                       username, password):
    """Config-фейк только с прокси-полями (зеркало _proxy_config:1763)."""
    config = Config.__new__(Config)
    config.data = {"proxy": {
        "mode": mode, "type": ptype, "address": address, "port": port,
        "auth": bool(auth), "username": username, "password": password,
    }}
    return config


def _cache_totals():
    """Размер кешей превью/аватаров + stale-лог старой версии (байт, шт)."""
    total = (directory_size(app_paths.THUMB_CACHE_DIR)
             + directory_size(app_paths.AVATAR_CACHE_DIR))
    files = 0
    stale_log = Path.home() / ".verybad_yt_downloader" / "app_messages.log"
    try:
        if stale_log.exists():
            total += stale_log.stat().st_size
            files += 1
    except OSError:
        pass
    return total, files


def _cache_clear() -> int:
    """Очистить кеши превью и аватаров, вернуть число удалённых файлов."""
    return (clear_cache(app_paths.THUMB_CACHE_DIR)
            + clear_cache(app_paths.AVATAR_CACHE_DIR))


def _validate_settings_values(config, values: dict):
    """Валидация плоского dict ключей — all-or-nothing (план 1.2).

    Возвращает (clean, errors, warnings): clean — только известные ключи,
    errors — {ключ: сообщение}, warnings — {ключ: сообщение} (шаблон).
    Секреты с пустым значением замещаются прежними из конфига.
    """
    import i18n
    tr = i18n.tr
    clean, errors, warnings = {}, {}, {}
    for key, value in values.items():
        spec = _SETTINGS_SPEC.get(key)
        if spec is None:
            if key in _SETTINGS_EXCLUDED:
                errors[key] = tr("Настройка не редактируется на этой странице")
            else:
                errors[key] = tr("Неизвестная настройка")
            continue
        kind = spec["t"]
        if key in _SETTINGS_SECRETS:
            # Пустое значение = «не менялся»: берём прежнее из конфига.
            if value is None or str(value) == "":
                value = config.get(key, "")
            clean[key] = str(value)
            continue
        if kind == "bool":
            if not isinstance(value, bool):
                errors[key] = tr("Ожидалось логическое значение")
                continue
            clean[key] = value
        elif kind in ("int", "speed"):
            try:
                num = int(value)
            except (TypeError, ValueError):
                errors[key] = tr("Ожидалось число")
                continue
            if num < 0:
                errors[key] = tr("Значение не может быть отрицательным")
                continue
            if kind == "speed":
                num = min(num, MAX_SPEED_BPS)
            else:
                if num < spec["min"] or num > spec["max"]:
                    errors[key] = tr("Значение должно быть от {} до {}").format(
                        spec["min"], spec["max"])
                    continue
            clean[key] = num
        elif kind == "enum":
            allowed = spec["values"]
            allowed = allowed() if callable(allowed) else list(allowed)
            if value not in allowed:
                errors[key] = tr("Недопустимое значение")
                continue
            clean[key] = value
        elif kind == "proxy_type":
            if value in (None, "", "none"):
                value = "https"  # legacy v1 → https (план 1.1)
            if value not in ("http", "https", "socks5"):
                errors[key] = tr("Недопустимое значение")
                continue
            clean[key] = value
        elif kind == "proxy_address":
            text = str(value or "")
            if any(c.isspace() or c in "/?#@" for c in text):
                errors[key] = tr("Адрес не должен содержать пробелы и /?#@")
                continue
            clean[key] = text
        elif kind == "proxy_port":
            text = str(value if value is not None else "").strip()
            if text:
                try:
                    if not 1 <= int(text) <= 65535:
                        raise ValueError
                except (TypeError, ValueError):
                    errors[key] = tr("Порт должен быть числом от 1 до 65535")
                    continue
            clean[key] = text
        elif kind == "subs_lang":
            text = str(value or "").strip()
            clean[key] = text or "ru"
        elif kind == "template":
            text = str(value or "")
            import re
            used = {m.group(1) for m in
                    re.finditer(r"\{(\w+)\}", text)}
            unknown = sorted(v for v in used
                             if v not in FILENAME_TEMPLATE_VARIABLES)
            clean[key] = text
            if unknown:
                warnings[key] = tr("Неизвестные переменные шаблона: {}").format(
                    ", ".join(unknown))
        else:  # str
            clean[key] = str(value if value is not None else "")
    # Кросс-правила (зеркало _save_and_close:1375-1382)
    if clean.get("subtitles.storage_mode") == "custom" \
            and not clean.get("subtitles.custom_dir"):
        errors["subtitles.custom_dir"] = tr("Выберите папку для субтитров.")
    if clean.get("proxy.mode") == "custom":
        fake = _fake_proxy_config(
            "custom",
            clean.get("proxy.type", "https"),
            clean.get("proxy.address", config.get("proxy.address", "")),
            clean.get("proxy.port", config.get("proxy.port", "")),
            clean.get("proxy.auth", config.get("proxy.auth", False)),
            clean.get("proxy.username", config.get("proxy.username", "")),
            clean.get("proxy.password", config.get("proxy.password", "")),
        )
        if not fake.get_proxy_url():
            errors["proxy.address"] = \
                tr("Укажите адрес и порт от 1 до 65535.")
    return clean, errors, warnings


def _larger_frame_urls(variant):
    """Крупные JPEG того же автокадра YouTube, от лучшего к меньшему."""
    name = variant.get('name')
    if name not in ('0', '1', '2', '3'):
        return
    match = re.fullmatch(
        r'https://(i[0-9]*\.ytimg\.com)/vi(?:_webp)?/([\w-]+)/(mq|hq|sd|maxres)?([0-3])\.(?:jpg|webp)',
        variant['url'].split('?', 1)[0])
    if not match or match[4] != name or match[3] == 'maxres':
        return
    base = f'https://{match[1]}/vi/{match[2]}/'
    width = variant.get('width') or 0
    if width < 1280:
        yield f'{base}maxres{name}.jpg'
    if width < 480 and match[3] not in ('hq', 'sd'):
        yield f'{base}hq{name}.jpg'


def _valid_frame(data, url):
    """Ответ и старый кэш могут содержать заглушку вместо крупного кадра."""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as image:
            min_width = 1280 if '/maxres' in url else 480
            if image.width < min_width or image.height < 270:
                return False
            image.load()
            return True
    except (OSError, ValueError, Image.DecompressionBombError):
        return False


class Api:
    """js_api: методы зовутся pywebview из отдельных потоков."""

    def __init__(self, bridge: "Bridge"):
        self._bridge = bridge
        self._update_gate = threading.Lock()
        self._update_prompt = ""
        self._pending_subtitle_ids: set[str] = set()
        self._pending_subtitle_lock = threading.Lock()

    # Превью web-слоя: URL-aware ключи и кеш data/thumb_cache.
    # В этом модуле используются только ключ и путь дискового кеша.
    _thumb_mem: dict = {}        # URL-aware cache key -> data-URL
    _thumb_inflight: dict = {}   # URL-aware cache key -> Event
    _thumb_lock = threading.Lock()

    def get_thumbnail(self, video_id: str) -> dict:
        try:
            return self._get_thumbnail(video_id)
        except Exception as exc:
            logger.warning("get_thumbnail %s: %s", video_id, exc)
            return {"ok": False}

    def _get_thumbnail(self, video_id: str) -> dict:
        engine = self._bridge._engine
        url = None
        with engine._lock:
            task = engine.tasks.get(video_id)
            if task is not None:
                url = getattr(task, "thumbnail", None)
        return self._get_thumbnail_url(video_id, url)

    def get_thumbnail_variant(self, video_id: str, index: int) -> dict:
        try:
            engine = self._bridge._engine
            with engine._lock:
                task = engine.tasks.get(video_id)
                variants = list(getattr(task, "thumbnail_variants", None) or []) if task else []
            idx = int(index)
            if idx < 0 or idx >= len(variants):
                return {"ok": False}
            variant = variants[idx]
            name = str(variant.get("name") or f"variant-{idx}")
            for url in _larger_frame_urls(variant):
                result = self._get_thumbnail_url(video_id, url, name, upgrade=True)
                if result['ok']:
                    # Не заменяем исходник в списке: он нужен при следующем
                    # открытии галереи, если крупный кадр станет недоступен.
                    return dict(result, larger_url=url)
            return self._get_thumbnail_url(video_id, variant.get("url"), name)
        except Exception as exc:
            logger.warning("get_thumbnail_variant %s: %s", video_id, exc)
            return {"ok": False}

    def _get_thumbnail_url(self, video_id: str, url: str,
                           variant: str = "", *, upgrade=False) -> dict:
        if not url:
            return {"ok": False}
        cache_key = thumbnail_cache_key(video_id, url, variant)
        with self._thumb_lock:
            data_url = self._thumb_mem.get(cache_key)
        if data_url:
            if not upgrade or _valid_frame(base64.b64decode(data_url.split(',', 1)[1]), url):
                return {"ok": True, "data_url": data_url}
        path = app_paths.THUMB_CACHE_DIR / cache_filename(cache_key)
        data = None
        if path.exists():
            try:
                data = path.read_bytes()
            except OSError:
                data = None
        if data is None or (upgrade and not _valid_frame(data, url)):
            data = self._fetch_thumbnail(cache_key, url, path, upgrade=upgrade)
            if data is None:
                return {"ok": False}
        data_url = "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
        with self._thumb_lock:
            if len(self._thumb_mem) > 200:
                self._thumb_mem.clear()
            self._thumb_mem[cache_key] = data_url
        if variant:
            # Gallery and main preview share URL-aware cache entries so a
            # selected frame is visible immediately in the table.
            main_key = thumbnail_cache_key(video_id, url)
            main_path = app_paths.THUMB_CACHE_DIR / cache_filename(main_key)
            with self._thumb_lock:
                self._thumb_mem[main_key] = data_url
            try:
                if not main_path.exists() or (upgrade and main_path.read_bytes() != data):
                    main_path.parent.mkdir(parents=True, exist_ok=True)
                    main_path.write_bytes(data)
            except OSError:
                pass
        return {"ok": True, "data_url": data_url}

    def _fetch_thumbnail(self, cache_key: str, url: str, path: Path, *, upgrade=False):
        # Дедуп: параллельные вызовы JS ждут первый скачивающий.
        with self._thumb_lock:
            event = self._thumb_inflight.get(cache_key)
            if event is None:
                event = threading.Event()
                self._thumb_inflight[cache_key] = event
                owner = True
            else:
                owner = False
        if not owner:
            event.wait(timeout=20)
            with self._thumb_lock:
                data_url = self._thumb_mem.get(cache_key)
            if data_url:
                return base64.b64decode(data_url.split(",", 1)[1])
            return None
        try:
            if upgrade:
                # Превью не должно ждать окончания активной загрузки видео.
                if not site_limiter.acquire(timeout=0.25):
                    return None
                try:
                    response = self._bridge._engine.config.request('GET', url, timeout=5)
                    if response.status_code != 200:
                        return None
                    data = response.content
                finally:
                    site_limiter.release()
                if not _valid_frame(data, url):
                    return None
            else:
                req = urllib.request.Request(
                    url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    data = resp.read()
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            except OSError:
                pass
            with self._thumb_lock:
                self._thumb_mem[cache_key] = (
                    "data:image/jpeg;base64,"
                    + base64.b64encode(data).decode("ascii"))
            return data
        except Exception as exc:
            if not upgrade:
                logger.warning("Скачивание превью %s не удалось: %s", cache_key, exc)
            return None
        finally:
            with self._thumb_lock:
                self._thumb_inflight.pop(cache_key, None)
            event.set()

    # Аватар канала: кэш по channel_url (один аватар на канал), диск-кэш
    # рядом с превью — data/thumb_cache/av_<md5>.jpg
    _avatar_mem: dict = {}        # channel_url -> data-URL
    _avatar_inflight: dict = {}   # channel_url -> Event (дедуп скачиваний)
    _avatar_lock = threading.Lock()

    def get_channel_avatar(self, video_id: str) -> dict:
        try:
            return self._get_channel_avatar(video_id)
        except Exception as exc:
            logger.warning("get_channel_avatar %s: %s", video_id, exc)
            return {"ok": False}

    def _get_channel_avatar(self, video_id: str) -> dict:
        engine = self._bridge._engine
        url = channel_ref = ""
        with engine._lock:
            task = engine.tasks.get(video_id)
            if task is not None:
                url = getattr(task, "channel_avatar_url", None) or ""
                channel_ref = getattr(task, "channel_url", None) or url
        if not url:
            # Прямой URL неизвестен (yt-dlp не отдаёт
            # аватар для видео) — достаём og:image со страницы канала
            ref = self._channel_ref_from_url(channel_ref)
            if not ref:
                return {"ok": False}
            failed_at = self._avatar_fail.get(ref)
            if failed_at is not None and time.monotonic() - failed_at < self._AVATAR_FAIL_TTL:
                return {"ok": False}
            url = self._resolve_avatar_url(ref)
            if not url:
                self._avatar_fail[ref] = time.monotonic()
                return {"ok": False}
            self._avatar_fail.pop(ref, None)
        key = channel_ref or url
        with self._avatar_lock:
            data_url = self._avatar_mem.get(key)
        if data_url:
            return {"ok": True, "data_url": data_url}
        path = app_paths.THUMB_CACHE_DIR / cache_filename(key, prefix="av_")
        data = None
        if path.exists():
            try:
                data = path.read_bytes()
            except OSError:
                data = None
        if data is None:
            data = self._fetch_avatar(key, url, path)
            if data is None:
                return {"ok": False}
        data_url = "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
        with self._avatar_lock:
            if len(self._avatar_mem) > 200:
                self._avatar_mem.clear()
            self._avatar_mem[key] = data_url
        return {"ok": True, "data_url": data_url}

    # Негативный кэш резолвинга: канал без аватара не дёргаем на каждую
    # отрисовку таблицы (5 Гц тик иначе бьёт по YouTube страницей канала)
    _avatar_fail: dict = {}       # channel_ref -> monotonic time
    _AVATAR_FAIL_TTL = 600.0

    @staticmethod
    def _channel_ref_from_url(channel_url: str) -> str:
        # Канал определяется по UC-id или @handle в channel_url.
        ch_url = channel_url or ""
        if "/channel/" in ch_url:
            return ch_url.split("/channel/")[-1].split("/")[0].split("?")[0]
        if "/@" in ch_url:
            return ch_url.rstrip("/").split("/")[-1].split("?")[0]
        return ""

    def _resolve_avatar_url(self, channel_ref: str) -> str:
        # URL берётся из og:image страницы канала, затем из данных JSON.
        if channel_ref.startswith("@"):
            page_url = "https://www.youtube.com/" + channel_ref
        else:
            page_url = "https://www.youtube.com/channel/" + channel_ref
        try:
            from site_limit import site_limiter
            config = self._bridge._engine.config
            cookies = None
            cookie_path = app_paths.DATA_DIR / "youtube_cookies.txt"
            if cookie_path.is_file():
                jar = http.cookiejar.MozillaCookieJar(str(cookie_path))
                try:
                    jar.load(ignore_discard=True, ignore_expires=True)
                    cookies = jar
                except Exception as exc:
                    logger.debug("Не удалось прочитать cookies для аватара: %s",
                                 type(exc).__name__)
            with site_limiter.connection():
                resp = config.request("GET", page_url, timeout=10, headers={
                    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                                   "Chrome/124.0 Safari/537.36")},
                    cookies=cookies)
                resp.raise_for_status()
                page_text = resp.text
            import re
            m = re.search(
                r'<meta\s+property="og:image"\s+content="([^"]+)"', page_text)
            if m:
                return m.group(1).replace("&amp;", "&")
            m = re.search(
                r'"avatar":\{"thumbnails":\[\{"url":"([^"]+)"', page_text)
            if m:
                return m.group(1).replace("\\u0026", "&")
        except Exception as exc:
            logger.debug("Резолвинг URL аватара %s не удался: %s",
                         channel_ref, exc)
        return ""

    def _fetch_avatar(self, key: str, url: str, path: Path):
        # Дедуп: параллельные вызовы JS ждут первый скачивающий
        with self._avatar_lock:
            event = self._avatar_inflight.get(key)
            if event is None:
                event = threading.Event()
                self._avatar_inflight[key] = event
                owner = True
            else:
                owner = False
        if not owner:
            event.wait(timeout=20)
            with self._avatar_lock:
                data_url = self._avatar_mem.get(key)
            if data_url:
                return base64.b64decode(data_url.split(",", 1)[1])
            return None
        try:
            from site_limit import site_limiter
            with site_limiter.connection():
                resp = self._bridge._engine.config.request(
                    "GET", url, timeout=10,
                    headers={"User-Agent": "Mozilla/5.0"})
                resp.raise_for_status()
                data = resp.content
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            except OSError:
                pass
            with self._avatar_lock:
                self._avatar_mem[key] = (
                    "data:image/jpeg;base64,"
                    + base64.b64encode(data).decode("ascii"))
            return data
        except Exception as exc:
            logger.warning("Скачивание аватара %s не удалось: %s", key, exc)
            return None
        finally:
            with self._avatar_lock:
                self._avatar_inflight.pop(key, None)
            event.set()

    def get_tasks(self) -> dict:
        engine = self._bridge._engine
        with engine._lock:
            vot = bool(engine.config.get("subtitles.vot.enabled", True))
            tasks = [_task_to_dict(t, vot) for t in list(engine.tasks.values())]
        meta = self._status_meta(engine)
        result = {"tasks": tasks}
        result.update(meta)
        return result

    def _status_meta(self, engine) -> dict:
        """meta снапшота: глобальное состояние для статус-бара.

        Глобальная пауза, скорость, лимит, прокси, браузер и статистика.
        """
        from i18n import tr
        with engine._lock:
            temp_on = bool(getattr(engine, "_temporary_speed_limit_on", False))
            paused = engine.global_paused
            pause_message = engine.pause_message() if paused else ""
            cfg = engine.config
            global_bps = int(cfg.get("global_speed_limit_bps", 0) or 0)
            temp_bps = int(cfg.get("temporary_speed_limit_bps", 0) or 0)
            proxy_mode = cfg.get_proxy_mode()
        temp_active = temp_on and temp_bps > 0
        effective_bps = cfg.get_effective_speed_limit_bps(temp_active)
        if effective_bps > 0:
            limit_text = tr("макс скорость {}").format(_fmt_speed(effective_bps))
        else:
            limit_text = ""
        if temp_active and temp_bps > 0 and (
                global_bps <= 0 or temp_bps <= global_bps):
            source = tr("временный")
        elif global_bps > 0:
            source = tr("глобальный")
        elif temp_active and temp_bps > 0:
            source = tr("временный")
        else:
            source = ""
        tooltip_lines = [tr("Текущее ограничение скорости"), ""]
        tooltip_lines.append(tr("Глобальный лимит: {}").format(
            _fmt_speed(global_bps) if global_bps > 0 else tr("не задан")))
        tooltip_lines.append(tr("Временный лимит: {}").format(
            _fmt_speed(temp_bps) if temp_bps > 0 else tr("не задан")))
        tooltip_lines.append(tr("Состояние временного лимита: {}").format(
            tr("ВКЛЮЧЁН") if temp_active else tr("выключен")))
        if effective_bps > 0:
            tooltip_lines.extend(["", tr("Действует: макс: {}").format(
                _fmt_speed(effective_bps)), tr("Источник: {}").format(source)])
            if temp_active and global_bps > 0:
                tooltip_lines.append(tr(
                    "Действуют оба лимита; применяется меньшее значение."))
            elif global_bps > 0 and not temp_active:
                tooltip_lines.append(tr("Глобальное ограничение действует постоянно."))
        else:
            tooltip_lines.extend(["", tr("Действует: без ограничения")])
        # Логин и пароль не показываем в статусе прокси.
        proxy_url = cfg.get_proxy_url()
        if proxy_url and "@" in proxy_url:
            scheme, _, rest = proxy_url.partition("://")
            proxy_url = scheme + "://***@" + rest.rsplit("@", 1)[-1]
        if proxy_mode == "none":
            proxy_text = tr("Прокси: нет")
        elif proxy_mode == "system":
            proxy_text = (tr("Прокси: системный ({})").format(proxy_url) if proxy_url
                          else tr("Прокси: в системе не задан"))
        elif proxy_url:
            proxy_text = tr("Прокси: {}").format(proxy_url)
        else:
            proxy_text = tr("Прокси: не настроен (адрес/порт)")
        browser = self._bridge._browser_status()
        connection = dict(self._bridge._connection_state)
        interval = int(cfg.get("connection.check_interval_seconds", 10) or 10)
        if proxy_url:
            via = tr("Проверка идёт через прокси ({}) — как при скачивании.").format(proxy_url)
        elif proxy_mode == "system":
            via = tr("В системе не задан адрес прокси. VPN в режиме TUN работает независимо от этой настройки.")
        else:
            via = tr("Прокси не используется — проверка идёт напрямую.")
        checked = connection.get("checked_at") or tr("ещё не проверялась")
        state = connection.get("state")
        if state == "online":
            connection["tooltip"] = tr(
                "Подключение активно — YouTube доступен.\n\n"
                "Как проверяется: TCP-запрос к DNS-серверу {} (интернет) "
                "и HTTPS-запрос к {}/generate_204 (YouTube).\n{}\n"
                "Проверка выполняется автоматически каждые {} сек.\n"
                "Последняя проверка: {}.").format(
                    "8.8.8.8", "www.youtube.com", via, interval, checked)
        elif state == "no_internet":
            connection["tooltip"] = tr(
                "Нет подключения к интернету.\n\nПроверочный сервер "
                "{}:{} не отвечает — сеть недоступна целиком.\n{}\n"
                "Проверка выполняется автоматически каждые {} сек.\n"
                "Последняя проверка: {}.\n\nПодробности: {}").format(
                    "8.8.8.8", 53, via, interval, checked,
                    connection.get("detail", ""))
        elif state == "youtube_unreachable":
            connection["tooltip"] = tr(
                "Нет доступа к YouTube.\n\nИнтернет работает ({} отвечает), "
                "но HTTPS-запрос к {} не прошёл.\n{}\nПроверка выполняется "
                "автоматически каждые {} сек.\nПоследняя проверка: {}.\n\n"
                "Подробности: {}").format(
                    "8.8.8.8", "www.youtube.com", via, interval, checked,
                    connection.get("detail", ""))
        return {
            "global_paused": paused,
            "pause_message": pause_message,
            "stats": engine.get_stats(),
            "current_speed_bps": engine.get_current_speed_bps(),
            "speed_limit": {"active": temp_active, "text": limit_text,
                            "temporary_bps": temp_bps,
                            "global_bps": global_bps,
                            "effective_bps": effective_bps,
                            "tooltip": "\n".join(tooltip_lines)},
            "proxy": {"mode": proxy_mode, "text": proxy_text},
            "browser": browser,
            "browser_active": browser["active"],
            "connection": connection,
            "update": self.updates_state(),
        }

    # --- Обновления (GitHub Releases + self_update.ps1) ---------------------

    def updates_state(self) -> dict:
        st = _update_state_snapshot()
        st["seq"] = time.monotonic_ns() // 1000
        st["auto_install"] = bool(self._bridge._engine.config.get("updates.auto_install", False))
        st["prompt"] = self._update_prompt
        st["settings_open"] = bool(getattr(self._bridge, "_secondary", None))
        return st

    def updates_claim_prompt(self, token: str) -> bool:
        # Оба окна получают один снимок, но вопрос показываем только один раз.
        if not self._update_gate.acquire(blocking=False):
            return False
        try:
            if not token or token != self._update_prompt:
                return False
            self._update_prompt = ""
            return True
        finally:
            self._update_gate.release()

    def updates_check(self) -> dict:
        return self._start_update("check")

    def updates_apply(self) -> dict:
        return self._start_update("download")

    def updates_install(self, version: str = "") -> dict:
        return self._start_update("install", version)

    def _start_update(self, action: str, version: str = "") -> dict:
        import updater
        bridge = self._bridge
        engine = bridge._engine
        config = engine.config
        if not self._update_gate.acquire(blocking=False):
            return {"ok": False, "error": "busy"}

        def work():
            stage = action
            try:
                if action in ("check", "startup"):
                    stage = "check"
                    st = updater.check_release(config, manual=action == "check")
                    if st["status"] == "error" or not config.get("updates.auto_install", False):
                        return
                    if not getattr(sys, "frozen", False):
                        return
                else:
                    st = updater.state()
                if not st["staged"] and action != "install":
                    if not st["available"]:
                        return
                    stage = "download"
                    st = updater.download_and_stage(config, "", "", release=st,
                                                   speed_controller=engine.speed_controller)
                    if st["status"] != "staged" or not st["staged"]:
                        return
                stage = "install"
                if not st["staged"] or (version and version != st["latest"]):
                    raise ValueError("Подготовленная версия обновления изменилась")
                if action != "install" and not config.get("updates.auto_install", False):
                    self._update_prompt = str(time.monotonic_ns())
                    return
                # Полоса общая, слоты видео не занимаем. Только выход ждёт простоя.
                while not bridge._closed.is_set():
                    result = self._install_update()
                    if result.get("ok"):
                        return
                    if result.get("error") != "busy_downloads":
                        raise RuntimeError(result.get("error") or "install_failed")
                    updater._set_state(status="waiting", error="")
                    bridge._closed.wait(1)
            except Exception as exc:
                logger.warning("Обновление (%s): %s", stage, exc)
                updater._set_state(status="error", error_stage=stage, error=str(exc))
            finally:
                self._update_gate.release()
                bridge._queue_status_meta()

        try:
            if updater.state()["status"] == "installing":
                self._update_gate.release()
                return {"ok": False, "error": "busy"}
            self._update_prompt = ""
            threading.Thread(target=work, name="updates-" + action, daemon=True).start()
        except Exception:
            self._update_gate.release()
            raise
        return {"ok": True, "started": True}

    def updates_mark_seen(self, version_str: str) -> dict:
        """Запомнить версию, для которой «Список изменений» показан."""
        import re
        text = str(version_str or "").strip()
        if not re.fullmatch(r"\d+\.\d+\.\d+", text):
            return {"ok": False, "error": "bad_version"}
        config = self._bridge._engine.config
        config.set("updates.last_seen_version", text)
        config.save()
        return {"ok": True}

    def get_task_log(self, video_id: str) -> list:
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            if task is None:
                return []
            return list(getattr(task, "download_log", ()) or ())

    def get_stats(self) -> dict:
        return self._bridge._engine.get_stats()

    def get_locales(self, lang: str = None) -> dict:
        """Словарь интерфейса для JS; ru живёт без словаря (identity)."""
        import i18n
        if lang:
            i18n.set_language(lang)
        current = i18n.get_language()
        locale_dict = {}
        if current != "ru":
            path = i18n.LOCALES_DIR / f"{current}.json"
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    locale_dict = {str(k): str(v)
                                   for k, v in data.items() if v is not None}
            except (json.JSONDecodeError, IOError, OSError) as exc:
                logger.warning("Не удалось загрузить словарь %s: %s",
                               path, exc)
        return {
            "available": i18n.get_available_languages(),
            "current": current,
            "dict": locale_dict,
        }

    def add_url(self, url: str, auto_start: bool = False,
                audio_only: bool = False, subtitles: bool = False) -> dict:
        engine = self._bridge._engine
        if subtitles:
            auto_start = False
            audio_only = False
        try:
            task, duplicate = engine.add_url(url, auto_start=auto_start,
                                             audio_only=audio_only)
        except NotAVideoUrlError as exc:
            return {"ok": False, "error": str(exc), "code": "invalid_url"}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "code": "internal"}
        if subtitles:
            with self._pending_subtitle_lock:
                self._pending_subtitle_ids.add(task.video_id)
            self._bridge._wake.set()
        # link_added notification: only when auto_start is False
        # (when auto_start=True, on_started covers it — no double notify)
        if not subtitles and not auto_start and not duplicate:
            import i18n
            tr = i18n.tr
            title = task.title if task.title and task.title != tr("Получение информации...") else tr("Это видео")
            self._bridge._notifications.notify(
                "info", tr("Ссылка добавлена"),
                tr("«{}» добавлено в список загрузок").format(title),
                flag_key="notifications.on_link_added")
        return {"ok": True, "video_id": task.video_id, "duplicate": duplicate}

    def _process_pending_subtitles(self) -> None:
        engine = self._bridge._engine
        with self._pending_subtitle_lock:
            pending = list(self._pending_subtitle_ids)
        for video_id in pending:
            with engine._lock:
                task = engine.tasks.get(video_id)
                if task is None:
                    ready = True
                else:
                    ready = task.status != "fetching"
            if not ready:
                continue
            with self._pending_subtitle_lock:
                if video_id not in self._pending_subtitle_ids:
                    continue
                self._pending_subtitle_ids.remove(video_id)
            if task is None:
                continue
            import i18n
            from downloader import resolve_subtitle_language
            tr = i18n.tr
            config = engine.config
            preferred = str(config.get("subtitles.preferred_language", "ru") or "ru")
            language = resolve_subtitle_language(
                getattr(task, "available_subtitles", None) or [], preferred)
            if language:
                try:
                    result = engine.download_subtitles(video_id, language)
                except Exception:
                    logger.exception("Не удалось запустить субтитры для %s", video_id)
                    result = None
                if result is not None:
                    continue
            elif (bool(config.get("subtitles.vot.enabled", True))
                  and bool(config.get("subtitles.vot.auto_fallback", False))):
                try:
                    result = engine.download_subtitles_vot(video_id)
                except Exception:
                    logger.exception("Не удалось запустить VOT для %s", video_id)
                    result = None
                if result is not None:
                    continue
                self._bridge._notifications.notify(
                    "warning", tr("Субтитры VOT"),
                    tr("Не удалось начать получение субтитров VOT для этого видео"))
                continue
            self._bridge._notifications.notify(
                "warning", tr("Субтитры"),
                tr("Субтитры на предпочитаемом языке недоступны: {}").format(
                    task.title or video_id))

    def paste_clipboard(self, auto_start=None, audio_only=None,
                        force_dialog: bool = False) -> dict:
        """Сценарии кнопки «Вставить ссылку» (AGENTS.md 1-8).

        1 ссылка — сразу add_url; несколько — подтверждение в JS;
        ни одной — окно ручного ввода с prefill.
        """
        engine = self._bridge._engine
        if auto_start is None:
            auto_start = bool(engine.config.get("auto_download", False))
        if audio_only is None:
            audio_only = bool(engine.config.get("audio_only_mode", False))
        if force_dialog:
            return {"needs_dialog": True, "prefill": ""}
        text = _read_clipboard_text()
        links, invalid = parse_paste_links(text)
        if not links:
            return {"needs_dialog": True, "prefill": text,
                    "invalid": invalid}
        if len(links) == 1:
            result = self.add_url(links[0][0], auto_start=auto_start,
                                  audio_only=bool(audio_only))
            result["invalid"] = invalid
            result["auto_start"] = bool(auto_start)
            return result
        # В диалоге перечисляем только ссылки, которые реально добавятся.
        new = [(u, v) for u, v in links if v not in engine.tasks]
        existing = len(links) - len(new)
        if not new:
            return {"ok": False, "code": "all_existing", "invalid": invalid}
        overflow = max(0, len(new) - MAX_MULTI_PASTE)
        batch = new[:MAX_MULTI_PASTE]
        return {"needs_confirm": True, "links": [u for u, _ in batch],
                "invalid": invalid, "existing": existing,
                "overflow": overflow, "auto_start": bool(auto_start),
                "audio_only": bool(audio_only)}

    def start_task(self, video_id: str) -> dict:
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            if task is None:
                return {"ok": False, "error": "task not found"}
            status = task.status
            queued = task.queued
        if status == "fetching":
            return {"ok": False, "error": "metadata is being fetched"}
        if (status == "pending" and not queued) or status in ("paused", "retrying"):
            return {"ok": bool(engine.resume_task(video_id))}
        if status in ("error", "cancelled"):
            if engine.resume_download(video_id):
                return {"ok": True}
            return {"ok": bool(engine.retry_task(video_id))}
        if status == "completed":
            return {"ok": bool(engine.re_download_task(video_id))}
        return {"ok": False, "error": f"cannot start from status {status!r}"}

    def pause_task(self, video_id: str) -> dict:
        return {"ok": bool(self._bridge._engine.pause_task(video_id))}

    def stop_task(self, video_id: str) -> dict:
        """«Стоп»: отмена потока + сброс прогресса и недокачанных файлов."""
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
        if task is None:
            return {"ok": False, "error": "task not found"}
        task.stop_reset = True
        task.cancel()
        thread = getattr(task, "_thread", None)
        if thread is not None and thread.is_alive():
            thread.join(timeout=10)
        with engine._lock:
            engine.delete_partial_files(task)
            task.reset_download_progress()
            task.download_base = ""
            task.status = "pending"
            task.queued = False
            engine.save_state()
        return {"ok": True}

    def remove_task(self, video_id: str) -> dict:
        engine = self._bridge._engine
        engine.remove_archive_entry(video_id)
        with engine._lock:
            removed = engine.tasks.pop(video_id, None) is not None
            engine.save_state()
        return {"ok": removed}

    def pause_all(self) -> dict:
        return {"ok": True, "paused": self._bridge._engine.pause_all()}

    def set_global_pause(self, paused: bool) -> dict:
        # Состояние общей паузы в статус-баре.
        engine = self._bridge._engine
        if paused:
            engine.pause_all()
        else:
            engine.resume_all()
        self._bridge._queue_status_meta()
        with engine._lock:
            return {"ok": True, "paused": engine.global_paused,
                    "pause_message": engine.pause_message() if engine.global_paused else ""}

    def set_temporary_speed_limit(self, enabled: bool) -> dict:
        engine = self._bridge._engine
        if enabled and int(engine.config.get(
                "temporary_speed_limit_bps", 0) or 0) <= 0:
            enabled = False
        engine.set_temporary_speed_limit(bool(enabled))
        self._bridge._queue_status_meta()
        return {"ok": True, "active": bool(
            getattr(engine, "_temporary_speed_limit_on", False))}

    def set_temporary_speed_limit_bps(self, value: int) -> dict:
        try:
            bps = max(0, min(int(value), 1024 * 1024 * 1024))
        except (TypeError, ValueError):
            return {"ok": False, "error": "invalid speed limit"}
        engine = self._bridge._engine
        engine.config.set("temporary_speed_limit_bps", bps)
        engine.config.save()
        engine.reset_retry_backoff()
        if bps <= 0 and getattr(engine, "_temporary_speed_limit_on", False):
            engine.set_temporary_speed_limit(False)
        self._bridge._queue_status_meta()
        return {"ok": True, "bps": bps}

    def copy_text(self, text: str) -> dict:
        return self._copy_text(str(text or ""))

    def get_description(self, video_id: str) -> dict:
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            if task is None:
                return {"ok": False, "error": "task not found"}
            return {"ok": True, "title": str(task.title or ""),
                    "description": str(getattr(task, "description", "") or "")}

    def open_video_comments(self, video_id: str) -> dict:
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            url = str(getattr(task, "url", "") or "") if task else ""
        if not url:
            return {"ok": False, "error": "video URL is unavailable"}
        import webbrowser
        try:
            webbrowser.open(url.split("&list=", 1)[0].split("&index=", 1)[0]
                            + "#comments")
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def set_thumbnail_variant(self, video_id: str, index: int, larger_url: str = '') -> dict:
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            if task is None:
                return {"ok": False, "error": "task not found"}
            variants = list(getattr(task, "thumbnail_variants", None) or [])
            try:
                idx = int(index)
            except (TypeError, ValueError):
                return {"ok": False, "error": "invalid thumbnail"}
            if idx < -1 or idx >= len(variants):
                return {"ok": False, "error": "unknown thumbnail"}
            if larger_url and (idx < 0 or larger_url not in _larger_frame_urls(variants[idx])):
                return {"ok": False, "error": "unknown thumbnail"}
            task.selected_thumbnail_variant = idx
            task.thumbnail = (str(larger_url or variants[idx].get("url") or "")
                              if idx >= 0 else str(getattr(task, "thumbnail", "") or ""))
            engine.save_state()
        self._bridge._push_snapshot(force=True)
        return {"ok": True}

    def set_proxy_mode(self, mode: str) -> dict:
        if mode not in ("none", "system", "custom"):
            return {"ok": False, "error": "unknown proxy mode"}
        config = self._bridge._engine.config
        config.set("proxy.mode", mode)
        config.set("proxy.enabled", mode == "custom")
        config.save()
        self._bridge._engine.reset_retry_backoff()
        self._bridge._queue_status_meta()
        self._bridge.check_connectivity()
        return {"ok": True, "mode": mode}

    def check_connectivity(self) -> dict:
        self._bridge.check_connectivity()
        return {"ok": True, "started": True}

    def get_browser_status(self) -> dict:
        return self._bridge._browser_status()

    def browser_action(self, action: str) -> dict:
        bridge = self._bridge
        import webview_app
        state = bridge._browser_status()
        if not state.get("active"):
            return {"ok": False, "error": "browser is not active"}
        try:
            if action == "copy_url":
                return self._copy_text(state.get("url") or "")
            if action == "close":
                if state.get("kind") == "login":
                    webview_app.hide_login_window()
                marker = getattr(bridge, "_marker2", None)
                if marker is not None:
                    marker.cancel_all()
                    marker.cancel_current()
                    marker._close_window()
                    marker._browser_visible = False
            elif action in ("show", "hide"):
                if state.get("kind") == "login":
                    if action == "hide":
                        return {"ok": False, "error": "login window cannot be hidden"}
                    window = webview_app._login_window._window
                    window.show()
                    window.restore()
                else:
                    marker = getattr(bridge, "_marker2", None)
                    if getattr(marker, "_window", None) is None:
                        return {"ok": False, "error": "browser window is closed"}
                    # ghost-режим вместо window.hide(): обычное скрытие
                    # замораживает media в WebView2 (probe_hidden_webview4)
                    if action == "show":
                        marker.show_browser_window()
                    else:
                        marker.hide_browser_window()
            else:
                return {"ok": False, "error": "unknown browser action"}
            bridge._queue_status_meta()
            return {"ok": True}
        except Exception as exc:
            logger.warning("browser_action %s: %s", action, exc)
            return {"ok": False, "error": str(exc)}

    def resume_all(self) -> dict:
        return {"ok": True, "resumed": self._bridge._engine.resume_all()}

    # --- Волна 3a: тулбар (выделение + настройки вставки) ----------------

    def get_selection_actions(self, ids: list) -> dict:
        """Флаги действий тулбара для выбранных задач.

        Предикаты берутся из download_statuses напрямую (один источник
        истины); движок читается под lock.
        """
        from download_statuses import (panel_action_applies,
                                       is_playback_selection)
        engine = self._bridge._engine
        ids = [i for i in (ids or [])]
        with engine._lock:
            tasks = [engine.tasks[vid] for vid in ids if vid in engine.tasks]
            startable = any(
                panel_action_applies("start", t)
                and getattr(t, "status", "") != "completed"
                for t in tasks)
            playable = is_playback_selection(tasks)
            flags = {"run": playable or (bool(tasks) and startable
                                         and not engine.global_paused)}
            for aid in ("pause", "stop", "open_folder", "delete_file"):
                flags[aid] = bool(ids) and all(
                    panel_action_applies(aid, engine.tasks[vid])
                    for vid in ids if vid in engine.tasks)
        flags["run_playback"] = playable
        return flags

    def selection_action(self, ids: list, action: str,
                         confirm: bool = False) -> dict:
        """Исполнитель действий тулбара: run/pause/stop/open_folder/delete_file."""
        engine = self._bridge._engine
        ids = [i for i in (ids or []) if i in engine.tasks]
        if not ids:
            return {"ok": False, "error": "empty selection"}
        if action == "run":
            # Действие выбирается по
            # статусу каждой задачи; скачанное в мульти-выделении — no-op
            # (re_download только по явному действию пользователя).
            flags = self.get_selection_actions(ids)
            if not flags.get("run"):
                return {"ok": False, "error": "run not available"}
            if flags.get("run_playback"):
                return self._open_file(ids[0])
            if engine.global_paused:
                return {"ok": False, "error": "global paused"}
            results = {}
            for vid in ids:
                with engine._lock:
                    task = engine.tasks.get(vid)
                status = getattr(task, "status", "")
                if status == "pending":
                    if getattr(task, "queued", False):
                        results[vid] = {"ok": bool(engine.start_now(vid))}
                    else:
                        results[vid] = {"ok": bool(engine.resume_task(vid))}
                elif status == "waiting_live":
                    results[vid] = self._force_start(task)
                elif status in ("error", "cancelled"):
                    results[vid] = {"ok": bool(engine.resume_download(vid))}
                else:
                    # completed/fetching/downloading/retrying — no-op
                    results[vid] = {"ok": True, "skipped": True}
            return {"ok": all(r.get("ok") for r in results.values()),
                    "results": results}
        if action == "pause":
            results = {vid: {"ok": bool(engine.pause_task(vid))}
                       for vid in ids}
            return {"ok": all(r["ok"] for r in results.values()),
                    "results": results}
        if action == "stop":
            # Подтверждение остановки учитывает удаляемые данные:
            # без confirm — только перечень задач с данными на диске,
            # исполнение строго после подтверждения в JS.
            if not confirm:
                ids_with_data = [
                    vid for vid in ids
                    if self._stop_has_data(engine.tasks.get(vid))]
                if not ids_with_data:
                    results = {vid: self.stop_task(vid) for vid in ids}
                    return {"ok": all(r.get("ok") for r in results.values()),
                            "results": results}
                return {"needs_confirm": True,
                        "ids_with_data": ids_with_data,
                        "count": len(ids_with_data)}
            results = {vid: self.stop_task(vid) for vid in ids}
            return {"ok": all(r.get("ok") for r in results.values()),
                    "results": results}
        if action == "open_file":
            # Оверлей готового видео: открыть файл в плеере (main _open_file).
            return self._open_file(ids[0])
        if action == "open_folder":
            return self._open_folder(ids[0])
        if action == "delete_file":
            if not confirm:
                return {"needs_confirm": True}
            return self._delete_files(ids)
        return {"ok": False, "error": f"unknown action {action!r}"}

    @staticmethod
    def _stop_has_data(task) -> bool:
        # Наличие загруженных частей требует явного подтверждения.
        return bool(task is not None and (
            getattr(task, "status", "") in ("downloading", "retrying", "paused")
            or getattr(task, "progress", 0) > 0
            or getattr(task, "downloaded_bytes", 0) > 0))

    def _force_start(self, task) -> dict:
        """Принудительно начать задачу waiting_live
        (6316-6323): сброс live-флагов, задача встаёт в очередь, воркер
        поднимается — статус downloading напрямую не ставится."""
        engine = self._bridge._engine
        with engine._lock:
            task.live_status = ""
            task.is_live = False
            task.live_check_at = 0.0
            task.status = "pending"
            task.queued = True
            engine.start_worker()
        return {"ok": True}

    def _open_file(self, video_id: str) -> dict:
        """Открыть скачанный файл в системном плеере."""
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            path = getattr(task, "file_path", "") if task else ""
        if not path or not Path(path).is_file():
            return {"ok": False, "error": "file not found"}
        try:
            os.startfile(path)  # noqa: S606 — только Windows, путь из движка
            return {"ok": True}
        except OSError as exc:
            return {"ok": False, "error": str(exc)}

    def _open_folder(self, video_id: str) -> dict:
        """Показать папку с файлом задачи в проводнике."""
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            directory = (getattr(task, "download_directory", "") or ""
                         if task else "")
        if not directory:
            directory = engine.config.get_download_dir()
        folder = Path(directory)
        if not folder.is_dir():
            return {"ok": False, "error": "folder not found"}
        try:
            os.startfile(str(folder))  # noqa: S606
            return {"ok": True}
        except OSError as exc:
            return {"ok": False, "error": str(exc)}

    def _delete_files(self, ids: list) -> dict:
        """Удалить файлы выделенных задач с диска и убрать записи."""
        engine = self._bridge._engine
        results = {}
        for vid in ids:
            with engine._lock:
                task = engine.tasks.get(vid)
                path = getattr(task, "file_path", "") if task else ""
            if not path or not Path(path).is_file():
                results[vid] = {"ok": False, "error": "file missing or invalid"}
                continue
            try:
                Path(path).unlink()
            except OSError:
                results[vid] = {"ok": False, "error": "file could not be deleted"}
                continue
            engine.remove_archive_entry(vid)
            with engine._lock:
                engine.tasks.pop(vid, None)
                engine.save_state()
            results[vid] = {"ok": True}
        return {"ok": all(r["ok"] for r in results.values()),
                "results": results}

    def set_paste_options(self, auto: bool, audio: bool) -> dict:
        """Тумблеры попапа вставки: config.set + save, схема не меняется."""
        config = self._bridge._engine.config
        config.set("auto_download", bool(auto))
        config.set("audio_only_mode", bool(audio))
        config.save()
        return {"ok": True}

    def get_config(self) -> dict:
        """Настройки, нужные веб-UI (без секретов и ключей аккаунта)."""
        config = self._bridge._engine.config
        cfg = {
            "auto_download": bool(config.get("auto_download", False)),
            "audio_only_mode": bool(config.get("audio_only_mode", False)),
            "paste_on_hotkey": bool(config.get("paste_on_hotkey", True)),
            "language": config.get("language", "ru"),
            "theme": config.get("theme", "auto"),
            "view_mode": config.get("view_mode", "grid"),
            "table_thumb_size": config.get("table_thumb_size", "large"),
            "table_columns": config.get("table_columns", []),
            "table_sort": config.get("table_sort", {}),
            "temporary_speed_limit_bps": int(config.get(
                "temporary_speed_limit_bps", 0) or 0),
        }
        import version
        cfg["version"] = version.__version__
        cfg["updates_last_seen"] = str(
            config.get("updates.last_seen_version", "") or "")
        return cfg

    def get_default_columns(self) -> dict:
        """Дефолтные столбцы таблицы (DEFAULT_COLUMNS) для сброса в диалоге.

        Пользовательский конфиг не читается — всегда эталонный набор.
        """
        from table_columns import DEFAULT_COLUMNS, normalize_columns
        return {"ok": True, "columns": normalize_columns(DEFAULT_COLUMNS)}

    # --- «О программе» ------------------------------------------------------

    def get_about_assets(self) -> dict:
        """Логотип приложения для обеих тем как data-URL (webapp/О программе).

        Ключ — тема: в тёмной показывается snail-icon-light.svg, в светлой
        snail-icon-dark.svg.
        """
        try:
            import version
            resources = Path(__file__).resolve().parent / "resources"
            assets = {"ok": False}
            for theme_name, filename in (("light", "snail-icon-dark.svg"),
                                         ("dark", "snail-icon-light.svg")):
                path = resources / filename
                if not path.is_file():
                    logger.warning("get_about_assets: %s не найден", filename)
                    continue
                data = base64.b64encode(path.read_bytes()).decode("ascii")
                assets[theme_name] = "data:image/svg+xml;base64," + data
            assets["ok"] = bool(assets.get("light") and assets.get("dark"))
            assets["donate_url"] = version.DONATE_URL
            return assets
        except Exception as exc:
            logger.warning("get_about_assets: %s", exc)
            return {"ok": False}

    def get_changelog(self) -> dict:
        """Текст CHANGELOG.md (кнопка «Список изменений»).

        В frozen-режиме CHANGELOG.md лежит в _internal/ (sys._MEIPASS),
        а не рядом с exe — пробуем оба места.
        """
        import i18n
        import sys
        tr = i18n.tr
        candidates = [app_paths.BASE_DIR / "CHANGELOG.md"]
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "CHANGELOG.md")
        for path in candidates:
            try:
                return {"ok": True, "content": path.read_text(encoding="utf-8")}
            except FileNotFoundError:
                continue
            except OSError as exc:
                logger.warning("get_changelog: %s", exc)
                return {"ok": False,
                        "content": tr("Не удалось прочитать CHANGELOG.md: {}").format(exc)}
        return {"ok": False, "content": tr("Файл CHANGELOG.md не найден.")}

    def open_log_file(self) -> dict:
        """Открыть logs/app.log в системном вьюере; fallback — папка логов."""
        log_path = app_paths.LOGS_DIR / "app.log"
        try:
            if log_path.is_file():
                os.startfile(str(log_path))  # noqa: S606 — только Windows
            else:
                logger.warning("open_log_file: app.log не найден — открываю папку логов")
                os.startfile(str(app_paths.LOGS_DIR))  # noqa: S606
            return {"ok": True}
        except OSError as exc:
            logger.warning("open_log_file: %s", exc)
            return {"ok": False, "error": str(exc)}

    # --- Центр уведомлений (колокольчик веб-панели) -----------------------

    def get_notification_history(self, mark_read: bool = False) -> dict:
        """История уведомлений + счётчик непрочитанных.

        mark_read=True сбрасывает непрочитанные (вызов при открытии центра).
        """
        nc = self._bridge._notifications
        unread = int(getattr(nc, "unread_count", 0) or 0)
        if mark_read:
            nc.reset_unread()
            unread = 0
        return {"ok": True, "items": nc.history(), "unread": unread}

    def clear_notifications(self) -> dict:
        """Очистить историю уведомлений."""
        self._bridge._notifications.clear_history()
        return {"ok": True}

    # --- Волна 3b: очередь, копии, файлы, таблица -------------------------

    def queue_move(self, video_id: str, offset: int) -> dict:
        """Сдвиг queued-задачи по очереди; у границы движок вернёт False."""
        return {"ok": bool(self._bridge._engine.queue_move(video_id, offset))}

    def add_copy(self, video_id: str, audio_only: bool = False) -> dict:
        """«Добавить ещё раз»: копия задачи <id>::copy (без автозапуска)."""
        task = self._bridge._engine.add_copy(video_id,
                                             audio_only=bool(audio_only))
        if task is None:
            return {"ok": False, "error": "cannot copy task"}
        return {"ok": True, "video_id": task.video_id}

    def open_file(self, video_id: str) -> dict:
        return self._open_file(video_id)

    def open_folder(self, video_id: str) -> dict:
        return self._open_folder(video_id)

    def set_table_sort(self, column: str, order: str) -> dict:
        """Сохранить сортировку таблицы (column="" — порядок добавления)."""
        if order not in ("asc", "desc"):
            return {"ok": False, "error": "bad order"}
        config = self._bridge._engine.config
        config.set("table_sort", {"column": str(column or ""), "order": order})
        config.save()
        return {"ok": True}

    def set_view_mode(self, mode: str) -> dict:
        if mode not in ("grid", "table"):
            return {"ok": False, "error": "bad mode"}
        config = self._bridge._engine.config
        config.set("view_mode", mode)
        config.save()
        return {"ok": True}

    def set_table_thumb_size(self, size: str) -> dict:
        if size not in ("large", "small"):
            return {"ok": False, "error": "bad size"}
        config = self._bridge._engine.config
        config.set("table_thumb_size", size)
        config.save()
        return {"ok": True}

    def validate_url(self, text: str) -> dict:
        """Проверка ссылки до добавления (диалог вставки)."""
        from downloader import validate_video_url
        try:
            video_id = validate_video_url(text or "")
        except NotAVideoUrlError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "video_id": video_id}

    def add_urls(self, urls: list, auto_start: bool = False,
                 audio_only: bool = False) -> dict:
        """Батч-вставка: один проход add_url, один start_worker."""
        engine = self._bridge._engine
        added, duplicates, failed = [], [], []
        for url in urls or []:
            try:
                task, dup = engine.add_url(url, auto_start=bool(auto_start),
                                           audio_only=bool(audio_only))
            except NotAVideoUrlError as exc:
                failed.append({"url": url, "error": str(exc)})
                continue
            except Exception as exc:
                failed.append({"url": url, "error": str(exc)})
                continue
            if dup or task is None:
                duplicates.append(url)
            else:
                added.append(task.video_id)
        if added and auto_start:
            engine.start_worker()
        return {"ok": True, "added": added, "duplicates": duplicates,
                "failed": failed}

    def submit_paste_text(self, text: str, auto_start=None,
                          audio_only=None) -> dict:
        """Разбор текста из диалога вставки (порт _handle_paste без UI)."""
        engine = self._bridge._engine
        if auto_start is None:
            auto_start = bool(engine.config.get("auto_download", False))
        if audio_only is None:
            audio_only = bool(engine.config.get("audio_only_mode", False))
        links, invalid = parse_paste_links(text or "")
        if not links:
            return {"ok": False, "code": "no_links", "invalid": invalid}
        if len(links) == 1:
            result = self.add_url(links[0][0], auto_start=auto_start,
                                  audio_only=bool(audio_only))
            result["invalid"] = invalid
            result["auto_start"] = bool(auto_start)
            return result
        new = [(u, v) for u, v in links if v not in engine.tasks]
        existing = len(links) - len(new)
        if not new:
            return {"ok": False, "code": "all_existing", "invalid": invalid}
        overflow = max(0, len(new) - MAX_MULTI_PASTE)
        batch = new[:MAX_MULTI_PASTE]
        return {"needs_confirm": True, "links": [u for u, _ in batch],
                "invalid": invalid, "existing": existing,
                "overflow": overflow, "auto_start": bool(auto_start),
                "audio_only": bool(audio_only)}

    def show_window(self) -> dict:
        """Развернуть окно перед диалогом вставки (сценарии 6/8)."""
        window = self._bridge._window
        if window is not None:
            window.show()
            window.restore()
            return {"ok": True}
        import webview_app
        webview_app.show_window()
        return {"ok": True}

    def get_context_menu(self, video_id: str) -> dict:
        """Состав контекстного меню для задачи.

        Метки готовым переведённым текстом (i18n.tr); состав по статусу.
        Пункты фаз 4/6 отдаются disabled с тултипом.
        """
        import i18n
        from download_statuses import is_metadata_missing
        tr = i18n.tr
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            if task is None:
                return {"items": []}
            status = task.status
            missing = is_metadata_missing(task)
            queued = bool(task.queued)
            channel_url = task.channel_url or ""
            file_path = task.file_path or ""
            file_on_disk = bool(file_path) and Path(file_path).is_file()
            extra_loaded = bool(getattr(task, "extra_info_loaded", False))
            subtitles_only = bool(getattr(task, "subtitles_only", False))
            is_live = bool(getattr(task, "is_live", False))
            deletion_queued = bool(getattr(task, "deletion_queued", False))
            probe_repairable = self._probe_repair_available(task)
            mark_error = bool(getattr(task, "mark_error", "")) and not bool(
                getattr(task, "mark_cancelled", False))
            subs_available = list(
                getattr(task, "available_subtitles", None) or [])
            subs_saved = dict(getattr(task, "downloaded_subtitles", None) or {})
            queue_ids = [vid for vid, t in engine.tasks.items()
                         if t.status == "pending" and t.queued]
        yt_ok, _vid = _youtube_video_id(task.url)
        auth_tip = tr("Сначала войдите на YouTube во встроенном браузере:\n"
                      "Настройки → Аккаунт YouTube")
        items = []

        def add(action_id, label, tooltip="", enabled=True, **extra):
            items.append({"id": action_id, "label": label, "tooltip": tooltip,
                          "enabled": bool(enabled), "separator": False, **extra})

        def add_sep():
            if items and not items[-1]["separator"]:
                items.append({"separator": True})

        # --- Управление загрузкой ---
        if missing:
            add("refetch_info", tr("Загрузить информацию ещё раз"),
                tr("Перезапросить название, канал и качества по ссылке. "
                   "Загрузка не начнётся."))
        if status in ("downloading", "retrying"):
            add("pause", tr("Пауза"))
            add("stop", tr("Стоп"))
        elif status == "paused" and not missing:
            add("resume", tr("Продолжить"))
            add("stop", tr("Стоп"))
        elif status == "waiting_live":
            add("force_start", tr("Скачать сейчас"))
            add("remove", tr("Убрать из списка"))
        elif status in ("pending", "fetching") and not missing:
            if status == "pending" and queued:
                add("start_now", tr("Загрузить немедленно"),
                    tr("Запустить эту загрузку сейчас, не дожидаясь очереди: "
                       "активные загрузки будут приостановлены и вернутся "
                       "в очередь"))
                q_idx = queue_ids.index(video_id)
                add("move_up", tr("Поднять в очереди"),
                    tr("Сдвинуть на одну позицию вверх по очереди"),
                    enabled=q_idx > 0)
                add("move_down", tr("Опустить в очереди"),
                    tr("Сдвинуть на одну позицию вниз по очереди"),
                    enabled=q_idx < len(queue_ids) - 1)
                add("stop", tr("Стоп"),
                    tr("Остановить: сбросить прогресс и удалить недокачанные "
                       "файлы (если были) — видео останется в списке в "
                       "статусе «Ожидание»"))
            else:
                add("resume", tr("Продолжить"))
        if status in ("error", "cancelled") and not missing:
            add("resume_download", tr("Продолжить (докачать)"))
            add("restart", tr("Заново"))
        if status in ("pending", "fetching") and not missing:
            add("retry", tr("Повторить"))

        # --- Файловые действия (только completed) ---
        if status == "completed":
            add("open_file", tr("Открыть файл"))
            add("open_folder", tr("Открыть папку"))
            add("copy_path", tr("Скопировать как путь"))
            if file_on_disk:
                add("probe_file", tr("Проверить файл"),
                    tr("Полностью декодировать файл через ffmpeg и показать, "
                       "не обрезан ли он и нет ли ошибок.\nРезультат появится "
                       "в ячейке «Прогресс» (не сохраняется после "
                       "перезапуска)."))
            if probe_repairable:
                add("probe_repair", tr("Исправить файл"),
                    tr("Докачать повреждённый поток и пересобрать файл."))
            add_sep()
            add("re_download", tr("Скачать заново"),
                tr("Файл будет удалён с диска. Видео вернётся в состояние "
                   "«как только что добавленное»: выберите качество и "
                   "аудиодорожку, затем нажмите «Скачать»"))
            add_sep()
            add("delete_file", tr("Удалить файл"))

        add_sep()

        # --- Информационные (всегда) ---
        add("show_log", tr("Посмотреть историю ошибок"),
            tr("Все попытки, ошибки и автоповторы этой загрузки"))
        add("open_in_browser", tr("Открыть в браузере"))
        # Отметка просмотра — волна 6b: гейт на cookies_present
        yt_session = False
        try:
            import youtube_auth2
            yt_session = bool(youtube_auth2.cookies_present())
        except Exception as exc:
            logger.info("cookies_present недоступен: %s", exc)
        can_mark = bool(yt_ok and yt_session)
        add("mark_watched", tr("Отметить как просмотренное в YouTube"),
            auth_tip if not yt_ok else (
                "" if yt_session else
                tr("Сначала войдите на YouTube во встроенном браузере:\n"
                   "Настройки → Аккаунт YouTube")),
            enabled=can_mark)
        add("mark_and_delete",
            tr("Отметить просмотренным и удалить файл"),
            auth_tip if not yt_ok else (
                "" if yt_session else
                tr("Сначала войдите на YouTube во встроенном браузере:\n"
                   "Настройки → Аккаунт YouTube")),
            enabled=can_mark)
        if deletion_queued:
            add("cancel_deletion", tr("Отменить удаление"))
        add("copy_url", tr("Скопировать ссылку"))
        if mark_error:
            add("copy_mark_error", tr("Скопировать ошибку отметки"))
        if channel_url:
            add("open_channel", tr("Открыть канал автора"))

        add_sep()

        # --- Обновление данных (порядок колонок таблицы) — фаза 4 ---
        add("refresh_preview", tr("Обновить превью"),
            tr("Перезагрузить превью и ВСЕ его варианты (кадры) из сети."))
        add("refresh_channel", tr("Обновить информацию о канале"),
            tr("Перезагрузить аватар, название канала и число подписчиков"))
        add("refresh_extra",
            tr("Обновить доп. информацию") if extra_loaded
            else tr("Загрузить доп. информацию"),
            tr("Просмотры, лайки, комментарии, дата публикации и описание"))
        if status != "fetching" and not missing:
            add("refresh_quality",
                tr("Обновить информацию о качестве и аудио"),
                tr("Перезапросить списки качеств и аудиодорожек из сети "
                   "(видео не трогается)."))
        vot_enabled = bool(engine.config.get("subtitles.vot.enabled", True))
        if "::" not in video_id and not subtitles_only:
            add_sep()
            saved = existing_subtitles(subs_saved)
            add("show_subtitles", tr("Показать субтитры"), enabled=bool(saved),
                languages=[{"code": code, "name": audio_language_display(code)}
                           for code in saved])
            can_download = not missing and status != "fetching" and not is_live
            options = subtitle_language_options(subs_available) if can_download else []
            for option in options:
                option["downloaded"] = option["code"] in saved
            add("download_subtitles", tr("Скачать субтитры"),
                tr("Скачать субтитры на выбранном языке."), enabled=bool(options),
                languages=options)
            if can_download and vot_enabled:
                add("vot_subtitles", tr("Получить субтитры (VOT)"),
                    tr("Распознать субтитры Яндексом и сохранить переводы — "
                       "работает, когда у видео нет субтитров YouTube."))

        add_sep()

        if (status in ("pending", "fetching", "error", "paused", "cancelled")
                and not missing):
            # Пункт активен для этих статусов
            # (включая fetching); пустой список качеств обрабатывает диалог.
            add("quality", tr("Выбрать качество"))

        add_sep()

        # --- Удаление ---
        if status in ("cancelled", "completed", "error"):
            add("remove", tr("Удалить из списка"))
        else:
            add("remove", tr("Отменить / Удалить"))
        return {"items": items}

    @staticmethod
    def _repair_refusal_code(task, requested_kind=None) -> str:
        """Stable, path-free reason for refusing a repair request."""
        if not task or getattr(task, "status", "") != "completed":
            return "repair_task_unavailable"
        path = getattr(task, "file_path", "") or ""
        if not path or not Path(path).is_file():
            return "repair_source_missing"
        if (getattr(task, "probe_state", "") != "error"
                or not getattr(task, "probe_repairable", False)):
            return "repair_not_available"
        mode = getattr(task, "probe_repair_kind", "") or ""
        if mode not in ("video", "audio"):
            return "repair_not_available"
        identity = getattr(task, "probe_file_identity", None)
        if identity and not Api._probe_token_valid(dict(identity, video_id=task.video_id), task):
            return "repair_diagnosis_changed"
        if requested_kind is not None and requested_kind != mode:
            return "repair_diagnosis_changed"
        return ""

    @staticmethod
    def _probe_repair_available(task) -> bool:
        """Один гейт для меню и исполнения ремонта по последнему диагнозу."""
        if (task is None or getattr(task, "status", "") != "completed"
                or not getattr(task, "probe_repairable", False)
                or getattr(task, "probe_state", "") != "error"
                or getattr(task, "probe_repair_kind", "")
                not in ("video", "audio")):
            return False
        path = getattr(task, "file_path", "") or ""
        return bool(path) and Path(path).is_file()

    def context_action(self, video_id: str, action: str,
                       confirm: bool = False, kind: str = "") -> dict:
        """Исполнение пункта контекстного меню (dispatch по id)."""
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
        if task is None:
            if action in ("probe_repair", "probe_repair_go"):
                return {"ok": False, "code": "repair_task_unavailable"}
            return {"ok": False, "error": "task not found"}
        if action == "pause":
            return {"ok": bool(engine.pause_task(video_id))}
        if action == "stop":
            # Тот же confirm-протокол, что у stop в selection_action
            if not confirm and self._stop_has_data(task):
                return {"needs_confirm": True}
            return self.stop_task(video_id)
        if action == "resume":
            return {"ok": bool(engine.resume_task(video_id))}
        if action == "force_start":
            return self._force_start(task)
        if action == "start_now":
            return {"ok": bool(engine.start_now(video_id))}
        if action == "move_up":
            return {"ok": bool(engine.queue_move(video_id, -1))}
        if action == "move_down":
            return {"ok": bool(engine.queue_move(video_id, 1))}
        if action == "retry":
            return {"ok": bool(engine.retry_task(video_id))}
        if action == "resume_download":
            return {"ok": bool(engine.resume_download(video_id))}
        if action == "restart":
            # «Заново»: недокачанные части удаляются, загрузка с нуля
            engine.delete_partial_files(task)
            return {"ok": bool(engine.restart_task(video_id))}
        if action == "refetch_info":
            return {"ok": bool(engine.refetch_metadata(video_id))}
        if action == "refresh_preview":
            return {"ok": bool(engine.refresh_preview_info(video_id))}
        if action == "refresh_channel":
            return {"ok": bool(engine.refresh_channel_info(video_id))}
        if action == "refresh_extra":
            return {"ok": bool(engine.refresh_extra_info(video_id))}
        if action == "refresh_quality":
            return {"ok": bool(engine.refresh_quality_info(video_id))}
        if action == "probe_file":
            return self._start_probe(video_id)
        if action == "re_download":
            return {"ok": bool(engine.re_download_task(video_id))}
        if action == "open_file":
            return self._open_file(video_id)
        if action == "open_folder":
            return self._open_folder(video_id)
        if action == "copy_path":
            return self._copy_text(getattr(task, "file_path", "") or "")
        if action == "copy_url":
            return self._copy_text(getattr(task, "url", "") or "")
        if action == "copy_mark_error":
            if getattr(task, "mark_cancelled", False):
                return {"ok": False, "error": "mark cancelled"}
            return self._copy_text(getattr(task, "mark_error", "") or "")
        if action == "open_in_browser":
            return self._open_url(getattr(task, "url", ""))
        if action == "open_channel":
            return self._open_url(getattr(task, "channel_url", ""))
        if action == "show_log":
            # Список читает JS через get_task_log
            return {"ok": True}
        if action == "remove":
            engine.remove_archive_entry(video_id)
            with engine._lock:
                removed = engine.tasks.pop(video_id, None) is not None
                engine.save_state()
            return {"ok": removed}
        if action == "delete_file":
            return self._delete_files([video_id])
        if action == "cancel_deletion":
            # Отменить только эту отметку и восстановить состояние до composite.
            marker = getattr(self._bridge, "_marker2", None)
            cancelled_queued = False
            if marker is not None:
                if marker._current_id == video_id:
                    marker.cancel_current()
                else:
                    cancelled_queued = marker.cancel_queued(video_id)
                    if not cancelled_queued and marker._current_id == video_id:
                        # Worker мог атомарно перенести id из очереди в current.
                        marker.cancel_current()
            with engine._lock:
                snapshots = getattr(self._bridge, "_deletion_snapshots", {})
                snap = snapshots.get(video_id)
                getattr(self._bridge, "_deletion_after_mark", set()).discard(video_id)
                task = engine.tasks.get(video_id)
                if task is not None:
                    if snap is not None:
                        for field, value in snap.items():
                            setattr(task, field, value)
                    task.deletion_queued = False
                    task.mark_error = ""
                    task.mark_cancelled = True
                    if cancelled_queued:
                        task.add_log_entry("mark_cancelled")
                    engine.save_state()
                snapshots.pop(video_id, None)
            self._bridge._push_snapshot(force=True)
            return {"ok": task is not None}
        if action == "mark_watched":
            # Общая пауза блокирует отметку просмотра.
            # (иначе скрытое окно запускается и качает без лимита).
            if getattr(engine, "global_paused", False):
                return {"ok": False, "error": "global_paused"}
            try:
                import youtube_auth2
                marker = youtube_auth2.get_watch_marker2()
                self._bind_marker2(marker)
                queued = marker.mark(video_id)
                return {"ok": True, "queued": bool(queued)}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
        if action == "mark_and_delete":
            # Общая пауза: гейт ДО composite-регистрации — иначе после
            # успеха скрытой отметки был бы удалён файл.
            if getattr(engine, "global_paused", False):
                return {"ok": False, "error": "global_paused"}
            # Composite регистрируется до запуска worker, чтобы callback
            # не мог опередить снимок и флаг удаления.
            try:
                import youtube_auth2
                marker = youtube_auth2.get_watch_marker2()
                self._bind_marker2(marker)
                fields = (
                    "video_id", "url", "title", "author", "duration", "thumbnail",
                    "qualities", "selected_quality", "audio_tracks", "audio_sizes",
                    "selected_audio_language", "status", "progress", "file_path",
                    "channel_url", "subscriber_count", "channel_avatar_url",
                    "thumbnail_variants", "selected_thumbnail_variant",
                    "watched_on_youtube", "watched_account", "audio_only",
                    "audio_only_lang", "audio_source_id", "audio_added_as",
                    "view_count", "like_count", "comment_count", "upload_date",
                    "upload_timestamp", "description", "extra_info_loaded",
                    "segment_current", "segment_count", "segment_progress",
                    "is_merging", "attempt_count", "download_elapsed", "queued",
                    "mark_error", "mark_cancelled",
                )
                with engine._lock:
                    task = engine.tasks.get(video_id)
                    if task is None:
                        return {"ok": False, "error": "task not found"}
                    snap = {field: getattr(task, field, None) for field in fields}
                    self._bridge._deletion_snapshots[video_id] = snap
                    self._bridge._deletion_after_mark.add(video_id)
                    task.deletion_queued = True
                    engine.save_state()
                    try:
                        queued = marker.mark(video_id)
                    except Exception:
                        self._bridge._deletion_after_mark.discard(video_id)
                        self._bridge._deletion_snapshots.pop(video_id, None)
                        task.deletion_queued = False
                        engine.save_state()
                        raise
                    if not queued:
                        self._bridge._deletion_after_mark.discard(video_id)
                        self._bridge._deletion_snapshots.pop(video_id, None)
                        task.deletion_queued = False
                        engine.save_state()
                if not queued:
                    return {"ok": False, "error": "already busy"}
                self._bridge._push_snapshot(force=True)
                return {"ok": True, "queued": True, "deletion": True}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
        if action == "probe_repair":
            refusal = self._repair_refusal_code(task)
            if refusal:
                return {"ok": False, "code": refusal}
            mode = task.probe_repair_kind
            return {
                "ok": False,
                "code": "needs_repair_confirm",
                "kind": mode,
                "probe_text": getattr(task, "probe_text", "") or "",
            }
        if action == "probe_repair_go":
            refusal = self._repair_refusal_code(task, kind)
            if refusal:
                return {"ok": False, "code": refusal}
            mode = task.probe_repair_kind
            if not engine.repair_task(video_id, mode):
                return {"ok": False, "code": "repair_start_failed"}
            return {"ok": True}
        if action == "vot_subtitles":
            return self.download_subtitles_vot(video_id)
        if action in ("download_subtitles", "show_subtitles"):
            # Меню вызывает отдельный метод с выбранным языком.
            return {"ok": False, "code": "needs_language"}
        return {"ok": False, "error": f"unknown action {action!r}"}

    @staticmethod
    def _copy_text(text: str) -> dict:
        """Записать текст в буфер обмена (CF_UNICODETEXT)."""
        if not text:
            return {"ok": False, "error": "empty text"}
        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p
        kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        buf = ctypes.create_unicode_buffer(text)
        opened = False
        for attempt in range(5):
            if user32.OpenClipboard(0):
                opened = True
                break
            if attempt < 4:
                time.sleep(0.05)
        if not opened:
            return {"ok": False, "error": "clipboard busy"}
        try:
            user32.EmptyClipboard()
            handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, ctypes.sizeof(buf))
            if not handle:
                return {"ok": False, "error": "GlobalAlloc failed"}
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return {"ok": False, "error": "GlobalLock failed"}
            try:
                ctypes.memmove(ptr, buf, ctypes.sizeof(buf))
            finally:
                kernel32.GlobalUnlock(handle)
            if not user32.SetClipboardData(CF_UNICODETEXT, handle):
                return {"ok": False, "error": "SetClipboardData failed"}
            return {"ok": True}
        finally:
            user32.CloseClipboard()

    @staticmethod
    def _open_url(url: str) -> dict:
        import webbrowser
        if not url:
            return {"ok": False, "error": "empty url"}
        try:
            webbrowser.open(url)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


    # --- Волна 4b: редактор шаблонов имён и столбцы таблицы ----------------

    def get_template_meta(self) -> dict:
        """Метаданные редактора шаблона имени: переменные, категории, сэмплы.

        JS строит предпросмотр локально (замена {key} на значение),
        без Api-вызова на каждое изменение.
        """
        import i18n
        tr = i18n.tr
        variables = [
            {"key": key, "description": tr(desc)}
            for key, desc in FILENAME_TEMPLATE_VARIABLES.items()
        ]
        # Категории: ключ -> категория (для цвета блока в UI)
        # Категории блоков редактора шаблонов.
        _CATEGORY_MAP = {}
        for k in ("title", "uploader", "quality", "height", "fps", "ext",
                  "duration", "duration_hms"):
            _CATEGORY_MAP[k] = "content"
        for k in ("upload_date", "upload_year", "release_date",
                  "release_year", "date"):
            _CATEGORY_MAP[k] = "dates"
        for k in ("view_count", "like_count", "playlist", "playlist_index",
                  "description", "tags", "category", "language"):
            _CATEGORY_MAP[k] = "stats"
        for k in ("author", "url", "video_id"):
            _CATEGORY_MAP[k] = "identity"
        # Статические значения для локального предпросмотра.
        sample_values = {
            "title": tr("Как делать код"),
            "author": "SomeChannel",
            "uploader": "SomeChannel",
            "quality": "1080p",
            "height": "1080",
            "fps": "60",
            "ext": "mp4",
            "upload_date": "20261104",
            "upload_year": "2026",
            "release_date": "20260915",
            "release_year": "2026",
            "duration": "482",
            "duration_hms": "00:08:02",
            "url": "https://youtu.be/abc123",
            "video_id": "abc123def456",
            "playlist": tr("Курсы"),
            "playlist_index": "3",
            "view_count": "12500",
            "like_count": "830",
            "description": tr("Курс по разработке…"),
            "tags": tr("python, разработка"),
            "category": tr("Наука и технологии"),
            "language": "ru",
            "date": "20261201",
        }
        return {
            "variables": variables,
            "categories": _CATEGORY_MAP,
            "sample_values": sample_values,
        }

    def set_table_columns(self, columns: list) -> dict:
        """Сохранить порядок и видимость столбцов таблицы.

        Валидация: normalize_columns (table_columns.py).
        Неизвестные/дубли id отбрасываются, порядок известных сохраняется.
        """
        from table_columns import normalize_columns, DEFAULT_COLUMNS
        config = self._bridge._engine.config
        normalized = normalize_columns(columns or [])
        if not normalized:
            normalized = [dict(c) for c in DEFAULT_COLUMNS]
        config.set("table_columns", normalized)
        config.save()
        # Снапшот в главное окно: таблица перечитывает колонки без перезапуска
        self._bridge._js_call(
            "window.App && window.App.onTableColumns"
            " && window.App.onTableColumns(%s)"
            % _json({"table_columns": normalized,
                     "table_sort": config.get("table_sort", {})}))
        return {"ok": True, "columns": normalized}

    # --- Отдельное окно настроек -------------------------------------------

    def open_settings_window(self) -> dict:
        """Открыть настройки в отдельном pywebview-окне."""
        try:
            import webview_app
            opened = webview_app.open_settings_window()
            return {"ok": bool(opened),
                    "error": "settings window is not ready" if not opened else ""}
        except Exception as exc:
            logger.error("open_settings_window: %s", exc)
            return {"ok": False, "error": str(exc)}

    def fit_settings_window(self, height: int, viewport_height: int,
                            screen_height: int, screen_top: int) -> None:
        """Подогнать окно под высоту содержимого настроек."""
        import webview_app
        webview_app.fit_settings_window(height, viewport_height, screen_height, screen_top)

    def close_settings_window(self) -> dict:
        """Закрыть окно настроек (Отмена/Сохранить/крестик из JS)."""
        try:
            import webview_app
            webview_app.close_settings_window()
            return {"ok": True}
        except Exception as exc:
            logger.error("close_settings_window: %s", exc)
            return {"ok": False, "error": str(exc)}

    # --- Волна 4a: страница настроек --------------------------------------

    def get_settings(self) -> dict:
        """Значения всех ключей карты 1.1 + метаданные вкладок.

        Секреты (proxy.username/password) не отдаются: JS рисует пустые
        поля, при сохранении пустое значение = «оставить прежнее».
        """
        import i18n
        from downloader import AUDIO_LANGUAGE_NAMES
        config = self._bridge._engine.config
        values = {}
        for key, spec in _SETTINGS_SPEC.items():
            if key in _SETTINGS_SECRETS:
                continue  # секреты не отдаются (правило задачи)
            value = config.get(key, _default_for(key))
            if spec["t"] == "proxy_type" and value in (None, "", "none"):
                value = "https"  # legacy v1 показываем как https
            values[key] = value
        engine = self._bridge._engine
        values["temporary_limit_on"] = bool(
            getattr(engine, "_temporary_speed_limit_on", False))
        auth = {"present": False, "time": "", "count": None}
        try:
            import youtube_auth2
            meta = youtube_auth2.cookie_meta() or {}
            auth = {"present": bool(youtube_auth2.cookies_present()),
                    "time": str(meta.get("time") or ""),
                    "count": meta.get("count")}
        except Exception as exc:
            logger.info("Статус сессии YouTube недоступен: %s", exc)
        return {
            "values": values,
            "auth_status": auth,
            "languages": i18n.get_available_languages(),
            "audio_language_names": AUDIO_LANGUAGE_NAMES,
            "theme_choices": [k for k, _l in app_theme.THEME_CHOICES],
        }

    def set_settings(self, values: dict) -> dict:
        """Сохранить настройки: валидация all-or-nothing (зеркало
        сохранения страницы настроек.

        При любой ошибке конфиг не пишется — {ok: False, errors}.
        Возвращаются warnings (шаблон имени с неизвестными переменными).
        """
        import i18n
        engine = self._bridge._engine
        config = engine.config
        values = dict(values or {})
        temporary_on = values.pop("temporary_limit_on", None)
        clean, errors, warnings = _validate_settings_values(config, values)
        if errors:
            return {"ok": False, "errors": errors, "warnings": warnings}
        # Запись: set по всем ключам + атомарный save (legacy-поля
        # глобального лимита синхронизирует Config.save()).
        for key, value in clean.items():
            config.set(key, value)
        config.set("proxy.enabled", config.get_proxy_mode() == "custom")
        config.save()
        engine.reset_retry_backoff()
        # Применяем настройки к живому движку и UI-мосту.
        try:
            engine.set_max_concurrent(
                int(config.get("max_concurrent_downloads", 1)))
        except Exception as exc:
            logger.warning("set_max_concurrent: %s", exc)
        try:
            from site_limit import site_limiter
            site_limiter.set_limit(int(config.get("max_site_connections", 10)))
        except Exception as exc:
            logger.warning("site_limiter.set_limit: %s", exc)
        try:
            engine.refresh_audio_auto_lang()
        except Exception as exc:
            logger.warning("refresh_audio_auto_lang: %s", exc)
        try:
            engine.speed_controller.reset()
        except Exception as exc:
            logger.warning("speed_controller.reset: %s", exc)
        try:
            import app_logger
            app_logger.setup(bool(config.get("debug_logging", False)))
        except Exception as exc:
            logger.warning("app_logger.setup: %s", exc)
        # Временный лимит — тот же переключатель, что улитка статус-бара:
        # дёргаем движок только при реальной смене состояния.
        if temporary_on is not None:
            want_on = bool(temporary_on)
            if want_on != bool(getattr(
                    engine, "_temporary_speed_limit_on", False)):
                engine.set_temporary_speed_limit(want_on)
        # Тема/язык: Python-сторона помнит язык (строки тр) и шлёт
        # событие предпросмотра в JS (data-theme + словарь).
        language = config.get("language", "ru")
        if i18n.get_language() != language:
            i18n.set_language(language)
        self._push_config_changed()
        return {"ok": True, "warnings": warnings}

    def preview_theme(self, name: str) -> dict:
        """Предпросмотр темы: JS перекрашивается, конфиг не пишется."""
        if name not in [k for k, _l in app_theme.THEME_CHOICES]:
            return {"ok": False, "error": "unknown theme"}
        self._push_config_changed(theme=name)
        return {"ok": True, "theme": app_theme.resolve_theme(name)}

    def preview_language(self, code: str) -> dict:
        """Предпросмотр языка: i18n-модуль переключается сразу."""
        import i18n
        if code not in i18n.get_available_languages():
            return {"ok": False, "error": "unknown language"}
        if i18n.get_language() != code:
            i18n.set_language(code)
        self._push_config_changed(language=code)
        return {"ok": True}

    def _push_config_changed(self, theme: str = None,
                             language: str = None) -> None:
        """Событие config_changed в JS: применить тему/язык/флаг хоткея на лету."""
        config = self._bridge._engine.config
        payload = {
            "theme": app_theme.resolve_theme(
                theme if theme is not None else config.get("theme", "auto")),
            "language": language or config.get("language", "ru"),
            "paste_on_hotkey": bool(config.get("paste_on_hotkey", True)),
            "auto_download": bool(config.get("auto_download", False)),
            "audio_only_mode": bool(config.get("audio_only_mode", False)),
        }
        self._bridge._js_call(
            "window.App && window.App.onConfigChanged(%s)" % _json(payload))

    # --- Волна 6a: YouTube-авторизация через WebView2 --------------------

    def youtube_status(self) -> dict:
        """Статус сессии YouTube: cookies_present + meta."""
        try:
            import youtube_auth2
            meta = youtube_auth2.cookie_meta() or {}
            return {
                "ok": True,
                "cookies_present": bool(youtube_auth2.cookies_present()),
                "meta": {
                    "time": str(meta.get("time") or ""),
                    "count": meta.get("count"),
                    "browser": str(meta.get("browser") or ""),
                },
            }
        except Exception as exc:
            logger.info("youtube_status: %s", exc)
            return {"ok": False, "error": str(exc),
                    "cookies_present": False, "meta": {}}

    def youtube_login_open(self) -> dict:
        """Открыть окно входа в YouTube (WebView2)."""
        try:
            import webview_app
            webview_app.show_login_window(on_saved=self._youtube_session_saved)
            return {"ok": True}
        except Exception as exc:
            logger.error("youtube_login_open: %s", exc)
            return {"ok": False, "error": str(exc)}

    def _youtube_session_saved(self) -> None:
        self._bridge._engine.reset_retry_backoff()
        self._bridge._js_call(
            "window.App && window.App.onYoutubeSessionSaved && window.App.onYoutubeSessionSaved(%s)"
            % _json(self.youtube_status()))

    def youtube_check_session(self) -> dict:
        """Проверить сессию: cookies_present + meta (без открытия окна)."""
        return self.youtube_status()

    def youtube_delete_session(self) -> dict:
        """Удалить сохранённую сессию YouTube и cookies браузера."""
        try:
            import youtube_auth2
            import webview_app
            webview_app.clear_login_cookies()
            youtube_auth2.delete_saved_session()
            self._bridge._engine.reset_retry_backoff()
            return {"ok": True}
        except Exception as exc:
            logger.error("youtube_delete_session: %s", exc)
            return {"ok": False, "error": "Не удалось удалить сессию YouTube."}

    # --- Волна 6b: отметка просмотра --------------------------------------

    def youtube_mark(self, video_id: str) -> dict:
        """Отметить видео просмотренным (serial-очередь, гейт сессии)."""
        # Общая пауза блокирует отметку просмотра.
        if getattr(self._bridge._engine, "global_paused", False):
            return {"ok": False, "error": "global_paused"}
        try:
            import youtube_auth2
            marker = youtube_auth2.get_watch_marker2()
            self._bind_marker2(marker)
            queued = marker.mark(video_id)
            return {"ok": True, "queued": bool(queued)}
        except Exception as exc:
            logger.error("youtube_mark: %s", exc)
            return {"ok": False, "error": str(exc)}

    def youtube_mark_cancel(self) -> dict:
        """Отменить все отметки просмотра."""
        try:
            import youtube_auth2
            youtube_auth2.get_watch_marker2().cancel_all()
            return {"ok": True}
        except Exception as exc:
            logger.error("youtube_mark_cancel: %s", exc)
            return {"ok": False, "error": str(exc)}

    def youtube_mark_cancel_current(self) -> dict:
        """Отменить текущую отметку просмотра."""
        try:
            import youtube_auth2
            youtube_auth2.get_watch_marker2().cancel_current()
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _bind_marker2(self, marker) -> None:
        """Подключить хуки маркера к движку один раз за экземпляр."""
        bound = getattr(self._bridge, "_marker2", None)
        if bound is marker:
            return
        self._bridge._marker2 = marker
        # Флаг «удаление файла после успешной отметки» для текущего видео.
        # Сбрасывается в _yt2_finished; используется только там.
        self._bridge._deletion_after_mark = set()
        self._bridge._deletion_snapshots = {}
        marker._on_started = self._yt2_started
        marker._on_stage = self._yt2_stage
        marker._on_progress = self._yt2_progress
        marker._on_finished = self._yt2_finished

    # --- хуки маркера -> задачи движка ------------------------------------

    def _yt2_task(self, video_id: str):
        return self._bridge._engine.tasks.get(video_id)

    def _yt2_started(self, video_id: str) -> None:
        """Начало отметки: чистим watched-флаги (зеркало _on_mark_started)."""
        logger.info("yt2: отметка начата (%s)", video_id)
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            if task is None:
                logger.warning("yt2: старт проигнорирован, задача не найдена (%s)", video_id)
                return
            task.watched_on_youtube = False
            task.watched_account = ""
            task.marking_youtube = True
            task.marking_left = 0
            task.mark_error = ""
            task.mark_cancelled = False
            engine.save_state()
        self._bridge._push_snapshot(force=True)

    def _yt2_stage(self, video_id: str, text: str) -> None:
        """Стадия отметки: «Подготовка…» / «Проверка сессии…» / countdown."""
        logger.info("yt2: стадия %r (%s)", text, video_id)
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            if task is None:
                logger.warning("yt2: стадия проигнорирована, задача не найдена (%s)", video_id)
                return
            if not getattr(task, "marking_youtube", False):
                logger.warning("yt2: стадия проигнорирована, отметка не активна (%s)", video_id)
                return  # не наша отметка — игнорируем
            task.marking_stage = text
            task.mark_error = ""
            engine.save_state()
        self._bridge._push_snapshot(force=True)

    def _yt2_progress(self, video_id: str, seconds_left: int) -> None:
        """Countdown: «⏳ Отметка просмотра на YouTube (~N с)»."""
        logger.debug("yt2: осталось %d с (%s)", seconds_left, video_id)
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            if task is None:
                logger.warning("yt2: прогресс проигнорирован, задача не найдена (%s)", video_id)
                return
            if not getattr(task, "marking_youtube", False):
                logger.warning("yt2: прогресс проигнорирован, отметка не активна (%s)", video_id)
                return
            task.marking_left = max(0, int(seconds_left))
            if seconds_left >= 0:
                task.marking_stage = ""   # пошёл отсчёт — этап больше не нужен
        self._bridge._push_snapshot(force=True)

    def _yt2_finished(self, video_id: str, ok: bool, message: str,
                      account: str) -> None:
        """Конец отметки: ok/cancel/error (зеркало _on_mark_finished)."""
        if ok:
            logger.info("yt2: отметка ok (%s, аккаунт %r)", video_id,
                        account or "?")
        else:
            logger.info("yt2: отметка НЕ выполнена (%s): %s", video_id,
                        message)
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            snapshots = getattr(self._bridge, "_deletion_snapshots", {})
            snap = snapshots.get(video_id)
            composite_cancelled = bool(
                snap is not None
                and video_id not in self._bridge._deletion_after_mark
                and task is not None
                and not getattr(task, "deletion_queued", False))
            if task is None:
                logger.warning("yt2: финал проигнорирован, задача не найдена (%s)", video_id)
                snapshots.pop(video_id, None)
                marker = getattr(self._bridge, "_marker2", None)
                if marker is not None:
                    marker._close_window()
                    marker._browser_visible = False
                self._bridge._queue_status_meta()
                return
            task.marking_youtube = False
            task.marking_left = 0
            task.marking_stage = ""
            if composite_cancelled:
                task.watched_on_youtube = snap.get("watched_on_youtube", False)
                task.watched_account = snap.get("watched_account", "")
                task.mark_error = snap.get("mark_error", "")
                task.mark_cancelled = snap.get("mark_cancelled", False)
                task.deletion_queued = False
                task.mark_cancelled = True
                task.mark_error = ""
                task.add_log_entry("mark_cancelled")
                logger.info("yt2: отменённый composite восстановлен (%s)", video_id)
            elif ok:
                task.watched_on_youtube = True
                task.watched_account = account or ""
                task.mark_error = ""
                task.mark_cancelled = False
            else:
                task.watched_on_youtube = False
                task.watched_account = ""
                cancelled = ("отмен" in message.lower())
                task.mark_cancelled = cancelled
                task.mark_error = "" if cancelled else message
                if cancelled:
                    task.add_log_entry("mark_cancelled")
                else:
                    task.add_log_entry("mark_error", error=message or "неизвестная ошибка")
            engine.save_state()
            should_delete = ok and video_id in self._bridge._deletion_after_mark
            if should_delete:
                self._bridge._deletion_after_mark.discard(video_id)
            snapshots.pop(video_id, None)
        # Уведомления отметки; отмена пользователем не считается ошибкой.
        if not composite_cancelled:
            import i18n
            tr = i18n.tr
            if ok:
                self._bridge._notifications.notify(
                    "success", tr("Отметка просмотра"),
                    tr("«{}» — отмечено как просмотренное").format(task.title),
                    flag_key="notifications.on_watched_marked")
            elif "отмен" not in message.lower():
                title = task.title or task.video_id
                self._bridge._notifications.notify(
                    "error", title or tr("Отметка не выполнена"),
                    tr("Отметка не выполнена: {}").format(
                        message or tr("неизвестная ошибка")),
                    flag_key="notifications.on_watched_mark_error")
        # Снимок передаёт только существующие задачи. Об удалении сообщаем явно.
        deleted = False
        if should_delete:
            deleted = self._delete_files([video_id]).get("ok", False)
            if not deleted:
                self._bridge._js_call(
                    "window.Dialogs && window.Dialogs.toast(window.I18n.t(%s))"
                    % _json("Отмечено просмотренным, но файл не удалось удалить."))
        self._bridge._js_call(
            "window.App && window.App.onEngineEvent(%s, %s)"
            % (_json("mark_finished"),
               _json({"video_id": video_id, "ok": bool(ok),
                      "message": message, "account": account, "deleted": deleted})))
        self._bridge._push_snapshot(force=True)
        marker = getattr(self._bridge, "_marker2", None)
        if marker is not None:
            marker._close_window()
            marker._browser_visible = False
        self._bridge._queue_status_meta()

    def get_cache_stats(self) -> dict:
        """Размер кешей превью/аватаров + stale-лог (до подтверждения)."""
        total, files = _cache_totals()
        return {"ok": True, "bytes": total, "files": files}

    def clear_all_caches(self) -> dict:
        """Очистить кеши превью и аватаров.

        Подтверждение делает JS; здесь только исполнение.
        """
        total, _files = _cache_totals()
        removed = _cache_clear()
        stale_log = Path.home() / ".verybad_yt_downloader" / "app_messages.log"
        if stale_log.exists():
            try:
                stale_log.unlink()
                removed += 1
            except OSError:
                pass
        return {"ok": True, "removed": removed, "bytes": total}

    def cleanup_temp_files(self) -> dict:
        """Удалить недокачанные .part/.fpart/.ytdl.

        Защита активных задач обязательна: downloading/retrying/paused/
        error/cancelled и pending+queued; стемы — из шаблона имени,
        file_path и video_id.
        """
        from downloader import download_base_name, is_task_partial
        engine = self._bridge._engine
        config = engine.config
        download_dir = Path(config.get_download_dir())
        if not download_dir.is_dir():
            return {"ok": True, "removed": 0, "freed": 0, "skipped": 0}
        with engine._lock:
            tasks = list(engine.tasks.values())
        protected_stems = set()
        for t in tasks:
            status = getattr(t, "status", "")
            queued = bool(getattr(t, "queued", False))
            if not (status in ("downloading", "retrying", "paused",
                               "error", "cancelled")
                    or (status == "pending" and queued)):
                continue
            try:
                protected_stems.add(download_base_name(t, config))
            except Exception:
                pass
            # Fallback: реальный .part мог быть назван по другому шаблону
            # (переименование/смена шаблона) — защищаем и по заголовку
            title = getattr(t, "title", "") or ""
            if title:
                protected_stems.add(Path(title).name)
            fp = getattr(t, "file_path", "") or ""
            if fp:
                protected_stems.add(Path(fp).stem)
            protected_stems.add(t.video_id)
        partial_exts = (".part", ".fpart", ".ytdl")
        removed = freed = skipped = 0
        try:
            for f in download_dir.iterdir():
                if (not f.is_file() or f.is_symlink()
                        or not f.name.lower().endswith(partial_exts)):
                    continue
                if any(is_task_partial(f.name, stem)
                       for stem in protected_stems):
                    skipped += 1
                    continue
                try:
                    size = f.stat().st_size
                    f.unlink()
                    removed += 1
                    freed += size
                except OSError:
                    pass  # файл занят другим процессом — оставляем
        except OSError as exc:
            logger.warning("cleanup_temp_files: %s", exc)
        return {"ok": True, "removed": removed, "freed": freed,
                "skipped": skipped}

    def test_proxy(self, mode: str = "none", ptype: str = "https",
                   address: str = "", port: str = "", auth: bool = False,
                   username: str = "", password: str = "") -> dict:
        """Проверить прокси.

        pywebview зовёт Api из отдельного потока — синхронный запрос
        блокирует только поток вызова.
        """
        if mode == "none":
            return {"ok": False, "code": "disabled"}
        config = _fake_proxy_config(mode, ptype, address, port, auth,
                                    username, password)
        if not config.get_proxy_url():
            return {"ok": False, "code": "invalid"}
        from site_limit import site_limiter
        ok = False
        if site_limiter.acquire(timeout=3.0):
            try:
                response = config.request(
                    "GET", "https://www.youtube.com/generate_204", timeout=7)
                ok = response.status_code == 204
            except Exception:
                pass
            finally:
                site_limiter.release()
        return {"ok": ok, "code": "tested"}

    def choose_folder(self, kind: str = "download") -> dict:
        """Системный диалог выбора папки (зеркало QFileDialog веток
        _browse_download_dir/_browse_subtitles_dir)."""
        window = self._bridge._window
        if window is None:
            return {"ok": False, "error": "no window"}
        try:
            import webview
            result = window.create_file_dialog(webview.FOLDER_DIALOG)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        if not result:
            return {"ok": False, "error": "cancelled"}
        if isinstance(result, (list, tuple)):
            result = result[0] if result else None
        if not result:
            return {"ok": False, "error": "cancelled"}
        return {"ok": True, "path": str(result)}

    # --- Волна 4c: обновляющие действия, качество/аудио, rename, probe ----

    def get_subtitles(self, video_id: str) -> dict:
        """Данные для диалога субтитров: языки, скачанные, выбранный.

        Списки не раздувает снапшот — диалог запрашивает их по требованию.
        """
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            if task is None:
                return {"ok": False, "error": "task not found"}
            available = subtitle_language_options(
                getattr(task, "available_subtitles", None) or [])
            downloaded = {
                str(lang): str(path)
                for lang, path in (
                    getattr(task, "downloaded_subtitles", {}) or {}).items()}
            selected = str(getattr(task, "selected_subtitle_language", "") or "")
            subtitles_only = bool(getattr(task, "subtitles_only", False))
            vot_enabled = bool(engine.config.get(
                "subtitles.vot.enabled", True))
        return {"ok": True, "available": available, "downloaded": downloaded,
                "selected": selected, "subtitles_only": subtitles_only,
                "preferred": str(engine.config.get(
                    "subtitles.preferred_language", "ru") or "ru"),
                "vot_enabled": vot_enabled}

    def get_subtitle_text(self, video_id: str, lang: str) -> dict:
        """Клиент выбирает только язык, путь берём из самой задачи."""
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            path = (getattr(task, "downloaded_subtitles", None) or {}).get(str(lang))
        text = read_subtitle_text(path)
        return {"ok": bool(text), "text": text}

    def download_subtitles(self, video_id: str, lang: str) -> dict:
        """Скачать субтитры выбранного языка отдельной задачей."""
        engine = self._bridge._engine
        task = engine.download_subtitles(video_id, str(lang or ""))
        if task is None:
            return {"ok": False, "error": "language unavailable"}
        return {"ok": True, "video_id": task.video_id}

    def download_subtitles_vot(self, video_id: str) -> dict:
        """Получить субтитры VOT (Яндекс) отдельной задачей."""
        engine = self._bridge._engine
        task = engine.download_subtitles_vot(video_id)
        if task is None:
            return {"ok": False, "error": "cannot start VOT"}
        return {"ok": True, "video_id": task.video_id}

    def set_quality(self, video_id: str, quality: str) -> dict:
        """Выбор качества.

        quality == "__audio_only__" — режим «Только аудио»; video-качество
        валидируется по task.qualities ("" = «Лучшее доступное»).
        Для completed пункт меню не показывается (гейт get_context_menu).
        """
        AUDIO_ONLY = "__audio_only__"
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            if task is None:
                return {"ok": False, "error": "task not found"}
            audio_only = bool(getattr(task, "audio_only", False))
            if quality == AUDIO_ONLY:
                if audio_only:
                    return {"ok": True}  # уже в режиме «Только аудио»
                task.audio_only = True
                task.audio_added_as = True
                # Явно выбранная дорожка сохраняется; иначе язык подтянется
                # из настроек автодубляжа при получении метаданных/старте.
                task.audio_only_lang = str(task.selected_audio_language or "")
            else:
                quality = str(quality or "")
                if quality and not any(
                        str(q.get("quality")) == quality
                        for q in (task.qualities or [])):
                    return {"ok": False, "error": "unknown quality"}
                if audio_only:
                    # Возврат к видео: сбросить аудио-режим и применить
                    task.audio_only = False
                    task.audio_added_as = False
                    task.audio_only_lang = ""
                if quality != str(task.selected_quality or "") or audio_only:
                    task.selected_quality = quality
            task.reset_retry_backoff()
            engine.save_state()
        self._bridge._push_snapshot(force=True)
        return {"ok": True}

    def set_audio_lang(self, video_id: str, lang: str) -> dict:
        """Выбор аудиодорожки.

        lang "" — «Автоматически». Для audio_only-задач выбор попадает
        прямо в загрузчик (audio_only_lang). Для completed смена дорожки —
        отдельный сценарий set_completed_audio_change (меню отдаёт пункт
        только с этим id).
        """
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            if task is None:
                return {"ok": False, "error": "task not found"}
            tracks = getattr(task, "audio_tracks", None) or []
            lang = str(lang or "")
            if lang and not any(str(t.get("code", "")) == lang
                                for t in tracks):
                return {"ok": False, "error": "unknown track"}
            if task.status == "completed":
                return {"ok": False, "code": "completed"}
            current = (str(getattr(task, "audio_only_lang", "") or "")
                       if getattr(task, "audio_only", False)
                       else str(getattr(task, "selected_audio_language", "") or ""))
            if lang != current:
                task.selected_audio_language = lang
                if getattr(task, "audio_only", False):
                    task.audio_only_lang = lang
                task.reset_retry_backoff()
                engine.save_state()
        self._bridge._push_snapshot(force=True)
        return {"ok": True}

    def set_completed_audio_change(self, video_id: str, lang: str,
                                   mode: str) -> dict:
        """Смена дорожки у скачанного видео (порт _prompt_completed_audio_change).

        mode "re_download" — дорожка фиксируется, видео сбрасывается «как
        только что добавленное» (re_download_task); mode "audio_file" —
        дорожка отдельным аудиофайлом (download_audio_track). Отмена —
        ничего не меняется (JS просто не вызывает метод).
        """
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            if task is None:
                return {"ok": False, "error": "task not found"}
            if task.status != "completed":
                return {"ok": False, "error": "not completed"}
            tracks = getattr(task, "audio_tracks", None) or []
            lang = str(lang or "")
            if not lang:
                return {"ok": False, "error": "pick a concrete track"}
            if not any(str(t.get("code", "")) == lang for t in tracks):
                return {"ok": False, "error": "unknown track"}
            if getattr(task, "audio_added_as", False):
                # «Только аудио»: другая дорожка — перекачка аудио
                task.selected_audio_language = lang
                task.audio_only_lang = lang
                engine.save_state()
                new_task = None
                ok = bool(engine.re_download_task(video_id))
            elif mode == "audio_file":
                new_task = engine.download_audio_track(video_id, lang)
                ok = new_task is not None
            elif mode == "re_download":
                task.selected_audio_language = lang
                engine.save_state()
                new_task = None
                ok = bool(engine.re_download_task(video_id))
            else:
                return {"ok": False, "error": "bad mode"}
        self._bridge._push_snapshot(force=True)
        result = {"ok": ok}
        if new_task is not None:
            result["video_id"] = new_task.video_id
        return result

    def rename_task(self, video_id: str, title: str) -> dict:
        """Переименовать запись.

        Разрешено только для fetching/pending. Заголовок сохраняется явно
        в задаче и в файле состояния.
        """
        title = str(title or "").strip()
        if not title:
            return {"ok": False, "error": "empty title"}
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            if task is None:
                return {"ok": False, "error": "task not found"}
            if task.status not in ("fetching", "pending"):
                return {"ok": False, "error": "rename not allowed in status "
                                              f"{task.status!r}"}
            task.title = title
            engine.save_state()
        self._bridge._push_snapshot(force=True)
        return {"ok": True}

    def probe_file(self, video_id: str) -> dict:
        """Запустить полную проверку видеофайла.

        Гейт «одна проверка за раз» — токен-паспорт файла (размер+mtime);
        результат применяется только к той же задаче с неизменённым файлом
        (stale-ответы отбрасываются). Результат приходит событием
        probe_finished + force-снапшот; состояние — task.probe_state.
        """
        engine = self._bridge._engine
        with engine._lock:
            task = engine.tasks.get(video_id)
            if task is None:
                return {"ok": False, "error": "task not found"}
            path = task.file_path or ""
            if not path or not Path(path).is_file():
                task.probe_state = "error"
                task.probe_text = "Файл не найден"
                engine.save_state()
                self._bridge._push_snapshot(force=True)
                return {"ok": False, "error": "file not found"}
            if self._bridge._probe_token:
                # Воркер один: вторая параллельная проверка перезаписала бы
                # токен первой — обе задачи остались бы в «Проверяем файл…».
                return {"ok": False, "error": "busy"}
            task.probe_state = "checking"
            task.probe_text = "Проверяем файл…"
            self._bridge._probe_token = self._make_probe_token(task)
        threading.Thread(target=self._probe_run, args=(video_id, path),
                         daemon=True, name="webapp-probe").start()
        self._bridge._push_snapshot(force=True)
        return {"ok": True}

    def _start_probe(self, video_id: str) -> dict:
        return self.probe_file(video_id)

    @staticmethod
    def _make_probe_token(task) -> dict:
        """Паспорт файла на момент запуска проверки (main:8512-8519)."""
        try:
            st = os.stat(task.file_path)
        except OSError:
            return {}
        return {"video_id": task.video_id, "path": task.file_path,
                "size": st.st_size, "mtime_ns": st.st_mtime_ns}

    @staticmethod
    def _probe_token_valid(token: dict, task) -> bool:
        """Актуален ли токен: тот же файл, размер и mtime (main:8522-8533)."""
        if not token or task is None:
            return False
        if token.get("video_id") != task.video_id:
            return False
        if (task.file_path or "") != token.get("path", ""):
            return False
        try:
            st = os.stat(task.file_path)
        except OSError:
            return False
        return (st.st_size == token.get("size")
                and st.st_mtime_ns == token.get("mtime_ns"))

    def _probe_run(self, video_id: str, path: str) -> None:
        """Полное декодирование видео/аудио потоков (порт MediaProbeWorker).

        ffmpeg-сабпроцесс запускается в фоновом потоке.
        Результат — task.probe_state/probe_text/probe_repairable + событие
        probe_finished в JS. Признак ремонта — по длительностям декода
        (DATA), не по тексту результата.
        """
        import re as _re
        import subprocess
        from i18n import tr
        bridge = self._bridge
        ffmpeg = app_paths.ffmpeg_executable()

        def ffmpeg_lines(stream):
            pending = b""
            while chunk := stream.read1(4096):
                *lines, pending = _re.split(rb"[\r\n]", pending + chunk)
                yield from lines
            if pending:
                yield pending

        def probe_stream(map_arg, on_progress):
            cmd = [ffmpeg, "-nostdin", "-v", "error", "-stats",
                   "-i", path, "-map", map_arg, "-f", "null", "-"]
            try:
                proc = subprocess.Popen(
                    cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except FileNotFoundError:
                return {"error": "no_ffmpeg"}
            except Exception as e:
                return {"error": str(e)[:80]}
            err_lines, last_time = [], 0.0
            try:
                for raw in ffmpeg_lines(proc.stderr):
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    tm = _re.search(
                        r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", line)
                    if tm:
                        h, m, s = tm.groups()
                        last_time = int(h) * 3600 + int(m) * 60 + float(s)
                        on_progress(last_time)
                    elif line.startswith(("frame=", "size=", "bitrate=")):
                        on_progress(last_time)
                    else:
                        err_lines.append(line)
                proc.wait(timeout=600)
            except Exception:
                proc.kill()
                return {"error": "__timeout__", "time_s": last_time}
            finally:
                proc.stderr.close()
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
            real = [l for l in err_lines if "Sample size" not in l]
            return {"error": real[0][:100] if real else None,
                    "time_s": last_time}

        def container_duration(p):
            try:
                proc = subprocess.run(
                    [ffmpeg, "-nostdin", "-v", "info", "-i", p],
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    timeout=30,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                m = _re.search(
                    r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)",
                    proc.stderr.decode("utf-8", "replace"))
                if m:
                    h, mi, s = m.groups()
                    return int(h) * 3600 + int(mi) * 60 + float(s)
            except Exception:
                pass
            return 0.0

        def fmt_time(t):
            h, rem = divmod(int(t), 3600)
            m, s = divmod(rem, 60)
            return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

        def emit(ok, text, kind=""):
            """Применить результат с гейтом stale-паспорта (main:8591-8645)."""
            engine = bridge._engine
            with engine._lock:
                task = engine.tasks.get(video_id)
                if task is None:
                    if bridge._probe_token.get("video_id") == video_id:
                        bridge._probe_token = {}
                    return
                token = bridge._probe_token
                valid = self._probe_token_valid(token, task)
                stale = task.probe_state != "checking"
                if stale or not valid:
                    # Поздний ответ по старому/изменённому/удалённому файлу:
                    # результат отбрасывается, проверка «зависать» не должна —
                    # сбрасываем состояние (зеркало _cancel_probe_for_task).
                    if token.get("video_id") == video_id:
                        bridge._probe_token = {}
                        if task.probe_state == "checking":
                            task.probe_state = ""
                            task.probe_text = ""
                    return
                task.probe_state = "ok" if ok else "error"
                task.probe_text = text
                if not ok and text != tr("Проверка отменена"):
                    task.add_log_entry("probe_error", error=text)
                task.probe_repairable = (
                    task.status == "completed" and not ok
                    and bool(getattr(task, "file_path", ""))
                    and kind in ("video", "audio"))
                task.probe_repair_kind = kind
                task.probe_file_identity = {
                    "path": token["path"], "size": token["size"],
                    "mtime_ns": token["mtime_ns"],
                }
                bridge._probe_token = {}
                engine.save_state()
            bridge._push_snapshot(force=True)
            bridge._js_call(
                "window.App && window.App.onEngineEvent(%s, %s)"
                % (_json("probe_finished"),
                   _json({"video_id": video_id, "ok": ok, "text": text,
                          "repairable": kind})))

        if not ffmpeg:
            emit(False, tr("ffmpeg не найден"))
            return
        if media_repair.damaged_index(path):
            emit(False, tr("Повреждён индекс видео. Звук проверим при ремонте."), "video")
            return
        try:
            total = container_duration(path)
            results = {}
            for name, map_arg in (("video", "0:v:0"), ("audio", "0:a:0")):
                def on_progress(seen_t, _total=total):
                    if _total:
                        pct = min(100, seen_t / _total * 100)
                        with bridge._engine._lock:
                            task = bridge._engine.tasks.get(video_id)
                            if task is not None and task.probe_state == "checking":
                                task.probe_text = tr(
                                    "Проверяем файл… {}%").format(int(pct))
                        bridge._push_snapshot(force=True)
                results[name] = probe_stream(map_arg, on_progress)
                if results[name].get("error") == "no_ffmpeg":
                    emit(False, tr("ffmpeg не найден"))
                    return
        except Exception as e:
            emit(False, tr("Ошибка проверки: {}").format(str(e)[:80]))
            return

        v, a = results.get("video", {}), results.get("audio", {})
        v_err, v_t = v.get("error"), v.get("time_s", 0.0)
        a_err, a_t = a.get("error"), a.get("time_s", 0.0)
        total = container_duration(path)
        total_str = fmt_time(total) if total else "?"
        v_broken = bool(v_err) or (total and v_t < total - 0.5)
        a_broken = bool(a_err) or (total and a_t < total - 0.5)

        # Классическая порча «обрезанное видео в слитном файле»
        if v_broken and not a_broken and not v_err and total:
            if v_t < max(a_t, total) - 0.5:
                emit(False, tr("Видео обрывается на {}, звук цел до {}").format(
                    fmt_time(v_t), fmt_time(max(a_t, total))), "video")
                return

        if not v_broken and not a_broken:
            emit(True, tr("Файл в порядке ({})").format(total_str))
            return

        parts = []
        if v_err:
            parts.append(tr("видео: ошибка на {} — {}").format(
                fmt_time(v_t), v_err[:60]))
        elif total and v_t < total - 0.5:
            parts.append(tr("видео обрывается на {} (без сообщения об "
                            "ошибке)").format(fmt_time(v_t)))
        if a_err:
            parts.append(tr("аудио: ошибка на {} — {}").format(
                fmt_time(a_t), a_err[:60]))
        elif total and a_t >= total - 0.5:
            parts.append(tr("аудио цело до {}").format(
                fmt_time(max(a_t, total))))
        elif total and a_t < total - 0.5:
            parts.append(tr("аудио обрывается на {} (без сообщения об "
                            "ошибке)").format(fmt_time(a_t)))
        if parts:
            kind = ("both" if v_broken and a_broken
                    else "audio" if a_broken and not v_broken
                    else "video" if v_broken and not a_broken else "")
            emit(False, "; ".join(parts), kind)
            return
        emit(True, tr("Файл в порядке ({})").format(total_str))


class Bridge:
    """Очередь событий движка + снимки задач → evaluate_js (5 Гц)."""

    def __init__(self, engine, config):
        self._engine = engine
        self._config = config
        self._window = None
        self._secondary: list = []   # доп. окна (настройки) — адресаты _js_call
        self._probe_token: dict = {}   # паспорт файла идущей проверки
        self._outbox: queue.Queue = queue.Queue()
        self._wake = threading.Event()
        self._ready = threading.Event()
        self._closed = threading.Event()
        self._js_lock = threading.Lock()
        self._signatures: dict = {}
        self._tray = None
        self._connection_state = {"state": "checking", "checking": True,
                                  "detail": ""}
        self._connectivity_requested = threading.Event()
        self._connectivity_thread = None
        self._last_meta_push = 0.0
        self._meta_push_requested = False
        self.api = Api(self)
        self._dispatch: threading.Thread | None = None
        # NotificationCenter2: history ALWAYS written; toast gated by flags
        self._notifications = NotificationCenter2(config)
        # Subscribe to engine events that map to notifications
        engine.add_listener("task_started", self._on_task_started)
        engine.add_listener("task_completed", self._on_task_completed)
        for event in ENGINE_EVENTS:
            engine.add_listener(event, self.on_engine_event)

    def attach_window(self, window) -> None:
        """Запомнить окно и подписаться на loaded/closed."""
        self._window = window
        events = getattr(window, "events", None)
        if events is not None:
            events.loaded += self._on_loaded
            events.closed += self._on_closed
        self._dispatch = threading.Thread(target=self._dispatch_loop,
                                          name="webapp-bridge-dispatch",
                                          daemon=True)
        self._dispatch.start()

    def attach_tray(self, tray) -> None:
        self._tray = tray
        self._connectivity_thread = threading.Thread(
            target=self._connectivity_loop, name="connectivity-checker",
            daemon=True)
        self._connectivity_thread.start()

    def _queue_status_meta(self) -> None:
        self._meta_push_requested = True
        self._wake.set()

    def check_connectivity(self) -> None:
        self._connectivity_requested.set()

    def _connectivity_loop(self) -> None:
        from site_limit import site_limiter

        dns_host, dns_port = "8.8.8.8", 53
        probe_url = "https://www.youtube.com/generate_204"
        while not self._closed.is_set():
            self._connection_state = {"state": "checking", "checking": True,
                                      "detail": ""}
            self._queue_status_meta()
            try:
                socket.create_connection((dns_host, dns_port), timeout=2).close()
            except OSError as exc:
                state, detail = "no_internet", f"{dns_host}:{dns_port}: {exc}"
            else:
                if not site_limiter.acquire(timeout=1.0):
                    state, detail = "online", "Все подключения заняты загрузками"
                else:
                    try:
                        response = self._engine.config.request(
                            "HEAD", probe_url, timeout=5, allow_redirects=True)
                        status = int(response.status_code)
                        state = "online" if status < 400 else "youtube_unreachable"
                        detail = f"HTTP {status}"
                    except Exception as exc:
                        state, detail = "youtube_unreachable", str(exc)
                    finally:
                        site_limiter.release()
            self._connection_state = {"state": state, "checking": False,
                                      "detail": detail,
                                      "checked_at": time.strftime("%H:%M:%S")}
            if self._tray is not None:
                try:
                    self._tray.set_connection_state(state)
                except Exception:
                    logger.exception("Не удалось обновить значок трея")
            self._queue_status_meta()
            interval = max(3, min(600, int(self._engine.config.get(
                "connection.check_interval_seconds", 10) or 10)))
            self._connectivity_requested.wait(interval)
            self._connectivity_requested.clear()

    def _browser_status(self) -> dict:
        marker = getattr(self, "_marker2", None)
        if marker is not None and (marker.is_busy() or marker._window is not None):
            return {"active": True, "kind": "marker",
                    "visible": bool(getattr(marker, "_browser_visible", False)),
                    "url": str(getattr(marker, "_current_url", "") or "")}
        try:
            import webview_app
            login = webview_app._login_window
            if login is not None and not login.is_done():
                return {"active": True, "kind": "login", "visible": True,
                        "url": login.current_url}
        except Exception:
            pass
        return {"active": False, "kind": "", "visible": False, "url": ""}

    def attach_secondary(self, window) -> None:
        """Доп. окно (настройки): только адресат _js_call, без подписок.

        loaded/closed окна НЕ подписываются: closed главного окна
        останавливает мост, closed настроек — нет.
        """
        if window not in self._secondary:
            self._secondary.append(window)

    def detach_secondary(self, window) -> None:
        """Убрать доп. окно (закрыто/уничтожено)."""
        if window in self._secondary:
            self._secondary.remove(window)

    def _on_loaded(self) -> None:
        self._ready.set()
        self._wake.set()

    def _on_closed(self, *args) -> None:
        self.close()

    def on_engine_event(self, event: str, payload: dict) -> None:
        """Слушатель движка: только put, никаких evaluate_js отсюда."""
        self._outbox.put((event, payload))
        self._wake.set()

    def _on_task_started(self, event: str, payload: dict) -> None:
        """task_started -> notification (info, flag notifications.on_started)."""
        vid = payload.get("video_id")
        task = self._engine.tasks.get(vid)
        if task is None:
            return
        if getattr(task, "suppress_started_notify", False):
            task.suppress_started_notify = False
            return
        import i18n
        tr = i18n.tr
        self._notifications.notify(
            "info", tr("Загрузка началась"),
            tr("«{}» — загрузка началась").format(task.title),
            flag_key="notifications.on_started")

    def _on_task_completed(self, event: str, payload: dict) -> None:
        """task_completed -> success/error notification."""
        vid = payload.get("video_id")
        status = payload.get("status", "")
        task = self._engine.tasks.get(vid)
        if task is None:
            return
        from i18n import tr
        if status == "repair_done" and isinstance(vid, str) and vid.endswith("::repair"):
            src_id = vid[:-len("::repair")]
            with self._engine._lock:
                self._engine.tasks.pop(vid, None)
                source = self._engine.tasks.get(src_id)
                if source is not None and source is getattr(task, "_published_source", source):
                    source.probe_state = "ok"
                    source.probe_text = tr("Файл исправлен. Видео и звук проверены")
                    source.probe_repair_kind = ""
                    source.probe_file_identity = Api._make_probe_token(source)
                    source.probe_repairable = False
                    source.repair_feedback_code = ""
            self._engine.save_state()
            self._push_snapshot(force=True)
            return
        if status == "error" and (str(vid).endswith("::repair")
                or getattr(task, "repair_source_id", "")):
            source_id = (getattr(task, "repair_source_id", "")
                         or str(vid)[:-len("::repair")])
            with self._engine._lock:
                source = self._engine.tasks.get(source_id)
                if source is not None:
                    source.repair_feedback_code = "repair_failed"
            if source is not None:
                self._engine.save_state()
                self._push_snapshot(force=True)
        if status == "completed":
            stats = tr("Время: {} · попыток: {}").format(
                _fmt_elapsed(task.timer_elapsed()),
                getattr(task, "attempt_count", 0))
            self._notifications.notify(
                "success", tr("Готово"),
                tr("«{}» успешно загружено\n{}").format(task.title, stats),
                flag_key="notifications.on_success")
        elif status == "error":
            self._notifications.notify(
                "error", tr("Ошибка"),
                task.error_message or tr("Произошла ошибка при загрузке"),
                flag_key="notifications.on_error")

    def _dispatch_loop(self) -> None:
        last_pass = time.monotonic()
        while not self._closed.is_set():
            # Не чаще 5 Гц: Event.wait не годится — события взводят wake
            # и ожидание схлопывается. Спим остаток интервала гарантированно.
            elapsed = time.monotonic() - last_pass
            if elapsed < SNAPSHOT_INTERVAL:
                time.sleep(SNAPSHOT_INTERVAL - elapsed)
            self._wake.clear()
            last_pass = time.monotonic()
            if self._closed.is_set():
                break
            if self._tray is not None:
                try:
                    self._tray.refresh_icon()
                except Exception:
                    logger.exception("Не удалось обновить значок трея")
            if not self._ready.is_set():
                continue
            self._flush_events()
            self.api._process_pending_subtitles()
            self._push_snapshot()

    def _flush_events(self) -> None:
        batch, seen = [], {}
        while len(batch) < MAX_EVENTS_PER_FLUSH:
            try:
                item = self._outbox.get_nowait()
            except queue.Empty:
                break
            batch.append(item)
            event, payload = item
            seen[(event, payload.get("video_id"))] = item  # последний побеждает
        for event, payload in seen.values():
            self._js_call("window.App && window.App.onEngineEvent(%s, %s)"
                          % (_json(event), _json(payload)))

    def _push_snapshot(self, force: bool = False) -> None:
        engine = self._engine
        changed = []
        with engine._lock:
            vot = bool(engine.config.get("subtitles.vot.enabled", True))
            for vid, task in list(engine.tasks.items()):
                data = _task_to_dict(task, vot)
                sig = _signature(data)
                if force or self._signatures.get(vid) != sig:
                    self._signatures[vid] = sig
                    changed.append(data)
        now = time.monotonic()
        push_meta = (self._meta_push_requested
                     or now - self._last_meta_push >= 1.0)
        if not changed and not push_meta:
            return
        meta = self.api._status_meta(engine)
        self._last_meta_push = now
        self._meta_push_requested = False
        if changed:
            self._js_call("window.App && window.App.onTasks(%s, %s)"
                          % (_json(changed), _json(meta)))
        else:
            self._js_call("window.StatusBar && window.StatusBar.update(%s)"
                          % _json(meta))

    def _js_call(self, script: str) -> None:
        if self._closed.is_set() or not self._ready.is_set():
            return
        windows = ([self._window] if self._window is not None else []) \
            + list(self._secondary)
        if not windows:
            return
        with self._js_lock:
            if self._closed.is_set():
                return
            for window in windows:
                try:
                    window.evaluate_js(script)
                except Exception as exc:
                    logger.warning("evaluate_js не выполнен: %s", exc)

    def close(self) -> None:
        self._closed.set()
        self._connectivity_requested.set()
        self._wake.set()
        check_thread = self._connectivity_thread
        if check_thread is not None and check_thread.is_alive():
            check_thread.join(timeout=1)
        thread = self._dispatch
        if thread is not None and thread.is_alive():
            thread.join(timeout=1)

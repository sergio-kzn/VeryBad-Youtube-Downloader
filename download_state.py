"""Сохранение и восстановление состояния загрузок (атомарный JSON)."""
import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List

import app_paths

logger = logging.getLogger(__name__)

# Поля DownloadTask, которые подлежат сериализации.
SERIALIZABLE_FIELDS = (
    "video_id",
    "url",
    "title",
    "author",
    "duration",
    "thumbnail",
    "qualities",
    "selected_quality",
    # Аудиодорожки (языки, включая автодубляж) и явный выбор языка —
    # чтобы выбор дорожки переживал перезапуск приложения.
    "audio_tracks",
    "audio_sizes",
    "selected_audio_language",
    # Очередь (queued) и задача «дорожка отдельным файлом» (audio_only):
    # чтобы ожидание пользователя и аудио-задачи переживали перезапуск.
    "queued",
    "audio_only",
    "audio_only_lang",
    "audio_source_id",
    "audio_added_as",
    "status",
    "progress",
    "speed",
    "error_message",
    "file_path",
    "probe_state",
    "probe_text",
    "probe_repairable",
    "probe_repair_kind",
    "probe_file_identity",
    "download_base",
    "download_directory",
    "filename_date",
    "filename_metadata",
    "repair_video_only",
    "repair_audio_only",
    "repair_source_id",
    "repair_source_path",
    "repair_identity",
    "repair_feedback_code",
    # Задача-копия того же видео («Добавить ещё раз»): id исходной задачи.
    "copy_of",
    "channel_url",
    "subscriber_count",
    "channel_avatar_url",
    # Варианты превью и выбранный вариант — чтобы галерея и выбор
    # превью переживали перезапуск приложения.
    "thumbnail_variants",
    "selected_thumbnail_variant",
    # Сегменты (видео/аудио) и merge — чтобы при докачке не терять,
    # какой сегмент недокачан и какой общий прогресс уже есть.
    "segment_current",
    "segment_count",
    "segment_progress",
    "is_merging",
    # Статистика загрузки (таймер + попытки) — чтобы время и число
    # попыток переживали перезапуск приложения.
    "attempt_count",
    "download_elapsed",
    # Журнал загрузки: попытки, ошибки и автоповторы (история по видео).
    "download_log",
    # Доп. информация (колонка «Дополнительно») — чтобы просмотры, лайки,
    # комментарии, дата публикации и описание переживали перезапуск приложения.
    "view_count",
    "like_count",
    "comment_count",
    "upload_date",
    "upload_timestamp",
    "description",
    "extra_info_loaded",
    # Отметка «просмотрено на YouTube» — переживает перезапуск (вместе
    # с аккаунтом, от которого прошёл просмотр).
    "watched_on_youtube",
    "watched_account",
    # Ожидание окончания live-трансляции: статус и время проверки.
    "live_status",
    "is_live",
    "live_check_at",
    # Общая пауза: переживает перезапуск (восстанавливается в движке).
    "_global_paused",
    # Субтитры: доступные варианты, скачанные файлы и признак задачи
    # «только субтитры» — без него после рестарта она качалась как видео.
    "available_subtitles",
    "downloaded_subtitles",
    "subtitles_only",
    "subtitles_target_lang",
    # Субтитры VOT (Яндекс): вид задачи — иначе после рестарта она пойдёт
    # в yt-dlp как обычная задача субтитров.
    "vot_subtitles",
    # Язык субтитров, выбранный в ячейке строки (переживает перезапуск).
    "selected_subtitle_language",
)

# Статусы, которые подлежат сохранению и восстановлению.
# completed включён, чтобы история загрузок переживала перезапуск приложения.
# retrying (фаза автоповтора) после рестарта воспринимается как downloading
# (восстановление из .part файла) — см. restore_state().
ACTIVE_STATUSES = {"fetching", "pending", "downloading", "retrying", "paused", "error", "completed", "waiting_live"}


class DownloadStateStore:
    """Атомарное хранилище состояния очереди загрузок."""

    SCHEMA_VERSION = 1

    def __init__(self, path: Path | str | None = None):
        if path is None:
            path = app_paths.STATE_PATH
        self.path = Path(path)
        # Флаги уровня движка, прочитанные последним load().
        self.engine_flags: Dict[str, Any] = {}

    def save(self, tasks: Dict[str, Any],
             engine_flags: Dict[str, Any] | None = None) -> None:
        """Сохранить состояние всех активных задач атомарно.

        engine_flags — флаги уровня движка (например, '_global_paused'):
        не привязаны к конкретной задаче и сохраняются рядом с tasks.
        """
        items: List[Dict[str, Any]] = []
        for task in tasks.values():
            status = getattr(task, "status", "")
            # Сохраняем все задачи из ACTIVE_STATUSES, включая completed,
            # чтобы история загрузок переживала перезапуск приложения.
            if status not in ACTIVE_STATUSES:
                continue
            data: Dict[str, Any] = {}
            for field in SERIALIZABLE_FIELDS:
                value = getattr(task, field, None)
                # Скорость — эфемерная метрика, при восстановлении ставим 0.
                if field == "speed":
                    value = 0.0
                data[field] = value
            items.append(data)

        payload = {
            "_schema_version": self.SCHEMA_VERSION,
            "tasks": items,
        }
        if engine_flags:
            payload.update(engine_flags)
        self._write_atomic(payload)

    def load(self) -> List[Dict[str, Any]]:
        """Загрузить список сохранённых задач. Возвращает пустой список при ошибке."""
        self.engine_flags = {}
        if not self.path.exists():
            return []
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                logger.warning("Корневой элемент downloads_state не является объектом")
                return []
            # Флаги уровня движка (общая пауза и т.п.) читаются рядом с tasks.
            self.engine_flags = {
                k: v for k, v in raw.items()
                if k.startswith("_") and k != "_schema_version"
            }
            tasks = raw.get("tasks", [])
            if not isinstance(tasks, list):
                logger.warning("Поле 'tasks' в downloads_state не является списком")
                return []
            return [t for t in tasks if isinstance(t, dict)]
        except (json.JSONDecodeError, OSError, ValueError) as e:
            logger.warning("Не удалось загрузить состояние загрузок %s: %s", self.path, e)
            return []

    def _write_atomic(self, data: dict) -> None:
        """Атомарная запись через temp + fsync + os.replace."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        dir_name = str(self.path.parent)
        fd = None
        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(
                suffix=".tmp", prefix="dlstate_", dir=dir_name
            )
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                fd = None
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, str(self.path))
        except Exception:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            raise
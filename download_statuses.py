"""Определение статусов загрузок и доступных действий для каждого статуса.

Этот файл — единственный источник истины для:
- Списка всех возможных статусов задач
- Описания каждого статуса (для UI и логирования)
- Набора доступных действий (кнопок) для каждого статуса
"""
from pathlib import Path

from i18n import tr

# Все возможные статусы задач загрузки
STATUSES = {
    "fetching": {
        "description": "Получение метаданных видео (название, автор, качество)",
        "display_name": "Загрузка данных",
        "actions": [
            {"id": "cancel", "label": "", "tooltip": "Отменить получение данных и убрать из списка"},
        ],
    },
    "pending": {
        "description": "Ожидает запуска пользователем либо свободного слота загрузки",
        "display_name": "Ожидание",
        "actions": [
            {"id": "resume", "label": "Продолжить", "tooltip": "Начать загрузку (очередь соблюдается)"},
            {"id": "cancel", "label": "", "tooltip": "Убрать задачу из списка (без удаления файла)"},
        ],
    },
    "waiting_live": {
        "description": "Онлайн-трансляция идёт — ждём окончания эфира, затем скачаем запись",
        "display_name": "Ожидание эфира",
        "actions": [
            {"id": "force_start", "label": "Скачать сейчас",
             "tooltip": "Начать загрузку прямо сейчас, не дожидаясь окончания эфира"},
            {"id": "cancel", "label": "", "tooltip": "Убрать задачу из списка (без удаления файла)"},
        ],
    },
    "downloading": {
        "description": "Активная загрузка видео (включая фазы автоповтора)",
        "display_name": "Загрузка",
        "actions": [
            {"id": "pause", "label": "Пауза", "tooltip": "Приостановить загрузку — можно продолжить позже с того же места"},
            {"id": "stop", "label": "Стоп", "tooltip": "Остановить загрузку и удалить все загруженные данные — придётся скачивать заново"},
            {"id": "cancel", "label": "Удалить", "tooltip": "Отменить загрузку и удалить все недокачанные файлы — задание будет убрано из списка"},
        ],
    },
    "retrying": {
        # Автоповтор после ошибки: идёт пауза между попытками либо новая
        # попытка докачки. Кнопки совпадают с «downloading», но в строке
        # статуса/прогресса показываются фаза и текст ошибки.
        "description": "Идёт автоповтор после ошибки (ожидание между попытками)",
        "display_name": "Повтор…",
        "actions": [
            {"id": "pause", "label": "Пауза", "tooltip": "Приостановить загрузку — можно продолжить позже с того же места"},
            {"id": "stop", "label": "Стоп", "tooltip": "Остановить загрузку и удалить все загруженные данные — придётся скачивать заново"},
            {"id": "cancel", "label": "Удалить", "tooltip": "Отменить загрузку и удалить все недокачанные файлы — задание будет убрано из списка"},
        ],
    },
    "paused": {
        "description": "Загрузка приостановлена пользователем",
        "display_name": "Пауза",
        "actions": [
            {"id": "resume", "label": "Продолжить", "tooltip": "Возобновить загрузку с того же места"},
            {"id": "stop", "label": "Стоп", "tooltip": "Остановить загрузку и удалить все загруженные данные — придётся скачивать заново"},
            {"id": "cancel", "label": "Удалить", "tooltip": "Отменить загрузку и удалить все недокачанные файлы — задание будет убрано из списка"},
        ],
    },
    "completed": {
        "description": "Видео успешно скачано и сохранено",
        "display_name": "Готово",
        "actions": [
            {"id": "open", "label": "Открыть", "tooltip": "Открыть скачанный файл в системном плеере"},
            {"id": "open_folder", "label": "Папка", "tooltip": "Показать папку со скачанным файлом"},
            {"id": "re_download", "label": "Заново", "tooltip": "Удалить файл и вернуть видео в состояние «как только что добавленное»: выберите качество и аудиодорожку, затем нажмите «Скачать»"},
            {"id": "delete_file", "label": "Удалить файл", "tooltip": "Удалить видеофайл с диска и убрать задачу из списка (с подтверждением)"},
            {"id": "remove", "label": "Убрать из списка", "tooltip": "Убрать задачу из списка — файл на диске останется нетронутым"},
        ],
    },
    "error": {
        "description": "Ошибка при загрузке (сеть, YouTube, файл и т.д.)",
        "display_name": "Ошибка",
        "actions": [
            {"id": "retry", "label": "Продолжить", "tooltip": "Докачать с места сбоя — уже скачанное сохраняется"},
            {"id": "restart", "label": "Заново", "tooltip": "Начать загрузку заново: прогресс и недокачанные части будут удалены"},
            {"id": "copy_url", "label": "Копировать URL", "tooltip": "Скопировать ссылку на видео в буфер обмена"},
            {"id": "cancel", "label": "", "tooltip": "Убрать задачу из списка — файлы на диске не трогаются"},
        ],
    },
    "cancelled": {
        "description": "Загрузка отменена пользователем",
        "display_name": "Отменено",
        "actions": [
            {"id": "retry", "label": "Продолжить", "tooltip": "Докачать с того же места — уже скачанное сохраняется"},
            {"id": "restart", "label": "Заново", "tooltip": "Начать загрузку заново: прогресс и недокачанные части будут удалены"},
            {"id": "remove", "label": "Убрать из списка", "tooltip": "Убрать задачу из списка — файлы на диске не трогаются"},
        ],
    },
}


def _translate_actions(actions: list[dict]) -> list[dict]:
    # Перевод при выдаче, а не в данных: словарь статусов общий и не
    # должен замораживать подписи на момент импорта модуля.
    return [{"id": a["id"], "label": tr(a["label"]), "tooltip": tr(a["tooltip"])}
            for a in actions]


def get_actions_for_status(status: str) -> list[dict]:
    """Вернуть список действий для указанного статуса.
    
    Args:
        status: Строковый идентификатор статуса
        
    Returns:
        Список словарей с действиями: [{"id": "...", "label": "...", "tooltip": "..."}, ...]
        Если статус неизвестен, возвращает пустой список.
    """
    status_info = STATUSES.get(status, {})
    return _translate_actions(status_info.get("actions", []))


# Действия для задачи, стоящей в очереди (pending + queued=True).
# «Скачать» в очереди — пустой клик: задача уже ждёт слота, поэтому
# вместо него — внеочередной старт и сдвиг позиции вверх/вниз.
QUEUED_PENDING_ACTIONS = [
    {"id": "start_now", "label": "Загрузить немедленно",
     "tooltip": "Запустить эту загрузку сейчас, не дожидаясь очереди: "
                "активные загрузки будут приостановлены и вернутся в очередь"},
    {"id": "move_up", "label": "Поднять в очереди",
     "tooltip": "Сдвинуть на одну позицию вверх по очереди"},
    {"id": "move_down", "label": "Опустить в очереди",
     "tooltip": "Сдвинуть на одну позицию вниз по очереди"},
    {"id": "stop", "label": "Стоп",
     "tooltip": "Остановить: сбросить прогресс и удалить недокачанные "
                "файлы (если были) — видео останется в списке в статусе "
                "«Ожидание»"},
    {"id": "remove", "label": "Убрать из списка",
     "tooltip": "Убрать задачу из списка — файлы на диске не трогаются"},
]


def get_actions_for_task(task) -> list[dict]:
    """Действия для конкретной задачи: учитывает флаг очереди.

    Для задачи в очереди pending-действия заменяются на QUEUED_PENDING_ACTIONS.
    """
    if task is not None and getattr(task, "status", "") == "pending" \
            and getattr(task, "queued", False):
        return _translate_actions(QUEUED_PENDING_ACTIONS)
    status = getattr(task, "status", "") if task is not None else ""
    return get_actions_for_status(status)


def get_display_name(status: str) -> str:
    """Вернуть человекочитаемое название статуса для UI.
    
    Args:
        status: Строковый идентификатор статуса
        
    Returns:
        Отображаемое имя статуса. Если статус неизвестен, возвращает сам status.
    """
    status_info = STATUSES.get(status, {})
    return tr(status_info.get("display_name", status))


def is_user_paused(task) -> bool:
    """Задача стоит на паузе с точки зрения пользователя.

    Два машинных состояния означают одно и то же «приостановлено»:
    настоящая пауза загрузки и задача, добавленная без автозапуска.
    Очередь (pending + queued) сюда НЕ входит — это отдельный статус.
    """
    if task is None:
        return False
    status = getattr(task, "status", "")
    return status == "paused" or (
        status == "pending" and not getattr(task, "queued", False))


# Заглушки, которые прежние версии писали в task.title переведёнными.
# Сравниваем с литералами, а не с tr(): после смены языка сохранённый
# заголовок не должен переставать распознаваться.
_LEGACY_PLACEHOLDER_TITLES = ("Получение информации...", "Fetching info...")


def is_metadata_missing(task) -> bool:
    """Задача, у которой метаданные так и не были получены.

    Строка для неё — одна ссылка + «Загрузить информацию ещё раз»;
    «Продолжить» предлагать нечего: название/канал/качество неизвестны.
    Статус 'fetching' сюда НЕ входит — это запрос, который ещё идёт
    (обычная строка с «...»); 'completed' — файл скачан, метаданные есть.
    """
    if task is None:
        return False
    if getattr(task, "status", "") in ("fetching", "completed"):
        return False
    title = (getattr(task, "title", "") or "").strip()
    if title and title not in _LEGACY_PLACEHOLDER_TITLES:
        return False
    return (not (getattr(task, "qualities", None) or [])
            and not getattr(task, "duration", 0)
            and not (getattr(task, "author", "") or "").strip()
            and not (getattr(task, "thumbnail", "") or "").strip())


def has_repair_link(task) -> bool:
    """Ссылка «Исправить» активна только для завершённых задач.

    Устаревшие probe-флаги после перезапуска загрузки не должны превращать
    статистику в мёртвую ссылку. deletion_queued — отдельная ссылка
    «Отменить удаление», она доступна в любом статусе.
    """
    if task is None:
        return False
    if getattr(task, "deletion_queued", False):
        return True
    return (getattr(task, "status", "") == "completed"
            and bool(getattr(task, "probe_repairable", False))
            and getattr(task, "probe_state", "") == "error")


def build_status_text(task) -> str:
    """Единый текст статуса для таблицы и сетки (сырая строка для tr()).

    Сюда стекаются все точки отображения, чтобы «пауза» выглядела
    одинаково в таблице, карточке и любом будущем представлении.
    """
    if task is None:
        return tr("Ожидание")
    status = getattr(task, "status", "")
    if status == "completed" and getattr(task, "file_missing", False):
        return tr("Файл удалён")
    probe_state = getattr(task, "probe_state", "")
    if probe_state in ("checking", "ok", "error"):
        probe_text = getattr(task, "probe_text", "") or ""
        if probe_text:
            return probe_text
        if probe_state == "checking":
            return tr("Проверяем файл…")
        return tr("Проверка пройдена" if probe_state == "ok"
                  else "Проверка не пройдена")
    if is_user_paused(task):
        return tr("Пауза")
    if status == "pending" and getattr(task, "queued", False):
        pos = int(getattr(task, "queue_position", 0) or 0)
        return (tr("В очереди (позиция {})").format(pos) if pos > 0
                else tr("В очереди"))
    return get_display_name(status)


def get_description(status: str) -> str:
    """Вернуть описание статуса для логирования или подсказок.
    
    Args:
        status: Строковый идентификатор статуса
        
    Returns:
        Описание статуса. Если статус неизвестен, возвращает пустую строку.
    """
    status_info = STATUSES.get(status, {})
    return status_info.get("description", "")


# --- Панель действий -------------------------------------------------------
# Кнопки операций над ВЫДЕЛЕННЫМИ видео, сгруппированные как на ленте Word.
# Кнопка включается, только если действие применимо ко всем выделенным
# задачам (см. panel_action_applies). group задаёт визуальную группу.
PANEL_ACTIONS = [
    # Группа 1: управление загрузкой
    {"id": "resume", "group": "run", "label": "Продолжить",
     "tooltip": "Возобновить выбранные видео: пауза, ошибка или отмена — "
                "загрузка продолжится с того же места"},
    {"id": "pause", "group": "run", "label": "Пауза",
     "tooltip": "Приостановить выбранные загрузки — продолжить можно с того же места"},
    {"id": "stop", "group": "run", "label": "Стоп",
     "tooltip": "Остановить выбранные загрузки: прогресс и недокачанные файлы "
                "будут удалены"},
    {"id": "download", "group": "run", "label": "Скачать",
     "tooltip": "Поставить выбранные видео в очередь на загрузку"},
    {"id": "move_up", "group": "run", "label": "Поднять в очереди",
     "tooltip": "Сдвинуть выбранные загрузки на одну позицию вверх по очереди"},
    {"id": "move_down", "group": "run", "label": "Опустить в очереди",
     "tooltip": "Сдвинуть выбранные загрузки на одну позицию вниз по очереди"},
    {"id": "restart", "group": "run", "label": "Заново",
     "tooltip": "Сбросить выбранные видео и начать загрузку с нуля: прогресс "
                "и недокачанные части удаляются"},
    # Группа 2: файлы на диске
    {"id": "open", "group": "files", "label": "Открыть файл",
     "tooltip": "Открыть скачанные файлы в системном плеере"},
    {"id": "open_folder", "group": "files", "label": "Открыть папку",
     "tooltip": "Показать папку со скачанными файлами"},
    {"id": "delete_file", "group": "files", "label": "Удалить файл",
     "tooltip": "Удалить скачанные файлы с диска и убрать записи из списка"},
    # Группа 3: запись в списке
    {"id": "remove", "group": "list", "label": "Убрать запись",
     "tooltip": "Убрать выбранные записи из списка — файлы на диске останутся"},
    # Группа 4: проверка и ремонт файла
    {"id": "check_file", "group": "check", "label": "Проверить файл",
     "tooltip": "Полностью декодировать файл через ffmpeg и показать, не обрезан "
                "ли он и нет ли ошибок. Результат появится в колонке «Прогресс»"},
    {"id": "repair_file", "group": "check", "label": "Исправить файл",
     "tooltip": "Докачать только повреждённый поток и пересобрать файл без "
                "перекодирования. Доступно, когда проверка нашла обрыв"},
]


def get_panel_actions() -> list[dict]:
    """Кнопки панели действий с переведёнными подписями и подсказками."""
    return [{"id": a["id"], "group": a["group"],
             "label": tr(a["label"]), "tooltip": tr(a["tooltip"])}
            for a in PANEL_ACTIONS]


def _has_file(task) -> bool:
    """Есть ли скачанный файл на диске (для файловых действий)."""
    path = getattr(task, "file_path", "") or ""
    if not path or getattr(task, "file_missing", False):
        return False
    return Path(path).is_file()


def is_playback_selection(tasks) -> bool:
    """Выделено ровно одно скачанное видео с файлом на диске."""
    return (len(tasks) == 1
            and getattr(tasks[0], "status", "") == "completed"
            and _has_file(tasks[0]))


def panel_action_applies(action_id: str, task) -> bool:
    """Применимо ли действие панели к ОДНОЙ задаче.

    Один источник истины для доступности кнопок: панель включает кнопку
    только когда предикат истинен для каждой выделенной задачи.
    """
    if task is None:
        return False
    status = getattr(task, "status", "")
    queued = getattr(task, "queued", False)
    queued_pending = status == "pending" and queued
    if action_id == "start":
        # Иконка «Продолжить / Запустить» на тулбаре: старт/докачка по статусу,
        # для скачанного видео — воспроизведение файла (см. обработчик run).
        # Без метаданных запускать нечего — иначе клик молча ничего не делает.
        return (not is_metadata_missing(task)
                and (status in ("pending", "paused", "error", "cancelled")
                     or status == "waiting_live"
                     or (status == "completed" and _has_file(task))))
    if action_id == "resume":
        # pending+queued снимается с очереди отдельно, «Ожидание» запускается
        # кнопкой «Скачать» — resume только для паузы/ошибки/отмены.
        # Без метаданных продолжать нечего — сначала перезапрос информации.
        return (status in ("paused", "error", "cancelled")
                and not is_metadata_missing(task))
    if action_id == "pause":
        return status in ("downloading", "retrying")
    if action_id == "stop":
        return status in ("downloading", "retrying", "paused") or queued_pending
    if action_id == "download":
        return (not is_metadata_missing(task)
                and (status == "waiting_live"
                     or (status == "pending" and not queued)))
    if action_id in ("move_up", "move_down"):
        # Сдвиг по очереди — только для queued-задач; границы очереди
        # (первая/последняя позиция) проверяет вызывающая сторона.
        return queued_pending
    if action_id == "restart":
        return (status in ("completed", "error", "cancelled")
                and not is_metadata_missing(task))
    if action_id in ("open", "open_folder", "delete_file", "check_file"):
        return status == "completed" and _has_file(task)
    if action_id == "repair_file":
        # deletion_queued — отдельная ссылка «Отменить удаление», не диагноз.
        # Кнопка требует завершённой задачи с валидным результатом проверки.
        return (status == "completed"
                and bool(getattr(task, "probe_repairable", False))
                and getattr(task, "probe_state", "") == "error"
                and _has_file(task))
    if action_id == "remove":
        return True
    return False

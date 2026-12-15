"""Конфигурация приложения VeryBadYoutubeDownloader."""
import json
import logging
import os
import tempfile
from copy import deepcopy
from urllib.parse import quote, urlsplit
from pathlib import Path

logger = logging.getLogger(__name__)

import app_paths

# Переменные, доступные для использования в шаблоне имени файла.
# Структура: {ключ: описание} — используется в UI для подсказок и валидации.
FILENAME_TEMPLATE_VARIABLES = {
    "title": "Название видео",
    "author": "Автор / канал",
    "uploader": "Загрузивший (если отличается от автора)",
    "quality": "Выбранное качество (например, 1080p)",
    "height": "Высота видео в пикселях (например, 1080)",
    "fps": "Частота кадров (например, 60)",
    "ext": "Расширение файла (mp4, mkv, webm)",
    "upload_date": "Дата загрузки на YouTube (YYYYMMDD)",
    "upload_year": "Год загрузки (YYYY)",
    "release_date": "Дата создания/публикации видео (YYYYMMDD)",
    "release_year": "Год создания/публикации (YYYY)",
    "duration": "Длительность в секундах",
    "duration_hms": "Длительность в формате ЧЧ:ММ:СС",
    "url": "Ссылка на видео",
    "video_id": "Уникальный ID видео на YouTube",
    "playlist": "Название плейлиста (если есть)",
    "playlist_index": "Номер видео в плейлисте",
    "view_count": "Количество просмотров",
    "like_count": "Количество лайков",
    "description": "Описание видео (первые 100 символов)",
    "tags": "Теги через запятую",
    "category": "Категория видео",
    "language": "Язык видео (код, например ru, en)",
    "date": "Текущая дата загрузки (YYYYMMDD)",
}

DEFAULT_CONFIG = {
    "_schema_version": 3,
    # Язык интерфейса: 'ru' (исходные строки) или 'en' (locales/en.json).
    # Новый ключ: deep-merge сам заполняет его в старых конфигах,
    # миграция схемы не нужна.
    "language": "ru",
    "max_concurrent_downloads": 1,
    # Максимум ОДНОВРЕМЕННО открытых подключений к сайту. Все сетевые
    # вызовы (метаданные, превью, аватары, загрузки, проверки) проходят
    # через общий семафор site_limit.site_limiter — большое число
    # параллельных запросов сайт расценивает как абуз и блокирует.
    # Новый ключ: deep-merge сам заполняет его в старых конфигах,
    # миграция схемы не нужна.
    "max_site_connections": 10,
    # --- Ограничения скорости -------------------------------------------
    # Значения хранятся в байтах/сек: 0 = без ограничений. Так одна и та же
    # величина одинаково понимается настройками, статус-баром и yt-dlp.
    "global_speed_limit_bps": 0,        # постоянный: работает, пока улитка выключена
    "temporary_speed_limit_bps": 500 * 1024,  # значение, включаемое кнопкой улитки
    # Поля ниже — устаревшая форма v2 (КБ/с). Оставлены для отката версии:
    # Config.save() синхронизирует их из новых *_bps ключей.
    "global_speed_limit": 0,           # legacy, КБ/с
    "speed_limit_mode": 500,           # legacy, КБ/с
    "prevent_sleep": True,
    "max_resolution": "1080p",
    "download_dir": str(Path.home() / "Videos"),
    "proxy": {
        "mode": "none",  # none — без прокси, system — системный прокси, custom — свои настройки
        "enabled": False,  # устаревшее поле v1, оставлено для совместимости
        "type": "none",  # none, http, https, socks5
        "address": "",
        "port": "",
        "auth": False,
        "username": "",
        "password": ""
    },
    "filename_template": "{author} - {title}",
    "remove_emojis": True,
    "format": "mp4",
    "view_mode": "table",  # table, grid
    # Тема оформления: 'dark' | 'light' | 'auto' (как в системе).
    # Новый ключ: deep-merge сам заполняет его в старых конфигах,
    # миграция схемы не нужна.
    "theme": "auto",
    "minimizeToTrayOnClose": False,
    "minimizeToTrayOnMinimize": False,
    # Ctrl+V / Shift+Insert в главном окне работают как кнопка «Вставить
    # ссылку». Новый ключ: deep-merge сам заполняет его в старых конфигах,
    # миграция схемы не нужна.
    "paste_on_hotkey": True,
    "retry_count": 3,  # количество автоповторов при ошибке загрузки
    "retry_delay_seconds": 10,  # пауза между автоповторами (сек)
    "notifications": {
        "enabled": True,      # главный выключатель (колокольчик в статус-баре)
        "on_success": True,   # всплывашка при успешном завершении
        "on_error": True,     # всплывашка при ошибке загрузки
        "on_warning": True,   # всплывашка при перезапуске загрузки заново
        "on_info": True,      # прочие информационные всплывашки
        "on_started": True,   # всплывашка о начале загрузки
        "on_link_added": True,  # всплывашка об успешном добавлении ссылки
        "on_watched_marked": True,  # всплывашка об успешной отметке просмотра
        "on_watched_mark_error": True,  # всплывашка об ошибке отметки просмотра
    },
    "download_all_thumbnails": True,  # предзагружать все варианты превью (галерея открывается с готовыми картинками)
    "extra_info_autoload": True,  # заполнять колонку «Дополнительно» сразу при получении метаданных
    # Галочки тулбара. auto_download уже существовал как динамический ключ
    # (обрабатывается UI-слоем, но должен быть объявлен в конфиге) —
    # deep-merge давал предсказуемый дефолт и настройка сохранялась.
    "auto_download": False,
    # Как часто перепроверять live-трансляцию, пока ждём окончания эфира
    # (минуты). Новый ключ: deep-merge добавит его в старые конфиги.
    "live_check_interval_minutes": 5,
    "audio_only_mode": False,  # добавлять ссылки как «только аудио» (без видеодорожки)
    # Порядок и видимость столбцов таблицы загрузок.
    # Список словарей: [{"id": "preview", "visible": true}, ...].
    # Порядок элементов определяет визуальный порядок колонок.
    # Новый ключ: deep-merge добавит дефолт в старые конфиги.
    "table_columns": [
            {"id": "preview", "visible": True},
            {"id": "title", "visible": True},
            {"id": "channel", "visible": True},
            {"id": "extra", "visible": True},
            {"id": "extra_short", "visible": False},
            {"id": "quality", "visible": True},
            {"id": "status", "visible": True},
                        {"id": "queue", "visible": True},
                                                {"id": "subtitles", "visible": True},
                                                {"id": "progress", "visible": True},
                                ],
        # Текущая сортировка таблицы/сетки: column — id столбца или "" (дефолтный
        # порядок добавления), order — "asc" / "desc". Новый ключ: deep-merge
        # добавит дефолт в старые конфиги, миграция схемы не нужна.
        "table_sort": {"column": "", "order": "asc"},
    # --- Язык аудиодорожки (автодубляж) ---------------------------------
    # preferred — код предпочитаемого языка (ISO 639-1: ru, en, de, ...).
    # auto_dub — если у видео есть дорожка на предпочитаемом языке
    # (в т.ч. автоперевод с ИИ-озвучкой), скачивать её; иначе — оригинал.
    # Выбор дорожки для конкретного видео перекрывает эти настройки.
    "audio_language": {
            "preferred": "ru",
            "auto_dub": True,
        },
        # --- Субтитры ---------------------------------------------------------
        # auto_download — скачивать субтитры автоматически при загрузке видео.
        # preferred_language — код предпочитаемого языка (ISO 639-1).
        # storage_mode — куда сохранять: 'data' (в папке программы), 'video'
        # (рядом с видео), 'custom' (выбранная пользователем папка).
        # custom_dir — путь для режима 'custom'.
        "subtitles": {
            "auto_download": False,
            "preferred_language": "ru",
            "storage_mode": "data",
            "custom_dir": "",
            # VOT (Яндекс): свои субтитры для видео, у которых их нет в YouTube.
            # enabled — показывать входы в интерфейсе; auto_fallback — сразу
            # ставить задачу, если субтитров нет; use_proxy — ходить к Яндексу
            # через прокси из настроек (по умолчанию напрямую); worker_host —
            # прокси-воркер вместо api.browser.yandex.ru.
            "vot": {
                "enabled": True,
                "auto_fallback": False,
                "use_proxy": False,
                "worker_host": "",
            },
        },
    "debug_logging": False,  # режим отладки: полные логи в папке logs/ (выкл — только критические ошибки)
    # --- Авторизация YouTube (куки из браузера) -------------------------
    # Снапшот сессии Google копируется из браузера пользователя
    # (Настройки → Авторизация) в data/youtube_cookies.txt — он не
    # попадает в конфиг. Здесь только источник снапшота и поведение.
    "youtube_auth": {
        "browser": "chrome",   # браузер, из которого копируются куки
        "auto_mark": False,    # отмечать видео просмотренным после закачки
        # показывать окно встроенного браузера при отметке и проверке сессии
        "show_browser_window": False,
        # сколько последних секунд ролика досматривать и сколько ждать
        # после события ended (пауза для отправки прогресса на сервер)
        "mark_tail_seconds": 25,
        "mark_settle_seconds": 10,
    },
    "connection": {
        "check_interval_seconds": 10,  # интервал фоновой проверки доступности YouTube (сек)
    },
    # Обновления: mode — проверять при запуске (startup) или только вручную
    # (manual). last_check — ts последней проверки (троттлинг автопроверки),
    # last_seen_version — версия, для которой «Список изменений» уже
    # показан (мажорные X.Y). Новый ключ: deep-merge сам доливает его
    # в старые конфиги, миграция схемы не нужна.
    "updates": {
        "mode": "startup",
        "use_proxy": True,
        "auto_install": False,
        "last_check": 0,
        "last_seen_version": "",
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    """Рекурсивное слияние словарей. Значения из override имеют приоритет."""
    result = deepcopy(base)
    for key, value in override.items():
        if isinstance(result.get(key), dict):
            if isinstance(value, dict):
                result[key] = _deep_merge(result[key], value)
        elif not isinstance(result.get(key), list) or isinstance(value, list):
            result[key] = deepcopy(value)
    return result


class Config:
    """Управление настройками приложения с атомарной записью и миграцией."""

    SCHEMA_VERSION = 3

    def __init__(self, config_path=None):
        if config_path is None:
            config_path = app_paths.CONFIG_PATH
        self.config_path = Path(config_path)
        self.data = self._load()

    def _load(self) -> dict:
        """Загрузить настройки из файла, применить миграции и дефолты."""
        if self.config_path.exists():
            try:
                with open(self.config_path, 'r', encoding='utf-8') as f:
                    raw = json.load(f)
                if not isinstance(raw, dict):
                    raise ValueError("Config root must be a JSON object")
                migrated = self.migrate(raw)
                merged = _deep_merge(DEFAULT_CONFIG.copy(), migrated)
                return merged
            except (json.JSONDecodeError, IOError, OSError, ValueError) as e:
                logger.warning(
                    "Не удалось загрузить конфиг %s: %s. Используются значения по умолчанию.",
                    self.config_path, e
                )
        else:
            logger.info("Файл конфига %s не найден. Создаётся новый с дефолтными значениями.", self.config_path)
        return deepcopy(DEFAULT_CONFIG)

    def migrate(self, data: dict) -> dict:
        """Цепочка миграций схемы конфигурации."""
        version = data.get("_schema_version", 1)
        if type(version) is not int or version < 1:
            version = 1
        current = deepcopy(data)

        # Миграция v1 -> v2: режим прокси (нет / системный / свои настройки)
        if version < 2:
            current = self._migrate_v1_to_v2(current)
            version = 2

        # Миграция v2 -> v3: два независимых лимита скорости в байтах/сек.
        # В v2 global_speed_limit хранил ТЕКУЩЕЕ ограничение (его включала
        # улитка), а speed_limit_mode — значение для повторного включения.
        # Теперь глобальный лимит — постоянная настройка (пока улитка
        # выключена), а временный включается кнопкой и ЗАМЕНЯЕТ глобальный.
        # Переносим оба значения.
        if version < 3:
            current = self._migrate_v2_to_v3(current)
            version = 3

        current["_schema_version"] = version
        return current

    def _migrate_v2_to_v3(self, data: dict) -> dict:
        """v2 -> v3: КБ/с (global_speed_limit / speed_limit_mode) -> байты/сек.

        Если кнопка улитки была выключена (global_speed_limit == 0), в v3
        глобальный лимит остаётся выключенным, но значение для улитки берём
        из speed_limit_mode, чтобы пользователь не потерял свою настройку.
        """
        if "global_speed_limit_bps" not in data:
            try:
                old_global = max(0, int(data.get("global_speed_limit") or 0))
            except (TypeError, ValueError, OverflowError):
                old_global = 0
            data["global_speed_limit_bps"] = old_global * 1024
        if "temporary_speed_limit_bps" not in data:
            try:
                old_mode = int(data.get("speed_limit_mode") or 500)
            except (TypeError, ValueError, OverflowError):
                old_mode = 500
            data["temporary_speed_limit_bps"] = (old_mode if old_mode > 0 else 500) * 1024
        return data

    def _migrate_v1_to_v2(self, data: dict) -> dict:
        """v1 -> v2: добавить proxy.mode, выведя его из устаревших полей v1.

        В v1 прокси задавался парой enabled + type: enabled=True и
        type != 'none' означало «свои настройки», всё остальное — «без прокси».
        """
        proxy = data.get("proxy")
        if isinstance(proxy, dict) and "mode" not in proxy:
            if proxy.get("enabled", False) and proxy.get("type", "none") != "none":
                proxy["mode"] = "custom"
            else:
                proxy["mode"] = "none"
        return data

    def _save_atomic(self, data: dict):
        """Атомарная запись: temp file + fsync + os.replace."""
        self.config_path.parent.mkdir(parents=True, exist_ok=True)

        dir_name = str(self.config_path.parent)
        fd = None
        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(
                suffix=".tmp", prefix="config_", dir=dir_name
            )
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                fd = None  # os.fdopen взял владение дескриптором
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, str(self.config_path))
        except Exception:
            # При ошибке удаляем временный файл, если он остался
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

    def save(self):
        """Сохранить текущие настройки в файл (атомарно).

        Устаревшие поля speed_limit_* (КБ/с) поддерживаются в согласованном
        виде с новыми *_bps — при откате версии приложения лимиты не теряются.
        """
        self.data["global_speed_limit"] = int(
            (self.data.get("global_speed_limit_bps", 0) or 0) // 1024)
        self.data["speed_limit_mode"] = int(
            (self.data.get("temporary_speed_limit_bps", 0) or 0) // 1024)
        self._save_atomic(self.data)

    def get_effective_speed_limit_bps(self, temporary_on: bool) -> int:
        """Итоговое ограничение скорости в байтах/сек для yt-dlp.

        Глобальный лимит действует постоянно. Включённый временный лимит
        действует одновременно с ним; ограничивает более низкое значение.
        """
        limits = [int(self.get("global_speed_limit_bps", 0) or 0)]
        if temporary_on:
            limits.append(int(self.get("temporary_speed_limit_bps", 0) or 0))
        configured = [limit for limit in limits if limit > 0]
        return min(configured) if configured else 0

    def get(self, key, default=None):
        """Получить значение настройки по точечному пути (например, 'proxy.enabled')."""
        keys = key.split('.')
        value = self.data
        for k in keys:
            if isinstance(value, dict):
                value = value.get(k, default)
            else:
                return default
        return value

    def set(self, key, value):
        """Установить значение настройки по точечному пути."""
        keys = key.split('.')
        d = self.data
        for k in keys[:-1]:
            if k not in d or not isinstance(d[k], dict):
                d[k] = {}
            d = d[k]
        d[keys[-1]] = value

    def get_download_dir(self):
        """Получить директорию загрузки."""
        return self.get('download_dir', DEFAULT_CONFIG['download_dir'])

    def get_proxy_mode(self):
        """Режим прокси: 'none' (без прокси), 'system' (системный) или 'custom' (свои).

        Для старых конфигов без поля mode (например, временный Config,
        собранный в памяти) режим выводится из устаревших полей v1.
        """
        proxy = self.data.get('proxy', {})
        mode = proxy.get('mode')
        if mode in ('none', 'system', 'custom'):
            return mode
        # Обратная совместимость с v1: enabled + type
        if proxy.get('enabled', False) and proxy.get('type', 'none') != 'none':
            return 'custom'
        return 'none'

    @staticmethod
    def get_system_proxy_url():
        """Найти системный прокси и вернуть его URL или None, если не задан.

        urllib.request.getproxies() на Windows читает реестр
        (ProxyEnable/ProxyServer в HKCU\\Internet Settings), на других
        системах — переменные окружения http_proxy/https_proxy и т.п.
        """
        import urllib.request
        try:
            proxies = urllib.request.getproxies()
        except Exception:
            return None
        if not isinstance(proxies, dict):
            return None
        schemes = ('https', 'http', 'socks5', 'socks', 'all')
        # На Windows даже один NO_PROXY делает результат окружения непустым,
        # и urllib.getproxies() уже не заглядывает в настройки Windows.
        registry = getattr(urllib.request, 'getproxies_registry', None)
        if registry and not any(proxies.get(key) for key in schemes):
            proxies = registry()
        for scheme in schemes:
            url = proxies.get(scheme)
            if url:
                if '://' not in str(url):
                    url = f"{'http' if scheme == 'all' else scheme}://{url}"
                return str(url)
        return None

    def get_proxy_url(self):
        """Получить URL прокси для yt-dlp с учётом режима.

        Возвращает None, если прокси не используется (режим 'none'),
        системный прокси не найден (режим 'system') или не заполнены
        адрес/порт (режим 'custom').
        """
        mode = self.get_proxy_mode()

        if mode == 'none':
            return None

        if mode == 'system':
            return self.get_system_proxy_url()

        # mode == 'custom': собрать URL из полей конфига
        proxy = self.data.get('proxy', {})
        proxy_type = proxy.get('type', 'none')

        address = str(proxy.get('address') or '').strip()
        if not address or any(c.isspace() or c in '/?#@' for c in address):
            return None
        try:
            port = int(proxy.get('port') or 0)
        except (TypeError, ValueError, OverflowError):
            return None
        if not 1 <= port <= 65535:
            return None
        if ':' in address and not address.startswith('['):
            address = f'[{address}]'
        try:
            urlsplit(f'http://{address}:{port}').port
        except ValueError:
            return None

        # Лечение старых конфигов: раньше при сохранении из режима
        # «нет»/«системный» type затирался в 'none', хотя адрес/порт
        # оставались. Диалог настроек такой тип показывает как https —
        # здесь делаем так же, чтобы ручные данные не пропадали зря.
        if proxy_type in (None, '', 'none'):
            proxy_type = 'https'

        if proxy.get('auth', False):
            username = proxy.get('username', '')
            password = proxy.get('password', '')
            if username and password:
                user = quote(str(username), safe="")
                secret = quote(str(password), safe="")
                return f"{proxy_type}://{user}:{secret}@{address}:{port}"

        return f"{proxy_type}://{address}:{port}"

    def get_proxy_args(self):
        """Получить URL прокси для yt-dlp (все режимы). Совместимое имя."""
        return self.get_proxy_url() or ""

    def request(self, method: str, url: str, *, use_proxy=True, **kwargs):
        import requests
        with requests.Session() as session:
            session.trust_env = False
            proxy = self.get_proxy_url() if use_proxy else None
            if proxy:
                session.proxies.update(http=proxy, https=proxy)
            return session.request(method, url, **kwargs)

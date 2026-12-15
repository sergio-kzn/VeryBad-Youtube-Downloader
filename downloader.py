"""Движок загрузки видео с поддержкой докачки прерванных файлов."""
from i18n import tr
import logging
import os
import re
import shutil
import subprocess
import struct
import tempfile
import threading
import time
import traceback
import unicodedata
from uuid import uuid4
from datetime import datetime
from pathlib import Path
import sys
from typing import Callable, Dict, List, Optional

import yt_dlp

from download_state import DownloadStateStore
from download_statuses import is_metadata_missing
from site_limit import site_limiter
import app_paths
import app_logger
import media_repair
from config import FILENAME_TEMPLATE_VARIABLES
from vot_client import VotClient, VotError, write_srt_atomic

# yt-dlp не понимает числа, записанные словами, в parse_count: для «272
# thousand subscribers» (accessibility-лейбл из dialog'а соавторов, по нему
# берётся channel_follower_count, когда у видео нет subscriberCountText)
# он возвращает 272 вместо 272000. Таблица единиц знает только K/M/B.
# То же с русским «тыс./млн», если YouTube отдаёт метаданные по геолокации.
# Оборачиваем parse_count: слова-единицы считаем сами, остальное — оригинал.
_ORIG_PARSE_COUNT = yt_dlp.utils.parse_count

_RU_COUNT_RE = re.compile(
    r'(\d+(?:[.,]\d+)?)\s*'
    r'(billion\w*|thousand\w*|million\w*|млрд|миллиард\w*|млн|миллион\w*|тысяч\w*|тыс)',
    re.IGNORECASE,
)

_COUNT_UNIT_MULT = (
    ('billion', 10 ** 9), ('млрд', 10 ** 9), ('миллиард', 10 ** 9),
    ('million', 10 ** 6), ('млн', 10 ** 6), ('миллион', 10 ** 6),
    ('thousand', 1000), ('тысяч', 1000), ('тыс', 1000),
)


# Отображаемые названия языков (код ISO → по-русски). Общий словарь
# для аудиодорожек и субтитров: код без перевода показывается как есть.
AUDIO_LANGUAGE_NAMES = {
    "ru": "Русский", "en": "Английский", "uk": "Украинский",
    "de": "Немецкий", "fr": "Французский", "es": "Испанский",
    "it": "Итальянский", "pt": "Португальский", "pl": "Польский",
    "nl": "Нидерландский", "tr": "Турецкий", "ar": "Арабский",
    "aa": "Афар", "ab": "Абхазский", "af": "Африкаанс",
    "ak": "Акан", "am": "Амхарский", "as": "Ассамский",
    "ay": "Аймара", "az": "Азербайджанский", "ba": "Башкирский",
    "be": "Белорусский", "bg": "Болгарский", "bho": "Бходжпури",
    "bn": "Бенгальский", "bo": "Тибетский", "br": "Бретонский",
    "bs": "Боснийский", "ca": "Каталанский", "ceb": "Себуанский",
    "co": "Корсиканский", "crs": "Сейшельский креольский", "cs": "Чешский",
    "cy": "Валлийский", "da": "Датский", "dv": "Мальдивский",
    "dz": "Дзонг-кэ", "ee": "Эве", "el": "Греческий",
    "eo": "Эсперанто", "et": "Эстонский", "eu": "Баскский",
    "fa": "Персидский", "fi": "Финский", "fil": "Филиппинский",
    "fj": "Фиджийский", "fo": "Фарерский", "fy": "Западнофризский",
    "ga": "Ирландский", "gaa": "Га", "gd": "Шотландский (гэльский)",
    "gl": "Галисийский", "gn": "Гуарани", "gu": "Гуджарати",
    "gv": "Мэнский", "ha": "Хауса", "haw": "Гавайский",
    "he": "Иврит", "hi": "Хинди", "hmn": "Хмонг",
    "hr": "Хорватский", "ht": "Гаитянский креольский", "hu": "Венгерский",
    "hy": "Армянский", "id": "Индонезийский", "ig": "Игбо",
    "is": "Исландский", "iu": "Инуктитут", "iw": "Иврит",
    "ja": "Японский", "jv": "Яванский", "ka": "Грузинский",
    "kha": "Кхаси", "kk": "Казахский", "kl": "Гренландский",
    "km": "Кхмерский", "kn": "Каннада", "ko": "Корейский",
    "kri": "Крио", "ku": "Курдский", "ky": "Киргизский",
    "la": "Латинский", "lb": "Люксембургский", "lg": "Луганда",
    "ln": "Лингала", "lo": "Лаосский", "lt": "Литовский",
    "lua": "Луба-лулуа", "luo": "Луо", "lv": "Латышский",
    "mfe": "Маврикийский креольский", "mg": "Малагасийский", "mi": "Маори",
    "mk": "Македонский", "ml": "Малаялам", "mn": "Монгольский",
    "mr": "Маратхи", "ms": "Малайский", "mt": "Мальтийский",
    "my": "Бирманский", "ne": "Непальский", "new": "Неварский",
    "no": "Норвежский", "nso": "Северный сото", "ny": "Ньянджа",
    "oc": "Окситанский", "om": "Оромо", "or": "Ория",
    "os": "Осетинский", "pa": "Панджабский", "pam": "Пампанго",
    "ps": "Пушту", "qu": "Кечуа", "rn": "Рунди",
    "ro": "Румынский", "rw": "Киньяруанда", "sa": "Санскрит",
    "sd": "Синдхи", "sg": "Санго", "si": "Сингальский",
    "sk": "Словацкий", "sl": "Словенский", "sm": "Самоанский",
    "sn": "Шона", "so": "Сомалийский", "sq": "Албанский",
    "sr": "Сербский", "ss": "Свати", "st": "Сесото",
    "su": "Сунданский", "sv": "Шведский", "sw": "Суахили",
    "ta": "Тамильский", "te": "Телугу", "tg": "Таджикский",
    "th": "Тайский", "ti": "Тигринья", "tk": "Туркменский",
    "tn": "Тсвана", "to": "Тонганский", "ts": "Тсонга",
    "tt": "Татарский", "tum": "Тумбука", "ug": "Уйгурский",
    "ur": "Урду", "uz": "Узбекский", "ve": "Венда",
    "vi": "Вьетнамский", "war": "Варай", "wo": "Волоф",
    "xh": "Коса", "yi": "Идиш", "yo": "Йоруба",
    "zh": "Китайский", "zh-hans": "Китайский (упрощённый)",
    "zh-hant": "Китайский (традиционный)", "zu": "Зулу",
}


def audio_language_display(code: str) -> str:
    """Человекочитаемое название языка по коду ('ru' → 'Русский').

    Сначала точный код (zh-Hans, zh-Hant), затем базовый: региональные
    варианты ('en-US', 'pt-BR') сводятся к нему. Незнакомый код
    возвращается как есть — лучше честный код, чем «???».
    """
    if not code:
        return ""
    key = str(code).strip().lower().replace("_", "-")
    if key in AUDIO_LANGUAGE_NAMES:
        return tr(AUDIO_LANGUAGE_NAMES[key])
    base = key.split("-")[0]
    return tr(AUDIO_LANGUAGE_NAMES.get(base, code))


def _subtitle_group_key(code: str) -> str:
    """Ключ группы: варианты одного языка (ru/ru-orig, pt/pt-PT) — один пункт."""
    parts = str(code).strip().lower().split("-")
    base = parts[0]
    if base == "zh" and len(parts) > 1 and parts[1] in ("hans", "hant"):
        return f"{base}-{parts[1]}"
    return base


def subtitle_language_options(available: List[Dict]) -> List[Dict]:
    """Языки субтитров для выбора: без дублей кодов, с человекочитаемыми именами.

    Представитель группы: ручные субтитры важнее авто, код без «-orig»
    важнее варианта «-orig», более короткий код важнее регионального.
    """
    best: Dict[str, tuple] = {}
    for sub in available or []:
        code = str(sub.get("code") or "")
        if not code:
            continue
        key = _subtitle_group_key(code)
        rank = (bool(sub.get("auto")), code.lower().endswith("-orig"),
                len(code), code.lower())
        if key not in best or rank < best[key][0]:
            best[key] = (rank, {"code": code,
                                "name": audio_language_display(code),
                                "auto": bool(sub.get("auto"))})
    options = [item for _, item in best.values()]
    options.sort(key=lambda o: (o["auto"], o["name"].casefold()))
    return options


def resolve_subtitle_language(available: List[Dict], preferred: str) -> str:
    """Код из available для предпочитаемого языка ('' — языка нет)."""
    want = str(preferred or "").strip().lower().replace("_", "-")
    if not want:
        return ""
    options = subtitle_language_options(available)
    for opt in options:
        if opt["code"].lower() == want:
            return opt["code"]
    base = want.split("-")[0]
    for opt in options:
        if opt["code"].split("-")[0].lower() == base:
            return opt["code"]
    return ""


def _parse_count_with_ru_units(s):
    if isinstance(s, str):
        m = _RU_COUNT_RE.search(s)
        if m:
            num = float(m.group(1).replace(' ', '').replace(',', '.'))
            unit = m.group(2).lower()
            mult = 1
            for prefix, candidate in _COUNT_UNIT_MULT:
                if unit.startswith(prefix):
                    mult = candidate
                    break
            return int(num * mult)
    return _ORIG_PARSE_COUNT(s)


yt_dlp.utils.parse_count = _parse_count_with_ru_units
try:
    yt_dlp.utils._utils.parse_count = _parse_count_with_ru_units
except AttributeError:
    pass
# Модули, уже импортировавшие parse_count по значению (from ... import).
# vars(), а не getattr: у yt-dlp есть ленивые compat-прокси-модули, у которых
# getattr триггирует импорт и падает.
for _mod in list(sys.modules.values()):
    _vars = getattr(_mod, '__dict__', None)
    if _vars and _vars.get('parse_count') is _ORIG_PARSE_COUNT:
        _mod.parse_count = _parse_count_with_ru_units

logger = logging.getLogger(__name__)


def _windows_date_format_to_strftime(date_format: str) -> str:
    """Convert Windows short-date tokens without substituting twice."""
    token_map = {
        "dddd": "%A", "ddd": "%a", "MMMM": "%B", "MMM": "%b",
        "yyyy": "%Y", "yy": "%y", "MM": "%m", "dd": "%d",
        "M": "%#m", "d": "%#d",
    }
    pattern = "|".join(re.escape(token) for token in token_map)
    return re.sub(pattern, lambda match: token_map[match.group(0)], date_format)


def _get_system_date_format() -> str:
    """Get the OS short-date format in a strftime-compatible form."""
    if sys.platform == "win32":
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(80)
            ctypes.windll.kernel32.GetLocaleInfoW(0, 0x1F, buf, len(buf))
            if buf.value.strip():
                return _windows_date_format_to_strftime(buf.value.strip())
        except Exception:
            pass
    else:
        try:
            import locale
            return locale.nl_langinfo(locale.D_FMT)
        except (AttributeError, ValueError):
            pass
    return "%x"


def _fmt_bytes(n: float) -> str:
    """Размер в человекочитаемом виде (КБ/МБ/ГБ, 1024-базис)."""
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024:
            return f"{n:.0f} Б" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} ТБ"

# Известные видео-расширения, включая двойные (yt-dlp при мердже может
# сохранить файл как .mp4.webm, если контейнер не совпал с расширением).
KNOWN_VIDEO_EXTS = (".mp4.webm", ".mp4", ".webm", ".mkv")


# Ошибки, которые автоповтор не вылечит: доступ к видео/сессия.
# Повтор 999 раз только имитирует загрузку (прогресс 0) и замусоривает лог —
# пользователю нужно сразу увидеть причину и обновить сессию/доступ.
_FATAL_DOWNLOAD_MARKERS = (
    "private video",
    "sign in to confirm you",
    "video unavailable",
    "this video is not available",
    "members-only",
    "no longer valid",
    # «Requested format is not available» воспроизводится при каждом повторе
    # на одних метаданных (YouTube не отдал видео-форматы, например
    # SABR-эксперимент). Помогает «Обновить информацию» или обновление
    # yt-dlp, но не автоповтор.
    "requested format is not available",
    # Возрастное ограничение: лечится подтверждением возраста в аккаунте
    # Google, а не повторами.
    "age-restricted",
)


# Ошибки протухшей сессии — отличаем от приватного/удалённого видео:
# только здесь уместна подсказка «войдите заново».
_SESSION_EXPIRED_MARKERS = (
    "no longer valid",
)


_QUEUE_PAUSE_MESSAGES = {
    "youtube_sign_in": "Очередь на паузе. YouTube требует входа в аккаунт.",
    "youtube_rate_limit": "Очередь на паузе. YouTube ограничил частоту запросов (HTTP 429).",
}


def _youtube_queue_pause_reason(message: str) -> str:
    low = (message or "").lower()
    if re.search(r"sign in to confirm you(?:['’]re| are) not a bot", low):
        return "youtube_sign_in"
    if re.search(r"\bhttp(?: error)? 429\b", low) or "too many requests" in low:
        return "youtube_rate_limit"
    return ""


def _is_session_expired_error(message: str) -> bool:
    low = (message or "").lower()
    return (_youtube_queue_pause_reason(message) == "youtube_sign_in"
            or any(marker in low for marker in _SESSION_EXPIRED_MARKERS))


# Возрастное ограничение — отдельная фатальная причина: аккаунт должен
# пройти age-verification, автоповтор и сессия тут не помогут.
_AGE_RESTRICTED_MARKERS = (
    "age-restricted",
    "confirm your age",
)


def _is_age_restricted_error(message: str) -> bool:
    low = (message or "").lower()
    return any(marker in low for marker in _AGE_RESTRICTED_MARKERS)


def _is_fatal_download_error(message: str) -> bool:
    """Самовоспроизводимая ошибка доступа — ретраить бессмысленно."""
    low = (message or "").lower()
    return any(marker in low for marker in _FATAL_DOWNLOAD_MARKERS)


# Сессия YouTube для yt-dlp: копия снапшота кук на каждую задачу.
# Сам снапшот (data/youtube_cookies.txt) yt-dlp перезаписывает при
# выходе (save_cookies), а параллельные задачи конфликтовали бы за один
# файл — поэтому работаем с временной копией и удаляем её после загрузки.
def _make_cookie_copy() -> Optional[Path]:
    """Временная копия снапшота кук YouTube или None, если сессии нет."""
    import youtube_auth2 as youtube_auth
    src = youtube_auth.COOKIES_PATH
    if not youtube_auth.cookies_present():
        return None
    name = None
    try:
        fd, name = tempfile.mkstemp(prefix="ytdl_cookies_", suffix=".txt",
                                     dir=app_paths.DATA_DIR)
        with os.fdopen(fd, "wb") as out, open(src, "rb") as inp:
            out.write(inp.read())
        return Path(name)
    except OSError:
        _drop_cookie_copy(name)
        return None


def _drop_cookie_copy(path) -> None:
    """Удалить временную копию кук (тихо, ошибка не важна)."""
    if path is None:
        return
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        logger.warning("Не удалось удалить временную копию сессии", exc_info=True)

class _YdlLogger:
    """Перенаправление вывода yt-dlp в app.log.

    Без него причины обрывов невосстановимы: yt-dlp пишет
    «Resuming download at byte N», выбранное формат-ID, реальные HTTP-ошибки
    и тексты ретраев только в stdout/stderr, а GUI-приложение их теряет.
    """

    @staticmethod
    def debug(msg: str) -> None:
        # DEBUG yt-dlp шумный (построчный прогресс) — но не бесполезный:
        # там видны повторы соединений и выбор формата. Оставляем в app.log
        # (уровень DEBUG и так пишется).
        logger.debug("ytdlp: %s", msg)

    @staticmethod
    def warning(msg: str) -> None:
        logger.warning("ytdlp: %s", msg)

    @staticmethod
    def error(msg: str) -> None:
        logger.error("ytdlp: %s", msg)


def strip_video_ext(name: str) -> str:
    """Убрать только известное видео-расширение, не трогая точки в названии."""
    for kext in KNOWN_VIDEO_EXTS:
        if name.lower().endswith(kext):
            return name[:-len(kext)]
    return name


def clean_emojis(text: str) -> str:
    """Удалить эмодзи (включая дополнительные плоскости Unicode и
    вариационные селекторы U+FE0F) и опасные для файловой системы символы."""
    def is_emoji(char):
        cp = ord(char)
        return (
            # Смайлики и символы (основные блоки эмодзи)
            (0x1F000 <= cp <= 0x1FAFF) or   # Mahjong .. Symbols Extended-A
            (0x1FB00 <= cp <= 0x1FFFB) or   # Blocks, Halfwidth/Fullwidth
            (0x2600 <= cp <= 0x27BF) or     # Misc Symbols + Dingbats
            (0x2B00 <= cp <= 0x2BFF) or     # Misc Symbols and Arrows
            (0xFE00 <= cp <= 0xFE0F) or     # Variation Selectors ()
            (0x200D == cp) or               # Zero-Width Joiner
            (0x20D0 <= cp <= 0x20FF)        # Combining marks
        )

    cleaned = ''.join(c for c in text if not is_emoji(c))
    cleaned = re.sub(r'[\\/:*?"<>|]', '_', cleaned)
    # Удалить оставшиеся управляющие символы
    cleaned = re.sub(r'[\x00-\x1F\x7F]', '', cleaned)
    return cleaned.strip()


class NotAVideoUrlError(ValueError):
    """Ссылка не является видео YouTube (не YouTube вовсе или не видео).

    str(exc) — сообщение, готовое для показа пользователю. Поднимается
    из validate_video_url() и DownloadEngine.add_url(), чтобы путь
    добавления ссылки не «молча» игнорировал неподходящий URL.
    """


# ID видео YouTube: ровно 11 символов [A-Za-z0-9_-]
_VIDEO_ID_RE = re.compile(r'^[A-Za-z0-9_-]{11}$')

# Сегменты пути youtube.com, ведущие к видео: /shorts/<id>, /live/<id>,
# /embed/<id>, /v/<id> (плюс /watch?v=<id> и youtu.be/<id> отдельно)
_VIDEO_PATH_SEGMENTS = ("shorts", "live", "embed", "v")


def _youtube_url_host(url: str):
    """Нормализованный хост URL, если домен принадлежит YouTube, иначе None.

    Точное сравнение хоста (youtube.com, youtu.be, m./music.youtube.com,
    youtube-nocookie.com), а не подстрока: «notyoutube.com» и
    «youtube.com.evil.com» не проходят.
    """
    from urllib.parse import urlparse
    try:
        parsed = urlparse(url)
        # Схемы нет (пользователь вставил «youtu.be/abc») — парсим как //host/path
        if not parsed.netloc and "://" not in url:
            parsed = urlparse("//" + url.strip())
        host = parsed.netloc.lower()
    except Exception:
        return None
    if not host:
        return None
    if "@" in host:                      # user:pass@host
        host = host.rsplit("@", 1)[-1]
    if ":" in host:                      # порт
        host = host.rsplit(":", 1)[0]
    if host.startswith("www."):
        host = host[4:]
    if host in ("youtube.com", "youtu.be", "youtube-nocookie.com"):
        return host
    if host.endswith(".youtube.com") or host.endswith(".youtube-nocookie.com"):
        return host
    return None


def _youtube_video_id(url: str) -> tuple:
    """Классифицировать ссылку: (домен YouTube?, ID видео или None).

    Локальная проверка, без сети. ID извлекается только из форм,
    указывающих на видео: /watch?v=, /shorts|live|embed|v/<id>,
    youtu.be/<id>. Каналы, плейлисты, главная и пр. -> (True, None).
    """
    if _youtube_url_host(url) is None:
        return False, None
    from urllib.parse import urlparse, parse_qs
    try:
        parsed = urlparse(url)
        if not parsed.netloc and "://" not in url:
            parsed = urlparse("//" + url.strip())
        segments = [s for s in parsed.path.split("/") if s]

        def _vid(value):
            value = (value or "").strip()
            return value if _VIDEO_ID_RE.match(value) else None

        host = _youtube_url_host(url)
        if host == "youtu.be":
            return True, _vid(segments[0] if segments else "")
        if segments and segments[0] == "watch":
            return True, _vid(parse_qs(parsed.query).get("v", [""])[0])
        if len(segments) >= 2 and segments[0] in _VIDEO_PATH_SEGMENTS:
            return True, _vid(segments[1])
    except Exception:
        pass
    # YouTube, но не ссылка на видео (канал, плейлист, главная и т.п.)
    return True, None


# Примеры ссылок для подсказок об ошибках. В коде, а не в переводах,
# чтобы перевод не мог испортить URL или разойтись между языками.
YT_LINK_EXAMPLES = ("https://www.youtube.com/watch?v=…", "https://youtu.be/…")


def validate_video_url(url: str) -> str:
    """Проверить, что ссылка ведёт на видео YouTube. Вернуть video_id.

    Бросает NotAVideoUrlError с сообщением для пользователя, если ссылка
    не на YouTube или на YouTube, но не на видео. Единая точка проверки
    для всех способов вставки ссылки (буфер, диалог, движок).
    """
    is_youtube, video_id = _youtube_video_id(url)
    if not is_youtube:
        raise NotAVideoUrlError(
            tr("Это не ссылка на YouTube.\n\n"
            "Скопируйте ссылку на видео вида {} или {}").format(*YT_LINK_EXAMPLES)
        )
    if not video_id:
        raise NotAVideoUrlError(
            tr("Ссылка ведёт на YouTube, но не на видео "
            "(канал, плейлист или другая страница).\n\n"
            "Нужна ссылка на видео вида {} или {}").format(*YT_LINK_EXAMPLES)
        )
    return video_id


# Ограничения журнала загрузки задачи: попытки и ошибки для истории.
DOWNLOAD_LOG_LIMIT = 50          # записей на задачу
DOWNLOAD_LOG_TEXT_LIMIT = 500    # символов на текст ошибки


class DownloadTask:
    """Представляет задачу загрузки видео."""
    
    def __init__(self, video_id: str, url: str, title: str, author: str,
                 duration: int, thumbnail: str, qualities: List[Dict],
                 status: str = "pending", channel_url: str = "",
                 subscriber_count: int = 0, channel_avatar_url: str = ""):
        self.video_id = video_id
        self.url = url
        self.title = title
        self.author = author
        self.duration = duration
        self.thumbnail = thumbnail
        self.qualities = qualities  # [{quality, url, ext, size}]
        self.selected_quality = ""   # качество, выбранное пользователем или по умолчанию
        # --- Аудиодорожки (языки, включая автодубляж) ----------------------
        # audio_tracks — список дорожек из метаданных:
        #   [{"code": "ru", "name": "Русский", "original": False,
        #     "auto_dub": True}, ...]
        # selected_audio_language — явный выбор пользователя ("" = автоматом).
        # audio_auto_lang — язык, который выберут настройки (снимок на момент
        # получения метаданных): показывается в UI до старта загрузки.
        self.audio_tracks = []
        # Размеры всех аудиоформатов (video+audio → только звук): нужны для
        # оценки размера в пункте «Только аудио», когда дорожки без языковых
        # меток либо размер конкретной дорожки неизвестен.
        self.audio_sizes = []
        self.selected_audio_language = ""
        self.audio_auto_lang = ""
        # --- Субтитры ----------------------------------------------------------
        self.available_subtitles = []
        self.downloaded_subtitles = {}
        self.subtitles_only = False
        self.subtitles_target_lang = ""
        # Субтитры VOT (Яндекс) для видео без субтитров YouTube: вид задачи.
        self.vot_subtitles = False
        # Язык, выбранный пользователем в ячейке («» — язык из настроек).
        self.selected_subtitle_language = ""
        # Файлы субтитров текущей загрузки (lang → путь). Служебное поле
        # выполнения: в состояние не пишется, после старта собирается заново.
        self.subtitle_files = {}
        self.status = status  # fetching, pending, downloading, paused, completed, error
        # Live-стрим: статус из yt-dlp ('is_live', 'was_live', 'not_live')
        # и время следующей проверки. Оба поля переживают перезапуск.
        self.live_status = ""
        self.is_live = False
        self.live_check_at = 0.0
        self.progress = 0.0
        self.speed = 0.0
        self.downloaded_bytes = 0
        self.total_bytes = 0
        self.eta_seconds = 0
        self.error_message = ""
        self.file_path = ""
        self.download_base = ""
        self.download_directory = ""
        self.filename_date = datetime.now().strftime(_get_system_date_format())
        self.filename_metadata = {}
        self.media_stage = ""
        self.repair_identity = None
        self.repair_video_only = False
        self.repair_audio_only = False
        self.repair_source_id = ""
        self.repair_source_path = ""
        # Вторая задача на то же видео («Добавить ещё раз»): id исходной
        # задачи. Копии не пишутся в архив yt-dlp.
        self.copy_of = ""
        # Файл завершённой задачи отсутствует на диске (удалён вручную).
        # Ставится при восстановлении состояния (restore_state), если видео
        # в архиве yt-dlp, но самого файла больше нет.
        self.file_missing = False
        # Сегментные части задачи (видео / аудио потоки):
        # current - номер текущего сегмента (0 - ещё не начался или часть),
        # count - общее количество сегментов (0 = не определено, 1 = один файл).
        self.segment_current = 0
        self.segment_count = 0
        self.segment_progress = 0.0  # прогресс ТЕКУЩЕГО сегмента, 0..100
        self.segment_downloaded = 0
        self.segment_total = 0
        # Объединение (merge) видео и аудио
        self.is_merging = False
        self.merge_progress = 0.0  # 0..100
        self.merge_eta_seconds = 0
        self.retry_attempt = 0  # текущий номер автоповтора (0 = первая попытка)
        self._stalled_403 = 0  # серия без продвижения, отдельно от лимита повторов
        # Фазы автоповтора (status == "retrying"):
        #   "waiting"     — пауза между попытками, UI показывает обратный отсчёт
        #   "downloading" — идёт новая попытка докачки
        self.retry_phase = ""
        # Момент времени (time.time()), когда завершится ожидание перед следующей
        # попыткой. UI использует его для отображения обратного отсчёта.
        self.retry_waiting_until = 0.0
        # Последняя фатальная ошибка до текущего автоповтора. error_message
        # перезаписывается отсчётом «Ждём Nс», поэтому оригинальный текст
        # ошибки хранится здесь, чтобы UI мог показать причину сбоя.
        self.last_error = ""
        # yt-dlp сообщил, что сессия YouTube протухла/недействительна —
        # подсказка в UI ведёт во встроенный браузер для повторного входа.
        self.session_expired = False
        # Видео доступно только после age-verification в аккаунте Google —
        # отдельная фатальная причина с собственной подсказкой в UI.
        self.age_restricted = False
        # Отметка «просмотрено на YouTube» (через скрытый браузер).
        self.watched_on_youtube = False
        # Аккаунт (e-mail из шапки YouTube), от которого прошёл просмотр.
        self.watched_account = ""
        # Идёт отметка (transient, не сохраняется) и остаток секунд
        # воспроизведения для статусной строки (-1 = неизвестно).
        self.marking_youtube = False
        self.marking_left = -1
        # Последняя ошибка отметки (transient): показывается в статусе
        # задачи, чтобы сбой не выглядел молчаливым «сработало».
        self.mark_error = ""
        # Отметка отменена пользователем (transient): не ошибка.
        self.mark_cancelled = False
        # Видео стоит в очереди «отметить просмотренным и удалить файл».
        # Transient: после перезапуска очередь не восстанавливается.
        self.deletion_queued = False
        # --- Статистика загрузки (таймер + попытки) --------------------------
        # attempt_count — все попытки с первой до успешной (автоповторы и
        # повторы после ошибки считаются, продолжение после паузы — нет).
        # Сбрасывается при отмене (стоп) и «Заново».
        self.attempt_count = 0
        # Чистое время загрузки, сек: накапливается в run(), паузы
        # пользователя и ожидание в статусах вне загрузки не считаются.
        self.download_elapsed = 0.0
        # Журнал загрузки: попытки, ошибки и автоповторы этой задачи.
        self.download_log = []
        self._timer_since = 0.0      # контрольная точка активного отрезка
        self._attempt_open = False   # попытка ещё не закончена (пауза = продолжение)
        # Runtime-флаги (в состояние не сохраняются):
        # stop_reset — «Стоп»: поток при выходе сбросит прогресс и
        # вернёт задачу в «Ожидание» вместо «Отменено»;
        # preempt_to_queue — вытеснение по «Загрузить немедленно»: выход
        # из паузы означает возврат в очередь, а не остановку в «Паузе».
        self.stop_reset = False
        self.preempt_to_queue = False
        # Позиция в очереди запуска: активные 1..k, затем ожидающие.
        # 0 — задача вне очереди. Считается под замком в
        # _assign_queue_positions_locked и показывается в UI.
        self.queue_position = 0
        # Задача ПОСТАВЛЕНА В ОЧЕРЕДЬ к скачиванию. False = задача ждёт
        # решения пользователя (добавлена при выключенной автозагрузке):
        # воркер её НЕ подхватывает, UI показывает «Не начато» вместо
        # ложного «В очереди». True ставится при автозагрузке, кнопке
        # «Скачать» (force_start), повторе и восстановлении активных задач.
        self.queued = False
        # Продолжение (докачка после паузы/сбоя/перезапуска), а не новый
        # старт: при таком запуске уведомление «Загрузка началась» не шлётся.
        self.suppress_started_notify = False
        # Задача «скачать только аудиодорожку отдельным файлом» (не
        # перекачивая видео). Ключом в engine.tasks служит
        # '<video_id>::audio::<код языка>', video_id исходного видео
        # хранится в audio_source_id — для проверки «видео уже скачано».
        self.audio_only = False
        self.audio_only_lang = ""
        self.audio_source_id = ""
        # Признак «ссылка добавлена в режиме "только аудио"» (галочка тулбара).
        # Отличает такие задачи от «дорожка отдельным файлом»: после
        # «Заново» режим сохраняется, «Заново» для них начинается сразу
        # с выбора языка дорожки.
        self.audio_added_as = False
        self.channel_url = channel_url
        self.subscriber_count = subscriber_count
        self.channel_avatar_url = channel_avatar_url
        # Варианты превью: [{"name": "...", "url": "...", "width": N, "height": N, "source": "default|auto"}]
        # Заполняется в _fetch_info_thread, если включено скачивание всех вариантов.
        self.thumbnail_variants = []
        # Индекс активного варианта (для галереи / основного превью). -1 = авто.
        self.selected_thumbnail_variant = -1
        # --- Доп. информация о видео (колонка «Дополнительно») --------------
        # Заполняется при включённой автозагрузке (настройка extra_info_autoload)
        # прямо из того же ответа extract_info, либо отдельным запросом —
        # refresh_extra_info (кнопка в ячейке / пункт контекстного меню).
        self.view_count = 0        # просмотры
        self.like_count = 0        # лайки
        self.comment_count = 0     # количество комментариев
        self.upload_date = ""      # дата публикации, YYYYMMDD (запасной вариант)
        self.upload_timestamp = 0  # unix-время публикации (дата + время)
        self.description = ""      # описание видео
        self.extra_info_loaded = False  # доп. информация получена
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._pause_event.set()  # не заблокировано
    
    def is_paused(self) -> bool:
        return self._pause_event.is_set() is False
    
    def reset_retry_backoff(self):
        """Сбросить ожидание и его причину, сохранив журнал и число попыток."""
        self._stalled_403 = 0
        self.retry_waiting_until = 0.0
        self.retry_phase = ""
        self.last_error = ""
        if self.status == "retrying":
            self.error_message = ""

    def pause(self):
        self._pause_event.clear()
        self.reset_retry_backoff()
        self.status = "paused"
    
    def resume(self):
        self.reset_retry_backoff()
        self._pause_event.set()
        if self.status == "paused":
            self.status = "downloading"
    
    def stop(self):
        self._stop_event.set()
        self.reset_retry_backoff()
    
    def cancel(self):
        self.stop()
        self.status = "cancelled"

    # --- Статистика загрузки ------------------------------------------------
    def timer_start(self):
        """Запустить счётчик времени загрузки (идёт до конца run())."""
        if self._timer_since == 0.0:
            self._timer_since = time.time()

    def timer_stop(self):
        """Остановить счётчик и накопить текущий отрезок (идемпотентно)."""
        if self._timer_since > 0.0:
            self.download_elapsed += time.time() - self._timer_since
            self._timer_since = 0.0

    def timer_elapsed(self) -> float:
        """Чистое время загрузки: накопленное + текущий активный отрезок."""
        active = (time.time() - self._timer_since) if self._timer_since > 0.0 else 0.0
        return self.download_elapsed + active

    def stats_reset(self):
        """Сброс статистики при отмене: таймер и попытки в ноль."""
        self.download_elapsed = 0.0
        self._timer_since = 0.0
        self.attempt_count = 0
        self._attempt_open = False

    def add_log_entry(self, kind: str, **data):
        """Добавить событие загрузки в журнал задачи (worker-поток)."""
        clean = {}
        for key, value in data.items():
            if isinstance(value, str) and len(value) > DOWNLOAD_LOG_TEXT_LIMIT:
                value = value[:DOWNLOAD_LOG_TEXT_LIMIT].rstrip() + "…"
            clean[key] = value
        self.download_log.append({"ts": time.time(), "kind": kind, "data": clean})
        if len(self.download_log) > DOWNLOAD_LOG_LIMIT:
            del self.download_log[:len(self.download_log) - DOWNLOAD_LOG_LIMIT]

    def reset_download_progress(self):
        """Сбросить прогресс и счётчики загрузки, статистику в ноль.

        Информация о видео (название, автор, качества) не трогается.
        Используется «Стоп» и «Заново».
        """
        self.progress = 0.0
        self.speed = 0.0
        self.downloaded_bytes = 0
        self.total_bytes = 0
        self.segment_current = 0
        self.segment_progress = 0.0
        self.segment_downloaded = 0
        self.segment_total = 0
        self.is_merging = False
        self.merge_progress = 0.0
        self.retry_attempt = 0
        self.reset_retry_backoff()
        self.stats_reset()


class SharedSpeedController:
    """Общий ограничитель скорости И измеритель для всех загрузок сразу.

    yt-dlp применяет ``ratelimit`` к каждому экземпляру YoutubeDL отдельно
    (``self.params`` у каждого свой, см. downloader/common.py:slow_down),
    поэтому N параллельных задач с лимитом L давали суммарно N*L. Здесь
    один контроллер на движок: каждый принятый chunk резервирует свой слот
    в общей полосе (``_next_free_time``), а поток спит ровно до своего
    слота. Суммарная скорость ≤ лимиту по построению, независимо от числа
    задач и сегментов (видео/аудио) — нагрузка распределяется сама.

    Замер скорости идёт по тем же ФАКТИЧЕСКИ принятым байтам за скользящее
    окно 1 секунда. Статус-бар показывает реальную цифру, а не сумму
    оценок yt-dlp по отдельным сегментам.
    """
    WINDOW = 1.0

    def __init__(self, limit_provider: Callable[[], int], *,
                 monotonic: Optional[Callable[[], float]] = None,
                 sleep: Optional[Callable[[float], None]] = None):
        self._limit_provider = limit_provider
        # Часы/сон injected — в тестах подменяем виртуальное время, не трогая
        # глобальный модуль time (иначе ломаются Barrier/другие потоки).
        self._monotonic = monotonic or time.monotonic
        self._sleep = sleep or time.sleep
        self._lock = threading.Lock()
        self._next_free_time = 0.0
        self._last_sample_time = self._monotonic()
        self._speed_bytes = 0
        self._last_speed_bps = 0.0

    def reset(self):
        """Сбросить расписание полосы при смене лимита.

        Без этого снижение лимита оставило бы уже занятые слоты в будущем,
        а включение/выключение улитки — «хвост» ожидания от старого значения.
        """
        with self._lock:
            self._next_free_time = 0.0

    def on_bytes(self, count: int) -> float:
        """Зарегистрировать принятые байты; при лимите — подождать свой слот.

        Вызывается из progress hook в потоке загрузки. Возвращает реальное
        время ожидания (сек). Замер ведётся ВСЕГДА, даже без ограничения.
        """
        if count <= 0:
            return 0.0
        now = self._monotonic()
        limit = int(self._limit_provider() or 0)
        with self._lock:
            self._speed_bytes += count
            if limit <= 0:
                return 0.0
            # Общая очередь полосы: _next_free_time — конец слота
            # предыдущего chunk (любого потока). Каждый следующий chunk
            # начинается не раньше этого момента, поэтому суммарная
            # скорость ≤ лимиту по построению.
            start = max(now, self._next_free_time)
            self._next_free_time = start + count / limit
            sleep_for = start - now
        if sleep_for > 0:
            self._sleep(sleep_for)
        return sleep_for

    def sample_speed_bps(self) -> float:
        """Скорость за последнюю секунду (байты/сек).

        Каждый вызов с интервалом >= 1с фиксирует байты, принятые с прошлого
        замера, и обнуляет счётчик. Внутри одной секунды возвращается
        последнее посчитанное значение, чтобы метка не мигала.
        """
        now = self._monotonic()
        with self._lock:
            elapsed = now - self._last_sample_time
            if elapsed >= self.WINDOW:
                self._last_speed_bps = self._speed_bytes / elapsed
                self._last_sample_time = now
                self._speed_bytes = 0
            return self._last_speed_bps


_archive_lock = threading.Lock()


class _ArchiveYoutubeDL(yt_dlp.YoutubeDL):
    def record_download_archive(self, info_dict):
        self._archive_candidate = info_dict

    def record_verified_download(self):
        info = getattr(self, "_archive_candidate", None)
        if info is not None:
            with _archive_lock:
                super().record_download_archive(info)


def _yt_dlp_runtime_options() -> dict:
    local_node = app_paths.BASE_DIR / "node.exe"
    bundled_node = Path(__file__).resolve().parent / "runtime" / "node.exe"
    if bundled_node.is_file():
        node = str(bundled_node)
    else:
        node = str(local_node) if local_node.is_file() else shutil.which("node")
    return {
        "js_runtimes": {"node": {"path": node}} if node else {},
        # YouTube's "main" player variant can break yt-dlp's n-challenge
        # solver for some accounts; the TV variant avoids that player code.
        "extractor_args": {"youtube": {"player_js_variant": ["tv"]}},
        "cachedir": str(app_paths.DATA_DIR / "yt_dlp_cache"),
    }


# События движка, публикуемые через add_listener/emit.
ENGINE_EVENTS = {
    "task_info_fetched", "task_completed", "preview_refreshed",
    "preview_refresh_failed", "extra_info_failed", "quality_info_failed",
    "task_started", "live_detected", "live_finished",
}


class DownloadEngine:
    """Менеджер загрузок с поддержкой докачки и ограничения скорости."""

    def __init__(self, config, max_concurrent: int = 1):
        self.config = config
        self.max_concurrent = max_concurrent
        self.tasks: Dict[str, DownloadTask] = {}
        self._lock = threading.RLock()
        self._state_save_lock = threading.Lock()
        self._state_save_thread = None
        self._state_dirty = False
        self._queue_wake = threading.Event()
        self._closing = False
        self._downloaders: List["Downloader"] = []
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._active_count = 0
        # Задачи в 'paused', которые должны продолжиться сами, когда
        # освободится слот: превышение лимита при его уменьшении и
        # «Продолжить» при ещё живом старом потоке.
        self._auto_resume: set = set()
        # Задачи, ожидающие внеочередного старта («Загрузить немедленно»):
        # воркер ставит их в начало очереди ожидания. Только на сессию.
        self._priority_ids: set = set()
        # Временное ограничение скорости (кнопка улитки в статус-баре /
        # пункт меню иконки трея). Живёт только в текущей сессии: не
        # сохраняется в конфиг, при запуске приложения всегда выключено.
        self._temporary_speed_limit_on = False
        # Один контроллер на ВСЕ загрузки: общая полоса + замер реальной
        # скорости за 1с. Передаётся в каждый Downloader (создаётся ниже).
        self.speed_controller = SharedSpeedController(
            self.get_effective_speed_limit_bps)
        
        # Глобальная пауза («Общая пауза»): все текущие и будущие задачи
        # ждут, пока пользователь её не снимет. Воркер ничего не стартует,
        # каждая точка запуска проверяет _start_gate.
        self.global_paused = False
        self.pause_reason = ""

        # Замок слияния: merge (ffmpeg) не должен идти у двух задач
        # одновременно, а задачи в merge не занимают слот очереди —
        # воркер вычитает их из занятых слотов через _slots_free_locked.
        self._merge_lock = threading.Lock()

        # Хранилище состояния загрузок
        self._state_store = DownloadStateStore()
        
        # Статистика
        self.total_downloaded_count = 0
        self.total_downloaded_seconds = 0

        # Подписчики получают события движка через callback-слой.
        self._listeners: Dict[str, List[Callable]] = {}
        self._listener_lock = threading.Lock()
        self._task_completed_bridge = _TaskCompletedEvent(self)
    
    def add_listener(self, event: str, fn: Callable[[str, dict], None]) -> None:
        """Подписать колбэк на событие движка."""
        if not callable(fn):
            raise TypeError("listener must be callable")
        with self._listener_lock:
            self._listeners.setdefault(event, []).append(fn)

    def remove_listener(self, event: str, fn: Callable) -> None:
        with self._listener_lock:
            handlers = self._listeners.get(event)
            if handlers and fn in handlers:
                handlers.remove(fn)

    def emit(self, event: str, payload: Optional[dict] = None) -> None:
        """Разослать событие всем подписчикам, не блокируя worker-потоки."""
        payload = payload or {}
        with self._listener_lock:
            handlers = list(self._listeners.get(event, ()))
        for fn in handlers:
            try:
                fn(event, payload)
            except Exception as exc:
                logger.warning("Подписчик события %s упал: %s", event, exc)

    def _slots_free_locked(self) -> int:
        """Свободные слоты очереди; вызывать уже под self._lock.

        Задача, сливающая файлы (ffmpeg), слот не занимает: очередь может
        запустить следующую загрузку. Пара is_merging + живой поток
        обязательна: у восстановленной задачи is_merging может остаться
        True при мёртвом потоке — такую вычитать нельзя.
        """
        merging = sum(
            1 for t in self.tasks.values()
            if t.is_merging and t._thread is not None and t._thread.is_alive())
        return self.max_concurrent - (self._active_count - merging)

    def _assign_queue_positions_locked(self) -> list:
        """Пересчитать queue_position: активные первыми, затем ожидающие.

        Активные занимают слот (downloading/retrying) или стоят на
        автозапуск (fetching+queued) и получают 1..k, pending+queued —
        дальше по порядку словаря, приоритетные впереди. Остальные — 0.
        Вызывать под self._lock; возвращает ожидающих в порядке запуска.
        """
        for task in self.tasks.values():
            task.queue_position = 0
        active = [
            t for t in self.tasks.values()
            if t.status in ("downloading", "retrying")
            or (t.status == "fetching" and getattr(t, "queued", False))
        ]
        for pos, task in enumerate(active, start=1):
            task.queue_position = pos
        pending = [
            t for t in self.tasks.values()
            if t.status == "pending" and getattr(t, "queued", False)
            and not (t._thread and t._thread.is_alive())
            and not t._stop_event.is_set()
        ]
        if self._priority_ids:
            # «Загрузить немедленно»: приоритетные первыми, остальные
            # сохраняют свой порядок (стабильная сортировка).
            pending.sort(key=lambda t: 0 if t.video_id in self._priority_ids else 1)
        for pos, task in enumerate(pending, start=len(active) + 1):
            task.queue_position = pos
        return pending

    def set_max_concurrent(self, value: int):
        """Обновить лимит одновременных загрузок.

        При уменьшении лишние активные задачи (downloading/retrying)
        приостанавливаются: поток завершится на ближайшей контрольной
        точке, а задача продолжится сама, когда освободится слот
        (_auto_resume). Увеличение лимита ничего не прерывает — очередь
        подхватит ожидающие задачи сама.
        """
        with self._lock:
            self.max_concurrent = max(1, int(value))
            active = [t for t in self.tasks.values()
                      if t.status in ("downloading", "retrying")]
            # Порядок словаря = порядок очереди: остаются первые по
            # очереди, лишние снимаются.
            excess = active[self.max_concurrent:]
            for t in excess:
                if not self.global_paused:
                    self._auto_resume.add(t.video_id)
        for t in excess:
            t.pause()  # статус 'paused' сразу; поток выйдет на чекпоинте
            if self.global_paused:
                # Общая пауза снятия не ждёт: задача остаётся на паузе,
                # продолжится только по «Продолжить все».
                t.error_message = ""
        for t in excess:
            self.emit("task_info_fetched", {"video_id": t.video_id, "task": t})

    def _start_gate(self, task: DownloadTask) -> str:
        """Разрешение на запуск/возобновление задачи.

        'block' — запуск запрещён глобальной паузой (задача ждёт);
        'auto' — можно продолжать самим (задача уже была активна);
        'user' — задачу ждёт пользователь (queued=False).
        """
        if self.global_paused:
            return "block"
        if getattr(task, "queued", False):
            return "auto"
        return "user"

    def start_worker(self):
        with self._lock:
            if self._closing or (self._thread and self._thread.is_alive()):
                return
            self._running = True
            self._thread = threading.Thread(target=self._run_worker, daemon=True)
            self._thread.start()

    def _run_worker(self):
        try:
            self._worker_loop()
        finally:
            with self._lock:
                self._running = False

    def begin_shutdown(self):
        with self._lock:
            self._closing = True
            self._running = False
            self._queue_wake.set()
            for task in self.tasks.values():
                if (task._thread and task._thread.is_alive() and not task._stop_event.is_set()
                        and not task.is_paused()):
                    task.shutdown_resume = True
                    task.stop()

    def downloads_stopped(self) -> bool:
        with self._lock:
            return not ((self._thread and self._thread.is_alive()) or
                        (self._state_save_thread and self._state_save_thread.is_alive()) or
                        any(t._thread and t._thread.is_alive() for t in self.tasks.values()))

    def _worker_loop(self):
        """Основной цикл обработки загрузок."""
        import time
        while self._running:
            # Проверить свободные слоты; заодно проставить позиции в очереди
            # для отображения в UI («В очереди — позиция 2»).
            # Подхватываются только tasks с queued=True: задача, добавленная
            # при выключенной автозагрузке, ждёт пользователя, а не слота.
            with self._lock:
                active_tasks = [t for t in self.tasks.values() if t.status == "downloading"]
                pending_tasks = self._assign_queue_positions_locked()
                slots_free = self._slots_free_locked()

            # Сначала продолжаем уже начатые загрузки с мёртвым потоком
            # (восстановленные после перезапуска / зависшие). Они имеют
            # приоритет перед pending: пользователь уже запускал их, и
            # иначе при наличии pending+queued ветка ниже недостижима.
            for task in active_tasks:
                if task.is_paused():
                    continue
                if task._thread and task._thread.is_alive():
                    continue
                if self._start_gate(task) != "auto":
                    # Глобальная пауза или ожидание пользователя:
                    # не продолжаем сами, честно ставим в очередь.
                    task.status = "pending"
                    continue
                with self._lock:
                    slots_free = self._slots_free_locked()
                if slots_free <= 0:
                    # Слоты кончились: «осиротевшая» downloading-задача
                    # честно встаёт в очередь, чтобы UI показывал «В очереди»,
                    # а не ложную «Загрузку» с мёртвым потоком.
                    task.status = "pending"
                    continue
                self._resume_download(task)

            # Затем стартуем ожидающие — на оставшиеся слоты. Пересчитываем
            # slots_free после докачки: _resume_download увеличил _active_count.
            with self._lock:
                slots_free = self._slots_free_locked()
                if self._priority_ids and pending_tasks:
                    pending_tasks.sort(
                        key=lambda t: 0 if t.video_id in self._priority_ids else 1)
            # Старт только когда глобальная пауза снята И первая задача
            # очереди разрешена сама (queued=True — значит была активна).
            if (pending_tasks
                    and self._start_gate(pending_tasks[0]) == "auto"
                    and slots_free > 0):
                self._start_download(pending_tasks[0])

            # Задачи в retrying — между автоповторами: подхватываем их, если поток
            # завершился (например, приостановлена и возобновлена resume_task).
            with self._lock:
                retrying_tasks = [t for t in self.tasks.values() if t.status == "retrying"]
            for task in retrying_tasks:
                if task.is_paused():
                    continue
                if task._thread is None or not task._thread.is_alive():
                    if self._start_gate(task) != "auto":
                        # Глобальная пауза / ожидание пользователя: ждём.
                        continue
                    # Пересчёт слотов на каждой задаче (см. комментарий выше):
                    # устаревший slots_free позволял превысить лимит.
                    with self._lock:
                        slots_free = self._slots_free_locked()
                    if slots_free <= 0:
                        break
                    self._resume_download(task)

            # Автопродолжение задач в 'paused', ждущих свободный слот
            self._auto_resume_tick(slots_free, pending_tasks)
            # Периодическая перепроверка онлайн-трансляций
            self._live_check_tick()
            
            self._queue_wake.wait(0.5)

    def _live_check_interval(self) -> float:
        """Интервал перепроверки эфира в секундах (настройка, минуты)."""
        try:
            minutes = float(self.config.get('live_check_interval_minutes', 5) or 5)
        except (TypeError, ValueError):
            minutes = 5.0
        return max(0.5, minutes) * 60.0

    def _live_check_tick(self):
        """Перепроверить живые трансляции; эфир закончился — запустить загрузку."""
        now = time.time()
        with self._lock:
            due = [t for t in self.tasks.values()
                   if t.status == "waiting_live"
                   and (not t.live_check_at or now >= t.live_check_at)]
            for t in due:
                t.live_check_at = now + self._live_check_interval()
        for task in due:
            threading.Thread(
                target=self._check_live_thread, args=(task,), daemon=True
            ).start()

    def _check_live_thread(self, task: DownloadTask):
        """Фоновый запрос метаданных: закончился ли эфир."""
        try:
            _vid, info = self._fetch_video_info(task.url)
            status = str(info.get('live_status') or '')
            still_live = (status == 'is_live' or bool(info.get('is_live')))
            with self._lock:
                if self.tasks.get(task.video_id) is not task or task.status != "waiting_live":
                    return
                task.live_status = status
                task.is_live = still_live
                if still_live:
                    task.live_check_at = time.time() + self._live_check_interval()
                    logger.debug("Эфир %s ещё идёт, следующая проверка через %.0f с",
                                 task.video_id, self._live_check_interval())
                    return
                # Эфир завершён: метаданные теперь обычного видео.
                task.duration = info.get('duration', 0) or task.duration
                task.qualities = self._extract_qualities(info)
                task.audio_tracks = self._extract_audio_tracks(info)
                task.audio_sizes = self._extract_audio_sizes(info)
                task.thumbnail = info.get('thumbnail', task.thumbnail) or task.thumbnail
                task.thumbnail_variants = self._extract_thumbnail_variants(info)
                if not getattr(task, 'selected_quality', ''):
                    task.selected_quality = self._default_quality(task.qualities)
                task.status = "pending"
                task.error_message = ""
                task._stop_event.clear()
                task._pause_event.set()
            logger.info("Эфир %s закончился — запускаем загрузку записи", task.video_id)
            self.emit("task_info_fetched", {"video_id": task.video_id, "task": task})
            if task.queued:
                self.emit("live_finished", {"video_id": task.video_id})
            self.save_state()
        except Exception as e:
            logger.warning("Не удалось проверить эфир %s: %s", task.video_id, e)
            with self._lock:
                if self.tasks.get(task.video_id) is task:
                    task.live_check_at = time.time() + self._live_check_interval()

    def _auto_resume_tick(self, slots_free: int, pending_tasks: list):
        """Продолжить задачу из 'paused', ждущую свободный слот.

        Ждут две категории: задачи, приостановленные из-за уменьшения
        лимита одновременных загрузок, и задачи, чей «Продолжить» пришёлся
        на ещё живой старый поток. Слот отдаём только когда нет
        ожидающих очереди — они встали раньше. Задача переводится в
        'downloading' с мёртвым потоком; сам запуск с проверкой слотов
        делает основной цикл (_resume_download).
        """
        with self._lock:
            if not self._auto_resume or self.global_paused:
                # Глобальная пауза: ни одна paused-задача не продолжается
                # сама, даже если слоты свободны.
                return
            # Чистим протухшие id: задача удалена или уже не в 'paused'
            for vid in [v for v in self._auto_resume
                        if v not in self.tasks
                        or self.tasks[v].status != "paused"]:
                self._auto_resume.discard(vid)
        if slots_free <= 0 or pending_tasks:
            return
        with self._lock:
            # Старый поток должен выйти: живой поток при снятом флаге
            # паузы продолжил бы качать в обход лимита.
            cand = next(
                (t for t in self.tasks.values()
                 if t.status == "paused"
                 and t.video_id in self._auto_resume
                 and not (t._thread and t._thread.is_alive())),
                None)
            if cand is None:
                return
            self._auto_resume.discard(cand.video_id)
            cand._stop_event.clear()
            cand._pause_event.set()
            cand.error_message = ""
            cand.session_expired = False
            cand.status = "downloading"
            cand.queued = True
        self.emit("task_info_fetched", {"video_id": cand.video_id, "task": cand})
    
    def _start_download(self, task: DownloadTask):
        self._launch_download(task, resume=False)

    def _resume_download(self, task: DownloadTask):
        self._launch_download(task, resume=True)

    def _launch_download(self, task: DownloadTask, *, resume: bool):
        with self._lock:
            eligible = ("downloading", "retrying") if resume else ("pending",)
            if (self._closing or self.tasks.get(task.video_id) is not task
                    or self._start_gate(task) != "auto"
                    or getattr(task, "finishing_action", False)
                    or task.status not in eligible or task._stop_event.is_set()
                    or (task._thread and task._thread.is_alive())
                    or self._slots_free_locked() <= 0):
                return
            try:
                if not task.download_base and not (
                        task.repair_video_only or task.repair_audio_only or task.subtitles_only):
                    base = download_base_name(task, self.config)
                    directory = Path(task.download_directory or self.config.get_download_dir()).absolute()
                    reserved = {
                        other.download_base.casefold() for other in self.tasks.values()
                        if other is not task and other.download_base
                        and Path(other.download_directory or directory).absolute() == directory
                    }
                    if base.casefold() in reserved or any(
                            (directory / f"{base}.{ext}").exists() for ext in _MEDIA_EXTENSIONS):
                        # Суффикс от полного ключа: у двух копий одного видео
                        # он разный, иначе они писали бы в один .part.
                        tag = task.video_id.replace("::", "-")
                        base = f"{base} [{tag}]"
                    task.download_base = base
                source_task = self.tasks.get(task.repair_source_id)
                downloader = Downloader(task, self.config, self._on_complete, resume=resume,
                                        publish_repair=lambda result, path: self._publish_repair(
                                            task, source_task, result, path),
                                        task_completed=self._task_completed_bridge,
                                        speed_controller=self.speed_controller,
                                        merge_lock=self._merge_lock,
                                        pause_queue=self.pause_all)
                task._thread = threading.Thread(target=downloader.run, daemon=True)
                task.status = "downloading"
                self._assign_queue_positions_locked()
                task.suppress_started_notify = resume
                task._thread.start()
                self._active_count += 1
                self._priority_ids.discard(task.video_id)
                self.emit("task_started", {"video_id": task.video_id})
            except Exception as exc:
                self._priority_ids.discard(task.video_id)
                task.status = "error"
                task.queued = False
                task.error_message = str(exc)
                logger.warning("Не удалось запустить загрузку %s: %s", task.video_id, exc)
                self.emit("task_completed", {"video_id": task.video_id, "status": "error"})
                self.request_state_save()

    def reset_retry_backoff(self):
        """После изменения настроек не ждать старый интервал 403."""
        with self._lock:
            for task in self.tasks.values():
                if task.status in ("downloading", "retrying") and task._stalled_403:
                    task.reset_retry_backoff()

    def pause_task(self, video_id: str) -> bool:
        """Приостановить задачу (из сетки эскизов или контекстного меню).

        Для retrying/downloading задач: ставит pause-флаг, поток загрузки
        перехватит его и прервёт загрузку. Статус станет 'paused'.
        """
        with self._lock:
            task = self.tasks.get(video_id)
            if not task:
                return False
            if task.status not in ("downloading", "retrying"):
                return False
            task.pause()
        self.emit("task_info_fetched", {"video_id": video_id, "task": task})
        self.request_state_save()
        return True

    def resume_task(self, video_id: str) -> bool:
        """Возобновить задачу из паузы (из сетки эскизов или контекстного меню).

        Для 'paused' — снимает pause-флаг, переводит в 'downloading'
        (воркер подхватит и запустит Downloader с resume=True — докачка).
        Для 'retrying' — переводит в 'downloading' (повтор через воркер).
        """
        with self._lock:
            task = self.tasks.get(video_id)
            if not task:
                return False
            if is_metadata_missing(task):
                # Метаданных нет — продолжать нечего, нужен перезапрос
                # информации (refetch_metadata), а не загрузка.
                logger.info("resume_task %s: метаданные не получены, отказ",
                            video_id)
                return False
            # «Не начато» — та же пауза для пользователя: ставим в очередь,
            # запуск сделает воркер с соблюдением лимита слотов.
            if (task.status == "pending"
                    and not getattr(task, "queued", False)):
                task.queued = True
                task.error_message = ""
                task.session_expired = False
                self.start_worker()
                self.emit("task_info_fetched", {"video_id": video_id, "task": task})
                self.request_state_save()
                return True
            if task.status not in ("paused", "retrying"):
                return False
            if self.global_paused:
                # Общая пауза: явное «Продолжить» одной задачи не снимает
                # её — продолжит только после снятия общей паузы.
                logger.info("resume_task %s: общая пауза, отказ", video_id)
                return False
            task.reset_retry_backoff()
            if (task.status == "paused"
                    and task._thread is not None
                    and task._thread.is_alive()):
                # Старый поток ещё не обработал паузу: снятие флага паузы
                # заставило бы его продолжить качать в обход лимита
                # одновременных загрузок. Оставляем 'paused' — поток
                # выйдет на чекпоинте, а воркер продолжит задачу сам,
                # когда освободится слот (_auto_resume).
                task.error_message = ""
                task.session_expired = False
                self._auto_resume.add(video_id)
            else:
                task._stop_event.clear()
                task._pause_event.set()
                task.error_message = ""
                task.status = "downloading"
                self._auto_resume.discard(video_id)
        # Воркер должен быть жив: без него 'downloading' с мёртвым потоком
        # никто не подхватит и не проверит слоты. start_worker идемпотентен.
        self.start_worker()
        self.emit("task_info_fetched", {"video_id": video_id, "task": task})
        self.request_state_save()
        return True

    def pause_all(self, *, reason: str = "") -> int:
        """«Общая пауза»: остановить ВСЁ и заморозить очередь.

        Ставит флаг global_paused: воркер ничего не запускает, каждая
        точка запуска проверяет _start_gate. Активные загрузки
        (downloading/retrying) уходят в паузу на ближайшем чекпоинте;
        pending+queued остаётся в очереди (позиции сохраняются), но не
        стартует. Возвращает число приостановленных активных задач.
        """
        paused = []
        with self._lock:
            if reason:
                if self._closing or self.pause_reason:
                    return 0
                self.pause_reason = reason
            self.global_paused = True
            for task in self.tasks.values():
                if task.status in ("downloading", "retrying"):
                    task.pause()
                    paused.append(task)
        logger.info("Общая пауза: приостановлено %d активных задач (%s)",
                    len(paused), reason or "manual")
        for task in paused:
            self.emit("task_info_fetched", {"video_id": task.video_id, "task": task})
        self.save_state()
        return len(paused)

    def pause_message(self) -> str:
        return tr(_QUEUE_PAUSE_MESSAGES.get(self.pause_reason, "Все загрузки на паузе"))

    def resume_all(self) -> int:
        """Снять «Общую паузу» и продолжить всё, что было на паузе.

        Как resume_task для каждой: downloading с мёртвым потоком воркер
        подхватит по свободным слотам. Возвращает число возобновлённых.
        """
        resumed = []
        with self._lock:
            self.global_paused = False
            self.pause_reason = ""
            for task in self.tasks.values():
                if task.status not in ("paused", "retrying"):
                    continue
                task.reset_retry_backoff()
                if (task.status == "paused"
                        and task._thread is not None
                        and task._thread.is_alive()):
                    # Живой старый поток — как в resume_task: не снимаем
                    # флаг паузы, ждём слота через _auto_resume.
                    task.error_message = ""
                    task.session_expired = False
                    self._auto_resume.add(task.video_id)
                    resumed.append(task)
                    continue
                task._stop_event.clear()
                task._pause_event.set()
                task.error_message = ""
                task.session_expired = False
                task.status = "downloading"
                self._auto_resume.discard(task.video_id)
                resumed.append(task)
        logger.info("Общая пауза снята: возобновлено %d задач", len(resumed))
        for task in resumed:
            self.emit("task_info_fetched", {"video_id": task.video_id, "task": task})
        self.start_worker()
        self.save_state()
        return len(resumed)

    def _register_subtitles(self, task: DownloadTask) -> None:
        """Перенести скачанные субтитры в задачу-источник (видео)."""
        files = {}
        for lang, path in (getattr(task, "subtitle_files", None) or {}).items():
            if path and Path(path).is_file():
                files[str(lang)] = str(path)
        if not files:
            return
        src_id = str(getattr(task, "audio_source_id", "") or "")
        with self._lock:
            src = self.tasks.get(src_id) if src_id else task
            if src is None:
                src = task
            mapping = dict(getattr(src, "downloaded_subtitles", None) or {})
            mapping.update(files)
            src.downloaded_subtitles = mapping
            # Счётчик для ячейки: перерисовка даже при том же наборе
            # языков (повторное скачивание перезаписывает файл).
            src.subtitle_revision = int(
                getattr(src, "subtitle_revision", 0) or 0) + 1
        logger.info("Субтитры зарегистрированы: %s (%s)",
                    src.video_id, ", ".join(sorted(files)))
        self.emit("task_info_fetched", {"video_id": src.video_id, "task": src})

    def _on_complete(self, task: DownloadTask):
        """Обработчик завершения загрузки."""
        with self._lock:
            self._active_count = max(0, self._active_count - 1)

        # Вытеснение по «Загрузить немедленно»: поток вышел в паузу —
        # задача возвращается в очередь с сохранением прогресса.
        if getattr(task, "preempt_to_queue", False):
            task.preempt_to_queue = False
            if task.status in ("paused", "cancelled") and not getattr(task, "finishing_action", False):
                task.status = "pending"
                task.queued = True
                task._stop_event.clear()
                task.error_message = ""
                task.session_expired = False
                self.emit("task_info_fetched", {"video_id": task.video_id, "task": task})

        if task.status == "completed" and not (task.repair_video_only or task.repair_audio_only):
            self.total_downloaded_count += 1
            self.total_downloaded_seconds += task.duration
            # Скачанные субтитры переносятся в задачу-источник ДО сохранения
            # состояния: иначе «скачано» не показывалось и не переживало
            # перезапуск.
            self._register_subtitles(task)
        
        # Сохранять состояние при каждом завершении/смене статуса задачи
        self.save_state()
    
    def add_url(self, url: str, auto_start: bool = False,
                audio_only: bool = False) -> tuple[Optional[DownloadTask], bool]:
        """Добавить URL. Метаданные грузятся в фоновом потоке, UI не блокируется.

        audio_only=True — задача «скачать только аудио» (отдельный аудиофайл
        без видеодорожки): ссылка добавляется сразу как audio_only-задача,
        в колонке «Качество» — заглушка «Только аудио» и выбор языка дорожки.

        Возвращает кортеж (task, is_duplicate):
          - task: DownloadTask в статусе 'fetching' или None при ошибке парсинга
          - is_duplicate: True, если видео уже есть в списке (добавление отменено)
        """
        # Извлечь video_id из URL локально (не требует сети).
        # Невалидная ссылка (не YouTube или не видео) — громкая ошибка,
        # а не тихий (None, False): UI показывает предупреждение.
        video_id = validate_video_url(url)
        if not video_id:
            return None, False
        
        # Не дублировать уже существующие задачи
        with self._lock:
            if video_id in self.tasks:
                return self.tasks[video_id], True
        
        # Создаём заглушку: строка появляется в таблице сразу,
        # метаданные подтянутся фоном.
        task = DownloadTask(
            video_id=video_id,
            url=url,
            title="",
            author="",
            duration=0,
            thumbnail="",
            qualities=[],
            status="fetching"
        )
        task.audio_only = bool(audio_only)
        if audio_only:
            # Признак «добавлено галочкой "только аудио"»: переживает
            # перезапуск, «Заново» начинается с выбора дорожки.
            task.audio_added_as = True
        
        with self._lock:
            self.tasks[video_id] = task
            # Общая пауза: новая задача (и её метаданные) ждёт снятия —
            # queued=False держит её «Ожиданием», воркер её не трогает.
            if self.global_paused:
                auto_start = False
            task.queued = bool(auto_start)
        
        # Фоновое получение метаданных
        self.request_state_save()
        fetch_thread = threading.Thread(
            target=self._fetch_info_thread, args=(task, auto_start), daemon=True
        )
        fetch_thread.start()
        
        # Воркер будет запущен из UI только при включённом автоскачивании;
        # здесь стартуем лишь для обработки pending/fetching задач, но не загрузки.
        return task, False

    def add_copy(self, video_id: str, *, audio_only: bool = False) -> Optional[DownloadTask]:
        """Добавить вторую задачу на уже добавленное видео («Добавить ещё раз»).

        Копия получает ключ '<id>::copy[::N]' и метаданные исходной задачи.
        В очередь не встаёт: пользователь сам выберет качество/дорожку.
        """
        with self._lock:
            src = self.tasks.get(video_id)
            if src is None or "::" in video_id:
                return None
            key = f"{video_id}::copy"
            n = 2
            while key in self.tasks:
                key = f"{video_id}::copy::{n}"
                n += 1
            missing = src.status == "fetching" or is_metadata_missing(src)
            task = DownloadTask(
                video_id=key, url=src.url, title=src.title, author=src.author,
                duration=src.duration, thumbnail=src.thumbnail,
                qualities=list(src.qualities or []),
                status="fetching" if missing else "pending",
                channel_url=src.channel_url or "",
                subscriber_count=src.subscriber_count or 0,
                channel_avatar_url=src.channel_avatar_url or "",
            )
            task.copy_of = video_id
            task.selected_quality = src.selected_quality or ""
            task.selected_audio_language = src.selected_audio_language or ""
            task.audio_auto_lang = getattr(src, "audio_auto_lang", "") or ""
            task.audio_tracks = list(src.audio_tracks or [])
            task.audio_sizes = list(src.audio_sizes or [])
            task.thumbnail_variants = list(getattr(src, "thumbnail_variants", None) or [])
            task.selected_thumbnail_variant = getattr(src, "selected_thumbnail_variant", -1)
            task.filename_metadata = dict(src.filename_metadata or {})
            task.available_subtitles = list(src.available_subtitles or [])
            task.downloaded_subtitles = dict(src.downloaded_subtitles or {})
            task.upload_date = src.upload_date or ""
            task.upload_timestamp = src.upload_timestamp or 0
            task.description = src.description or ""
            task.view_count = src.view_count or 0
            task.like_count = src.like_count or 0
            task.comment_count = src.comment_count or 0
            task.extra_info_loaded = bool(src.extra_info_loaded)
            # Тот же ролик на YouTube уже мог быть отмечен просмотренным.
            task.watched_on_youtube = bool(src.watched_on_youtube)
            task.watched_account = src.watched_account or ""
            task.live_status = getattr(src, "live_status", "") or ""
            task.is_live = bool(getattr(src, "is_live", False))
            task.live_check_at = float(getattr(src, "live_check_at", 0.0) or 0.0)
            if audio_only:
                task.audio_only = True
                task.audio_added_as = True
                task.audio_only_lang = str(
                    src.selected_audio_language or getattr(src, "audio_auto_lang", "") or "")
            # Автозапуска нет: пользователь сам выберет качество/дорожку.
            task.queued = False
            if task.is_live and not missing:
                task.status = "waiting_live"
                if not task.live_check_at:
                    task.live_check_at = time.time() + self._live_check_interval()
            self.tasks[key] = task
        self.request_state_save()
        if missing:
            threading.Thread(target=self._fetch_info_thread,
                             args=(task, False), daemon=True).start()
        self.emit("task_info_fetched", {"video_id": key, "task": task})
        return task
    
    def resume_download(self, video_id: str) -> bool:
        """Возобновить недокачанную задачу с того же места (докачка).

        Отличается от retry_task тем, что НЕ сбрасывает прогресс и не требует
        повторного получения метаданных. Переводит задачу в 'downloading';
        поток запускает воркер, когда освободится слот (очередь соблюдается).
        """
        with self._lock:
            task = self.tasks.get(video_id)
            if not task:
                return False
            if task.status in ("completed", "fetching", "downloading"):
                return False
            if is_metadata_missing(task):
                # Без метаданных докачивать нечего — нужен перезапрос
                logger.info("resume_download %s: метаданные не получены, отказ",
                            video_id)
                return False
            if self.global_paused:
                # Общая пауза: докачка по кнопке тоже ждёт её снятия.
                logger.info("resume_download %s: общая пауза, отказ", video_id)
                return False

            # Сброс ошибок и событий
            task.reset_retry_backoff()
            task.error_message = ""
            task.session_expired = False
            task._stop_event.clear()
            task._pause_event.set()
            task.retry_attempt = 0
            task.status = "downloading"
            task.queued = True

        self.emit("task_info_fetched", {"video_id": video_id, "task": task})

        # Поток НЕ запускаем напрямую: это обходило бы ограничение
        # одновременных загрузок. Задача в 'downloading' с мёртвым потоком
        # будет подхвачена воркером (_resume_download), когда освободится слот.
        # Воркер обязан быть жив — иначе задачу никто не подхватит.
        self.start_worker()
        return True

    def retry_task(self, video_id: str) -> bool:
        """Сбросить ошибку и перезапустить загрузку. Возвращает True, если задача найдена."""
        with self._lock:
            task = self.tasks.get(video_id)
            if not task or getattr(task, "finishing_action", False):
                return False
            
            # Если метаданные ещё не получены (пустой title или заглушка),
            # нужно заново запустить fetch, иначе воркер будет ждать pending вечность
            needs_refetch = (not task.title) or (task.title == tr("Получение информации...")) or (not task.qualities)
            task.reset_retry_backoff()
            if self.global_paused:
                # Общая пауза: повтор/докачка ждут её снятия. Задача
                # становится «Ожидание» (не в очереди), запуск после
                # снятия паузы — кнопкой пользователя.
                task.error_message = ""
                task.session_expired = False
                task.status = "pending"
                task.queued = False
                task.queue_position = 0
                gate_blocked = True
            else:
                gate_blocked = False
            
            # Сбрасываем состояние ошибки
            if not gate_blocked:
                task.error_message = ""
                task.session_expired = False
                task.retry_attempt = 0
                task._stop_event.clear()
                task._pause_event.set()
            
                if needs_refetch:
                    task.status = "fetching"
                    task.title = ""
                    task.progress = 0.0
                    task.speed = 0.0
                else:
                    # При повторе без refetch сразу переходим в downloading,
                    # чтобы воркер не держал задачу в pending и UI показывал верный статус
                    task.status = "downloading"
                    task.queued = True
                    # Прогресс НЕ сбрасываем — это retry с докачкой, а не новая загрузка
                    task.speed = 0.0

        # Уведомляем UI о смене статуса
        self.emit("task_info_fetched", {"video_id": video_id, "task": task})
        
        # Запускаем повторное получение инфо, если нужно
        if needs_refetch and not gate_blocked:
            fetch_thread = threading.Thread(
                target=self._fetch_info_thread, args=(task, True), daemon=True
            )
            fetch_thread.start()
            
        if not gate_blocked:
            self.start_worker()
        self.save_state()
        return True

    def refetch_metadata(self, video_id: str) -> bool:
        """Перезапросить ТОЛЬКО метаданные (название, канал, качества).

        Загрузка не начинается: после успеха задача встаёт в 'pending'
        (queued=False) и ждёт «Продолжить». Отличается от retry_task,
        который при пустых метаданных автостартует загрузку.
        """
        with self._lock:
            task = self.tasks.get(video_id)
            if not task or task.status == "fetching":
                return False
            task.error_message = ""
            task.session_expired = False
            task.retry_attempt = 0
            task.progress = 0.0
            task.speed = 0.0
            task.queued = False
            task.queue_position = 0
            task.status = "fetching"
            task.title = ""
        self.emit("task_info_fetched", {"video_id": video_id, "task": task})
        threading.Thread(target=self._fetch_info_thread,
                         args=(task, False), daemon=True).start()
        return True

    def restart_task(self, video_id: str) -> bool:
        """Начать загрузку заново с нуля: прогресс сбрасывается.

        Отличается от retry_task обнулением прогресса и счётчиков сегментов.
        Недокачанные .part-файлы удаляет вызывающая сторона (UI) — здесь
        только сброс состояния. Задачу подхватит воркер (_resume_download),
        когда освободится слот, как после resume_download.
        """
        with self._lock:
            task = self.tasks.get(video_id)
            if not task:
                return False
            if task.status in ("completed", "fetching", "downloading", "retrying"):
                return False

            task.error_message = ""
            task.last_error = ""
            task.session_expired = False
            task.reset_download_progress()
            task.download_base = ""
            task.download_directory = ""
            task._stop_event.clear()
            task._pause_event.set()
            task.status = "downloading"
            task.queued = True
            task.queue_position = 0

        self.emit("task_info_fetched", {"video_id": video_id, "task": task})
        self.save_state()
        self.start_worker()
        return True

    def start_now(self, video_id: str) -> bool:
        """Внеочередной старт: вытеснить активные загрузки и начать эту.

        Принимает любую задачу, которую можно запускать: ожидание, паузу,
        ошибку, отмену, а также уже загружающуюся (после «Повторить» статус
        часто downloading/retrying). Раньше метод требовал status == 'pending'
        и молча возвращал False — кнопка выглядела доступной, но ничего не
        делала.

        Вытеснение делается через stop_event: поток загрузки прерывается и
        _on_complete возвращает задачу в pending+queued с сохранением
        прогресса. pause() тут не годится — задача осталась бы в 'paused'
        до ручного «Продолжить» и слот не освободился бы (особенно при
        max_concurrent=1).
        """
        preempted = []
        with self._lock:
            task = self.tasks.get(video_id)
            if not task or task.status in ("fetching", "completed"):
                logger.info("start_now %s: отказ, статус=%s", video_id,
                            getattr(task, 'status', 'нет задачи'))
                return False
            if task._thread and task._thread.is_alive():
                return False
            if self.global_paused:
                # Общая пауза: внеочередной старт не пробивает её.
                logger.info("start_now %s: общая пауза, отказ", video_id)
                return False
            for t in self.tasks.values():
                if t is task or t.status not in ("downloading", "retrying"):
                    continue
                if t._thread is not None and t._thread.is_alive():
                    # Остановить поток: он выйдет через _finalize_cancelled,
                    # а _on_complete вернёт задачу в очередь с прогрессом.
                    t.preempt_to_queue = True
                    t.stop()
                else:
                    # Потока нет — в очередь напрямую, progress сохраняем.
                    t.status = "pending"
                    t.queued = True
                preempted.append(t)
            task.reset_retry_backoff()
            task.status = "pending"
            task.queued = True
            task.error_message = ""
            task.session_expired = False
            task._stop_event.clear()
            task._pause_event.set()
            self._priority_ids.add(video_id)
        logger.info("start_now %s: задача в очереди с приоритетом, "
                    "вытеснено=%d", video_id, len(preempted))
        for t in preempted:
            self.emit("task_info_fetched", {"video_id": t.video_id, "task": t})
        self.emit("task_info_fetched", {"video_id": video_id, "task": task})
        self.save_state()
        self.start_worker()
        return True

    def queue_move(self, video_id: str, offset: int) -> bool:
        """Переставить queued-задачу на одну позицию вверх/вниз.

        Порядок очереди — порядок словаря tasks (воркер читает его каждый
        такт и пересчитывает queue_position), поэтому сдвиг делается
        перестановкой с соседом прямо в словаре. offset: -1 — вверх,
        +1 — вниз; у первой/последней позиции соседа нет.
        """
        moved = []
        with self._lock:
            queued_ids = [vid for vid, t in self.tasks.items()
                          if t.status == "pending" and t.queued]
            try:
                idx = queued_ids.index(video_id)
            except ValueError:
                return False
            new_idx = idx + offset
            if offset not in (-1, 1) or not 0 <= new_idx < len(queued_ids):
                return False
            other_id = queued_ids[new_idx]
            items = list(self.tasks.items())
            pos = {vid: i for i, (vid, _) in enumerate(items)}
            items[pos[video_id]], items[pos[other_id]] = (
                items[pos[other_id]], items[pos[video_id]])
            self.tasks.clear()
            self.tasks.update(items)
            # Приоритет «Загрузить немедленно» сильнее порядка словаря —
            # после ручной перестановки снимаем его с обеих задач.
            self._priority_ids.discard(video_id)
            self._priority_ids.discard(other_id)
            self._assign_queue_positions_locked()
            moved = [video_id, other_id]
        for vid in moved:
            t = self.tasks.get(vid)
            if t is not None:
                self.emit("task_info_fetched", {"video_id": vid, "task": t})
        self.save_state()
        return True

    @staticmethod
    def _remove_archive_id(video_id: str, *, strict=False) -> bool:
        """Убрать video_id из .download_archive.txt yt-dlp.

        Пока строка в архиве, yt-dlp молча пропускает повторную загрузку
        («has already been downloaded») — «Скачать заново» без этого
        мгновенно «завершалось» бы без скачивания. Перезапись атомарная
        (temp + os.replace), как в DownloadStateStore.
        """
        with _archive_lock:
            return DownloadEngine._rewrite_archive_without(video_id, strict=strict)

    @staticmethod
    def _rewrite_archive_without(video_id: str, *, strict: bool) -> bool:
        archive_file = app_paths.ARCHIVE_PATH
        if not archive_file.exists():
            return False
        try:
            lines = archive_file.read_text(encoding="utf-8").splitlines()
        except OSError as e:
            if strict:
                raise
            logger.warning("Не удалось прочитать архив загрузок %s: %s",
                           archive_file, e)
            return False
        kept = [
            ln for ln in lines
            if not (ln.split() and len(ln.split()) >= 2
                    and ln.split()[1] == video_id)
        ]
        if len(kept) == len(lines):
            return False  # строки и не было
        tmp_path = None
        try:
            archive_file.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(
                suffix=".tmp", prefix="archive_",
                dir=str(archive_file.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("\n".join(kept) + ("\n" if kept else ""))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, str(archive_file))
        except OSError as e:
            logger.warning("Не удалось переписать архив загрузок: %s", e)
            if tmp_path:
                try:
                    Path(tmp_path).unlink(missing_ok=True)
                except OSError:
                    pass
            if strict:
                raise
            return False
        logger.info("Видео %s убрано из архива загрузок (скачать заново)",
                    video_id)
        return True

    def re_download_task(self, video_id: str, *, auto_start: bool = False) -> bool:
        """Сбросить завершённое видео «как только что добавленное».

        Файл удаляется, строка видео убирается из архива yt-dlp, задача
        перезапрашивает метаданные (качество + аудиодорожки) и встаёт в
        pending с queued=False — точно как вставка ссылки при выключенной
        автозагрузке: выбери качество/дорожку, загрузка начнётся только
        по «Скачать». Возвращает True, если задача найдена и была
        завершена.
        """
        from pathlib import Path
        with self._lock:
            task = self.tasks.get(video_id)
            if not task or task.status != "completed":
                return False

        try:
            if not task.audio_only:
                self._remove_archive_id(video_id, strict=True)
            if task.file_path:
                Path(task.file_path).unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("Не удалось подготовить повторную загрузку %s: %s", video_id, exc)
            return False
        task.file_path = ""

        with self._lock:
            task.file_missing = False
            task.download_base = ""
            task.download_directory = ""
            task.progress = 0.0
            task.speed = 0.0
            task.downloaded_bytes = 0
            task.total_bytes = 0
            task.error_message = ""
            task.last_error = ""
            task.session_expired = False
            task.retry_attempt = 0
            task.retry_phase = ""
            task.stats_reset()
            task.segment_current = 0
            task.segment_progress = 0.0
            task.segment_downloaded = 0
            task.segment_total = 0
            task.is_merging = False
            task.merge_progress = 0.0
            # Как «только что добавили без автозагрузки»: задача ждёт
            # ПОЛЬЗОВАТЕЛЯ, а не слот — можно выбрать качество и дорожку,
            # затем нажать «Скачать». Автозагрузка игнорируется
            # (она только для добавляемых ссылок).
            task.queued = auto_start
            # Метаданные перезапрашиваются заново: у старых записей
            # audio_tracks мог быть пуст — «Заново» подтягивает свежие
            # списки качества и дорожек, как при добавлении новой ссылки.
            task.status = "fetching"
            task.queue_position = 0

        if auto_start:
            with self._lock:
                task.status = "pending"
            self.save_state()
            self.start_worker()
            self.emit("task_info_fetched", {"video_id": video_id, "task": task})
            return True

        # Фоновое повторное получение метаданных (завершится в pending,
        # queued=False — старт только по кнопке «Скачать»).
        threading.Thread(
            target=self._fetch_info_thread, args=(task, auto_start), daemon=True
        ).start()
        self.emit("task_info_fetched", {"video_id": video_id, "task": task})
        return True

    def remove_archive_entry(self, video_id: str) -> bool:
        """Убрать video_id из архива yt-dlp (.download_archive.txt).

        Публичная обёртка над _remove_archive_id для UI: вызывается при
        удалении записи задачи из списка. Пока строка в архиве, повторное
        добавление той же ссылки «завершается» мгновенно без скачивания
        («has already been downloaded») — и с удалённым файлом задача
        попадает в состояние «Файл удалён». Для задач, которых в архиве
        нет (недокачанные, audio_only), метод безвредно вернёт False.
        """
        return self._remove_archive_id(video_id)

    @staticmethod
    def analyze_repair(file_path: str):
        """Диагноз файла для диалога «Исправить» (прокси на Downloader)."""
        return Downloader.analyze_repair(file_path)

    def _publish_repair(self, task, source, result, path):
        """Only the current worker can publish to its original queue entry."""
        with self._lock:
            if (self.tasks.get(task.video_id) is not task or source is None
                    or self.tasks.get(task.repair_source_id) is not source
                    or source.status != "completed" or source.file_path != str(path)
                    or task._stop_event.is_set() or task.is_paused()
                    or media_repair.local_identity(path) != task.repair_identity):
                raise OSError(tr("Исходный файл изменился"))
            os.replace(result, path)
            task._published_source = source

    def repair_task(self, video_id: str, mode: str) -> bool:
        """Queue video ranges or an audio-only donor for a completed file."""
        if mode not in ("video", "audio"):
            return False
        with self._lock:
            src = self.tasks.get(video_id)
            if not src or src.status != "completed":
                return False
            src_path = getattr(src, "file_path", "") or ""
            if not src_path or not Path(src_path).is_file():
                return False
            key = f"{video_id}::repair"
            try:
                identity = media_repair.local_identity(Path(src_path))
            except OSError:
                return False
            task = self.tasks.get(key)
            if task is not None:
                if (task.status in ("downloading", "retrying")
                        or (task.status == "pending" and task.queued)):
                    return True
                if (task.status not in ("error", "cancelled", "pending")
                        or (task._thread and task._thread.is_alive())):
                    return False
                task._stop_event.clear()
                task._pause_event.set()
                task.status = "pending"
                task.error_message = task.media_stage = ""
                task.url = src.url
                task.duration = src.duration
            else:
                task = DownloadTask(
                    video_id=key, url=src.url, title=src.title, author=src.author,
                    duration=src.duration, thumbnail=src.thumbnail,
                    qualities=list(src.qualities or []), status="pending",
                    channel_url=src.channel_url or "",
                    subscriber_count=src.subscriber_count or 0,
                    channel_avatar_url=src.channel_avatar_url or "",
                )
            task.selected_quality = src.selected_quality or ""
            task.audio_tracks = src.audio_tracks or []
            task.audio_sizes = getattr(src, "audio_sizes", None) or []
            task.selected_audio_language = getattr(
                src, "selected_audio_language", "") or ""
            task.repair_video_only = mode == "video"
            task.repair_audio_only = mode == "audio"
            if task.repair_audio_only:
                task.audio_only_lang = getattr(src, "audio_only_lang", "") or ""
            # Связь с исходником: где файл и какую задачу обновлять.
            task.repair_identity = identity
            task.repair_source_path = src_path
            task.repair_source_id = video_id
            src.repair_feedback_code = ""

            task.queued = True
            self.tasks[key] = task

        logger.info("Ремонт файла %s: докачка %s-потока (%s)",
                    src_path, mode, key)
        self.start_worker()
        self.emit("task_info_fetched", {"video_id": key, "task": task})
        return True

    def download_audio_track(self, video_id: str, lang: str) -> Optional[DownloadTask]:
        """Скачать аудиодорожку отдельным файлом, не перекачивая видео.

        Создаёт ОТДЕЛЬНУЮ задачу (ключ '<video_id>::audio::<код>'), копируя
        метаданные исходной, с audio_only=True: скачивается только
        bestaudio[language^=<код>] без слияния и без записи в архив yt-dlp
        (иначе архив «видео уже скачано» заблокировал бы и дорожку).
        Возвращает новую задачу или None, если исходной нет/дорожка
        неизвестна.
        """
        with self._lock:
            src = self.tasks.get(video_id)
            if not src:
                return None
            tracks = getattr(src, "audio_tracks", None) or []
            if not any(t.get("code") == lang for t in tracks):
                return None
            key = f"{video_id}::audio::{lang}"
            existing = self.tasks.get(key)
            if existing is not None:
                # Дорожка уже в списке: если завершена — переигрываем заново,
                # иначе просто показываем существующую задачу.
                if existing.status == "completed":
                    existing.status = "pending"
                    existing.queued = True
                    existing.progress = 0.0
                    existing.file_path = ""
                    existing.stats_reset()
                self.start_worker()
                return existing
            task = DownloadTask(
                video_id=key,
                url=src.url,
                title=src.title,
                author=src.author,
                duration=src.duration,
                thumbnail=src.thumbnail,
                qualities=list(src.qualities or []),
                status="pending",
                channel_url=src.channel_url or "",
                subscriber_count=src.subscriber_count or 0,
                channel_avatar_url=src.channel_avatar_url or "",
            )
            task.audio_tracks = src.audio_tracks or []
            task.audio_sizes = getattr(src, "audio_sizes", None) or []
            task.selected_audio_language = lang
            task.audio_auto_lang = ""
            task.audio_only = True
            task.audio_only_lang = lang
            task.audio_source_id = video_id
            task.queued = True
            self.tasks[key] = task

        logger.info("Задача «дорожка отдельным файлом»: %s (язык %s)",
                    key, lang)
        self.start_worker()
        self.emit("task_info_fetched", {"video_id": key, "task": task})
        return task

    def _extract_video_id_from_url(self, url: str) -> str:
        """Извлечь ID видео из YouTube URL локально (без обращения к сети)."""
        # Делегирует общей классификации _youtube_video_id: те же формы
        # ссылок, что и в validate_video_url, — без расхождения логики.
        _, video_id = _youtube_video_id(url)
        return video_id or ""
    
    def _fetch_info_thread(self, task: DownloadTask, auto_start: bool):
        """Получить метаданные в фоновом потоке и обновить задачу.

        После смены task.video_id на «настоящий» из метаданных задача
        переезжает в self.tasks под новым ключом; строка таблицы хранит
        старый (локально извлечённый) ID. Чтобы UI обновил нужную строку,
        после блокировки эмитим task_info_fetched для ОБА ID — обработчик
        игнорирует ID, которого нет в engine.tasks.
        """
        try:
            video_id, info = self._fetch_video_info(task.url)
            old_id = task.video_id
            with self._lock:
                # Задача могла быть удалена пользователем
                if self._closing or self.tasks.get(old_id) is not task:
                    return
                # Обновляем video_id из метаданных (если был временным).
                # Служебные ключи (::copy, ::repair, ::audio, ::subs) сохраняют
                # свой id: иначе копия затёрла бы исходную задачу.
                if video_id and video_id != old_id and "::" not in old_id:
                    task.video_id = video_id
                    self.tasks[video_id] = task
                    del self.tasks[old_id]
                # Обновляем метаданные
                task.title = info.get('title', task.title)
                # Стабильное имя автора: uploader — это отображаемое имя, которое видит зритель
                task.author = info.get('uploader', '') or info.get('channel', '')
                task.duration = info.get('duration', 0) or 0
                # Live-трансляция: yt-dlp отдаёт 'is_live' / 'was_live'.
                # Вместо «Загрузки» с нулевым прогрессом ставим отдельный
                # статус ожидания и проверяем эфир периодически.
                live_status = str(info.get('live_status') or '')
                is_live_now = (live_status == 'is_live'
                               or bool(info.get('is_live')))
                task.live_status = live_status
                task.is_live = is_live_now
                task.thumbnail = info.get('thumbnail', '')
                task.thumbnail_variants = self._extract_thumbnail_variants(info)
                task.qualities = self._extract_qualities(info)
                # Аудиодорожки: языки, включая автодубляж. Нужны для выбора
                # дорожки (настройки/контекстное меню) и для построения
                # селектора формата с фильтром языка.
                task.audio_tracks = self._extract_audio_tracks(info)
                task.audio_sizes = self._extract_audio_sizes(info)
                task.audio_auto_lang = self._resolve_auto_audio_lang(task)
                task.available_subtitles = self._extract_subtitles(info)
                # Язык audio_only-задачи: явный выбор ещё не сделан — берём
                # авто-язык (настройки автодубляжа); пусто = оригинальная
                # дорожка. Подставляется в _get_audio_language() при старте.
                if getattr(task, 'audio_only', False) and not str(
                        task.selected_audio_language or '').strip():
                    # Язык audio_only-задачи ещё не выбран явно — берём
                    # авто-язык (настройки автодубляжа); пусто = оригинал.
                    # Явный выбор пользователя (selected_audio_language)
                    # НЕ перезаписывается: он должен пережить «Заново».
                    task.audio_only_lang = str(task.audio_auto_lang or '')
                # Метаданные канала
                task.filename_metadata = {
                    key: info.get(key) or ""
                    for key in ("uploader", "release_date", "playlist",
                                "playlist_index", "language", "fps")
                }
                task.filename_metadata["release_year"] = str(task.filename_metadata["release_date"])[:4]
                task.filename_metadata["tags"] = ", ".join(info.get("tags") or [])
                task.filename_metadata["category"] = ", ".join(info.get("categories") or [])
                task.upload_date = info.get("upload_date") or task.upload_date
                task.channel_url = info.get('uploader_url', '') or info.get('channel_url', '')
                task.subscriber_count = info.get('channel_follower_count', 0) or 0
                # Доп. информация приходит в том же ответе extract_info —
                # отдельных сетевых запросов нет. При выключенной галочке
                # оставляем поля пустыми: ячейка покажет кнопку загрузки.
                if self.config.get('extra_info_autoload', True):
                    self._apply_extra_info(task, info)
                # Аватар канала: yt-dlp не отдаёт для отдельных видео, оставляем пустым;
                # загрузка аватара будет реализована через отдельный кешер по channel_id
                task.channel_avatar_url = ''
                
                # Выбор качества по умолчанию из настроек
                task.selected_quality = self._default_quality(task.qualities)
                # queued: True — старт уже согласован (автозагрузка, повтор
                # или «Скачать» во время получения метаданных); False —
                # задача ждёт действия пользователя. Уже выставленный
                # При автоматической паузе сохраняем согласованный старт.
                if self.global_paused and not self.pause_reason:
                    auto_start = False
                    task.queued = False
                task.queued = task.queued or bool(auto_start)
                if is_live_now:
                    # Онлайн-трансляция ещё идёт: не «загрузка с 0%», а
                    # отдельное ожидание с периодической перепроверкой.
                    task.status = "waiting_live"
                    task.live_check_at = time.time() + self._live_check_interval()
                else:
                    task.status = "pending"

            # Уведомляем UI о готовности. Если ID изменился — для строки
            # таблицы нужен СТАРЫЙ ID (под ним она и создана), поэтому
            # эмитим сигнал и для обоих, обработчик пропустит несуществующие.
            self.emit("task_info_fetched", {"video_id": task.video_id, "task": task})
            if old_id and old_id != task.video_id:
                self.emit("task_info_fetched", {"video_id": old_id, "task": task})

            if is_live_now:
                logger.info("Обнаружена онлайн-трансляция %s — ждём окончания эфира",
                            task.video_id)
                self.emit("live_detected", {"video_id": task.video_id})
            if is_live_now or task.queued:
                self.start_worker()

        except Exception as e:
            error_message = str(e)
            pause_reason = _youtube_queue_pause_reason(error_message)
            with self._lock:
                current_task = self.tasks.get(task.video_id) is task
                if current_task:
                    task.add_log_entry("metadata_error", error=error_message)
                    task.status = "error"
                    task.error_message = error_message
                    task.session_expired = _is_session_expired_error(error_message)
                    task.age_restricted = _is_age_restricted_error(error_message)
            if current_task and pause_reason:
                self.pause_all(reason=pause_reason)
            self.emit("task_info_fetched", {"video_id": task.video_id, "task": task})
        finally:
            self.save_state()

    @staticmethod
    def _upgrade_frame_url(frame_name: str, url: str) -> str:
        """Поднять разрешение автоматического кадра (0..3).

        YouTube отдаёт авто-кадры 1-3 крошечными (120x90, ~2 КБ) — в
        галерее на плитке 240x135 они выглядят размытыми. У того же кадра
        существуют версии крупнее: vi/<id>/hq<N>.jpg (480x360) и
        vi/<id>/maxres<N>.jpg (1280x720). Проверяем кандидатов HEAD-
        запросом (404 — кадра в этом разрешении нет) и возвращаем первый
        существующий; при ошибке сети — исходный URL.

        Вызывается только из фоновых потоков получения метаданных.
        """
        if not frame_name.isdigit() or frame_name not in ('0', '1', '2', '3'):
            return url
        try:
            import requests
            base = url.rsplit('/', 1)[0]
            for cand in (f'maxres{frame_name}.jpg', f'hq{frame_name}.jpg'):
                test = f'{base}/{cand}'
                try:
                    # HEAD-проба — тоже подключение к сайту: проходит через
                    # общий лимит одновременных подключений.
                    with site_limiter.connection():
                        if self.config.request("HEAD", test, timeout=5).status_code == 200:
                            return test
                except requests.RequestException:
                    continue
        except Exception:
            pass
        return url

    @staticmethod
    def _extract_thumbnail_variants(info: dict) -> List[Dict]:
        """Извлечь уникальные варианты превью из info_dict.

        yt-dlp отдаёт info['thumbnails'] — список, где каждая запись описывает
        ОДИН кадр (по умолчанию 'default', либо автоматические кадры 0..3)
        в нескольких разрешениях (mq/hq/sd/maxres) и форматах (jpeg/webp).
        Кадры группируются по «костяку» URL (vi/<id>/<frame> без расширения
        и query-хвоста); для каждого кадра выбирается изображение с
        наибольшей площадью (width*height) — обычно это maxres. Итог:
        обычно 4 разных изображения (default + авто-кадры 0..3), меньше —
        если у видео нет дополнительных кадров.
        Возвращает список словарей (отсортировано: default первым):
          {"name": "default"|"0"|"1"|..., "url": ..., "width": N, "height": N}
        """
        import re
        entries = info.get('thumbnails') or []
        by_frame = {}
        for t in entries:
            url = (t.get('url') or '').strip()
            if not url:
                continue
            width = t.get('width') or 0
            height = t.get('height') or 0
            # Костяк кадра: убираем query-хвост, затем расширение, затем
            # префикс качества (mq/hq/sd/maxres).
            # '.../vi/dQw4w9WgXcQ/maxresdefault.jpg' -> 'default'
            # '.../vi/dQw4w9WgXcQ/hq720.webp'      -> '720'
            # '.../vi/dQw4w9WgXcQ/3.jpg'           -> '3'
            clean = url.split('?')[0]
            stem = re.sub(r'\.(jpg|jpeg|webp|png)$', '', clean, flags=re.I)
            raw_name = stem.rsplit('/', 1)[-1]
            # Нормализуем имя кадра:
            #   default/hqdefault/sddefault/maxresdefault -> 'default'
            #   hq1/mq2/sd3 (кадр + префикс качества)    -> '1'/'2'/'3'
            #   mqdefault/sddefault/hqdefault             -> 'default' (уже выше)
            #   0..9                                      -> как есть
            if raw_name in ('default', 'hqdefault', 'sddefault', 'maxresdefault',
                           'mqdefault'):
                frame_name = 'default'
            else:
                # (mq|hq|sd|maxres)?NNN — числовой кадр с опциональным префиксом
                # качества: hq1 -> '1', hq720 -> '720', mqdefault уже выше.
                m = re.match(r'^(?:mq|hq|sd|maxres)?(\d+)$', raw_name)
                if m:
                    frame_name = m.group(1)
                else:
                    # Непознанное имя — оставляем как есть, чтобы не терять вариант.
                    frame_name = raw_name
            cur = by_frame.get(frame_name)
            if cur is None or (width * height) > (cur['width'] * cur['height']):
                by_frame[frame_name] = {
                    'name': frame_name,
                    'url': clean,
                    'width': width,
                    'height': height,
                }
            elif width > cur['width'] and height > cur['height']:
                cur['width'] = width
                cur['height'] = height

        # Поднять разрешение авто-кадров (1-3 отдаются 120x90 — в галерее
        # размыто; существуют hq/maxres версии того же кадра)
        for item in by_frame.values():
            item['url'] = DownloadEngine._upgrade_frame_url(item['name'], item['url'])

        def sort_key(item):
            n = item['name']
            if n == 'default':
                return (0, 0, n)
            # Численные кадры (0..3) — по номеру; прочее — по имени
            if n.isdigit():
                return (1, int(n), n)
            return (2, 0, n)
        variants = sorted(by_frame.values(), key=sort_key)
        return variants
    
    @staticmethod
    def _extract_audio_tracks(info: dict) -> List[Dict]:
        """Извлечь доступные аудиодорожки (языки, включая автодубляж).

        Дорожка автоперевода — это обычный аудио-формат yt-dlp с полем
        language; YouTube отдаёт по одной дорожке на язык в двух кодеках
        (m4a/140-N и webm/251-N). Оригинальная дорожка отличается
        language_preference > 0 и пометкой «original (default)» в
        format_note. Один язык попадает в результат один раз.

        Возвращает [{code, name, original, sizes}, ...] — оригинал первым.
        sizes — известные размеры потоков дорожки (два кодека дают
        разные размеры; для оценки показываем максимум).
        """
        tracks = {}
        sizes_by_lang = {}
        for f in info.get('formats', []):
            vcodec = (f.get('vcodec') or 'none').lower()
            acodec = (f.get('acodec') or 'none').lower()
            lang = f.get('language') or ''
            if vcodec in ('none', 'unknown', '') and acodec not in ('none', 'unknown', '') and lang:
                fmt_size = int(f.get('filesize') or f.get('filesize_approx') or 0)
                if fmt_size > 0:
                    sizes_by_lang.setdefault(lang, set()).add(fmt_size)
                is_original = bool(
                    (f.get('language_preference') or 0) > 0
                    or 'original' in (f.get('format_note') or '').lower()
                )
                entry = tracks.get(lang)
                if entry is None:
                    tracks[lang] = {
                        'code': lang,
                        'name': audio_language_display(lang),
                        'original': is_original,
                    }
                elif is_original and not entry['original']:
                    # кодек-двойник той же дорожки принёс пометку оригинала
                    entry['original'] = True
        for lang, entry in tracks.items():
            entry['sizes'] = sorted(sizes_by_lang.get(lang, ()))
        return sorted(tracks.values(),
                       key=lambda t: (not t['original'], t['name']))

    @staticmethod
    def _extract_audio_sizes(info: dict) -> List[int]:
        """Размеры всех аудиоформатов видео (только звук), по возрастанию.

        Не зависит от языковых меток: страховка для оценки размера
        «Только аудио» у видео, где дорожки без language.
        """
        sizes = set()
        for f in info.get('formats', []):
            vcodec = (f.get('vcodec') or 'none').lower()
            acodec = (f.get('acodec') or 'none').lower()
            if vcodec in ('none', 'unknown', '') and acodec not in ('none', 'unknown', ''):
                fmt_size = int(f.get('filesize') or f.get('filesize_approx') or 0)
                if fmt_size > 0:
                    sizes.add(fmt_size)
        return sorted(sizes)

    @staticmethod
    def _extract_subtitles(info: dict) -> List[Dict]:
        """Извлечь доступные субтитры (ручные + автогенерация)."""
        subs = {}
        for lang, variants in (info.get('subtitles') or {}).items():
            exts = []
            if isinstance(variants, list):
                exts = sorted({v.get('ext', '') for v in variants if v.get('ext')})
            subs[lang] = {
                'code': lang,
                'name': audio_language_display(lang),
                'auto': False,
                'exts': exts or ['srt', 'vtt'],
            }
        for lang, variants in (info.get('automatic_captions') or {}).items():
            if lang not in subs:
                exts = []
                if isinstance(variants, list):
                    exts = sorted({v.get('ext', '') for v in variants if v.get('ext')})
                subs[lang] = {
                    'code': lang,
                    'name': audio_language_display(lang),
                    'auto': True,
                    'exts': exts or ['srt', 'vtt'],
                }
        return sorted(subs.values(), key=lambda s: (s['auto'], s['name']))

    def download_subtitles(self, video_id: str, lang: str) -> Optional[DownloadTask]:
        """Скачать субтитры отдельной задачей (без видео)."""
        with self._lock:
            src = self.tasks.get(video_id)
            if not src:
                return None
            available = getattr(src, "available_subtitles", None) or []
            if not any(s.get("code") == lang for s in available):
                return None
            key = f"{video_id}::subs::{lang}"
            existing = self.tasks.get(key)
            if existing is not None:
                if existing.status == "completed":
                    existing.status = "pending"
                    existing.queued = True
                    existing.progress = 0.0
                    existing.file_path = ""
                    existing.stats_reset()
                self.start_worker()
                return existing
            task = DownloadTask(
                video_id=key,
                url=src.url,
                title=src.title,
                author=src.author,
                duration=src.duration,
                thumbnail=src.thumbnail,
                qualities=list(src.qualities or []),
                status="pending",
                channel_url=src.channel_url or "",
                subscriber_count=src.subscriber_count or 0,
                channel_avatar_url=src.channel_avatar_url or "",
            )
            task.available_subtitles = src.available_subtitles or []
            task.subtitles_only = True
            task.subtitles_target_lang = lang
            task.audio_source_id = video_id
            task.queued = True
            self.tasks[key] = task
        logger.info("Задача субтитры: %s (язык %s)", key, lang)
        self.start_worker()
        self.emit("task_info_fetched", {"video_id": key, "task": task})
        return task

    def download_subtitles_vot(self, video_id: str, lang: str = "auto") -> Optional[DownloadTask]:
        """Скачать субтитры VOT (Яндекс) для видео без субтитров YouTube."""
        with self._lock:
            src = self.tasks.get(video_id)
            if not src or "::" in video_id:
                return None
            key = f"{video_id}::subs::vot"
            existing = self.tasks.get(key)
            if existing is not None:
                if existing.status in ("completed", "error", "cancelled", "paused"):
                    existing.status = "pending"
                    existing.progress = 0.0
                    existing.file_path = ""
                    existing.error_message = ""
                    existing.subtitle_files = {}
                    existing.stats_reset()
                existing.queued = True
                self.start_worker()
                self.emit("task_info_fetched", {"video_id": key, "task": existing})
                return existing
            task = DownloadTask(
                video_id=key,
                url=src.url,
                title=src.title,
                author=src.author,
                duration=src.duration,
                thumbnail=src.thumbnail,
                qualities=list(src.qualities or []),
                status="pending",
                channel_url=src.channel_url or "",
                subscriber_count=src.subscriber_count or 0,
                channel_avatar_url=src.channel_avatar_url or "",
            )
            task.subtitles_only = True
            task.vot_subtitles = True
            task.subtitles_target_lang = str(lang or "").strip() or "auto"
            task.audio_source_id = video_id
            task.queued = True
            self.tasks[key] = task
        logger.info("Задача субтитры VOT: %s (язык %s)",
                    key, task.subtitles_target_lang)
        self.start_worker()
        self.emit("task_info_fetched", {"video_id": key, "task": task})
        return task

    def _resolve_auto_audio_lang(self, task: DownloadTask) -> str:
        """Язык аудио, который выберут НАСТРОЙКИ для этой задачи (или '').

        Возвращает код дорожки из task.audio_tracks, чей базовый язык
        совпадает с audio_language.preferred (ru совпадает и с ru-RU).
        Пусто, если автодубляж выключен или дорожки на этом языке нет —
        тогда будет скачан оригинал.
        """
        if not self.config.get('audio_language.auto_dub', False):
            return ""
        preferred = str(self.config.get('audio_language.preferred', '') or '')
        if not preferred:
            return ""
        base = preferred.split('-')[0].lower()
        for t in task.audio_tracks or []:
            if str(t.get('code', '')).split('-')[0].lower() == base:
                return t.get('code', '')
        return ""

    def refresh_audio_auto_lang(self):
        """Пересчитать audio_auto_lang всем задачам (настройки изменились).

        Вызывается после сохранения настроек, чтобы колонка «Качество»
        не показывала устаревший язык для ещё не начатых загрузок.
        """
        try:
            with self._lock:
                tasks = list(self.tasks.values())
            for task in tasks:
                task.audio_auto_lang = self._resolve_auto_audio_lang(task)
        except Exception as e:
            logger.warning("Не удалось обновить язык аудио: %s", e)

    def _default_quality(self, qualities: List[Dict]) -> str:
        """Выбрать качество по умолчанию: лучшее из доступных, но не выше максимального порога из настроек."""
        if not qualities:
            return ""
        
        max_res = self.config.get('max_resolution', '1080p')
        max_height = 1080
        if 'p' in max_res:
            try:
                max_height = int(max_res.replace('p', ''))
            except ValueError:
                max_height = 1080
        
        # qualities отсортированы по убыванию; берём первый <= максимального порога
        for q in qualities:
            if q['height'] <= max_height:
                return q['quality']
        
        # Если ничего не подходит (все выше лимита) — берём наименьшее доступное
        return qualities[-1]['quality']
    
    def _fetch_video_info(self, url: str):
        """Получить метаданные видео через yt-dlp с таймаутом."""
        logger.info("Получение метаданных: %s", url)
        opts = {
            'quiet': True,
            'no_warnings': True,
            'extract_flat': False,
            'noplaylist': True,
            'socket_timeout': 30,
            'retries': 2,
            # JavaScript runtime для извлечения подписей YouTube
            **_yt_dlp_runtime_options(),
        }

        opts['proxy'] = self.config.get_proxy_args()

        # Куки снапшота: метаданные видео с проверкой «не бот» тоже
        # требуют сессию. Копия создаётся на один вызов и удаляется
        # сразу после него.
        cookie_copy = _make_cookie_copy()
        if cookie_copy is not None:
            opts['cookiefile'] = str(cookie_copy)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl, site_limiter.connection():
                info = ydl.extract_info(url, download=False)
        except Exception as e:
            logger.error(f"Error fetching video info for {url}: {e}")
            raise
        finally:
            _drop_cookie_copy(cookie_copy)
        # Разбор info — только после успешного extract_info: в finally
        # переменной ещё нет, а return оттуда подменил бы настоящую
        # ошибку на «cannot access local variable 'info'».
        video_id = info.get('id', '')
        logger.info("Метаданные получены: %s (кадров превью: %s)",
                    video_id, len(info.get('thumbnails') or []))
        return video_id, info
    
    def _extract_qualities(self, info: dict) -> List[Dict]:
        """Извлечь доступные качества видео."""
        formats = info.get('formats', [])
        qualities = []
        seen_resolutions = set()

        # Размеры ВСЕХ потоков: для одного разрешения YouTube отдаёт
        # несколько кодеков (avc1/vp9/av01) с разными размерами, а yt-dlp
        # может скачать любой из них. Список нужен, чтобы распознавать
        # уже полностью скачанные .part-файлы (см. _promote_complete_parts).
        # ВАЖНО: собираем размеры и у форматов БЕЗ height (аудио) — иначе
        # полный аудио-.part никогда не распознаётся как готовый.
        all_sizes = set()
        sizes_by_height = {}
        for f in formats:
            fmt_size = int(f.get('filesize') or f.get('filesize_approx') or 0)
            if fmt_size <= 0:
                continue
            all_sizes.add(fmt_size)
            height = f.get('height')
            if height:
                sizes_by_height.setdefault(height, set()).add(fmt_size)

        for f in formats:
            height = f.get('height')
            if not height:
                continue
            
            if height in seen_resolutions:
                continue
            
            seen_resolutions.add(height)
            quality_str = f"{height}p"
            if f.get('fps') and f['fps'] > 30:
                quality_str += f" @ {int(f['fps'])}fps"
            
            qualities.append({
                'quality': quality_str,
                'height': height,
                'url': f.get('url', ''),
                'ext': f.get('ext', 'mp4'),
                'size': f.get('filesize', 0),
                'sizes': sorted(sizes_by_height.get(height, ())),
                # Размеры всех форматов (видео+аудио): для распознавания
                # полных аудио-.part в _promote_complete_parts.
                'all_sizes': sorted(all_sizes),
                'abr': f.get('abr', 0),  # audio bitrate
                'vbr': f.get('vbr', 0)  # video bitrate
            })
        
        # Отсортировать по убыванию качества
        qualities.sort(key=lambda x: x['height'], reverse=True)
        return qualities

    @staticmethod
    def _apply_extra_info(task: DownloadTask, info: dict):
        """Заполнить доп. информацию задачи из info_dict yt-dlp.

        Вызывается из фоновых потоков (под блокировкой движка): при
        автозагрузке в _fetch_info_thread, при обновлении превью и при
        явном запросе доп. информации (refresh_extra_info).
        """
        task.view_count = int(info.get('view_count') or 0)
        task.like_count = int(info.get('like_count') or 0)
        task.comment_count = int(info.get('comment_count') or 0)
        # timestamp (unix) точнее, чем upload_date: содержит время публикации.
        task.upload_timestamp = int(
            info.get('timestamp') or info.get('release_timestamp') or 0)
        task.upload_date = info.get('upload_date') or ''
        task.description = info.get('description') or ''
        task.extra_info_loaded = True

    def refresh_extra_info(self, video_id: str) -> bool:
        """Получить доп. информацию о видео (просмотры, лайки, комментарии,
        дату публикации, описание) фоновым запросом.

        Используется кнопкой «Загрузить доп. инфо» в ячейке «Дополнительно»
        и пунктом контекстного меню — им же можно ОБНОВИТЬ уже загруженные
        данные. Не трогает статус/прогресс активной загрузки.

        Возвращает True, если задача найдена и запущен фоновый fetch.
        """
        with self._lock:
            task = self.tasks.get(video_id)
            if not task:
                return False
        threading.Thread(
            target=self._refresh_extra_info_thread, args=(task,), daemon=True
        ).start()
        return True

    def _refresh_extra_info_thread(self, task: DownloadTask):
        """Фоновое обновление доп. информации задачи."""
        logger.info("Обновление доп. информации: %s", task.video_id)
        try:
            _info_video_id, info = self._fetch_video_info(task.url)
            with self._lock:
                # Задача могла быть удалена — выходим тихо
                if task.video_id not in self.tasks:
                    return
                self._apply_extra_info(task, info)
            # UI обновится через task_info_fetched
            self.emit("task_info_fetched", {"video_id": task.video_id, "task": task})
        except Exception as e:
            logger.warning("Не удалось обновить доп. информацию %s: %s",
                           task.video_id, e)
            self.emit("extra_info_failed", {"video_id": task.video_id})

    def refresh_preview_info(self, video_id: str) -> bool:
        """Обновить ТОЛЬКО превью задачи (и все его варианты).

        Пункт «Обновить превью» контекстного меню не трогает больше
        ничего: ни качество, ни аудиодорожки, ни канал, ни доп.информацию —
        для них есть свои пункты («Обновить информацию о качестве и
        аудио», «Обновить информацию о канале», «Обновить доп.
        информацию»). Не трогает статус/прогресс активной загрузки.

        Возвращает True, если задача найдена и запущен фоновый fetch.
        """
        with self._lock:
            task = self.tasks.get(video_id)
            if not task:
                return False
        threading.Thread(
            target=self._refresh_preview_info_thread, args=(task,), daemon=True
        ).start()
        return True

    def _refresh_preview_info_thread(self, task: DownloadTask):
        """Фоновое обновление ПРЕВЬЮ задачи: thumbnail + варианты кадров."""
        logger.info("Обновление превью: %s", task.video_id)
        try:
            info_video_id, info = self._fetch_video_info(task.url)
            with self._lock:
                # Задача могла быть удалена — выходим тихо
                if task.video_id not in self.tasks:
                    return
                task.thumbnail = info.get('thumbnail', task.thumbnail) or task.thumbnail
                task.thumbnail_variants = self._extract_thumbnail_variants(info)
            # UI обновится через task_info_fetched (превью, сетку и т.д.)
            logger.info("Превью обновлено: %s (вариантов: %s)",
                        task.video_id, len(task.thumbnail_variants or []))
            self.emit("task_info_fetched", {"video_id": task.video_id, "task": task})
        except Exception as e:
            logger.warning("Не удалось обновить превью %s: %s", task.video_id, e)
            # UI: показать «Не удалось обновить превью» в ячейке превью
            self.emit("preview_refresh_failed", {"video_id": task.video_id})

    def refresh_channel_info(self, video_id: str) -> bool:
        """Обновить ТОЛЬКО данные канала задачи: имя, URL, подписчики.

        Пункт «Обновить информацию о канале» контекстного меню. Аватар
        качается на стороне UI (avatar_cache, force). Возвращает True,
        если задача найдена и запущен фоновый fetch.
        """
        with self._lock:
            task = self.tasks.get(video_id)
            if not task:
                return False
        threading.Thread(
            target=self._refresh_channel_info_thread, args=(task,), daemon=True
        ).start()
        return True

    def _refresh_channel_info_thread(self, task: DownloadTask):
        """Фоновое обновление данных канала задачи."""
        logger.info("Обновление данных канала: %s", task.video_id)
        try:
            _info_video_id, info = self._fetch_video_info(task.url)
            with self._lock:
                if task.video_id not in self.tasks:
                    return
                task.author = info.get('uploader', task.author) or task.author
                task.channel_url = (info.get('uploader_url') or task.channel_url or '')
                task.subscriber_count = (info.get('channel_follower_count')
                                         or task.subscriber_count)
            self.emit("task_info_fetched", {"video_id": task.video_id, "task": task})
        except Exception as e:
            logger.warning("Не удалось обновить данные канала %s: %s",
                           task.video_id, e)
            self.emit("preview_refresh_failed", {"video_id": task.video_id})

    def refresh_quality_info(self, video_id: str) -> bool:
        """Обновить ТОЛЬКО данные о качестве и аудиодорожках задачи.

        Пункт «Обновить информацию о качестве и аудио»: перезапрашивает
        метаданные и заполняет qualities / audio_tracks. Нужен для старых
        записей, у которых список дорожек пуст (метаданные получены до
        извлечения дорожек), — видео при этом не трогается. Выбор
        пользователя сохраняется, если выбранное качество ещё доступно.

        Возвращает True, если задача найдена и запущен фоновый fetch.
        """
        with self._lock:
            task = self.tasks.get(video_id)
            if not task:
                return False
        threading.Thread(
            target=self._refresh_quality_info_thread, args=(task,), daemon=True
        ).start()
        return True

    def _refresh_quality_info_thread(self, task: DownloadTask):
        """Фоновое обновление качества и аудиодорожек задачи."""
        logger.info("Обновление качества/аудио: %s", task.video_id)
        try:
            _info_video_id, info = self._fetch_video_info(task.url)
            with self._lock:
                if task.video_id not in self.tasks:
                    return
                task.qualities = self._extract_qualities(info)
                task.audio_tracks = self._extract_audio_tracks(info)
                task.audio_sizes = self._extract_audio_sizes(info)
                if not task.selected_audio_language:
                    task.audio_auto_lang = self._resolve_auto_audio_lang(task)
                # Выбор качества не сбрасываем, если оно ещё доступно
                if task.selected_quality and not any(
                    q.get('quality') == task.selected_quality for q in task.qualities
                ):
                    task.selected_quality = self._default_quality(task.qualities)
            self.emit("task_info_fetched", {"video_id": task.video_id, "task": task})
        except Exception as e:
            logger.warning("Не удалось обновить качество/аудио %s: %s",
                           task.video_id, e)
            self.emit("quality_info_failed", {"video_id": task.video_id})

    def delete_partial_files(self, task: DownloadTask) -> None:
        """Удалить .part и временные файлы задачи; чужие файлы не трогаем."""
        try:
            base = download_base_name(task, self.config)
            siblings = [download_base_name(other, self.config) for other in self.tasks.values()
                        if other is not task]
            directory = Path(task.download_directory or self.config.get_download_dir())
            for path in directory.iterdir():
                if (path.is_file() and not path.is_symlink()
                        and is_task_partial(path.name, base)
                        and not any(is_task_partial(path.name, name) for name in siblings)):
                    path.unlink(missing_ok=True)
        except (OSError, KeyError, ValueError) as error:
            app_logger.background(f"Не удалось очистить временные файлы: {error}")

    def set_temporary_speed_limit(self, enabled: bool):
        """Включить/выключить ВРЕМЕННОЕ ограничение скорости (улитка).

        Состояние живёт только в текущей сессии и НЕ пишется в конфиг:
        глобальный лимит из настроек продолжает работать независимо.
        """
        self._temporary_speed_limit_on = bool(enabled)
        self.reset_retry_backoff()
        # Сбрасываем расписание полосы: старые слоты могли быть заняты под
        # предыдущий лимит (особенно при уменьшении или включении улитки).
        self.speed_controller.reset()
        logger.info(
            "Временное ограничение скорости %s (глобальный лимит: %s)",
            tr("включено") if enabled else tr("выключено"),
            self.config.get("global_speed_limit_bps", 0),
        )

    def get_current_speed_bps(self) -> float:
        """Фактическая суммарная скорость всех загрузок за последнюю 1с."""
        return self.speed_controller.sample_speed_bps()

    def get_effective_speed_limit_bps(self) -> int:
        """Итоговый лимит (байты/сек) с учётом текущего состояния улитки.

        Читается в момент построения opts yt-dlp: Config остаётся единственным
        источником значений, движок знает только флаг «временный включён».
        """
        return self.config.get_effective_speed_limit_bps(
            self._temporary_speed_limit_on)
    

    def get_stats(self) -> Dict:
        """Получить статистику загрузок."""
        completed = [t for t in self.tasks.values() if t.status == "completed"]
        total_seconds = sum(t.duration for t in completed)

        # Топ каналов по суммарной длительности скачанных видео:
        # [(имя автора, число видео, суммарные секунды), ...], максимум 5.
        per_author = {}
        for t in completed:
            name = (t.author or "").strip() or tr("Без канала")
            count, secs = per_author.get(name, (0, 0))
            per_author[name] = (count + 1, secs + t.duration)
        top_authors = sorted(
            ((name, c, s) for name, (c, s) in per_author.items()),
            key=lambda item: item[2], reverse=True,
        )[:5]

        return {
            'total_downloaded': self.total_downloaded_count,
            'total_hours': total_seconds / 3600,
            'total_seconds': total_seconds,
            'top_authors': top_authors,
            'completed_tasks': len(completed),
            'active_tasks': self._active_count
        }

    def request_state_save(self):
        with self._lock:
            self._state_dirty = True
            if self._state_save_thread and self._state_save_thread.is_alive():
                return
            self._state_save_thread = threading.Thread(target=self._flush_state_changes, daemon=True)
            self._state_save_thread.start()

    def _flush_state_changes(self):
        time.sleep(0.1)
        while True:
            with self._lock:
                if not self._state_dirty:
                    self._state_save_thread = None
                    return
                self._state_dirty = False
            self.save_state()

    def save_state(self):
        """Сохранить текущее состояние всех активных задач."""
        try:
            with self._state_save_lock:
                with self._lock:
                    tasks_snapshot = dict(self.tasks)
                    engine_flags = {"_global_paused": self.global_paused,
                                    "_pause_reason": self.pause_reason}
                self._state_store.save(tasks_snapshot, engine_flags)
        except Exception as e:
            logger.warning("Не удалось сохранить состояние загрузок: %s", e)

    @staticmethod
    def _load_archive_ids() -> set:
        """Прочитать .download_archive.txt yt-dlp и вернуть множество video_id.

        yt-dlp записывает строку 'youtube VIDEOID' только после успешного
        завершения загрузки, поэтому архив — надёжный признак «скачано».
        """
        archive_file = app_paths.ARCHIVE_PATH
        ids = set()
        try:
            if archive_file.exists():
                with open(archive_file, "r", encoding="utf-8") as f:
                    for line in f:
                        parts = line.strip().split()
                        if len(parts) >= 2:
                            ids.add(parts[1])
        except OSError as e:
            logger.warning("Не удалось прочитать архив загрузок %s: %s", archive_file, e)
        return ids

    @staticmethod
    def _resolve_completed_file(saved_file_path: str, download_dir: Path) -> Optional[str]:
        """Найти финальный файл задачи на диске. Возвращает путь или None.

        Порядок поиска:
        1. Точный сохранённый путь.
        2. То же имя файла в текущей папке загрузок (папка могла измениться).
        3. Перебор известных расширений (.mp4/.webm/.mkv/.mp4.webm) от
           базового имени без расширения (yt-dlp может дать двойное .mp4.webm).
        4. Сканирование папки: сравнение базовых имён, очищенных от эмодзи
           (настройка remove_emojis могла измениться между запусками).
        """
        if not saved_file_path:
            return None
        if Path(saved_file_path).exists():
            return saved_file_path

        alt_path = download_dir / Path(saved_file_path).name
        if alt_path.exists():
            return str(alt_path)

        base_name = strip_video_ext(alt_path.name)

        # Точные кандидаты: исходное имя и имя без эмодзи
        for cand_base in (base_name, clean_emojis(base_name)):
            for ext in KNOWN_VIDEO_EXTS:
                candidate = download_dir / f"{cand_base}{ext}"
                if candidate.exists():
                    return str(candidate)

        # Сканирование папки с нечувствительностью к эмодзи
        if download_dir.exists():
            target = clean_emojis(base_name)
            for f in download_dir.iterdir():
                if not f.is_file():
                    continue
                if clean_emojis(strip_video_ext(f.name)) == target:
                    return str(f)
        return None

    def restore_state(self, *, notify=True):
        """Восстановить задачи из сохранённого состояния при запуске.

        - Если файл полностью скачан (status=='completed' или progress>=100) и
          существует на диске → помечаем как completed.
        - Если файл частично скачан (есть .part или progress>0) → ставим в
          downloading для автоматического возобновления с сохранённого места.
        - Остальные активные задачи → pending для перезапуска.
        """
        items = self._state_store.load()
        # Флаг общей паузы переживает перезапуск: после рестарта очередь
        # и активные загрузки остаются замороженными до «Продолжить все».
        self.global_paused = bool(self._state_store.engine_flags.get(
            "_global_paused", False))
        self.pause_reason = ""
        if self.global_paused:
            reason = self._state_store.engine_flags.get("_pause_reason")
            if isinstance(reason, str) and reason in _QUEUE_PAUSE_MESSAGES:
                self.pause_reason = reason
            logger.info("Восстановлено состояние общей паузы")
        restored = 0
        resumed = 0
        verified_completed = 0
        download_dir = Path(self.config.get_download_dir())
        # Архив yt-dlp (.download_archive.txt) — авторитетный источник
        # «скачано до конца»: id попадает туда только после успешной загрузки.
        archive_ids = self._load_archive_ids()

        for data in items:
            try:
                video_id = data.get("video_id")
                url = data.get("url")
                if not video_id or not url:
                    continue
                # Не перезаписывать существующие задачи
                if video_id in self.tasks:
                    continue

                saved_status = data.get("status", "pending")
                saved_progress = float(data.get("progress") or 0.0)
                saved_file_path = data.get("file_path", "")

                # Определяем итоговый статус после проверки файла
                final_status = "pending"
                error_message = data.get("error_message", "")
                # Файл завершённой задачи отсутствует на диске (удалён вручную):
                # статус остаётся completed (архив yt-dlp всё равно не даст
                # перекачать), но UI честно показывает «Файл удалён».
                completed_file_missing = False

                in_archive = video_id in archive_ids
                if in_archive or saved_status == "completed":
                    # Ищем финальный файл на диске (учитывая двойные расширения
                    # вида .mp4.webm и разницу в эмодзи из-за настройки remove_emojis).
                    resolved_path = self._resolve_completed_file(saved_file_path, download_dir)
                    if resolved_path:
                        final_status = "completed"
                        saved_file_path = resolved_path
                        saved_progress = 100.0
                        verified_completed += 1
                    elif in_archive:
                        # Видео в архиве yt-dlp — оно было скачано до конца.
                        # Повторный запуск yt-dlp его всё равно пропустит,
                        # поэтому честно помечаем завершённым.
                        final_status = "completed"
                        saved_progress = 100.0
                        verified_completed += 1
                        completed_file_missing = True
                    else:
                        # Файл удалён и в архиве нет — нужно скачать заново
                        final_status = "pending"
                        saved_progress = 0.0
                        error_message = ""
                elif saved_status in ("downloading", "paused", "retrying"):
                    # Пауза остаётся паузой и после перезапуска: пользователь
                    # сам решит, продолжать ли. Только активные задачи, у которых
                    # был живой поток, авто-возобновляются с докачкой.
                    keep_paused = saved_status == "paused"
                    # Проверяем наличие частичного файла (.part).
                    # ВАЖНО: yt-dlp называет временные файлы
                    # '<base>.<format_id>.<ext>.part', а не '<final>.part',
                    # поэтому ищем по префиксу базового имени (без расширения).
                    # saved_file_path у активной задачи часто пуст (заполняется
                    # только при завершении) — тогда ориентируемся на прогресс.
                    part_found = False
                    if saved_file_path:
                        base = strip_video_ext(Path(saved_file_path).name)
                        if base:
                            try:
                                part_found = any(
                                    p.name.startswith(base + ".")
                                    and p.name.endswith((".part", ".fpart", ".ytdl"))
                                    for p in download_dir.iterdir() if p.is_file()
                                )
                            except OSError as e:
                                logger.warning(
                                    "Не удалось просканировать папку загрузок "
                                    "при восстановлении %s: %s", video_id, e,
                                )
                    if not part_found and saved_file_path:
                        # Фолбэк: старая проверка (на случай одиночного
                        # прогресс-файла без format_id в имени).
                        if Path(saved_file_path + ".part").exists():
                            part_found = True
                    if keep_paused:
                        # Пауза переживает перезапуск: сохраняем её вместе с
                        # прогрессом и статистикой, ждём «Продолжить» от юзера.
                        final_status = "paused"
                    elif part_found or saved_progress > 0:
                        # Есть частичный файл — возобновляем загрузку
                        final_status = "downloading"
                        resumed += 1
                    else:
                        # Частичного файла нет — начинаем заново
                        final_status = "pending"
                        saved_progress = 0.0
                elif saved_status == "error":
                    # Ошибки помечаем для повтора пользователем
                    final_status = "error"
                elif saved_status in ("fetching", "waiting_live"):
                    final_status = saved_status
                else:
                    final_status = "pending"

                task = DownloadTask(
                    video_id=video_id,
                    url=url,
                    title=data.get("title", ""),
                    author=data.get("author", ""),
                    duration=data.get("duration", 0),
                    thumbnail=data.get("thumbnail", ""),
                    qualities=data.get("qualities", []),
                    status=final_status,
                    # Данные канала: сохраняются в downloads_state.json и
                    # восстанавливаются, чтобы имя канала и подписчики не
                    # сбрасывались при перезапуске приложения.
                    channel_url=data.get("channel_url", "") or "",
                    subscriber_count=data.get("subscriber_count", 0) or 0,
                    channel_avatar_url=data.get("channel_avatar_url", "") or "",
                )
                task.thumbnail_variants = data.get("thumbnail_variants", [])
                task.selected_thumbnail_variant = data.get("selected_thumbnail_variant", -1)
                task.selected_quality = data.get("selected_quality", "")
                # Аудиодорожки и явный выбор языка переживают перезапуск;
                # автоматический язык пересчитывается по текущим настройкам.
                task.audio_tracks = data.get("audio_tracks", []) or []
                task.audio_sizes = data.get("audio_sizes", []) or []
                task.selected_audio_language = data.get("selected_audio_language", "") or ""
                task.audio_auto_lang = self._resolve_auto_audio_lang(task)
                # Очередь: активные (downloading/retrying/paused) задачи были
                # запущены осознанно — восстанавливаются как стоящие в очереди;
                # pending сохраняет сохранённое значение (False = ждёт пользователя).
                task.queued = final_status in ("downloading", "retrying") or bool(data.get("queued"))
                # Отдельная дорожка-файл: признаки задачи переживают перезапуск.
                task.audio_only = bool(data.get("audio_only", False))
                task.audio_only_lang = data.get("audio_only_lang", "") or ""
                task.audio_source_id = data.get("audio_source_id", "") or ""
                task.audio_added_as = bool(data.get("audio_added_as", False))
                # Субтитры: доступные языки и скачанные файлы переживают
                # перезапуск; без этого восстановленная subs-задача качалась
                # как обычное видео.
                task.available_subtitles = data.get("available_subtitles", []) or []
                task.downloaded_subtitles = data.get("downloaded_subtitles", {}) or {}
                task.subtitles_only = bool(data.get("subtitles_only", False))
                task.vot_subtitles = bool(data.get("vot_subtitles", False))
                task.subtitles_target_lang = data.get("subtitles_target_lang", "") or ""
                task.selected_subtitle_language = (
                    data.get("selected_subtitle_language", "") or "")
                # Прогресс сохраняется и для «не начато»: после «Стоп» он уже
                # сброшен в reset_download_progress, а вытесненная задача
                # возвращается с прогрессом — терять его при рестарте нельзя.
                task.progress = saved_progress
                task.error_message = error_message
                task.download_log = [e for e in (data.get("download_log") or [])
                                     if isinstance(e, dict)]
                task.file_path = saved_file_path
                identity = data.get("probe_file_identity")
                if saved_status == "completed" and isinstance(identity, dict):
                    try:
                        current = Path(saved_file_path).stat()
                        identity_matches = (
                            identity.get("path") == saved_file_path
                            and identity.get("size") == current.st_size
                            and identity.get("mtime_ns") == current.st_mtime_ns)
                    except (OSError, TypeError, ValueError):
                        identity_matches = False
                    if identity_matches:
                        task.probe_state = data.get("probe_state", "")
                        if task.probe_state == "checking":
                            task.probe_state = ""
                        task.probe_text = data.get("probe_text", "") or ""
                        task.probe_repairable = bool(data.get("probe_repairable"))
                        task.probe_repair_kind = data.get("probe_repair_kind", "") or ""
                        task.probe_file_identity = identity
                    else:
                        task.probe_state = ""
                        task.probe_text = ""
                        task.probe_repairable = False
                        task.probe_repair_kind = ""
                        task.probe_file_identity = None
                task.download_base = data.get("download_base") or ""
                task.download_directory = data.get("download_directory") or ""
                task.filename_date = data.get("filename_date") or task.filename_date
                task.filename_metadata = data.get("filename_metadata") or {}
                task.repair_identity = data.get("repair_identity")
                task.repair_video_only = bool(data.get("repair_video_only"))
                task.repair_audio_only = bool(data.get("repair_audio_only"))
                task.repair_source_id = data.get("repair_source_id") or ""
                task.repair_source_path = data.get("repair_source_path") or ""
                task.repair_feedback_code = data.get("repair_feedback_code", "") or ""

                task.copy_of = data.get("copy_of") or ""
                if video_id.endswith("::repair") and (
                        not task.repair_source_id or saved_status == "completed"):
                    continue
                task.file_missing = completed_file_missing
                # Отметка «просмотрено» и аккаунт переживают перезапуск.
                task.watched_on_youtube = bool(data.get("watched_on_youtube", False))
                task.watched_account = data.get("watched_account", "") or ""
                # Live-ожидание переживает перезапуск: после рестарта задача
                # не «виснет» в загрузке, а продолжит ждать окончания эфира.
                task.live_status = data.get("live_status", "") or ""
                task.is_live = bool(data.get("is_live", False))
                task.live_check_at = float(data.get("live_check_at", 0.0) or 0.0)
                if final_status == "waiting_live" and not task.live_check_at:
                    task.live_check_at = time.time()
                # Восстановить сегментные данные (видео/аудио), если они были
                # сохранены. Для устаревших состояний (без этих полей) атрибуты
                # уже имеют дефолты из DownloadTask.
                task.segment_current = data.get("segment_current", task.segment_current)
                task.segment_count = data.get("segment_count", task.segment_count)
                task.segment_progress = data.get("segment_progress", task.segment_progress)
                task.is_merging = data.get("is_merging", False)
                # Статистика сохраняется для всех незавершённых задач: пауза и
                # «не начато» — одно состояние, цифры после рестарта не скачут.
                if final_status != "completed":
                    task.attempt_count = int(data.get("attempt_count", 0) or 0)
                    task.download_elapsed = float(
                        data.get("download_elapsed", 0.0) or 0.0)
                # Доп. информация (колонка «Дополнительно»)
                task.view_count = int(data.get("view_count", 0) or 0)
                task.like_count = int(data.get("like_count", 0) or 0)
                task.comment_count = int(data.get("comment_count", 0) or 0)
                task.upload_date = data.get("upload_date", "") or ""
                task.upload_timestamp = int(data.get("upload_timestamp", 0) or 0)
                task.description = data.get("description", "") or ""
                task.extra_info_loaded = bool(data.get("extra_info_loaded", False))
                with self._lock:
                    self.tasks[video_id] = task
                # Статистика статус-бара: восстановленные завершённые задачи
                # должны попадать в счётчик «Загружено» и «Часов», иначе после
                # перезапуска бар показывает 0.
                if final_status == "completed":
                    self.total_downloaded_count += 1
                    self.total_downloaded_seconds += task.duration
                restored += 1
            except (AttributeError, OSError, OverflowError, TypeError, ValueError):
                logger.warning("Пропущена некорректная запись загрузки", exc_info=True)

        if restored > 0:
            logger.info(
                "Восстановлено %d задач: %d завершены (файл подтверждён), "
                "%d возобновляются с докачкой",
                restored, verified_completed, resumed,
            )
            # Уведомить UI о восстановленных задачах
            if notify:
                for vid, task in list(self.tasks.items()):
                    self.emit("task_info_fetched", {"video_id": vid, "task": task})
            # Запустить воркер: подхватить и возобновлённые с докачкой, и
            # стоящие в очереди (pending+queued). Без этого очередь,
            # восстановленная после падения приложения, не стартует никогда —
            # воркер никто не запускает, задачи висят «В очереди» до тех пор,
            # пока пользователь не добавит новую ссылку (add_url сам зовёт
            # start_worker). start_worker идемпотентен.
            queued_pending = any(
                t.status == "waiting_live" or (t.status == "pending" and t.queued)
                for t in self.tasks.values()
            )
            if resumed > 0 or queued_pending:
                self.start_worker()
            with self._lock:
                awaiting_metadata = [t for t in self.tasks.values() if t.status == "fetching"]
            for task in awaiting_metadata:
                threading.Thread(target=self._fetch_info_thread,
                                 args=(task, task.queued), daemon=True).start()


_MEDIA_EXTENSIONS = ("mp4", "webm", "mkv", "m4a", "opus", "mp3", "aac", "flac", "ogg", "wav", "mov", "m4v", "ts", "3gp")
_PARTIAL_SUFFIXES = r"(?:\.f[0-9][a-z0-9-]*)?(?:\.(?:" + "|".join(_MEDIA_EXTENSIONS) + r"))?(?:\.part(?:-Frag[0-9]+(?:\.part)?)?|\.fpart|\.ytdl)"


def is_task_partial(filename: str, base: str) -> bool:
    return bool(base and re.fullmatch(re.escape(base) + _PARTIAL_SUFFIXES,
                                      filename, flags=re.IGNORECASE))


def build_download_filename(task: DownloadTask, config) -> str:
    """Подставить данные задачи в пользовательский шаблон."""
    fields = dict.fromkeys(FILENAME_TEMPLATE_VARIABLES, "")
    fields.update(getattr(task, "filename_metadata", {}))
    duration = int(task.duration or 0)
    hours, rest = divmod(max(0, duration), 3600)
    minutes, seconds = divmod(rest, 60)
    quality = task.selected_quality or "auto"
    height = re.match(r"(\d+)p", quality)
    extension = config.get("format", "mp4")
    fields.update(
        title=task.title, author=task.author, quality=quality,
        height=height[1] if height else "", ext=extension,
        upload_date=task.upload_date, upload_year=(task.upload_date or "")[:4],
        date=getattr(task, "filename_date", "") or datetime.now().strftime("%Y%m%d"),
        duration=duration, duration_hms=f"{hours:02d}:{minutes:02d}:{seconds:02d}",
        url=task.url, video_id=task.video_id.split("::", 1)[0],
        view_count=task.view_count, like_count=task.like_count,
        description=(task.description or "")[:100],
    )
    fields["uploader"] = fields["uploader"] or task.author
    template = config.get("filename_template", "{author} - {title}")
    filename = re.sub(r"\{([a-z_]+)\}", lambda m: str(fields.get(m[1], m[0])), template)
    filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", filename).strip(" .")
    if config.get("remove_emojis", True):
        filename = clean_emojis(filename).strip(" .")
    filename = (filename[:160].rstrip(" .") or fields["video_id"])
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]",
                    filename.split(".", 1)[0], re.IGNORECASE):
        filename = "_" + filename
    return f"{filename}.{extension}"


def download_base_name(task: DownloadTask, config) -> str:
    if task.download_base and Path(task.download_base).name == task.download_base:
        return task.download_base
    base = Path(build_download_filename(task, config)).stem
    if task.audio_only:
        language = re.sub(r"[^A-Za-z0-9_-]", "_", task.audio_only_lang or "audio")
        return f"{base} [{language}]"
    return base


class _TaskCompletedEvent:
    """Адаптер обратного вызова Downloader к событию движка."""

    __slots__ = ("_engine",)

    def __init__(self, engine: "DownloadEngine"):
        self._engine = engine

    def emit(self, video_id: str, status: str) -> None:
        self._engine.emit("task_completed", {"video_id": video_id, "status": status})


class Downloader:
    """Скачиватель с поддержкой докачки через --download-archive."""

    FFMPEG = Path(__file__).parent / "resources" / "ffmpeg" / "ffmpeg.exe"
    
    def __init__(self, task: DownloadTask, config, on_complete: Callable, resume: bool = False,
                 task_completed=None, speed_controller: Optional["SharedSpeedController"] = None,
                 merge_lock: Optional[threading.Lock] = None,
                 pause_queue: Optional[Callable] = None, publish_repair=None):
        self.task = task
        self.config = config
        self.on_complete = on_complete
        self.resume = resume
        self._pause_queue = pause_queue
        self._publish_repair = publish_repair or os.replace
        # Замок слияния движка: merge не идёт у двух задач одновременно.
        self._merge_lock = merge_lock
        self._merge_lock_held = False
        # Адаптер события task_completed оповещает UI о смене статусов.
        self.task_completed = task_completed
        # Общий контроллер движка: резервирует полосу и меряет байты.
        # Один на все параллельные задачи, поэтому лимит — СУММАРНЫЙ.
        self._speed_controller = speed_controller
        # downloaded_bytes последнего progress hook ТЕКУЩЕГО сегмента.
        # Дельты между вызовами дают реально принятые байты; при смене
        # сегмента yt-dlp обнуляет счётчик — это не «минус», а новый файл.
        self._last_hook_bytes = 0
        self._last_hook_segment = -1
        self._segment_peaks = {task.segment_current: task.segment_downloaded}
        self._made_progress = False
        # Веса сегментов для честного общего процента: аудио обычно в разы
        # меньше видео, и «сегмент 0 из 2» не должен показывать 50%.
        self._segment_weights = self._compute_segment_weights(task)
        # Ожидаемые размеры потоков из метаданных (по номеру сегмента):
        # их сумму сверяем с фактическим размером файла после загрузки.
        self._seg_filesizes: Dict[int, int] = {}
        # Число автоперезапусков из-за несовпадения размера (защита от
        # вечного цикла при ошибочных метаданных).
        self._integrity_restarts = 0

        self._download_dir = Path(task.download_directory or config.get_download_dir()).absolute()
        self._download_dir.mkdir(parents=True, exist_ok=True)
        
        # Файл архива для отслеживания завершённых загрузок
        self._archive_file = app_paths.ARCHIVE_PATH
        # Копия снапшота кук YouTube: если сессии нет — None, и yt-dlp
        # работает анонимно, как раньше.
        self._cookie_copy = None
    
    def _get_ydl_opts(self, quality: str) -> dict:
        """Сформировать опции yt-dlp для загрузки с учётом настроек."""
        opts = {
            'outtmpl': str(self._download_dir / self._get_filename_template()),
            'quiet': False,
            'no_warnings': False,
            # Построчный прогресс дублируется progress_hooks — в лог не нужен.
            # При этом «Destination:», «Resuming download at byte N», ошибки
            # HTTP и тексты автоповторов yt-dlp в лог попадут.
            'noprogress': True,
            # Фиксированный мелкий блок чтения: троттлинг живёт в progress hook
            # и срабатывает ПОСЛЕ приёма блока, поэтому адаптивный блок yt-dlp
            # (до 4 МБ) превращал лимит в пачки и статус-бар показывал скорость
            # в разы выше лимита. 64 КБ держат показания в пределах ±блок.
            'buffersize': 64 * 1024,
            'noresizebuffer': True,
            # Весь вывод yt-dlp → app.log (см. _YdlLogger): без этого причины
            # обрывов загрузки не восстановить по логам приложения.
            'logger': _YdlLogger(),
            'noplaylist': True,
            # Repair retries keep one stable repair-owned base; explicitly
            # allow yt-dlp to continue that task's own stream .part.
            'continuedl': True,
            'download_archive': str(self._archive_file),
            'ignoreerrors': False,
            # JavaScript runtime для извлечения подписей YouTube (n/player.js)
            # Без этого для некоторых видео (возрастные ограничения, музыка, новые загрузки)
            # могут отсутствовать аудио-форматы или качество будет ограничено.
            **_yt_dlp_runtime_options(),
        }
        ffmpeg = app_paths.ffmpeg_executable()
        if ffmpeg != "ffmpeg":
            opts["ffmpeg_location"] = ffmpeg

        # Выбор качества + языка аудиодорожки (автодубляж). Фильтр языка
        # добавляется к bestaudio с откатом к оригиналу (см. _dub_variants).
        audio_lang = self._get_audio_language()
        if getattr(self.task, 'repair_video_only', False):
            # Metadata only. _repair_video never calls YoutubeDL.download().
            opts.pop('download_archive', None)
            opts['format'] = "bestvideo"
        elif getattr(self.task, 'repair_audio_only', False):
            # Режим «Исправить»: докачать ТОЛЬКО аудио-поток (видео цело).
            opts.pop('download_archive', None)
            lang = str(self.task.audio_only_lang or audio_lang or '')
            fmt = (f"bestaudio[language^{lang}]/bestaudio"
                   if lang else "bestaudio")
            opts['format'] = fmt
        elif getattr(self.task, 'audio_only', False):
            # Отдельный файл дорожки: ТОЛЬКО аудио, без видео и слияния.
            # Архив yt-dlp не используем: видео уже числится скачанным
            # и архив молча пропустил бы даже аудио-загрузку.
            opts.pop('download_archive', None)
            lang = str(self.task.audio_only_lang or audio_lang or '')
            fmt = (f"bestaudio[language^={lang}]/bestaudio"
                   if lang else "bestaudio/best")
            opts['format'] = fmt
        elif getattr(self.task, 'subtitles_only', False):
            opts.pop('download_archive', None)
            opts['skip_download'] = True
            opts['writesubtitles'] = True
            opts['writeautomaticsubtitles'] = True
            lang = str(getattr(self.task, 'subtitles_target_lang', '') or '').strip()
            opts['subtitleslangs'] = [lang] if lang else ['all']
            opts['subtitlesformat'] = 'srt/vtt/best'
            sub_dir = self._get_subtitles_dir()
            if sub_dir:
                opts['paths'] = {'subtitle': str(sub_dir)}
        elif quality and quality != "auto":
            opts['format'] = self._get_format_selector(quality, audio_lang)
        else:
            opts['format'] = self._dub_variants(
                "bestvideo[height>=1080]+bestaudio/bestvideo+bestaudio/best",
                audio_lang)

        if getattr(self.task, 'copy_of', ''):
            # Архив yt-dlp хранит id исходного видео — копию он молча
            # пропустил бы («has already been downloaded»).
            opts.pop('download_archive', None)

        # Ограничение скорости НЕ передаём в yt-dlp: его ratelimit
        # применяется к КАЖДОМУ YoutubeDL по отдельности (у каждого свой
        # self.params), поэтому N параллельных задач давали бы N*лимит.
        # Общую полосу держит SharedSpeedController движка из progress hook.
        # Прокси
        opts['proxy'] = self.config.get_proxy_args()
        
        # Сессия YouTube: видео с проверкой «не бот» качаются только
        # под куками из снапшота. yt-dlp пишет в cookiefile при выходе,
        # поэтому отдаём одноразовую копию, а не сам снапшот.
        if self._cookie_copy is not None:
            opts['cookiefile'] = str(self._cookie_copy)

        # Кастомный колбэк прогресса
        opts['progress_hooks'] = [self._progress_hook]
        # Колбэк post-process (объединение видео и аудио через ffmpeg) —
        # отдельная строка прогресса для merge-фазы.
        opts['postprocessor_hooks'] = [self._post_process_hook]

        # Автозагрузка субтитров при обычной загрузке видео
        if not getattr(self.task, 'subtitles_only', False) \
                and not getattr(self.task, 'audio_only', False) \
                and not getattr(self.task, 'repair_video_only', False) \
                and not getattr(self.task, 'repair_audio_only', False) \
                and self.config.get('subtitles.auto_download', False):
            pref_lang = str(self.config.get('subtitles.preferred_language', 'ru') or 'ru').strip()
            opts['writesubtitles'] = True
            opts['writeautomaticsubtitles'] = True
            opts['subtitleslangs'] = [pref_lang] if pref_lang else ['all']
            opts['subtitlesformat'] = 'srt/vtt/best'
            sub_dir = self._get_subtitles_dir()
            if sub_dir:
                opts.setdefault('paths', {})['subtitle'] = str(sub_dir)

        return opts
    
    def _get_filename_template(self) -> str:
        """Получить шаблон имени файла из настроек."""
        template = self.config.get('filename_template', '{author} - {title}')
        
        # Удаление эмодзи
        if self.config.get('remove_emojis', True):
            template = self._clean_emojis(template)
        
        return template
    
    def _clean_emojis(self, text: str) -> str:
        """Удалить эмодзи и спецсимволы (делегирует модульной clean_emojis)."""
        return clean_emojis(text)
    
    def _get_audio_language(self) -> Optional[str]:
        """Язык аудиодорожки для этой загрузки (или None = без фильтра).

        Приоритет: явный выбор пользователя для задачи → настройка
        автодубляжа (audio_language.preferred при включённой галочке).
        Код добавляется в селектор формата как фильтр language^=<код>
        (совпадает и с 'ru', и с 'ru-RU'); если дорожки на языке нет,
        селектор откатывается к обычному bestaudio — оригинал.
        """
        explicit = (getattr(self.task, 'selected_audio_language', '') or '').strip()
        if explicit:
            return explicit
        if getattr(self.task, 'audio_only', False):
            # Аудио-задача: язык дорожки уже зафиксирован в audio_only_lang
            # (авто-язык настроек или явный выбор); пусто = оригинал без фильтра.
            audio_lang = str(getattr(self.task, 'audio_only_lang', '') or '').strip()
            return audio_lang or None
        if self.config.get('audio_language.auto_dub', False):
            preferred = str(
                self.config.get('audio_language.preferred', '') or '').strip()
            if preferred:
                return preferred
        return None

    def _get_subtitles_dir(self) -> Optional[Path]:
        """Путь сохранения субтитров по настройкам storage_mode."""
        mode = str(self.config.get('subtitles.storage_mode', 'data') or 'data')
        if mode == 'video':
            return None
        if mode == 'custom':
            custom = str(self.config.get('subtitles.custom_dir', '') or '').strip()
            if custom:
                p = Path(custom)
                try:
                    p.mkdir(parents=True, exist_ok=True)
                except OSError:
                    pass
                return p
            return app_paths.SUBTITLES_DIR
        return app_paths.SUBTITLES_DIR

    def _collect_subtitle_files(self, base_filename: str,
                                langs: List[str]) -> Dict[str, str]:
        """Найти скачанные файлы субтитров: язык → путь.

        yt-dlp кладёт их как <база>.<язык>.<ext>; ищем в каталоге
        субтитров (если он задан) и рядом с видео.
        """
        if not base_filename:
            return {}
        dirs = []
        sub_dir = self._get_subtitles_dir()
        if sub_dir is not None:
            dirs.append(Path(sub_dir))
        if self._download_dir not in dirs:
            dirs.append(self._download_dir)
        found: Dict[str, str] = {}
        for lang in langs:
            lang = str(lang or "").strip()
            if not lang:
                continue
            for directory in dirs:
                for ext in ("srt", "vtt", "ass", "ttml", "json3"):
                    candidate = directory / f"{base_filename}.{lang}.{ext}"
                    if candidate.is_file():
                        found[lang] = str(candidate)
                        break
                if lang in found:
                    break
        return found

    @staticmethod
    def _dub_variants(selector: str, audio_lang: Optional[str]) -> str:
        """Добавить в селектор приоритет аудиодорожки выбранного языка.

        Каждая альтернатива с bestaudio дублируется версией с фильтром
        language^=<код> и ставится ПЕРЕД исходной цепочкой альтернатив.
        Дорожки на языке нет → yt-dlp перейдёт к исходной цепочке и возьмёт
        обычный bestaudio (оригинальную дорожку), а не упадёт с ошибкой.
        """
        if not audio_lang:
            return selector
        dubbed = [
            alt.replace('bestaudio', f'bestaudio[language^={audio_lang}]')
            for alt in selector.split('/') if 'bestaudio' in alt
        ]
        if not dubbed:
            return selector
        return '/'.join(dubbed) + '/' + selector

    def _get_format_selector(self, quality: str,
                             audio_lang: Optional[str] = None) -> str:
        """Создать селектор формата для указанного качества и языка аудио."""
        if quality == "auto" or not quality:
            base = "bestvideo+bestaudio/best"
            return self._dub_variants(base, audio_lang)

        height_match = re.search(r'(\d+)p', quality)
        if height_match:
            height = int(height_match.group(1))
            # Зафиксированное качество (ровно height, не выше)
            base = (
                f"bestvideo[height={height}]+bestaudio/"
                f"best[height={height}]/"
                f"bestvideo[height<=?{height}]+bestaudio/best"
            )
            return self._dub_variants(base, audio_lang)
        return self._dub_variants("bestvideo+bestaudio/best", audio_lang)
    
    def _compute_segment_weights(self, task: DownloadTask) -> tuple:
        """Ожидаемые веса (байты) сегментов видео/аудио для общего прогресса.

        Источники — выбранное качество и выбранная/автодорожка из метаданных
        задачи. Без данных → (0, 0): хук откатится к равным долям.
        """
        v = a = 0
        try:
            q = getattr(task, "selected_quality", "") or ""
            for qual in getattr(task, "qualities", None) or []:
                if qual.get("quality") == q:
                    sizes = qual.get("sizes") or [qual.get("size") or 0]
                    v = max(s for s in sizes if s) if any(sizes) else 0
                    break
            lang = getattr(task, "selected_audio_language", "") or ""
            tracks = getattr(task, "audio_tracks", None) or []
            track = None
            for tr in tracks:
                if tr.get("code") == lang:
                    track = tr
                    break
            if track is None and tracks:
                track = tracks[0]
            if track:
                sizes = track.get("sizes") or [0]
                a = max(s for s in sizes if s) if any(sizes) else 0
        except Exception:
            v = a = 0
        if getattr(task, "audio_only", False):
            v = 0
        return (v, a)

    def _detect_segment_count(self, quality: str) -> int:
        """Определить заранее, сколько файлов будет скачано (видео + аудио).

        Если выбрано качество, требующее слияния двух отдельных потоков
        (bestvideo+bestaudio), будут скачаны ДВА файла, а затем они
        объединятся. Иначе — один файл. Возвращаем 1 или 2 (0 если не ясно).
        """
        if getattr(self.task, 'audio_only', False):
            # Отдельная дорожка — один аудиофайл, слияния нет.
            return 1
        if not quality or quality == "auto":
            # авто = лучший доступный: обычно два потока + слияние
            return 2
        # Явное качество с отдельным видео и аудио → 2 файла
        if "+" in self._get_format_selector(quality):
            return 2
        return 1

    def _identify_segment(self, d: dict) -> int:
        """Определить номер сегмента (0 = видео, 1 = аудио) по info_dict.

        У каждого файла в d['info_dict'] есть vcodec/acodec:
          - vcodec != 'none' → видео-поток (сегмент 0)
          - vcodec == 'none' и acodec != 'none' → аудио-поток (сегмент 1)
          - оба 'none' / неизвестно → возвращаем текущий (не меняем)
        Если сегменты не разбиты (один файл) — всегда 0.
        """
        info = d.get('info_dict') or {}
        vcodec = (info.get('vcodec') or 'none').lower()
        acodec = (info.get('acodec') or 'none').lower()
        total_segments = max(self.task.segment_count, 1)
        if total_segments <= 1:
            return 0
        if vcodec not in ('none', 'unknown'):
            return 0
        if acodec not in ('none', 'unknown'):
            return 1
        # Не удалось определить — оставляем текущий сегмент
        return self.task.segment_current

    def _progress_hook(self, d: dict):
        """Обработчик прогресса загрузки.

        Учёт сегментов (видео/аудио): при загрузке двух файлов yt-dlp
        сбрасывает downloaded_bytes на 0 для второго файла. Мы определяем
        номер сегмента по info_dict (vcodec/acodec), чтобы держать прогресс
        каждого сегмента на своей «строке» и не обнулять общий прогресс.
        """
        # Количество сегментов фиксируется заранее (см. _detect_segment_count);
        # при докачке оно уже известно из task.segment_count.
        if self.task.segment_count == 0:
            self.task.segment_count = self._detect_segment_count(
                self.task.selected_quality or "auto"
            )
        # Текущий сегмент определяем надёжно по кодекам файла из info_dict.
        self.task.segment_current = self._identify_segment(d)

        if d['status'] == 'downloading':
            total = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
            downloaded = d.get('downloaded_bytes', 0)

            # Повторный отчёт о старом смещении .part — не новые байты.
            segment = self.task.segment_current
            if downloaded > self._segment_peaks.get(segment, 0):
                self._segment_peaks[segment] = downloaded
                if not self._made_progress:
                    self._made_progress = True
                    self.task.reset_retry_backoff()
                    self.task.error_message = ""

            # --- Общий контроллер скорости --------------------------------
            # Считаем ТОЛЬКО прирост байт внутри одного сегмента. При смене
            # сегмента yt-dlp обнуляет downloaded_bytes, при докачке начинает
            # с resume_len — в обоих случаях дельта была бы неверной.
            if (self._speed_controller is not None and
                    self._last_hook_segment == self.task.segment_current and
                    downloaded >= self._last_hook_bytes):
                self._speed_controller.on_bytes(downloaded - self._last_hook_bytes)
            self._last_hook_segment = self.task.segment_current
            self._last_hook_bytes = downloaded

            speed = d.get('speed') or 0
            eta = d.get('eta') or 0

            # Прогресс ТЕКУЩЕГО сегмента (0..100)
            if total > 0:
                self.task.segment_progress = (downloaded / total) * 100
            else:
                self.task.segment_progress = 0.0
            self.task.segment_downloaded = downloaded
            self.task.segment_total = total

            # Общий прогресс задачи взвешивается по ожидаемым размерам
            # сегментов: аудио обычно в разы меньше видео, поэтому
            # «сегмент 0 из 2» не должен показывать 50%. Без размеров —
            # старая равная доля (поведение не ухудшается).
            total_segments = max(self.task.segment_count, 1)
            if total_segments <= 1:
                overall = self.task.segment_progress
            else:
                v_w, a_w = self._segment_weights
                if v_w > 0 and a_w > 0:
                    # Сегменты до текущего завершены, после — не начаты
                    weights = [v_w, a_w]
                    done = 0.0
                    for i in range(total_segments):
                        if i < self.task.segment_current:
                            done += weights[i]
                        elif i == self.task.segment_current:
                            done += weights[i] * self.task.segment_progress / 100.0
                    overall = done / (v_w + a_w) * 100.0
                else:
                    completed_segments = self.task.segment_current
                    overall = ((completed_segments + self.task.segment_progress / 100.0)
                               / total_segments) * 100.0
            # Общий прогресс только растёт (при смене сегмента downloaded
            # обнуляется, но в общем он должен идти вперёд).
            if overall < self.task.progress:
                overall = self.task.progress
            self.task.progress = overall

            self.task.speed = speed
            self.task.downloaded_bytes = downloaded
            self.task.total_bytes = total
            self.task.eta_seconds = eta if eta and eta > 0 else 0

            # Проверка паузы/стопы
            if self.task._stop_event.is_set():
                raise yt_dlp.utils.DownloadCancelled
            if self.task.is_paused():
                # Приостановить загрузку
                raise yt_dlp.utils.DownloadPaused if hasattr(yt_dlp.utils, 'DownloadPaused') else Exception("paused")

        elif d['status'] == 'finished':
            # Завершён текущий сегмент (файл). Следующий сегмент начнёт
            # downloaded_bytes с 0 — сбрасываем базу дельты, чтобы первый
            # hook не посчитал «отрицательный прирост» или ложный ноль.
            self._last_hook_segment = -1
            self._last_hook_bytes = 0
            # Ожидаемый размер потока из МЕТАДАННЫХ формата (filesize), а не
            # Content-Length сервера: при обрывах канала yt-dlp может тихо
            # перезаписать .part и «завершить» поток раньше реального конца.
            # Сумма сверяется с фактом в _verify_result_size.
            seg_info = d.get('info_dict') or {}
            try:
                self._seg_filesizes[self.task.segment_current] = int(
                    seg_info.get('filesize') or 0)
            except (TypeError, ValueError):
                self._seg_filesizes[self.task.segment_current] = 0
            self.task.speed = 0.0
            # Завершён текущий сегмент: при взвешенной схеме прибавляем его
            # вес, при равной доле — старый расчёт.
            self.task.segment_progress = 100.0
            total_segments = max(self.task.segment_count, 1)
            v_w, a_w = self._segment_weights
            if total_segments > 1 and v_w > 0 and a_w > 0:
                done_w = v_w + a_w
                if self.task.segment_current == 0:
                    overall = v_w / done_w * 100.0
                else:
                    overall = 100.0
            else:
                finished = min(self.task.segment_current + 1, total_segments)
                overall = (finished / total_segments) * 100.0
                if finished == total_segments:
                    overall = 100.0
            if overall < self.task.progress:
                overall = self.task.progress
            self.task.progress = overall

    def _post_process_hook(self, d: dict):
        """Обработчик post-process (объединение видео и аудио через ffmpeg).

        Показываем прогресс слияния отдельной строкой. Реагируем только
        на Merger (остальные post-process'ы вроде MoveFiles не нужны в UI).
        """
        if d.get('postprocessor') != 'Merger':
            return
        if d['status'] == 'started':
            self._stage(tr("Идёт проверка перед сборкой…"))
            try:
                media_repair.before_merge(d.get("info_dict") or {}, self._check_media_stop)
            except (media_repair.RepairError, OSError):
                # yt-dlp treats finished .fNNN files as complete. On an explicit
                # retry isolate them without deleting or renaming either input.
                if not self.task.is_paused() and not self.task._stop_event.is_set():
                    self.task.download_base = f"{self.task.download_base[:150]} [{uuid4().hex[:12]}]"
                raise
            finally:
                self._stage("")
            # Один merge за раз: ждём замок движка, реагируя на стоп/паузу,
            # чтобы задача не висла в ожидании без выхода.
            if self._merge_lock is not None and not self._merge_lock_held:
                while True:
                    if self.task._stop_event.is_set():
                        raise yt_dlp.utils.DownloadCancelled
                    if self.task.is_paused():
                        raise Exception("paused")
                    if self._merge_lock.acquire(timeout=0.5):
                        self._merge_lock_held = True
                        break
            self.task.is_merging = True
            self.task.merge_progress = 0.0
        elif d['status'] == 'finished':
            if self._merge_lock is not None and self._merge_lock_held:
                self._merge_lock_held = False
                self._merge_lock.release()
            self.task.is_merging = False
            self.task.merge_progress = 100.0
            self.task.progress = 100.0
    
    def _resolve_audio_output(self, base_filename: str) -> str:
        """Найти готовый аудиофайл отдельной дорожки по базовому имени.

        yt-dlp сам выбирает расширение аудио-формата (m4a для 140, webm
        для 251 и т.п.), поэтому готовый файл ищем по префиксу
        '<база>.' — новейший файл без временных суффиксов. Возврат —
        строка-путь; пустая строка, если файл не найден (задача всё
        равно помечается завершённой, путь уточнится при следующем
        сканировании/восстановлении).
        """
        if not base_filename:
            return ""
        best: Optional[Path] = None
        best_mtime = -1.0
        try:
            for f in self._download_dir.iterdir():
                if not f.is_file():
                    continue
                # 'база.ext' (обычный случай) ИЛИ точное имя 'база' —
                # у экзотических кодеков (iamf и пр.) ext бывает пустым.
                if (not f.name.startswith(base_filename + ".")
                        and f.name != base_filename):
                    continue
                if f.name.endswith((".part", ".fpart", ".ytdl")):
                    continue
                try:
                    mtime = f.stat().st_mtime
                except OSError:
                    continue
                if mtime > best_mtime:
                    best, best_mtime = f, mtime
        except OSError as e:
            logger.warning("Не удалось найти аудиофайл '%s.': %s",
                           base_filename[:60], e)
        return str(best) if best else ""

    def _partial_files_for_base(self, base_filename: str) -> List[Path]:
        """Найти все временные файлы yt-dlp для базового имени (без расширения).

        yt-dlp называет временные файлы как '<база>.<format_id>.<ext>.part'
        (а также .fpart/.ytdl). Ищем их в папке загрузок по префиксу.
        """
        if not base_filename:
            return []
        parts: List[Path] = []
        try:
            for f in self._download_dir.iterdir():
                if not f.is_file() or f.is_symlink():
                    continue
                if is_task_partial(f.name, base_filename):
                    parts.append(f)
        except OSError as e:
            logger.warning("Не удалось просканировать папку загрузок: %s", e)
        return parts

    def _log_partial_state(self, base_filename: str, context: str) -> None:
        """Показать в логе все временные файлы задачи с размерами.

        Нужен при разборе обрывов: видно, докачивался ли .part, докуда,
        и почему _promote_complete_parts его не переименовал.
        """
        parts = self._partial_files_for_base(base_filename)
        if not parts:
            logger.info("[%s] временных файлов нет (префикс '%s.')", context,
                        base_filename[:80])
            return
        for part in parts:
            try:
                size = part.stat().st_size
            except OSError as e:
                logger.warning("[%s] %s: размер не прочитан: %s",
                               context, part.name, e)
                continue
            logger.info("[%s] временный файл: %s (%d байт)", context,
                        part.name, size)

    def _promote_complete_parts(self, base_filename: str) -> int:
        """Снять суффикс .part с временных файлов, которые уже скачаны целиком.

        Причина: если .part дорос ровно до размера потока (загрузка
        оборвалась перед переименованием), yt-dlp при следующем запуске
        продолжает его с конца (Range: bytes=<размер>-) и получает от
        YouTube HTTP 416 «Requested range not satisfiable» — задача падает
        навсегда. Размер сверяем с известным размером потока из метаданных
        (±100 байт, как это делает сам yt-dlp): совпал — файл целый,
        переименовываем, и yt-dlp пропустит этот поток как готовый.
        """
        known_sizes = set()
        for q in (self.task.qualities or []):
            # all_sizes — видео+аудио (новые метаданные); sizes — только
            # видео-форматы по высоте (старый state до миграции).
            size_list = q.get('all_sizes') or q.get('sizes') or [q.get('size') or 0]
            for size in size_list:
                size = int(size or 0)
                if size > 0:
                    known_sizes.add(size)
        if not known_sizes:
            logger.info(
                "[promote] для '%s' нет известных размеров потоков — "
                "проверка пропущена", base_filename[:80],
            )
            return 0
        logger.debug("[promote] известные размеры потоков: %s",
                     sorted(known_sizes))
        promoted = 0
        for part in self._partial_files_for_base(base_filename):
            if not part.name.endswith('.part'):
                continue
            try:
                size = part.stat().st_size
            except OSError:
                continue
            if not any(abs(size - known) <= 100 for known in known_sizes):
                # Не переименован — значит, либо не докачан, либо размер этого
                # потока отсутствует в метаданных (диагностика 416/докачки).
                logger.debug(
                    "[promote] %s (%d байт) не совпал ни с одним известным "
                    "размером — оставлен как есть", part.name, size,
                )
                continue
            target = part.with_name(part.name[:-len('.part')])
            try:
                if target.exists():
                    part.unlink()
                else:
                    part.replace(target)
                promoted += 1
                logger.info(
                    "Временный файл %s уже целый (%d байт) — переименован в %s",
                    part.name, size, target.name,
                )
            except OSError as e:
                logger.warning("Не удалось переименовать %s: %s", part.name, e)
        return promoted

    def _remove_partial_files(self, base_filename: str) -> int:
        """Удалить временные файлы задачи (докачка невозможна — начинаем заново)."""
        removed = 0
        for part in self._partial_files_for_base(base_filename):
            try:
                size = part.stat().st_size
            except OSError:
                size = -1
            try:
                part.unlink()
                removed += 1
                logger.info("Удалён несовместимый временный файл %s (%d байт)",
                            part.name, size)
            except OSError as e:
                logger.warning("Не удалось удалить %s: %s", part.name, e)
        return removed

    def _verify_result_size(self, final: Optional[Path]) -> Optional[str]:
        """Сверить фактический размер результата с метаданными потоков.

        Возвращает текст проблемы или None (размер сходится / проверить
        нельзя). Ловит случай, когда yt-dlp «успешно» завершает оборванный
        поток: merge тогда собирает файл с целым аудио и обрезанным
        видео, а оригиналы сегментов удаляет — восстановить уже нечего.
        """
        sizes = list(self._seg_filesizes.values())
        # Проверяем только когда размеры ВСЕХ потоков известны точно
        # (filesize, не approx): частичная сумма дала бы ложные срабатывания.
        if not sizes or any(s <= 0 for s in sizes):
            return None
        expected = sum(sizes)
        if not final:
            return tr("файл результата не найден на диске")
        try:
            actual = Path(final).stat().st_size
        except OSError as e:
            logger.warning("[integrity] размер %s не прочитан: %s", final, e)
            return None
        # Контейнер добавляет к сумме потоков доли процента (moov-таблицы),
        # поэтому допуск 5% в меньшую сторону.
        if actual + 1024 * 1024 < expected * 0.95:
            return tr("Скачанный файл неполный: {} из {} — "
                      "загрузка перезапущена").format(
                _fmt_bytes(actual), _fmt_bytes(expected))
        return None

    def _purge_failed_download(self, result: Optional[Path], existing_names: set[str]) -> bool:
        """Удалить только известный выходной файл этой попытки."""
        if (result is None or result.name.casefold() in existing_names
                or result.parent.resolve() != self._download_dir.resolve()
                or not result.is_file() or result.is_symlink()):
            return False
        try:
            result.unlink()
        except OSError:
            logger.warning("Не удалось удалить неполный файл %s", result, exc_info=True)
            return False
        return True

    @classmethod
    def _probe_streams(cls, path: str) -> Optional[dict]:
        """Декодировать файл по потокам и вернуть их состояние.

        Возвращает {'video': {...}, 'audio': {...}}: ok (код возврата),
        duration (декодированные секунды из статистики time=) и error
        (последняя строка stderr). Статистика включена -stats: без неё
        ffmpeg не пишет time= и обрезанный поток неотличим от целого.
        """
        ff = app_paths.ffmpeg_executable()
        result = {}
        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            for name, map_arg in (("video", "0:v:0"), ("audio", "0:a:0")):
                proc = subprocess.run(
                    [ff, "-nostdin", "-v", "error", "-stats", "-i", path,
                     "-map", map_arg, "-f", "null", "-"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    timeout=3600, creationflags=creation)
                err = proc.stderr.decode("utf-8", "replace")
                m = re.findall(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", err)
                dur = None
                if m:
                    h, mi, s = m[-1]
                    dur = int(h) * 3600 + int(mi) * 60 + float(s)
                lines = [l for l in err.strip().splitlines()
                         if l and "frame=" not in l and "size=" not in l]
                result[name] = {
                    "ok": proc.returncode == 0,
                    "duration": dur,
                    "error": (lines[-1][:120] if lines else ""),
                }
        except Exception as e:
            logger.warning("[repair] ffmpeg не запустился для %s: %s",
                           path, e)
            return None
        return result

    @classmethod
    def analyze_repair(cls, file_path: str) -> Optional[dict]:
        """Диагноз файла для диалога «Исправить».

        Возвращает {'mode': 'video'|'audio', 'short': сек_декода,
        'total': сек_контейнера} или None, если файла нет, оба потока
        целы или оба сломаны (ремонт невозможен).

        Надёжный критерий обрыва — декодированная длительность потока:
        ffmpeg возвращает код 0 даже на усечённом потоке (недостающие
        кадры глотаются молча), поэтому только код возврата порчу не
        показывает. Поток декодируется заметно меньше контейнера → он
        и есть обрезанный.
        """
        if not file_path or not Path(file_path).is_file():
            return None
        probe = cls._probe_streams(file_path)
        if probe is None:
            return None
        total = cls._container_duration(file_path)
        if total <= 0:
            return None
        v = probe.get("video") or {}
        a = probe.get("audio") or {}
        v_ok, a_ok = v.get("ok"), a.get("ok")
        if not v_ok and not a_ok:
            return None  # оба упали с ошибкой декодера — не чинится
        if v_ok and a_ok:
            # Коды возврата чистые: ищем обрезанный поток по длительности
            # декода (ffmpeg пишет time= в статистике даже без -stats).
            v_dur = v.get("duration") or 0.0
            a_dur = a.get("duration") or 0.0
            v_short = 0 < v_dur < total * 0.9
            a_short = 0 < a_dur < total * 0.9
            if v_short and not a_short:
                return {"mode": "video", "short": v_dur, "total": total}
            if a_short and not v_short:
                return {"mode": "audio", "short": a_dur, "total": total}
            return None  # оба целы / оба коротки — ремонт невозможен
        # Один поток упал с ошибкой декодера, второй цел: чиним упавший.
        return {"mode": "video" if not v_ok else "audio",
                "short": (v.get("duration") or 0.0),
                "total": total}

    @classmethod
    def _container_duration(cls, path: str) -> float:
        """Длительность контейнера из заголовка (строка Duration:)."""
        ff = app_paths.ffmpeg_executable()
        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(
                [ff, "-nostdin", "-v", "info", "-i", path],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                timeout=30, creationflags=creation)
            m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)",
                          proc.stderr.decode("utf-8", "replace"))
            if m:
                h, mi, s = m.groups()
                return int(h) * 3600 + int(mi) * 60 + float(s)
        except Exception:
            pass
        return 0.0

    @staticmethod
    def _fmt_ts(t: float) -> str:
        h, rem = divmod(int(t), 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

    def _repair_finalize(self, donor: Optional[Path]) -> None:
        """Завершение repair-задачи: ремикс и замена исходного файла.

        Скачанный поток '<база> [repair-N].<ext>' ремиксится с исходным
        файлом задачи (из него ffmpeg копирует целый поток), результат
        атомарно заменяет исходник. Статус/путь/сигналы — у ЗАДАЧИ-ИСТОЧНИКА
        (repair-задача сама себя удаляет из движка через on_complete-цепочку
        в repair_task).
        """
        import subprocess as _sp
        ff = app_paths.ffmpeg_executable()
        creation = getattr(_sp, "CREATE_NO_WINDOW", 0)
        # 2. Исходный файл задачи-источника.
        src_path = getattr(self.task, "repair_source_path", "") or ""
        if not donor or not donor.is_file() or not src_path or not Path(src_path).is_file():
            err = tr("[repair] ремонт не удался: не найден {}").format(
                "докачанный поток" if not donor else "исходный файл")
            logger.error("[repair] id=%s: %s", self.task.video_id, err)
            self.task.status = "error"
            self.task.error_message = err
            self.task.timer_stop()
            self.task._attempt_open = False
            if self.task_completed:
                self.task_completed.emit(self.task.video_id, "error")
            return
        # 3. Ремикс: целый поток копируем из исходника (-c copy),
        #    докачанный — из донора. Временный файл, затем replace.
        is_video_fix = bool(getattr(self.task, 'repair_video_only', False))
        # Вход 0 — исходник (целый поток), вход 1 — донор (докачанный).
        src_map = ("0:a:0" if is_video_fix else "0:v:0")
        donor_map = ("1:v:0" if is_video_fix else "1:a:0")
        source = Path(src_path)
        tmp_out = source.with_name(f".repair-{uuid4().hex}{source.suffix}")
        cmd = [ff, "-nostdin", "-y", "-v", "error",
               "-i", src_path, "-i", str(donor),
               "-map", src_map, "-map", donor_map,
               "-c", "copy", str(tmp_out)]
        logger.info("[repair] ремикс: %s", " ".join(cmd))
        try:
            source_stat = source.stat()
            with _sp.Popen(cmd, stdout=_sp.DEVNULL, stderr=_sp.PIPE, creationflags=creation) as process:
                while True:
                    try:
                        _, stderr = process.communicate(timeout=0.25)
                        proc = _sp.CompletedProcess(cmd, process.returncode, stderr=stderr)
                        break
                    except _sp.TimeoutExpired:
                        if self.task._stop_event.is_set() or self.task.is_paused():
                            process.kill()
                            process.communicate()
                            tmp_out.unlink(missing_ok=True)
                            if self.task._stop_event.is_set():
                                self._finalize_cancelled()
                            return
        except Exception as e:
            proc = None
            logger.error("[repair] ffmpeg упал: %s", e)
        if proc is None or proc.returncode != 0:
            err = (proc.stderr.decode("utf-8", "replace").strip()
                   if proc is not None else "").splitlines()
            err_text = (err[-1] if err else "код возврата")[:120]
            logger.error("[repair] ремикс не удался: %s", err_text)
            try:
                tmp_out.unlink(missing_ok=True)
            except OSError:
                pass
            self.task.status = "error"
            self.task.error_message = tr("Ремонт не удался: {}").format(err_text)
            self.task.timer_stop()
            self.task._attempt_open = False
            if self.task_completed:
                self.task_completed.emit(self.task.video_id, "error")
            return
        # 4. Замена исходника + донора, обновление задачи-источника.
        try:
            media_repair.verify(tmp_out, self.task.duration, check=self._check_media_stop,
                                stage=self._stage)
            self._check_media_stop()
            current_stat = source.stat()
            if (source_stat.st_mtime_ns, source_stat.st_size, source_stat.st_ino) != (
                    current_stat.st_mtime_ns, current_stat.st_size, current_stat.st_ino):
                raise OSError("Source changed during repair")
            self._publish_repair(tmp_out, source)
        except (OSError, media_repair.RepairError) as e:
            self._stage("")
            try:
                tmp_out.unlink(missing_ok=True)
            except OSError:
                pass
            logger.error("[repair] замена файла не удалась: %s", e)
            self.task.status = "error"
            self.task.error_message = (str(e) if isinstance(e, media_repair.RepairError)
                                       else tr("Ремонт не удался: замена файла"))
            self.task.timer_stop()
            self.task._attempt_open = False
            if self.task_completed:
                self.task_completed.emit(self.task.video_id, "error")
            return
        try:
            donor.unlink(missing_ok=True)
        except OSError:
            logger.warning("Не удалось удалить поток ремонта %s", donor, exc_info=True)
        self._repair_success()

    def _repair_success(self):
        self.task.media_stage = ""
        # 5. Задача-источник: обратно в completed, путь тот же.
        src_id = getattr(self.task, "repair_source_id", "") or ""
        logger.info("[repair] файл восстановлен: %s (источник %s)",
                    self.task.repair_source_path, src_id)
        self.task.status = "completed"
        self.task.progress = 100.0
        self.task.timer_stop()
        self.task._attempt_open = False
        if self.task_completed:
            self.task_completed.emit(self.task.video_id, "repair_done")

    def _check_media_stop(self):
        if self.task._stop_event.is_set() or self.task.is_paused():
            raise media_repair.RepairError(tr("Проверка отменена"))

    def _stage(self, text):
        self.task.media_stage = text

    def _repair_video(self, opts):
        task = self.task
        source = Path(task.repair_source_path)
        identity = media_repair.local_identity(source)
        if source.is_symlink() or identity != task.repair_identity:
            raise media_repair.RepairError(tr("Исходный файл изменился"))
        self._stage(tr("Ремонт видео · проверка индекса…"))
        task.segment_count = 1
        task.segment_downloaded = task.downloaded_bytes = 0
        task.progress = 0
        idx = media_repair.video_index(source)

        def plan(size, resumed):
            task.segment_total = task.total_bytes = size
            self._stage(tr("Ремонт видео · продолжение .part") if resumed
                        else tr("Ремонт видео · без продолжения"))

        def charge(count):
            if self._speed_controller:
                self._speed_controller.on_bytes(count)
            task.downloaded_bytes += count
            task.segment_downloaded = task.downloaded_bytes
            task.segment_progress = 100*task.downloaded_bytes/task.total_bytes
            task.progress = min(99, task.segment_progress)
            self._check_media_stop()

        with tempfile.TemporaryDirectory(dir=source.parent, prefix=".repair-",
                                         ignore_cleanup_errors=True) as directory:
            work = Path(directory)
            cleanup = []
            output = work / "result.mp4"
            while not site_limiter.acquire(timeout=0.25):
                self._check_media_stop()
            try:
                self._check_media_stop()
                with _ArchiveYoutubeDL(opts) as client:
                    info = client.extract_info(task.url, download=False)
                    media_repair.require(info["id"] == _youtube_video_id(task.url)[1])
                    frames, assemble = media_repair.prepare(
                        client, info, source, idx, work, charge, plan, task.duration,
                        cleanup=cleanup, check=self._check_media_stop)
            finally:
                site_limiter.release()
            self._check_media_stop()
            self._stage(tr("Ремонт видео · сборка…"))
            if self._merge_lock:
                while not self._merge_lock.acquire(timeout=0.25):
                    self._check_media_stop()
            try:
                assemble(output)
            finally:
                if self._merge_lock:
                    self._merge_lock.release()
            self._check_media_stop()
            media_repair.verify(output, task.duration, frames, self._check_media_stop, self._stage)
            self._check_media_stop()
            if identity != media_repair.local_identity(source):
                raise media_repair.RepairError(tr("Исходный файл изменился"))
            self._publish_repair(output, source)
        for path in cleanup:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logger.warning("Не удалось убрать фрагмент ремонта %s", path)
        self._repair_success()

    def run_repair_analysis(self) -> Optional[dict]:
        """Диагноз для UI: анализ файла задачи-источника."""
        src_path = getattr(self.task, "repair_source_path", "") or ""
        return self.analyze_repair(src_path)


    def _retry_limits(self) -> tuple:
        """Текущие лимиты автоповтора из настроек.

        Читаются перед каждой попыткой, а не один раз на задачу: изменение
        «Повторов»/«Паузы между попытками» в настройках применяется к уже
        идущей загрузке со следующего повтора.
        """
        max_retries = int(self.config.get('retry_count', 3) or 0)
        retry_delay = int(self.config.get('retry_delay_seconds', 10) or 0)
        return max_retries, retry_delay

    def _run_vot_subtitles(self):
        """Получить субтитры VOT (Яндекс) для задачи «только субтитры»."""
        task = self.task
        source_id = str(getattr(task, 'audio_source_id', '') or '')
        if not source_id:
            self._fail_vot(tr("Не удалось определить видео для субтитров VOT"))
            return
        base_filename = download_base_name(task, self.config)
        if not base_filename.strip(" .-_"):
            # Пустые title и author дают базу «-»: два видео затёрли бы
            # один и тот же SRT — имя строим по id.
            base_filename = source_id
        task.download_base = base_filename
        task.download_directory = str(self._download_dir)
        language = str(getattr(task, 'subtitles_target_lang', '') or '').strip() or "auto"
        if self._download_checkpoint():
            return
        client = VotClient(self.config)
        try:
            found = client.fetch_tracks(f"https://youtu.be/{source_id}", language)
        except VotError as exc:
            self._fail_vot(tr("Не удалось получить субтитры VOT: {}").format(exc))
            return
        if self._download_checkpoint():
            return
        if found.waiting or not found.tracks:
            self._fail_vot(tr("VOT ещё не подготовил субтитры — попробуйте позже"))
            return
        outputs = found.outputs()
        if not outputs:
            self._fail_vot(tr("VOT вернул пустые субтитры"))
            return
        sub_dir = Path(self._get_subtitles_dir() or self._download_dir)
        files: Dict[str, str] = {}
        try:
            for index, (code, track) in enumerate(outputs.items(), 1):
                if self._download_checkpoint():
                    return
                srt = client.to_srt(client.download_json(track.download_url))
                if not srt.strip():
                    continue
                safe_code = re.sub(r"[^A-Za-z0-9_-]", "_", code) or "sub"
                path = sub_dir / f"{base_filename}.{safe_code}.vot.srt"
                write_srt_atomic(path, srt)
                files[code] = str(path)
                task.progress = round(100.0 * index / len(outputs), 1)
        except (VotError, OSError) as exc:
            self._fail_vot(tr("Не удалось получить субтитры VOT: {}").format(exc))
            return
        if not files:
            self._fail_vot(tr("VOT вернул пустые субтитры"))
            return
        task.timer_stop()
        task._attempt_open = False
        task.subtitle_files = files
        task.file_path = next(iter(files.values()), "")
        task.progress = 100.0
        task.status = "completed"
        task.add_log_entry("completed", attempts=task.attempt_count)
        logger.info("Субтитры VOT получены: %s (%s)",
                    task.video_id, ", ".join(sorted(files)))
        if self.task_completed:
            self.task_completed.emit(task.video_id, "completed")

    def _download_checkpoint(self) -> bool:
        """Завершить текущую попытку, если поставлена пауза или стоп."""
        task = self.task
        if task._stop_event.is_set():
            self._finalize_cancelled()
            return True
        if task.is_paused():
            task.status = "paused"
            task.timer_stop()
            if self.task_completed:
                self.task_completed.emit(task.video_id, "paused")
            return True
        return False

    def _fail_vot(self, message: str):
        """Задача VOT не удалась: ошибка в статусе и в колонке «Прогресс»."""
        logger.warning("Субтитры VOT не получены (%s): %s",
                       self.task.video_id, message)
        self.task.status = "error"
        self.task.queued = False
        self.task.error_message = message
        self.task.timer_stop()
        self.task._attempt_open = False
        if self.task_completed:
            self.task_completed.emit(self.task.video_id, "error")

    def _finalize_cancelled(self):
        """Завершение по стопу/отмене.

        «Стоп» (stop_reset): недокачанные файлы удаляет UI, задача
        возвращается в «Ожидание» с нулевым прогрессом, информация о
        видео сохраняется. Иная отмена (Удалить) — прежний статус
        «cancelled»: задача будет убрана из списка вызывающей стороной.
        """
        # «Загрузить немедленно»: вытесненная задача возвращается в очередь
        # с сохранением прогресса и статистики. Обрабатываем здесь, а не
        # только в _on_complete — поток выходит через stop_event, т.е. в
        # _finalize_cancelled, а не через ветку 'paused'.
        if getattr(self.task, "shutdown_resume", False):
            self.task.status = "pending"
            self.task.queued = True
            self.task.timer_stop()
            return

        if (getattr(self.task, "preempt_to_queue", False)
                and not getattr(self.task, "finishing_action", False)):
            self.task.preempt_to_queue = False
            self.task._stop_event.clear()
            self.task.error_message = ""
            self.task.last_error = ""
            self.task.session_expired = False
            self.task.status = "pending"
            self.task.queued = True
            self.task.queue_position = 0
            self.task.timer_stop()
            if self.task_completed:
                self.task_completed.emit(self.task.video_id, "queued")
            return

        self.task.stats_reset()
        if getattr(self.task, "stop_reset", False):
            self.task.stop_reset = False
            self.task.reset_download_progress()
            self.task.add_log_entry("stopped")
            self.task.error_message = ""
            self.task.last_error = ""
            self.task.session_expired = False
            self.task.status = "pending"
            self.task.queued = False
            self.task.queue_position = 0
        else:
            self.task.add_log_entry("cancelled")
            self.task.status = "cancelled"
        if self.task_completed:
            self.task_completed.emit(self.task.video_id, "cancelled")

    def run(self):
        """Обёртка: гарантирует удаление временной копии кук после загрузки."""
        try:
            self.task.reset_retry_backoff()
            self._cookie_copy = _make_cookie_copy()
            self._run_impl()
        except Exception as exc:
            logger.exception("Ошибка фоновой загрузки %s", self.task.video_id)
            self.task.status = "error"
            self.task.error_message = str(exc)
            self.task.timer_stop()
            self.task._attempt_open = False
            if self.task_completed:
                self.task_completed.emit(self.task.video_id, "error")
        finally:
            _drop_cookie_copy(self._cookie_copy)
            self._cookie_copy = None
            if self.on_complete:
                self.on_complete(self.task)

    def _run_impl(self):
        """Выполнить загрузку видео с поддержкой автодокачки при ошибках."""
        # Базовое имя файла (без расширения) для outtmpl; нужно и в обработчике
        # ошибок, чтобы почистить временные файлы именно этой задачи.
        base_filename = ""

        # Фиксируем количество сегментов заранее (видео + аудио или один файл),
        # чтобы общий прогресс и строки прогресса были стабильны.
        if self.task.segment_count == 0:
            self.task.segment_count = self._detect_segment_count(
                self.task.selected_quality or "auto"
            )
        # Флаги merge-фазы сбрасываем на старте каждой попытки:
        # при докачке/повторе слияние будет происходить заново.
        self.task.is_merging = False
        self.task.merge_progress = 0.0

        # Статистика: продолжение после паузы — та же попытка, новый старт
        # после ошибки/отмены — новая. Таймер идёт от первой попытки.
        if not self.task._attempt_open:
            self.task.attempt_count += 1
            self.task._attempt_open = True
        self.task.timer_start()

        # Субтитры VOT (Яндекс): свой путь, yt-dlp не нужен.
        if getattr(self.task, 'vot_subtitles', False):
            self._run_vot_subtitles()
            return

        while True:
            max_retries, retry_delay = self._retry_limits()
            try:
                # Каждая попытка (в т.ч. автодокачка) начинает счётчик байт
                # заново: yt-dlp стартует с resume_len, а дельта от прошлой
                # попытки была бы неверной.
                self._last_hook_segment = -1
                self._last_hook_bytes = 0
                self._made_progress = False
                # Качество выбирается из task.selected_quality (установлено по умолчанию
                # из настроек или пользователем из выпадающего списка).
                quality = self.task.selected_quality or "auto"

                opts = self._get_ydl_opts(quality)
                if self.task.repair_video_only:
                    self._repair_video(opts)
                    break

                base_filename = download_base_name(self.task, self.config)
                is_repair = self.task.repair_video_only or self.task.repair_audio_only
                if is_repair and not self.task.download_base:
                    repair_tag = "video" if self.task.repair_video_only else "audio"
                    base_filename += f" [repair-{repair_tag}-{uuid4().hex}]"
                if not self.task.audio_only and not is_repair:
                    opts["merge_output_format"] = self.config.get("format", "mp4")

                self.task.download_base = base_filename
                self.task.download_directory = str(self._download_dir)
                output_template = str(self._download_dir / base_filename).replace("%", "%%")
                opts["outtmpl"] = output_template + ".%(ext)s"
                existing_names = {p.name.casefold() for p in self._download_dir.iterdir()}
                result = None

                def remember_output(filename):
                    nonlocal result
                    candidate = Path(filename).absolute()
                    if candidate.parent.resolve() == self._download_dir.resolve():
                        result = candidate

                logger.info(
                    "[attempt %d/%s] старт: id=%s, quality='%s', audio='%s', "
                    "format='%s', base='%s'",
                    self.task.retry_attempt + 1, max_retries,
                    self.task.video_id, quality, self._get_audio_language() or tr("оригинал"),
                    opts.get('format', ''),
                    base_filename[:80],
                )
                self.task.add_log_entry(
                    "attempt", n=self.task.retry_attempt + 1,
                    max=max_retries, quality=quality)
                # Временные файлы, докачанные до конца, переименовываем заранее:
                # иначе yt-dlp продолжит их с конца и получит HTTP 416.
                self._log_partial_state(base_filename, "attempt")
                self._promote_complete_parts(base_filename)

                try:
                    with _ArchiveYoutubeDL(opts) as ydl:
                        ydl.add_post_hook(remember_output)
                        while not site_limiter.acquire(timeout=0.25):
                            if self.task._stop_event.is_set() or self.task.is_paused():
                                raise yt_dlp.utils.DownloadError("cancelled")
                        try:
                            if self.task._stop_event.is_set() or self.task.is_paused():
                                raise yt_dlp.utils.DownloadError("cancelled")
                            ydl.download([self.task.url])
                        finally:
                            site_limiter.release()
                finally:
                    # Сбой постпроцессора не шлёт хуку 'finished': снимаем
                    # замок здесь, иначе остальные слияния ждут вечно.
                    if self._merge_lock_held:
                        self._merge_lock_held = False
                        self._merge_lock.release()

                # Ремонт: докачанный поток ремиксится с целым потоком из
                # готового файла; задача-источник обновляется в UI.
                if is_repair:
                    self._repair_finalize(result)
                    break

                # Целостность результата ДО пометки «Завершено»: yt-dlp
                # может «успешно» завершить оборванный поток (тихий
                # перезапуск .part при несовпадении Range/Content-Length) —
                # merge тогда соберёт файл с целым аудио и обрезанным видео
                # и удалит оригиналы. Сверяем фактический размер с суммой
                # размеров потоков из метаданных; при расхождении чистим
                # артефакты и качаем заново (ветка integrity ниже).
                integrity_err = self._verify_result_size(result)
                if integrity_err:
                    logger.error(
                        "[integrity] id=%s: %s — результат удаляется, "
                        "загрузка перезапустится", self.task.video_id,
                        integrity_err)
                    if self._purge_failed_download(result, existing_names):
                        raise yt_dlp.utils.DownloadError("integrity: " + integrity_err)
                    self.task.status = "error"
                    self.task.error_message = integrity_err
                    self.task.timer_stop()
                    self.task._attempt_open = False
                    if self.task_completed:
                        self.task_completed.emit(self.task.video_id, "error")
                    break

                # Финальный отрезок времени фиксируем ДО сохранения состояния,
                # чтобы статистика ушла на диск вместе со статусом.
                self.task.timer_stop()
                self.task._attempt_open = False
                if getattr(self.task, 'subtitles_only', False):
                    # У subs-задачи видеофайла нет: путь — сам файл субтитров.
                    self.task.subtitle_files = self._collect_subtitle_files(
                        base_filename,
                        [str(getattr(self.task, 'subtitles_target_lang', '') or '')])
                    self.task.file_path = next(
                        iter(self.task.subtitle_files.values()), "")
                elif getattr(self.task, 'audio_only', False):
                    # Расширение аудиофайла выбирает yt-dlp (m4a/webm/opus)
                    # — ищем фактический файл по базовому имени.
                    self.task.file_path = str(result) if result else self._resolve_audio_output(base_filename)
                else:
                    self.task.file_path = str(result) if result else ""
                    # Автозагрузка субтитров: регистрируем фактический файл,
                    # иначе состояние «скачано» не появлялось вовсе.
                    if (self.config.get('subtitles.auto_download', False)
                            and not getattr(self.task, 'repair_video_only', False)
                            and not getattr(self.task, 'repair_audio_only', False)):
                        pref = str(self.config.get(
                            'subtitles.preferred_language', 'ru') or 'ru').strip()
                        if pref:
                            self.task.subtitle_files = self._collect_subtitle_files(
                                base_filename, [pref])
                if not self.task.file_path or not Path(self.task.file_path).is_file():
                    if not self.task.subtitles_only and not result:
                        previous = DownloadEngine._resolve_completed_file(
                            str(self._download_dir / self._build_final_filename()),
                            self._download_dir)
                        self.task.file_path = previous or ""
                    if not self.task.file_path or not Path(self.task.file_path).is_file():
                        raise yt_dlp.utils.DownloadError(tr("Файл результата не найден на диске"))
                ydl.record_verified_download()
                self.task.reset_retry_backoff()
                self.task.error_message = ""
                self.task.status = "completed"
                self.task.progress = 100.0
                self.task.add_log_entry(
                    "completed", attempts=self.task.attempt_count)
                self.task.retry_attempt = 0
                if self.task_completed:
                    self.task_completed.emit(self.task.video_id, "completed")
                break

            except yt_dlp.utils.DownloadCancelled:
                self._finalize_cancelled()
                break

            except Exception as e:
                error_msg = str(e)
                if self._made_progress or not re.search(r"\bHTTP(?: Error)? 403\b", error_msg, re.I):
                    self.task._stalled_403 = 0
                else:
                    self.task._stalled_403 += 1
                self._stage("")
                # Маркер проверки целостности: срезаем, чтобы в UI ушёл
                # чистый текст, а ветка ниже узнала перезапуск.
                is_integrity_fail = error_msg.startswith("integrity: ")
                if is_integrity_fail:
                    error_msg = error_msg[len("integrity: "):]

                # Если пользователь явно остановил/отменил во время ошибки — выходим
                if self.task._stop_event.is_set():
                    self._finalize_cancelled()
                    break

                # Пауза, поставленная пользователем во время загрузки (включая
                # ожидание между автоповторами) — выходим в 'paused', не в 'error'.
                # При 'Продолжить' воркер запустит новый Downloader (resume=True)
                # и докачает с .part.
                if self.task.is_paused():
                    logger.info("Загрузка %s приостановлена пользователем "
                                "(в обработчике ошибки: %s)",
                                self.task.video_id, type(e).__name__)
                    self.task.status = "paused"
                    # Пауза — таймер останавливается до продолжения.
                    self.task.timer_stop()
                    if self.task_completed:
                        self.task_completed.emit(self.task.video_id, "paused")
                    break

                # Полная диагностика сбоя ДО веток обработки ниже: класс
                # исключения, repr (виден даже пустой message), трейс целиком
                # и состояние временных файлов на момент ошибки. Без этого
                # причины обрывов по логам не восстанавливаются. Пауза/стоп
                # сюда не доходят — проверены выше и логируются отдельно,
                # чтобы не выглядели ошибкой.
                logger.error(
                    "[attempt %d/%s] ошибка загрузки id=%s: %s: %r",
                    self.task.retry_attempt + 1, max_retries,
                    self.task.video_id, type(e).__name__, e,
                )
                logger.debug(
                    "[attempt] traceback:\n%s",
                    traceback.format_exc(),
                )
                if base_filename:
                    self._log_partial_state(base_filename, "error")

                pause_reason = _youtube_queue_pause_reason(error_msg)
                if pause_reason and self._pause_queue is not None:
                    self.task.add_log_entry("error", error=error_msg)
                    self._pause_queue(reason=pause_reason)
                    if self._download_checkpoint():
                        break

                if self.task.repair_video_only or isinstance(e, media_repair.RepairError):
                    if isinstance(e, (struct.error, IndexError)):
                        error_msg = tr("Неверный индекс MP4")
                    self.task.error_message = error_msg[:200]
                    self.task.status = "error"
                    self.task.timer_stop()
                    self.task._attempt_open = False
                    logger.warning("Media check failed: %s", error_msg[:200])
                    if self.task_completed:
                        self.task_completed.emit(self.task.video_id, "error")
                    break

                # HTTP 416 «Requested range not satisfiable» = временный файл
                # не соответствует удалённому (обычно .part уже полный, но не
                # переименован, либо размер потока на YouTube изменился).
                # Докачка в таком состоянии НЕВОЗМОЖНА: yt-dlp бесконечно
                # просит Range с конца файла. Удаляем временные файлы и
                # перезапускаем сразу, не тратя попытки автоповтора.
                # Удаляются только временные файлы ЭТОЙ задачи (префикс
                # '<база>.') и только те, что продолжать бессмысленно:
                # полный .part до этого уже переименован _promote_complete_parts.
                #
                # ВАЖНО: сопоставление только по формулировкам HTTP 416.
                # Голая подстрока "416" в error_msg — ложные срабатывания:
                # yt-dlp вставляет в текст ошибки полный URL googlevideo
                # (обрывы соединения, Max retries), где "416" встречается
                # в IP/портах/параметрах. Ложное срабатывание удаляло
                # докачанный multi-GB .part и начинало загрузку с нуля.
                is_http_416 = (
                    "requested range not satisfiable" in error_msg.lower()
                    or re.search(r"HTTP Error 416\b", error_msg) is not None
                )
                if is_http_416:
                    logger.warning(
                        "[416] id=%s: докачка невозможна, удаляю временные "
                        "файлы и начинаю заново (sizes в логе выше, контекст "
                        "'error')", self.task.video_id,
                    )
                    removed = self._remove_partial_files(base_filename)
                    if removed:
                        self.resume = False
                        self.task.progress = 0.0
                        self.task.segment_progress = 0.0
                        self.task.segment_downloaded = 0
                        self.task.segment_total = 0
                        self.task.error_message = ""
                        self.task.session_expired = False
                        self.task.status = "downloading"
                        # Начало с нуля — ещё одна попытка.
                        self.task.attempt_count += 1
                        if self.task_completed:
                            # Отдельный статус: UI показывает уведомление «докачка
                            # невозможна, качаем заново», чтобы сброс прогресса
                            # не выглядел молчаливой потерей данных.
                            self.task_completed.emit(self.task.video_id, "restarted")
                        continue

                # Результат неполный (размер не сошёлся с метаданными),
                # артефакты уже удалены — качаем заново сразу, не тратя
                # попытки автоповтора. Максимум два перезапуска: при
                # систематическом несовпадении (ошибочные метаданные)
                # выходим в обычную ошибку.
                if is_integrity_fail and self._integrity_restarts < 2:
                    self._integrity_restarts += 1
                    logger.warning(
                        "[integrity] id=%s: перезапуск %d/2 после "
                        "несовпадения размера", self.task.video_id,
                        self._integrity_restarts)
                    self.resume = False
                    self.task.progress = 0.0
                    self.task.segment_progress = 0.0
                    self.task.segment_downloaded = 0
                    self.task.segment_total = 0
                    self.task.error_message = ""
                    self.task.session_expired = False
                    self.task.status = "downloading"
                    self.task.attempt_count += 1
                    if self.task_completed:
                        # Отдельный статус: уведомление «файл оказался
                        # неполным, качаем заново» вместо 416-текста.
                        self.task_completed.emit(
                            self.task.video_id, "integrity_restarted")
                    continue

                # Ошибки доступа (приватное/удалённое видео, протухшая
                # сессия) не лечатся повторами: показываем сразу, без
                # бесконечного «Загрузка» с нулевым прогрессом.
                if _is_fatal_download_error(error_msg):
                    logger.warning(
                        "[fatal] id=%s: ошибка доступа, без автоповтора: %s",
                        self.task.video_id, error_msg[:200],
                    )
                    self.task.add_log_entry("error", error=error_msg)
                    self.task.status = "error"
                    self.task.error_message = error_msg
                    self.task.session_expired = _is_session_expired_error(error_msg)
                    self.task.age_restricted = _is_age_restricted_error(error_msg)
                    self.task.timer_stop()
                    self.task._attempt_open = False
                    if self.task_completed:
                        self.task_completed.emit(self.task.video_id, "error")
                    break

                # Автоповтор только если есть лимит попыток и он не исчерпан
                can_retry = self.task.retry_attempt < max_retries
                # Докачка возможна, если:
                #   - есть временные файлы этой задачи на диске (можно
                #     продолжить с места), или
                #   - yt-dlp явно не сказал «невозможно возобновить».
                # ВАЖНО: временные файлы yt-dlp называются
                # '<base>.<format_id>.<ext>.part' — не '<file>.part', а
                # task.file_path заполняется только при завершении загрузки.
                # Проверяем по фактическому префиксу outtmpl.
                part_exists = (
                    bool(self._partial_files_for_base(base_filename))
                    if base_filename else False
                )
                no_resume = "unable to resume" in error_msg.lower()
                # Если .part есть — докачка возможна независимо от текста ошибки.
                # Если .part нет — только если yt-dlp не сказал, что возобновить нельзя.
                resumable_hint = part_exists or (not no_resume)

                if can_retry and resumable_hint:
                    stalled = self.task._stalled_403
                    # Сначала даём новой сессии шанс с обычным интервалом.
                    if stalled > 3 and retry_delay < 300:
                        retry_delay = min(300, retry_delay * 2 ** min(stalled - 3, 9))
                    self.task.retry_attempt += 1
                    # Статус retrying: UI показывает фазы автоповтора и те же
                    # кнопки, что при загрузке (пауза/стоп/отмена), а в строке
                    # статуса виден текст ошибки и обратный отсчёт.
                    self.task.status = "retrying"
                    self.task.retry_phase = "waiting"
                    self.task.speed = 0.0
                    self.task.eta_seconds = 0
                    # Момент завершения ожидания — UI строит обратный отсчёт.
                    self.task.retry_waiting_until = time.time() + retry_delay
                    # Храним оригинальную причину сбоя, чтобы UI мог показать её
                    # в строке прогресса (error_message перезапишется отсчётом).
                    self.task.last_error = error_msg
                    self.task.add_log_entry("error", error=error_msg)
                    self.task.error_message = (
                        tr("Ошибка: {}").format(error_msg[:200])
                    )
                    self.task.add_log_entry(
                        "retry", n=self.task.retry_attempt,
                        max=max_retries, delay=retry_delay)
                    if self.task_completed:
                        self.task_completed.emit(self.task.video_id, "retrying")

                    # Ожидаем до следующей попытки, обновляя обратный отсчёт
                    # в status. Прерываем, если пользователь остановил или
                    # поставил паузу.
                    remaining = retry_delay
                    stopped = False
                    paused = False
                    while remaining > 0:
                        tick = min(1.0, remaining)
                        time.sleep(tick)
                        remaining -= tick
                        if self.task._stop_event.is_set():
                            stopped = True
                            break
                        if self.task.is_paused():
                            paused = True
                            break
                        if self.task.retry_phase != "waiting":
                            break
                        if remaining > 0:
                            self.task.error_message = (
                                tr("Ждём {}с — "
                                "повтор {}/{}").format(int(remaining), self.task.retry_attempt, max_retries)
                            )
                            if self.task_completed:
                                self.task_completed.emit(self.task.video_id, "retrying")

                    self.task.retry_waiting_until = 0.0
                    if stopped:
                        self._finalize_cancelled()
                        break
                    if paused:
                        self.task.status = "paused"
                        # Пауза — таймер останавливается до продолжения.
                        self.task.timer_stop()
                        if self.task_completed:
                            self.task_completed.emit(self.task.video_id, "paused")
                        break

                    # Пауза выдержана → следующая итерация цикла (докачка)
                    # YoutubeDL создаётся на каждой итерации. Обновляем и
                    # рабочую копию сессии, как при ручной докачке.
                    if stalled and (stalled % 3 == 0 or not self.task._stalled_403):
                        logger.info("[403] id=%s: новая сессия докачки", self.task.video_id)
                        _drop_cookie_copy(self._cookie_copy)
                        self._cookie_copy = _make_cookie_copy()
                    self.resume = True
                    self.task.status = "downloading"
                    self.task.retry_phase = "downloading"
                    self.task.error_message = ""
                    self.task.session_expired = False
                    # Автоповтор — ещё одна попытка.
                    self.task.attempt_count += 1
                    if self.task_completed:
                        self.task_completed.emit(self.task.video_id, "downloading")
                    continue

                # Повторы исчерпаны или ошибка не позволяет докачать
                self.task.add_log_entry("error", error=error_msg)
                self.task.status = "error"
                self.task.error_message = error_msg
                self.task.session_expired = _is_session_expired_error(error_msg)
                self.task.age_restricted = _is_age_restricted_error(error_msg)
                # Попытка закончилась ошибкой: таймер стоит до повтора,
                # следующий run() (кнопка «Повторить») её продолжит.
                self.task.timer_stop()
                self.task._attempt_open = False
                if self.task_completed:
                    self.task_completed.emit(self.task.video_id, "error")
                break

    def _build_final_filename(self) -> str:
        # Фактическая база уже содержит суффикс копии/коллизии: иначе
        # фолбэк мог бы «присвоить» файл исходной задачи.
        if self.task.download_base:
            return f"{self.task.download_base}.{self.config.get('format', 'mp4')}"
        return build_download_filename(self.task, self.config)

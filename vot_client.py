"""Клиент VOT (voice-over-translation Яндекса): субтитры для видео.

Субтитры YouTube не нужны: сервис распознаёт звук сам и отдаёт свои
ASR-дорожки плюс машинный перевод. Протокол неофициальный (vot.js, MIT):
protobuf-тела и HMAC-SHA256-подпись, см. ``VOT_SETTINGS``.
"""
import base64
import hashlib
import hmac
import json
import math
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Tuple

import requests

from i18n import tr

# Константы клиента vot.js (MIT). Ротируются вместе с версией Яндекс.Браузера:
# при 401/403 обновите их здесь — это единственное место.
VOT_SETTINGS = {
    "host": "https://api.browser.yandex.ru",
    "component_version": "26.11.1.1124",
    "hmac": "bt8xH3VOlb4mqf0nqAibnDOoiPlXsisf",
    "user_agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/154.0.0.0 YaBrowser/26.11.0.0 Safari/537.36"
    ),
}

SESSION_PATH = "/session/create"
SUBTITLES_PATH = "/video-subtitles/get-subtitles"
SESSION_MODULE = "video-translation"
DEFAULT_LANGUAGE = "auto"
SESSION_MIN_TTL = 60  # обновлять сессию заранее, за секунд до истечения


class VotError(Exception):
    """Ошибка VOT; текст пригоден для показа пользователю."""


# --- Мини-кодек protobuf (только varint и length-delimited) -----------------

def _pb_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        chunk = value & 0x7F
        value >>= 7
        if value:
            out.append(chunk | 0x80)
        else:
            out.append(chunk)
            return bytes(out)


def pb_string(field_number: int, value: str) -> bytes:
    """Поле типа string: тег (wire-type 2), длина, UTF-8."""
    data = str(value).encode("utf-8")
    return bytes([(field_number << 3) | 2]) + _pb_varint(len(data)) + data


def _read_varint(data: bytes, index: int) -> Tuple[int, int]:
    result = 0
    shift = 0
    while True:
        if index >= len(data):
            raise VotError(tr("VOT вернул некорректный ответ"))
        byte = data[index]
        index += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, index
        shift += 7
        if shift > 63:
            raise VotError(tr("VOT вернул некорректный ответ"))


def parse_message(data: bytes) -> List[Tuple[int, int, object]]:
    """Разобрать protobuf в список (поле, wire-type, значение)."""
    fields: List[Tuple[int, int, object]] = []
    index = 0
    size = len(data)
    while index < size:
        key, index = _read_varint(data, index)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, index = _read_varint(data, index)
        elif wire == 2:
            length, index = _read_varint(data, index)
            if index + length > size:
                raise VotError(tr("VOT вернул некорректный ответ"))
            value, index = data[index:index + length], index + length
        elif wire == 5:
            value, index = data[index:index + 4], index + 4
        elif wire == 1:
            value, index = data[index:index + 8], index + 8
        else:
            raise VotError(tr("VOT вернул некорректный ответ"))
        fields.append((number, wire, value))
    return fields


def _first(fields, number: int, default=None):
    for field_number, _wire, value in fields:
        if field_number == number:
            return value
    return default


def _field_text(fields, number: int, default: str = "") -> str:
    value = _first(fields, number)
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return default


def _field_int(fields, number: int, default: int = 0) -> int:
    value = _first(fields, number)
    return value if isinstance(value, int) else default


# --- Модель ответа ----------------------------------------------------------

@dataclass
class VotTrack:
    """Дорожка субтитров: исходный текст и/или его перевод."""

    language: str
    translated_language: str
    url: str
    translated_url: str
    has_translation: bool = False
    subtitle_id: int = 0

    @property
    def is_original(self) -> bool:
        """Дорожка с собственным текстом видео, без перевода."""
        return not self.translated_url or self.translated_language == self.language

    @property
    def download_url(self) -> str:
        return self.translated_url or self.url

    @property
    def output_language(self) -> str:
        """Код для имени файла: у оригинала суффикс «-asr», чтобы не затирать перевод."""
        base = (self.translated_language or self.language or "").strip()
        if not base:
            return ""
        return f"{base}-asr" if self.is_original else base


@dataclass
class VotSubtitles:
    """Ответ get-subtitles: ждёт ли сервер и какие дорожки готовы."""

    waiting: bool = False
    tracks: List[VotTrack] = field(default_factory=list)

    def outputs(self) -> Dict[str, VotTrack]:
        """Язык → дорожка для сохранения: без дублей по языку и по ссылке."""
        ordered: Dict[str, VotTrack] = {}
        urls = set()
        for track in self.tracks:
            if not track.download_url:
                continue
            key = track.output_language.strip()
            if not key or key in ordered or track.download_url in urls:
                continue
            ordered[key] = track
            urls.add(track.download_url)
        return ordered


def _format_timestamp(milliseconds: float) -> str:
    total = max(0, int(round(milliseconds)))
    hours, rest = divmod(total, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def _as_milliseconds(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


class VotClient:
    """HTTP-клиент VOT: сессия, список дорожек, JSON субтитров, SRT."""

    def __init__(self, config=None, timeout: int = 20, download_timeout: int = 30):
        self.config = config
        self.timeout = max(5, int(timeout))
        self.download_timeout = max(5, int(download_timeout))
        self.host = VOT_SETTINGS["host"].rstrip("/")
        self.component_version = VOT_SETTINGS["component_version"]
        self.user_agent = VOT_SETTINGS["user_agent"]
        self._hmac_key = VOT_SETTINGS["hmac"].encode("utf-8")
        # Воркер проксирует запросы в Яндекс (нужен вне РФ); пусто — напрямую.
        self.worker_host = ""
        self.use_proxy = False
        if config is not None:
            worker = str(config.get("subtitles.vot.worker_host", "") or "").strip()
            self.worker_host = worker.rstrip("/")
            self.use_proxy = bool(config.get("subtitles.vot.use_proxy", False))
        self._http_session = None
        self._session_uuid = ""
        self._secret_key = ""
        self._expires_at = 0.0
        self._lock = threading.Lock()

    # --- сеть --------------------------------------------------------------

    def _http(self):
        if self._http_session is None:
            session = requests.Session()
            # Прокси из окружения не подхватываем: к Яндексу по умолчанию прямо.
            session.trust_env = False
            proxy = ""
            if self.use_proxy and self.config is not None:
                proxy = str(self.config.get_proxy_url() or "")
            if proxy:
                session.proxies.update(http=proxy, https=proxy)
            self._http_session = session
        return self._http_session

    def _request(self, method: str, url: str, **kwargs):
        """Единственная точка сети — пробы подменяют этот метод."""
        return self._http().request(method, url, **kwargs)

    def _send(self, method: str, url: str, api: bool = True, **kwargs):
        try:
            response = self._request(method, url, **kwargs)
        except requests.RequestException as exc:
            raise VotError(tr("Сервер VOT не ответил: {}").format(exc)) from exc
        status = int(getattr(response, "status_code", 0) or 0)
        if status == 200:
            return response
        if status in (401, 403):
            if api:
                raise VotError(tr("VOT API изменился — обновите приложение"))
            raise VotError(tr("Ссылка на субтитры устарела — попробуйте ещё раз"))
        if status == 429:
            raise VotError(tr("VOT ограничил частоту запросов — попробуйте позже"))
        raise VotError(tr("VOT API недоступен: HTTP {}").format(status))

    def _base_headers(self) -> dict:
        return {
            "User-Agent": self.user_agent,
            "Accept": "application/x-protobuf",
            "Accept-Language": "en",
            "Content-Type": "application/x-protobuf",
            "Pragma": "no-cache",
            "Cache-Control": "no-cache",
        }

    def _post(self, path: str, body: bytes, headers: dict, timeout: int) -> bytes:
        url = self.host + path
        if self.worker_host:
            # Воркер ждёт обычные заголовки в base64-JSON.
            base = self.worker_host
            if not base.startswith(("http://", "https://")):
                base = "https://" + base
            url = base + path
            wrapped = base64.b64encode(
                json.dumps(headers, ensure_ascii=False).encode("utf-8")).decode()
            headers = {"X-VOT-Headers": wrapped,
                       "User-Agent": self.user_agent}
        response = self._send("POST", url, data=body, headers=headers, timeout=timeout)
        return response.content or b""

    def _sign(self, data: bytes) -> str:
        return hmac.new(self._hmac_key, data, hashlib.sha256).hexdigest()

    # --- сессия ------------------------------------------------------------

    def _ensure_session(self) -> Tuple[str, str]:
        with self._lock:
            if self._secret_key and time.time() < self._expires_at - SESSION_MIN_TTL:
                return self._session_uuid, self._secret_key
            self._create_session()
            return self._session_uuid, self._secret_key

    def _create_session(self):
        session_uuid = uuid.uuid4().hex.upper()
        body = pb_string(1, session_uuid) + pb_string(2, SESSION_MODULE)
        headers = self._base_headers()
        headers["Vtrans-Signature"] = self._sign(body)
        payload = self._post(SESSION_PATH, body, headers, self.timeout)
        fields = parse_message(payload)
        secret_key = _field_text(fields, 1)
        expires = _field_int(fields, 2) or 3600
        if not secret_key:
            raise VotError(tr("VOT вернул некорректный ответ"))
        self._session_uuid = session_uuid
        self._secret_key = secret_key
        self._expires_at = time.time() + max(expires, SESSION_MIN_TTL * 2)

    # --- API ---------------------------------------------------------------

    def fetch_tracks(self, video_url: str, language: str = DEFAULT_LANGUAGE) -> VotSubtitles:
        """Список дорожек субтитров для ссылки на видео."""
        url = str(video_url or "").strip()
        if not url:
            raise VotError(tr("Не удалось определить видео для субтитров VOT"))
        language = str(language or "").strip() or DEFAULT_LANGUAGE
        session_uuid, secret_key = self._ensure_session()
        body = pb_string(1, url) + pb_string(2, language)
        token = f"{session_uuid}:{SUBTITLES_PATH}:{self.component_version}"
        headers = self._base_headers()
        headers["Vsubs-Signature"] = self._sign(body)
        headers["Sec-Vsubs-Sk"] = secret_key
        headers["Sec-Vsubs-Token"] = f"{self._sign(token.encode('utf-8'))}:{token}"
        payload = self._post(SUBTITLES_PATH, body, headers, self.timeout)
        fields = parse_message(payload)
        result = VotSubtitles(waiting=bool(_field_int(fields, 1, 0)))
        for number, wire, value in fields:
            if number != 2 or wire != 2:
                continue
            sub = parse_message(value)
            language_code = _field_text(sub, 1)
            translated = _field_text(sub, 4)
            result.tracks.append(VotTrack(
                language=language_code,
                translated_language=translated,
                url=_field_text(sub, 2),
                translated_url=_field_text(sub, 5),
                has_translation=bool(_field_int(sub, 3, 0)),
                subtitle_id=_field_int(sub, 7, 0),
            ))
        return result

    def download_json(self, url: str) -> dict:
        """Скачать JSON субтитров по подписанной ссылке."""
        if not str(url or "").strip():
            raise VotError(tr("VOT вернул пустые субтитры"))
        response = self._send("GET", url, api=False,
                              headers={"User-Agent": self.user_agent},
                              timeout=self.download_timeout)
        try:
            document = response.json()
        except ValueError as exc:
            raise VotError(tr("VOT вернул некорректный ответ")) from exc
        if not isinstance(document, dict):
            raise VotError(tr("VOT вернул некорректный ответ"))
        return document

    @staticmethod
    def to_srt(document: dict) -> str:
        """JSON VOT → SRT (миллисекунды, конец = начало + длительность)."""
        items = document.get("subtitles") if isinstance(document, dict) else None
        if not isinstance(items, list):
            return ""
        blocks: List[str] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            text = " ".join(str(item.get("text") or "").split())
            if not text:
                continue
            text = text.replace("-->", "->")
            start = _as_milliseconds(item.get("startMs"))
            duration = _as_milliseconds(item.get("durationMs"))
            end = max(start + duration, start + 1.0)
            blocks.append(
                f"{len(blocks) + 1}\n"
                f"{_format_timestamp(start)} --> {_format_timestamp(end)}\n"
                f"{text}"
            )
        return "\n\n".join(blocks) + ("\n" if blocks else "")


def write_srt_atomic(path, text: str) -> None:
    """Записать SRT атомарно: временный файл рядом и os.replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)

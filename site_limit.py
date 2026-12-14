"""Глобальный лимит одновременных подключений к сайту (YouTube).

При большом количестве ОДНОВРЕМЕННЫХ сетевых обращений (метаданные,
превью, аватары каналов, сами загрузки, проверки прокси) сайт может
заблокировать доступ. Поэтому все сетевые вызовы приложения проходят
через один общий счётчик-семафор: одновременно открыто не больше
``max_site_connections`` подключений (по умолчанию 10; настраивается
в диалоге настроек, применяется на лету).

Модуль используется движком загрузок и WebView2-мостом; внутри — только
threading, поэтому импорт остаётся лёгким.

Слот занимает ВЕСЬ сетевой вызов целиком: загрузка видео держит слот
пока качается (у yt-dlp в этот момент есть открытое HTTPS-соединение),
короткий запрос превью — доли секунды. Лимит меняется на лету через
set_limit(): уже открытые подключения продолжают работать, новые
подчиняются новому лимиту.
"""
import threading
import time
from contextlib import contextmanager

# Значение по умолчанию; живёт в конфиге как max_site_connections.
DEFAULT_MAX_SITE_CONNECTIONS = 10


class SiteConnectionLimiter:
    """Счётчик одновременно открытых подключений к сайту.

    Реализован на Condition, а не на threading.Semaphore: семафор
    нельзя безопасно «перестроить» при активных держателях слота
    (release посчитается лишним и бросит ValueError), а Condition
    позволяет менять лимит на лету без риска для работающих вызовов.
    """

    def __init__(self, limit: int = DEFAULT_MAX_SITE_CONNECTIONS):
        self._cond = threading.Condition()
        self._limit = max(1, int(limit))
        self._active = 0

    @property
    def limit(self) -> int:
        """Текущий лимит одновременных подключений."""
        return self._limit

    @property
    def active(self) -> int:
        """Сколько подключений открыто прямо сейчас (для диагностики)."""
        with self._cond:
            return self._active

    def set_limit(self, limit: int) -> None:
        """Сменить лимит на лету (настройки сохранили новое значение).

        Уже открытые подключения НЕ рвутся: при уменьшении лимита новые
        вызовы ждут, пока счётчик опустится ниже нового порога. При
        увеличении ждущие потоки просыпаются и занимают свободные слоты.
        """
        new = max(1, int(limit))
        with self._cond:
            if new == self._limit:
                return
            self._limit = new
            # Разбудить всех ждущих: при росте лимита кто-то пройдёт
            # сразу; при уменьшении они перепроверят условие и уснут.
            self._cond.notify_all()

    def acquire(self, blocking: bool = True, timeout: float = None) -> bool:
        """Занять слот подключения. Возвращает False только при
        blocking=False/timeout, когда слот за отведённое время не достался.
        """
        with self._cond:
            if self._active < self._limit:
                self._active += 1
                return True
            if not blocking:
                return False
            deadline = None if timeout is None else time.monotonic() + timeout
            while self._active >= self._limit:
                if deadline is None:
                    self._cond.wait()
                else:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return False
                    self._cond.wait(remaining)
            self._active += 1
            return True

    def release(self) -> None:
        """Освободить слот (вызывается всегда, даже при ошибке вызова)."""
        with self._cond:
            if self._active > 0:
                self._active -= 1
                self._cond.notify()

    @contextmanager
    def connection(self):
        """Контекст сетевого вызова: держит слот на время тела with.

        Любое обращение к сайту оборачивается так::

            with site_limiter.connection():
                resp = requests.get(url, timeout=10)

        Слот освобождается и при исключении — иначе одна ошибка
        навсегда «съедала» бы разрешённое подключение.
        """
        self.acquire()
        try:
            yield
        finally:
            self.release()


# Единственный общий лимитер на всё приложение.
site_limiter = SiteConnectionLimiter()

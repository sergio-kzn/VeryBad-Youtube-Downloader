"""Центральное логирование приложения с режимом отладки.

Режим включается настройкой ``debug_logging`` (Настройки → Общие):

- **ВКЛ** — в ``logs/app.log`` пишется всё: действия пользователя,
  события интерфейса, фоновые операции (метаданные, превью, закачки).
  Файл ротируется: максимум 10 МБ активный + 1 копия.
- **ВЫКЛ** — в тот же файл пишутся только критические ошибки (ERROR+).

Краш-дампы faulthandler всегда пишутся в ``logs/crash.log`` независимо
от режима (это диагностика вылетов, критична всегда).

Все вызовы потокобезопасны: logging сам сериализует записи через блокировку
обработчика, фоновые потоки могут писать одновременно с GUI.
"""
from __future__ import annotations

import faulthandler
import logging
import logging.handlers
import sys
from pathlib import Path

import app_paths

# Логи — рядом с программой (в frozen-сборке — рядом с exe).
LOG_DIR = app_paths.LOGS_DIR
LOG_FILE = LOG_DIR / "app.log"
CRASH_FILE = LOG_DIR / "crash.log"
MAX_LOG_BYTES = 10 * 1024 * 1024  # 10 МБ на файл ротации

_logger = logging.getLogger("verybad.app")
_handler: logging.handlers.RotatingFileHandler | None = None
_console: logging.StreamHandler | None = None
_debug_enabled = False
_crash_file_open = False


def setup(debug_enabled: bool):
    """Настроить логирование. Безопасно вызывать повторно (смена режима в настройках)."""
    global _handler, _console, _debug_enabled, _crash_file_open
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"[logger] Не удалось создать папку логов {LOG_DIR}: {e}")
        return

    if _handler is None:
        _handler = logging.handlers.RotatingFileHandler(
            LOG_FILE, maxBytes=MAX_LOG_BYTES, backupCount=1, encoding="utf-8"
        )
        _handler.setFormatter(logging.Formatter(
            "%(asctime)s.%(msecs)03d [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        ))
        root = logging.getLogger()
        root.addHandler(_handler)
        # Модульные логгеры (downloader, thumbnail_loader, ...) наследуют
        # уровень от корня и пишут DEBUG+; в файл попадает то, что пропустит
        # уровень самого обработчика (см. ниже).
        root.setLevel(logging.DEBUG)
        # Дублировать критические ошибки в консоль/stderr всегда.
        # В windowed-сборке (PyInstaller) stderr нет — пропускаем.
        if sys.stderr is not None:
            _console = logging.StreamHandler(sys.stderr)
            _console.setFormatter(logging.Formatter("[%(levelname)s] %(name)s: %(message)s"))
            _console.setLevel(logging.ERROR)
            root.addHandler(_console)

    _debug_enabled = bool(debug_enabled)
    # ВКЛ — всё; ВЫКЛ — только критические ошибки
    _handler.setLevel(logging.DEBUG if _debug_enabled else logging.ERROR)

    # Краш-дампы — всегда в logs/crash.log, независимо от режима
    if not _crash_file_open:
        try:
            faulthandler.enable(open(CRASH_FILE, "a", encoding="utf-8"))
            _crash_file_open = True
        except (OSError, ValueError):
            faulthandler.enable()  # хотя бы в stderr

    _logger.info("Логирование перенастроено: режим отладки %s",
                 "ВКЛ (полные логи в logs/)" if _debug_enabled else "ВЫКЛ (только критические ошибки)")


def is_debug() -> bool:
    return _debug_enabled


def log_dir() -> Path:
    return LOG_DIR


def user_action(text: str):
    """Действие пользователя (логируется в режиме отладки)."""
    _logger.info("USER: %s", text)


def background(text: str):
    """Фоновая операция (метаданные, превью, загрузка) — режим отладки."""
    _logger.debug("BG: %s", text)


def warning(text: str):
    """Предупреждение: пишется в лог всегда, не только в режиме отладки."""
    _logger.warning("WARN: %s", text)

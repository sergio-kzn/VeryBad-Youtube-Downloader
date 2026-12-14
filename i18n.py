"""Локализация интерфейса.

Как это работает:
- Исходные строки в коде — русские. tr("Скачать") возвращает перевод
  текущего языка, а при его отсутствии — саму строку (русский текст).
  Поэтому русский язык работает без словаря, а неполный словарь любого
  другого языка деградирует построчно, а не ломает интерфейс.
- Словари лежат в locales/<код>.json в кодировке UTF-8:
      {"Скачать": "Download", ...}
- Чтобы добавить свой язык, положите рядом locales/<код>.json — язык
  появится в настройках автоматически. В значениях можно использовать
  фигурные скобки Python-формата ({}, {:.1f}, {{ }}) — tr() подставляет
  аргументы вызова через str.format.
- Язык выбирается в настройках и применяется сразу: set_language()
  вызывается в момент выбора, статические надписи переводит заново
  MainWindow._retranslate_ui() и SettingsDialog.retranslate_ui().
"""
import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

LOCALES_DIR = Path(__file__).resolve().parent / "locales"

# Человекочитаемые названия языков (ru — базовый, всегда доступен).
LANGUAGE_NAMES = {
    "ru": "Русский",
    "en": "English",
}

_current = "ru"
_dict = {}  # ключ = исходная русская строка


def set_language(lang):
    """Выбрать язык интерфейса и загрузить его словарь.

    Неизвестный язык (нет файла в locales/) откатывается на русский.
    """
    global _current, _dict
    _dict = {}
    _current = lang if lang in get_available_languages() else "ru"
    if _current == "ru":
        return
    path = LOCALES_DIR / f"{_current}.json"
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            _dict = {str(k): str(v) for k, v in data.items() if v is not None}
        else:
            logger.warning("Словарь %s должен быть JSON-объектом.", path)
    except (json.JSONDecodeError, IOError, OSError) as e:
        logger.warning("Не удалось загрузить словарь %s: %s. "
                       "Интерфейс останется на русском.", path, e)


def get_language():
    """Код текущего языка интерфейса."""
    return _current


def get_available_languages():
    """Все доступные языки: ru + все *.json в папке locales."""
    langs = dict(LANGUAGE_NAMES)
    if LOCALES_DIR.is_dir():
        for path in sorted(LOCALES_DIR.glob("*.json")):
            code = path.stem
            if code not in langs:
                # Название по умолчанию — код языка; автор словаря может
                # указать человекочитаемое имя в ключе "_language".
                name = code
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        meta = json.load(f)
                    name = str(meta.get("_language", code))
                except Exception:
                    pass
                langs[code] = name
    return langs


def tr(text, *args, **kwargs):
    """Перевести строку интерфейса.

    Ключ — исходная русская строка. Перевод при наличии подставляется из
    словаря текущего языка, иначе возвращается сама строка (русский).
    Аргументы подставляются в фигурные скобки через str.format — как у
    f-строк, но в момент вызова, поэтому перевод может менять их порядок.
    """
    translated = _dict.get(text, text)
    if args or kwargs:
        try:
            return translated.format(*args, **kwargs)
        except (IndexError, KeyError, ValueError):
            return translated
    return translated

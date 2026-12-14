"""Windows toast notifications with persistent history and unread count."""
import json
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional

import app_paths
from config import Config

KINDS = ("success", "error", "warning", "info")

KIND_LABELS = {
    "success": "Успех",
    "error": "Ошибка",
    "warning": "Внимание",
    "info": "Инфо",
}

HISTORY_LIMIT = 200

APP_ID = "VeryBadYoutubeDownloader"


# Колбэк клика по тосту назначается приложением (webview_app) после старта:
# set_activation_callback(callable). До этого клик ничего не делает.
_activation_callback = None


def set_activation_callback(fn) -> None:
    """Назначить функцию, вызываемую при клике по кнопке тоста (show_window)."""
    global _activation_callback
    _activation_callback = fn


def _on_toast_activated() -> None:
    if _activation_callback is not None:
        try:
            _activation_callback()
        except Exception:
            pass


def _normalize_kind(kind: str) -> str:
    return kind if kind in KINDS else "info"


class NotificationCenter2:
    """Notification center using winotify for Windows toasts."""

    def __init__(self, config: Config):
        self.config = config
        self._items: List[dict] = []
        self.unread_count = 0
        self._load()
        # Lazy import winotify
        self._winotify = None
        self._notifier = None
        try:
            import winotify
            self._winotify = winotify
            # Notifier нужен для callback_to_url: клик по кнопке тоста
            # запускает зарегистрированный колбэк через механизм winotify.
            self._notifier = winotify.Notifier(winotify.Registry(APP_ID))
            self._notifier.register_callback(_on_toast_activated)
        except Exception:
            self._notifier = None

    # --- Settings ---

    @staticmethod
    def _kind_key(kind: str) -> str:
        return f"notifications.on_{_normalize_kind(kind)}"

    def kind_enabled(self, kind: str) -> bool:
        return bool(self.config.get(self._kind_key(kind), True))

    def enabled(self) -> bool:
        return bool(self.config.get("notifications.enabled", True))

    def set_enabled(self, value: bool):
        self.config.set("notifications.enabled", bool(value))
        try:
            self.config.save()
        except Exception:
            pass

    # --- History ---

    def _history_path(self) -> Path:
        return app_paths.NOTIFICATIONS_PATH

    def _load(self):
        try:
            path = self._history_path()
            if path.exists():
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    self._items = [i for i in data
                                   if isinstance(i, dict)][-HISTORY_LIMIT:]
        except Exception:
            self._items = []

    def _save(self):
        try:
            path = self._history_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._items[-HISTORY_LIMIT:], f,
                          ensure_ascii=False, indent=2)
        except Exception:
            pass

    def history(self) -> List[dict]:
        return list(self._items)

    def clear_history(self):
        self._items = []
        self.unread_count = 0
        self._save()

    def reset_unread(self):
        self.unread_count = 0

    # --- Notify ---

    def notify(self, kind: str, title: str, message: str,
               flag_key: Optional[str] = None):
        """Record notification and show toast if allowed.

        History is ALWAYS written. Toast shown only when:
        - notifications.enabled is True
        - flag_key ? config[flag_key] : config[notifications.on_<kind>]
        """
        kind = _normalize_kind(kind)
        item = {
            "ts": time.time(),
            "kind": kind,
            "title": title,
            "message": message,
        }
        self._items.append(item)
        if len(self._items) > HISTORY_LIMIT:
            self._items = self._items[-HISTORY_LIMIT:]
        self.unread_count += 1
        self._save()
        self._show_toast(kind, title, message, flag_key)

    def _show_toast(self, kind: str, title: str, message: str,
                    flag_key: Optional[str] = None):
        """Show Windows toast via winotify (silent fail if unavailable).

        winotify 1.1.0 has no set_actions; use launch parameter for
        click-on-body activation. Inline callbacks require Notifier/Listener.
        """
        if not self.enabled():
            return
        if flag_key:
            if not self.config.get(flag_key, True):
                return
        elif not self.kind_enabled(kind):
            return
        if self._winotify is None:
            return
        try:
            toast = self._winotify.Notification(
                app_id=APP_ID,
                title=title,
                msg=message,
                icon=str(Path(__file__).resolve().parent / "resources" / "app.ico"),
            )
            if self._notifier is not None:
                try:
                    url = self._notifier.callback_to_url(_on_toast_activated)
                    toast.add_actions("Показать", url)
                except Exception:
                    pass  # кнопка не критична: тост остаётся информационным
            toast.show()
        except Exception:
            pass

    @staticmethod
    def format_ts(ts: float) -> str:
        try:
            return datetime.fromtimestamp(ts).strftime("%d.%m %H:%M:%S")
        except Exception:
            return "—"
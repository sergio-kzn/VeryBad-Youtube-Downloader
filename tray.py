"""System tray icon using pystray (Phase 5: pywebview migration).

Tray menu actions for the WebView2 application.
"""
import logging
import os
import threading
from pathlib import Path

import pystray
from PIL import Image, ImageDraw, ImageFont, ImageOps

import i18n
from config import Config


TRAY_RED = "#d12039"
TRAY_BLUE = "#007acc"
logger = logging.getLogger("verybad.app.tray")


class TrayIcon:
    """pystray system tray icon for the WebView2 application."""

    def __init__(self, window, engine, config: Config):
        self._window = window
        self._engine = engine
        self._config = config
        self._icon = None
        self._menu_items = {}
        self._running = False
        self._connection_state = "checking"
        self._icon_signature = None
        self._icon_lock = threading.Lock()

        # Load icon
        icon_path = Path(__file__).resolve().parent / "resources" / "app.ico"
        if icon_path.exists():
            with Image.open(icon_path) as icon_image:
                self._icon_image = icon_image.convert("RGBA")
        else:
            # Fallback: create a simple icon
            self._icon_image = Image.new("RGBA", (64, 64), (0, 122, 204, 255))

    def _get_pause_text(self, icon=None, item=None) -> str:
        """Dynamic pause/resume text based on engine state.

        pystray calls the text callable with (icon, item); accept both so
        opening the menu does not raise TypeError.
        """
        if getattr(self._engine, "global_paused", False):
            return i18n.tr("Продолжить все загрузки")
        return i18n.tr("Пауза — все загрузки")

    def _build_menu(self):
        """Build menu items dynamically (called on each open)."""
        tr = i18n.tr

        # Show window
        show_item = pystray.MenuItem(
            tr("Показать окно"),
            self._on_show,
            default=True,
        )

        # pystray calls action(icon, item).
        paste_items = [
            pystray.MenuItem(
                tr("Вставить ссылку (без загрузки)"),
                lambda icon, item: self._on_paste(auto_start=False, audio_only=False),
            ),
            pystray.MenuItem(
                tr("Вставить ссылку и поставить в очередь"),
                lambda icon, item: self._on_paste(auto_start=True, audio_only=False),
            ),
            pystray.MenuItem(
                tr("Вставить ссылку и скачать только аудио"),
                lambda icon, item: self._on_paste(auto_start=True, audio_only=True),
            ),
            pystray.MenuItem(
                tr("Вставить ссылку и загрузить титры"),
                lambda icon, item: self._on_paste(
                    auto_start=False, audio_only=False, subtitles=True),
            ),
        ]

        # Separator
        sep1 = pystray.Menu.SEPARATOR

        # Global pause toggle (dynamic text)
        pause_item = pystray.MenuItem(
            self._get_pause_text,
            self._on_toggle_pause,
        )

        # Open folder
        folder_item = pystray.MenuItem(
            tr("Открыть папку с видео"),
            self._on_open_folder,
        )

        # Separator
        sep2 = pystray.Menu.SEPARATOR

        # Speed limit toggle (checkable)
        speed_limit_item = pystray.MenuItem(
            lambda item: tr("Выключить временное ограничение скорости")
            if self._is_speed_limit_active() else tr("Включить временное ограничение скорости"),
            self._on_toggle_speed_limit,
            checked=lambda item: self._is_speed_limit_active(),
        )

        # Separator
        sep3 = pystray.Menu.SEPARATOR

        # Quit
        quit_item = pystray.MenuItem(
            tr("Выход"),
            self._on_quit,
        )

        return pystray.Menu(
            show_item,
            *paste_items,
            sep1,
            pause_item,
            folder_item,
            sep2,
            speed_limit_item,
            sep3,
            quit_item,
        )

    def _is_speed_limit_active(self) -> bool:
        """Check if temporary speed limit is active."""
        temporary_bps = self._config.get("temporary_speed_limit_bps", 0) or 0
        return bool(getattr(self._engine, "_temporary_speed_limit_on", False) and temporary_bps > 0)

    def run_detached(self):
        """Start tray icon in detached daemon thread."""
        if self._running:
            return
        self._running = True

        # Build initial menu
        menu = self._build_menu()

        self._icon = pystray.Icon(
            "VeryBadYoutubeDownloader",
            self._icon_image,
            title=APP_TITLE,
            menu=menu,
        )
        self._icon_signature = None
        self.refresh_icon()

        # Left click = show window
        self._icon.on_click = self._on_show

        # Run in daemon thread
        thread = threading.Thread(target=self._icon.run, name="pystray-tray", daemon=True)
        thread.start()

    def stop(self):
        """Stop tray icon."""
        with self._icon_lock:
            icon = self._icon
            self._icon = None
        if icon is not None:
            icon.stop()
        self._running = False

    def set_connection_state(self, state: str) -> None:
        self._connection_state = state
        self.refresh_icon()

    def refresh_icon(self) -> None:
        with self._icon_lock:
            icon = self._icon
            if icon is None:
                return
            with self._engine._lock:
                paused = self._engine.global_paused
                pause_reason = getattr(self._engine, "pause_reason", "")
                active = errors = 0
                for task in self._engine.tasks.values():
                    if task.status in ("fetching", "downloading", "retrying", "pending"):
                        active += 1
                    elif task.status == "error":
                        errors += 1
            connection_error = (self._connection_state in ("no_internet", "youtube_unreachable")
                                or pause_reason in ("youtube_sign_in", "youtube_rate_limit"))
            count = active or errors
            label = "99+" if count > 99 else str(count) if count else ""
            badge_color = TRAY_RED if connection_error or not active else TRAY_BLUE
            signature = (paused, connection_error, label, badge_color)
            if signature == self._icon_signature:
                return
            try:
                icon.icon = self._render_icon(*signature)
            except OSError:
                logger.warning("Не удалось обновить значок трея", exc_info=True)
                return
            self._icon_signature = signature

    def _render_icon(self, paused: bool, connection_error: bool,
                     label: str, badge_color: str) -> Image.Image:
        base = self._icon_image
        if not (paused or connection_error or label):
            return base

        size = base.width
        alpha = base.getchannel("A")
        if paused:
            background = TRAY_RED if connection_error else "#ffffff"
            foreground = "#ffffff" if connection_error else "#343a44"
            image = Image.new("RGBA", base.size, background)
            draw = ImageDraw.Draw(image)
            # Контур Lucide pause.svg на холсте 24×24.
            scale = size / (30 if label else 24)
            for left in (5, 14):
                outer = tuple(round(v * scale) for v in (left - 1, 2, left + 6, 22))
                inner = tuple(round(v * scale) for v in (left + 1, 4, left + 4, 20))
                draw.rounded_rectangle(outer, radius=round(2 * scale), fill=foreground)
                draw.rectangle(inner, fill=background)
        elif connection_error:
            image = ImageOps.colorize(base.convert("L"), "#ffffff", TRAY_RED).convert("RGBA")
        else:
            image = base.copy()
        image.putalpha(alpha)
        if label:
            self._draw_badge(image, label, badge_color)
        return image

    @staticmethod
    def _draw_badge(image: Image.Image, label: str, color: str) -> None:
        draw = ImageDraw.Draw(image)
        height = round(image.height * 0.60)
        padding = max(1, round(height * 0.12))
        try:
            font = ImageFont.truetype("arialbd.ttf", height)
        except OSError:
            font = ImageFont.load_default(size=height)
        left, top, right, bottom = draw.textbbox((0, 0), label, font=font)
        scale = min((height - 2 * padding) / (bottom - top),
                    (image.width - 2 * padding) / (right - left))
        font = font.font_variant(size=max(1, int(height * scale)))
        left, top, right, bottom = draw.textbbox((0, 0), label, font=font)
        width = min(image.width, max(height, right - left + 2 * padding))
        box = (image.width - width, image.height - height,
               image.width - 1, image.height - 1)
        draw.rounded_rectangle(box, radius=padding, fill=color)
        xy = (image.width - (width + right + left) / 2,
              image.height - (height + bottom + top) / 2)
        draw.text(xy, label, font=font, fill="#ffffff")

    # --- Menu handlers ---

    def _on_show(self, icon=None, item=None):
        """Show and restore window (LMB or menu item)."""
        if self._window is not None:
            try:
                self._window.show()
                self._window.restore()
            except Exception:
                pass

    def _on_paste(self, icon=None, item=None, auto_start=None, audio_only=None,
                  subtitles=False):
        """Paste link from tray with explicit mode.

        pystray calls action as action(icon, item): first two positional
        params are the icon and the MenuItem, so the explicit mode must be
        bound by a lambda/partial at menu-build time (see _build_menu).
        """
        if self._window is None:
            return
        try:
            # Import here to avoid circular
            import webview_app
            webview_app.paste_link(auto_start=auto_start, audio_only=audio_only,
                                    force_dialog=False, subtitles=subtitles)
        except Exception:
            pass

    def _on_toggle_pause(self, icon=None, item=None):
        """Toggle global pause."""
        if self._engine is None:
            return
        if getattr(self._engine, "global_paused", False):
            self._engine.resume_all()
        else:
            self._engine.pause_all()
        self.refresh_icon()

    def _on_open_folder(self, icon=None, item=None):
        """Open download folder."""
        path = Path(self._config.get_download_dir())
        if path.exists():
            try:
                os.startfile(str(path))
            except Exception:
                pass

    def _on_toggle_speed_limit(self, icon=None, item=None):
        """Toggle temporary speed limit."""
        if self._engine is None:
            return
        current = self._is_speed_limit_active()
        self._engine.set_temporary_speed_limit(not current)

    def _on_quit(self, icon=None, item=None):
        """Force quit application."""
        global _force_quit
        _force_quit = True
        if self._window is not None:
            try:
                self._window.destroy()
            except Exception:
                pass
        # Also stop the tray itself
        self.stop()
        # Force exit
        os._exit(0)


APP_TITLE = "VeryBad YouTube Downloader"
_force_quit = False

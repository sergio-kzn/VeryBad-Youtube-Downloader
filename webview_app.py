"""Entry point приложения на pywebview/WebView2."""
import argparse
import logging
import multiprocessing
import os
import sys
import threading
import time
from pathlib import Path

import webview

# PyInstaller runs this entry point as ``__main__``. Bridge callbacks import
# ``webview_app`` by name, so point that name at this live module and its state.
sys.modules.setdefault("webview_app", sys.modules[__name__])

import app_logger
import app_paths
import i18n
import notifications2
import theme
from config import Config
from downloader import DownloadEngine
from webapp_bridge import Bridge, _read_clipboard_text
from paste_links import parse_paste_links
from tray import TrayIcon

APP_TITLE = "VeryBad YouTube Downloader"
# В frozen-режиме (PyInstaller onedir) datas лежат в _internal/,
# а BASE_DIR указывает на каталог с exe. webapp/ кладётся через
# datas=('webapp','webapp') → _internal/webapp/.
if getattr(sys, "frozen", False):
    WEBAPP_DIR = Path(sys._MEIPASS).resolve() / "webapp"
else:
    WEBAPP_DIR = Path(__file__).resolve().parent / "webapp"

# Модульное состояние: окно/движок нужны guard-callback и будущему tray.py
_window = None
_engine = None
_bridge = None
_config = None
_tray_icon = None
_force_quit = False
_destroy_timer = None
_update_install_requested = False
_update_install_lock = threading.Lock()


def _has_active_downloads() -> bool:
    for task in _engine.tasks.values():
        if getattr(task, "status", None) in ("downloading", "retrying"):
            return True
    return False


def show_window() -> None:
    """Показать и поднять окно (вторая копия, будущий трей)."""
    if _window is None:
        return
    _window.show()
    _window.restore()


def hide_to_tray() -> None:
    if _window is not None:
        _window.hide()


def paste_link(auto_start=None, audio_only=None, force_dialog=False,
               subtitles=False) -> None:
    """Вставка ссылки вне веб-UI (трей/вторая копия; порт _paste_url)."""
    if _window is None or _bridge is None:
        return
    text = _read_clipboard_text()
    links, invalid = parse_paste_links(text)
    if auto_start is None:
        auto_start = bool(_config.get("auto_download", False))
    if audio_only is None:
        audio_only = bool(_config.get("audio_only_mode", False))
    if subtitles:
        for url, _video_id in links:
            _bridge.api.add_url(url, auto_start=False, audio_only=False,
                                subtitles=True)
        return
    if not links or force_dialog:
        show_window()
        _bridge._js_call("window.App && window.App.openPasteDialog(%s, %s, %s)"
                         % (_js_str(text), _js_bool(auto_start), _js_bool(audio_only)))
        return
    if len(links) == 1:
        _bridge.api.add_url(links[0][0], auto_start=auto_start,
                            audio_only=audio_only)
        return
    _bridge._js_call(
        "window.App && window.App.confirmMultiPaste(%s, %s, %s)"
        % (_js_str([u for u, _ in links]), _js_bool(auto_start),
           _js_bool(audio_only)))


def _js_str(value) -> str:
    import json
    return json.dumps(value, ensure_ascii=False)


def _js_bool(value) -> str:
    return "true" if value else "false"


def _inject_bootstrap() -> None:
    """events.loaded: стартовые тема/язык из конфига в JS (шаг 8 плана)."""
    if _window is None or _config is None:
        return
    payload = {
        "theme": theme.resolve_theme(_config.get("theme", "auto")),
        "theme_raw": _config.get("theme", "auto"),
        "language": _config.get("language", "ru"),
    }
    script = ("window.__bootstrap=%s; "
              "if (window.__applyBootstrap) window.__applyBootstrap();"
              % _js_str(payload))
    try:
        _window.evaluate_js(script)
        # Подтверждаем запуск только если bootstrap главного окна выполнен.
        import updater
        updater.mark_updated_ok()
    except Exception as exc:
        logging.getLogger("webview_app").warning(
            "Bootstrap/подтверждение обновления не выполнено: %s", exc)


def on_closing() -> bool:
    """events.closing: False отменяет закрытие (winforms args.Cancel)."""
    global _force_quit
    if _config.get("minimizeToTrayOnClose", False) and not _force_quit:
        hide_to_tray()
        return False
    if not _force_quit and _has_active_downloads():
        # Спросить подтверждение в JS; выход придёт через Api.force_quit.
        # evaluate_js блокирует вызывающего до закрытия window.confirm,
        # поэтому из GUI-потока (обработчик closing) его звать нельзя —
        # иначе дедлок с destroy() из js_api-потока.
        threading.Thread(
            target=lambda: _bridge._js_call(
                "window.App && window.App.confirmQuit()"),
            daemon=True).start()
        return False
    return True


def on_minimized() -> None:
    if _config.get("minimizeToTrayOnMinimize", False):
        hide_to_tray()


def on_closed() -> None:
    """Реальное закрытие окна: штатное завершение движка."""
    if _engine is None:
        return
    _engine.begin_shutdown()
    logging.getLogger("webview_app").info(
        "Ожидание остановки потоков загрузок (до 15 с)...")
    deadline = time.monotonic() + 15
    while not _engine.downloads_stopped() and time.monotonic() < deadline:
        time.sleep(0.1)
    if _tray_icon is not None:
        _tray_icon.stop()
    # Установка обновления: приложение закрывается, detached self_update.ps1
    # (запущен ДО смерти процесса) дождётся pid и заменит файлы.
    if _update_install_requested:
        try:
            import updater
            handed_off = updater.handoff()
            if not handed_off:
                logging.getLogger("webview_app").error(
                    "Передача установки обновления не выполнена")
                updater._set_state(status="error",
                                   error="Не удалось запустить установщик обновления")
        except Exception as exc:
            logging.getLogger("webview_app").error(
                "Запуск self_update.ps1 не удался: %s", exc)
            try:
                import updater
                updater._set_state(status="error", error=str(exc))
            except Exception:
                pass


def _updates_install_api() -> dict:
    """Подтверждённая установка обновления: один выход + handoff."""
    global _update_install_requested
    with _update_install_lock:
        if _update_install_requested:
            return {"ok": True, "already_requested": True}
        if not getattr(sys, "frozen", False):
            return {"ok": False, "error": "updates_require_installed_build"}
        if _engine is None:
            return {"ok": False, "error": "engine_unavailable"}
        with _engine._lock:
            if any(getattr(task, "status", None) in
                   ("downloading", "retrying", "fetching")
                   for task in _engine.tasks.values()):
                return {"ok": False, "error": "busy_downloads"}
        import updater
        if not updater.staged_manifest():
            return {"ok": False, "error": "not_staged"}
        if _config is not None:
            try:
                import version
                _config.set("updates.last_seen_version", version.__version__)
                _config.save()
            except Exception as exc:
                logging.getLogger("webview_app").warning(
                    "Не удалось сохранить текущую версию перед обновлением: %s", exc)
        updater._set_state(status="installing")
        _update_install_requested = True
        try:
            result = _force_quit_api()
        except Exception as exc:
            _update_install_requested = False
            updater._set_state(status="staged", error=str(exc))
            return {"ok": False, "error": "force_quit_failed"}
        if not result or not result.get("ok"):
            _update_install_requested = False
            updater._set_state(status="staged", error="force_quit_failed")
        return result


def _startup_update_check() -> None:
    """Фоновая автопроверка обновлений при старте (mode == startup)."""
    if _config is None or _bridge is None:
        return
    try:
        import updater
        if not updater.should_autostart_check(_config):
            return
    except Exception as exc:
        logging.getLogger("webview_app").warning(
            "Автопроверка обновлений недоступна: %s", exc)
        return

    def work():
        try:
            import updater
            state = updater.check_release(_config, manual=False)
            if state.get("available"):
                logging.getLogger("webview_app").info(
                    "Доступно обновление: %s -> %s",
                    state.get("current"), state.get("latest"))
                if _config.get("updates.auto_install", False) and getattr(sys, "frozen", False):
                    staged = updater.download_and_stage(_config, "", "")
                    if staged.get("staged") or staged.get("status") == "staged":
                        while _has_active_downloads():
                            time.sleep(5)
                        result = _updates_install_api()
                        if not result or not result.get("ok"):
                            logging.getLogger("webview_app").warning(
                                "Автоустановка обновления не удалась: %s",
                                (result or {}).get("error"))
        except Exception as exc:
            logging.getLogger("webview_app").warning(
                "Автопроверка обновлений не удалась: %s", exc)
        _bridge._queue_status_meta()

    threading.Thread(target=work, name="startup-update-check",
                     daemon=True).start()


def _start_activation_server(guard) -> None:
    """No-op: win32 single_instance активирует через PostMessageW.
    Оставлено для совместимости API webview_app.main()."""
    pass


def _smoke_test() -> None:
    """Check packaged WebView assets and runtime without opening the window."""
    app_logger.setup(False)
    required = (
        WEBAPP_DIR / "index.html",
        WEBAPP_DIR / "settings.html",
        Path(__file__).resolve().parent / "resources" / "icons" / "play.svg",
        Path(__file__).resolve().parent / "locales" / "en.json",
        Path(app_paths.ffmpeg_executable()),
    )
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise RuntimeError("WebView package is missing files: " + ", ".join(missing))
    logging.getLogger("webview_app").info("WebView package smoke test passed")


def _apply_webview2_proxy(config) -> None:
    """Прокси программы для WebView2 (окно входа и скрытый маркер).

    WebView2 не принимает прокси через create_window; единственный путь —
    флаг --proxy-server. Эксперимент (CDP/WMI, зонд pkgI) показал: Chromium
    читает переменную окружения WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS при
    создании браузерного процесса, поэтому она задаётся ДО webview.start;
    все окна процесса (вход YouTube, маркер) живут в одном браузерном
    процессе и наследуют флаг.

    Ограничение (экспериментально): user:pass@host в --proxy-server Chromium
    отвергает целиком (ERR_NO_SUPPORTED_PROXIES), поэтому учётные данные
    отбрасываются — прокси маршрутизируется, но окна WebView2 не смогут
    ответить на 407 (yt-dlp авторизуется как раньше). Задокументировано
    в tooltip «Требуется авторизация» (settings.js).
    """
    log = logging.getLogger("webview_app")
    url = ""
    try:
        url = config.get_proxy_url() or ""
    except Exception as exc:  # повреждённый конфиг не должен ронять старт
        log.warning("не удалось получить прокси для WebView2: %s", exc)
    if not url:
        # «Без прокси»: env не ставится (проверка плана пакета I).
        os.environ.pop("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", None)
        log.info("встроенный браузер: прокси не задан — прямое подключение")
        return
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    scheme = (parts.scheme or "http").lower()
    host_port = parts.netloc.rsplit("@", 1)[-1]
    if scheme.startswith("socks"):
        if scheme == "socks":
            scheme = "socks5"
        flag_url = f"{scheme}://{host_port}"
    else:
        # https:// в конфиге означает обычный HTTP-прокси для CONNECT-туннеля
        # (паритет apply_qt_proxy: TLS-до-прокси локальные прокси не слушают).
        flag_url = f"http://{host_port}"
    os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = \
        f"--proxy-server={flag_url}"
    log.info("встроенный браузер: через прокси %s", flag_url)


def main() -> None:
    global _config, _engine, _bridge, _window, _force_quit

    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke-test", action="store_true",
                        help="Check packaged files without starting the GUI")
    parser.add_argument("--debug", action="store_true",
                        help="DevTools в окне WebView")
    parser.add_argument("--remote-debugging-port", type=int, default=None,
                        help="CDP-порт WebView2 (для зондов)")
    args = parser.parse_args()
    if args.smoke_test:
        _smoke_test()
        return

    _config = Config()
    app_logger.setup(bool(_config.get("debug_logging", False)))
    i18n.set_language(_config.get("language", "ru"))
    # Прокси программы для WebView2 (вход, маркер): без него браузер ходит
    # напрямую и рвёт TLS на машинах без прямого доступа к YouTube —
    # WebView2 получает настройки до запуска браузерного процесса.
    _apply_webview2_proxy(_config)

    from single_instance import SingleInstanceGuard
    guard = SingleInstanceGuard()
    if not guard.try_lock():
        if guard.notify_running_instance():
            print("[single-instance] Приложение уже запущено — окно "
                  "активировано.")
        else:
            print("[single-instance] Приложение уже запущено.")
        sys.exit(0)
    app_paths.cleanup_abandoned_temporary_files()
    _start_activation_server(guard)

    _engine = DownloadEngine(
        _config, max_concurrent=_config.get("max_concurrent_downloads", 1))
    _engine.restore_state(notify=False)

    _bridge = Bridge(_engine, _config)
    # expose для JS: подтверждённый выход и смена темы (до create_window —
    # pywebview строит js-мост по атрибутам объекта)
    _bridge.api.force_quit = _force_quit_api
    _bridge.api.set_theme = _set_theme_api
    _bridge.api.updates_install = _updates_install_api
    # Автопроверка обновлений при старте — фон, UI не ждёт.
    _startup_update_check()
    # Клик по кнопке тоста -> развернуть окно (Phase 5)
    notifications2.set_activation_callback(show_window)

    resolved_theme = theme.resolve_theme(_config.get("theme", "auto"))
    palette = theme.THEMES[resolved_theme]
    if args.remote_debugging_port:
        webview.settings["REMOTE_DEBUGGING_PORT"] = args.remote_debugging_port

    _window = webview.create_window(
        APP_TITLE,
        url=str(WEBAPP_DIR / "index.html") + "?theme=" + resolved_theme,
        js_api=_bridge.api,
        width=1000, height=700,
        min_size=(480, 400),
        background_color=palette["bg"],
        hidden=False,
    )
    _bridge.attach_window(_window)

    _window.events.closing += on_closing
    _window.events.minimized += on_minimized
    _window.events.closed += on_closed
    _window.events.loaded += _inject_bootstrap

    # Tray icon (Phase 5): created after window exists
    _tray_icon = TrayIcon(_window, _engine, _config)
    _bridge.attach_tray(_tray_icon)
    _tray_icon.run_detached()

    from youtube_auth2 import webview_storage_path

    webview.start(debug=args.debug, http_server=True, private_mode=False,
                  storage_path=str(webview_storage_path()))


def _force_quit_api() -> dict:
    """Подтверждённый выход из JS: обход закрытия-в-трей."""
    global _force_quit, _destroy_timer
    _force_quit = True
    if _tray_icon is not None:
        _tray_icon.stop()
    if _window is not None and _destroy_timer is None:
        # destroy требует GUI-поток; синхронный вызов из js_api-потока
        # дедлочится (GUI-поток в этот момент внутри evaluate_js).
        _destroy_timer = threading.Timer(0.1, _destroy_window)
        _destroy_timer.daemon = True
        _destroy_timer.start()
    return {"ok": True}


def _destroy_window() -> None:
    """Отложенный destroy: один раз, с защитой от повторного вызова."""
    if _window is None:
        return
    try:
        _window.destroy()
    except Exception as exc:
        logging.getLogger("webview_app").warning(
            "destroy окна не выполнен: %s", exc)


# --- Волна 6a: YouTube-авторизация (окно входа WebView2) -------------------

_login_window = None


def show_login_window(on_saved=None) -> None:
    """Открыть или поднять окно входа в YouTube."""
    global _login_window
    if _login_window is not None and not _login_window.is_done():
        _login_window.show()
        return

    from youtube_auth2 import YoutubeLoginDialog2

    theme_name = _config.get("theme", "auto") if _config else "auto"
    _login_window = YoutubeLoginDialog2(on_saved=on_saved, theme_name=theme_name)


def hide_login_window() -> None:
    """Скрыть окно входа (если нужно закрыть принудительно)."""
    global _login_window
    login = _login_window
    if login is not None:
        try:
            login.close_window()
        except Exception:
            pass
        login.wait_for_save()
        if _login_window is login:
            _login_window = None


def clear_login_cookies() -> None:
    """Очистить cookies в профиле браузера приложения."""
    hide_login_window()
    if _window is not None:
        _window.clear_cookies()


# --- Отдельное окно настроек (перенос из #settingsDialog) -------------------

_settings_window = None
_settings_destroy_timer = None


def open_settings_window() -> bool:
    """Открыть окно настроек (одно на процесс; повторный вызов — поднять)."""
    global _settings_window, _settings_destroy_timer
    if _settings_window is not None:
        # Окно reopening: отмена отложенного destroy, иначе таймер
        # уничтожит только что поднятое окно (гонка reopen↔destroy)
        if _settings_destroy_timer is not None:
            _settings_destroy_timer.cancel()
            _settings_destroy_timer = None
        try:
            _settings_window.show()
            _settings_window.restore()
            return True
        except Exception:
            _settings_window = None
    if _bridge is None or _config is None:
        return False
    resolved_theme = theme.resolve_theme(_config.get("theme", "auto"))
    palette = theme.THEMES[resolved_theme]
    _settings_window = webview.create_window(
        i18n.tr("Настройки"),
        url=str(WEBAPP_DIR / "settings.html") + "?theme=" + resolved_theme,
        js_api=_bridge.api,
        width=720, height=460,
        min_size=(480, 360),
        background_color=palette["bg"],
    )
    _bridge.attach_secondary(_settings_window)
    _settings_window.events.loaded += _inject_settings_bootstrap
    _settings_window.events.closed += _on_settings_closed
    return True


def fit_settings_window(height: int, viewport_height: int,
                        screen_height: int, screen_top: int) -> None:
    window = _settings_window
    if window is None or viewport_height <= 0 or height <= 0 or screen_height <= 0:
        return
    current_height = window.height
    frame_height = max(0, current_height - viewport_height)
    target_height = min(height + frame_height, screen_height)
    if target_height == current_height:
        return
    target_y = min(window.y + (current_height - target_height) // 2,
                   screen_top + screen_height - target_height)
    window.resize(window.width, target_height)
    window.move(window.x, max(screen_top, target_y))


def _on_settings_closed() -> None:
    """events.closed окна настроек: сбросить ссылку (повторное открытие)."""
    global _settings_window
    window = _settings_window
    _settings_window = None
    if _bridge is not None and window is not None:
        _bridge.detach_secondary(window)


def _inject_settings_bootstrap() -> None:
    """events.loaded окна настроек: стартовые тема/язык из конфига."""
    if _settings_window is None or _config is None:
        return
    payload = {
        "theme": theme.resolve_theme(_config.get("theme", "auto")),
        "language": _config.get("language", "ru"),
    }
    script = ("window.__bootstrap=%s; "
              "if (window.__applyBootstrap) window.__applyBootstrap();"
              % _js_str(payload))
    try:
        _settings_window.evaluate_js(script)
    except Exception as exc:
        print(f"[bootstrap] Не удалось внедрить __bootstrap настроек: {exc}")


def close_settings_window() -> None:
    """Закрыть окно настроек: destroy только через Timer (js_api-поток)."""
    global _settings_destroy_timer
    window = _settings_window
    if window is None or _settings_destroy_timer is not None:
        return
    # Таймер помнит своё окно: reopen создаст новый объект, который
    # destroy чужого таймера не тронет (сравнение объектов)
    _settings_destroy_timer = threading.Timer(
        0.1, _destroy_settings_window, args=(window,))
    _settings_destroy_timer.daemon = True
    _settings_destroy_timer.start()


def _destroy_settings_window(window) -> None:
    """Отложенный destroy окна настроек: один раз, с защитой от повтора."""
    global _settings_window, _settings_destroy_timer
    _settings_destroy_timer = None
    # За окном мог reopen: текущее _settings_window — уже другой объект
    if window is None or _settings_window is not window:
        return
    _settings_window = None
    try:
        window.destroy()
    except Exception as exc:
        logging.getLogger("webview_app").warning(
            "destroy окна настроек не выполнен: %s", exc)
    finally:
        # closed от pywebview приходит после обнуления ссылки — убираем
        # окно из рассылки здесь, независимо от порядка событий
        if _bridge is not None:
            _bridge.detach_secondary(window)


def _set_theme_api(name: str) -> dict:
    """Тема применяется на стороне JS (data-theme); Python сохраняет выбор."""
    if name not in ("auto",) and name not in theme.THEMES:
        return {"ok": False}
    if _config is not None:
        _config.set("theme", name)
    return {"ok": True}


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()

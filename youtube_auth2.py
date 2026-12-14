"""YouTube авторизация через WebView2 (pywebview) — волны 6a/6b.

Окно авторизации использует WebView2:
- YoutubeLoginDialog2: окно входа (WebView2, https://www.youtube.com/)
- YoutubeWatchMarker2: скрытое окно отметки просмотра (волна 6b)
- модульный API (cookies_present, cookie_meta, save_session_cookies,
  delete_saved_session, apply_ui_config)
- user-data-dir под app_paths (портативность)
- Netscape-формат кук для yt-dlp
"""
import email.utils
import json
import logging
import re
import tempfile
import threading
import time
from html import escape
from http.cookiejar import Cookie
from pathlib import Path

import app_paths
import theme
from i18n import tr
from yt_dlp.cookies import YoutubeDLCookieJar

logger = logging.getLogger(__name__)

# Пути снапшота — в data/ (git-игнорируются)
COOKIES_PATH = app_paths.DATA_DIR / "youtube_cookies.txt"
META_PATH = app_paths.DATA_DIR / "youtube_cookies_meta.json"
_EMBEDDED_BROWSER = "embedded"
_SIGN_IN_URL = ("https://accounts.google.com/ServiceLogin?service=youtube"
                "&continue=https%3A%2F%2Fwww.youtube.com%2F")
_YOUTUBE_URL = "https://www.youtube.com/"

# Домены для отбора кук
_COOKIE_DOMAINS = ("youtube.com", "youtube-nocookie.com", "google.com")

# Наличие любой из этих кук = в браузере есть сессия Google
_AUTH_COOKIE_NAMES = (
    "LOGIN_INFO", "SID", "HSID", "SSID",
    "__Secure-1PSID", "__Secure-3PSID",
)

# Кука согласия на cookie-баннер
_CONSENT_COOKIE_NAME = "SOCS"
_CONSENT_COOKIE_VALUE = "CAI"

# Живой конфиг авторизации.
_UI_CONFIG = None


class YoutubeAuthError(Exception):
    """Ошибка сохранения сессии. str(e) — готовое сообщение для UI."""


def _domain_allowed(domain: str) -> bool:
    host = (domain or "").lstrip(".").split(":")[0].lower()
    return any(host == d or host.endswith("." + d) for d in _COOKIE_DOMAINS)


def _looks_authorized(cookies) -> bool:
    names = {c.name for c in cookies}
    return any(name in names for name in _AUTH_COOKIE_NAMES)


def apply_ui_config(config) -> None:
    """Запомнить конфиг для настроек (live config)."""
    global _UI_CONFIG
    _UI_CONFIG = config


def _config_int(key: str, default: int) -> int:
    try:
        value = _UI_CONFIG.get(key, default) if _UI_CONFIG else default
        return int(value)
    except (TypeError, ValueError):
        return default


def _config_bool(key: str, default: bool = False) -> bool:
    try:
        value = _UI_CONFIG.get(key, default) if _UI_CONFIG else default
        return bool(value)
    except Exception:
        return default


def cookies_present() -> bool:
    """Есть ли валидный снапшот с авторизационными куками."""
    try:
        jar = YoutubeDLCookieJar(str(COOKIES_PATH))
        jar.load(ignore_discard=True, ignore_expires=True)
    except Exception:
        return False
    return _looks_authorized(jar)


def cookie_meta() -> dict:
    """Метаданные последнего снапшота ({browser, time, count}) или {}."""
    try:
        data = json.loads(META_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def _network_cookie(c: dict) -> Cookie:
    """dict из get_cookies → http.cookiejar.Cookie."""
    expires = 0
    exp = c.get("expires") or 0
    if isinstance(exp, str) and exp:
        try:
            expires = int(email.utils.mktime_tz(
                email.utils.parsedate_tz(exp)))
        except (TypeError, ValueError):
            expires = 0
    elif isinstance(exp, (int, float)):
        expires = int(exp)
    domain = c.get("domain", "")
    dot = domain.startswith(".")
    return Cookie(
        version=0,
        name=c.get("name", ""),
        value=c.get("value", ""),
        port=None, port_specified=False,
        domain=domain, domain_specified=dot, domain_initial_dot=dot,
        path=c.get("path", "/"), path_specified=True,
        secure=bool(c.get("secure", False)), expires=expires or None,
        discard=not expires,
        comment=None, comment_url=None,
        rest={"HttpOnly": ""} if c.get("httponly", False) else {},
    )


def save_session_cookies(network_cookies) -> dict:
    """Куки из WebView2 (window.get_cookies) → снапшот Netscape + meta.

    network_cookies: список словарей с ключами name, value, domain, path,
    secure, httponly, expires (как возвращает window.get_cookies).
    """
    cookies = []
    now = time.time()
    for c in network_cookies:
        if _domain_allowed(c.get("domain", "")):
            cookie = _network_cookie(c)
            if not cookie.is_expired(now):
                cookies.append(cookie)

    if not cookies:
        raise YoutubeAuthError(
            "Куки YouTube не найдены — откройте YouTube во встроенном браузере.")
    if not _looks_authorized(cookies):
        raise YoutubeAuthError(
            "Сессия Google не найдена — войдите на YouTube во встроенном "
            "браузере.")

    snapshot = YoutubeDLCookieJar()
    for c in cookies:
        snapshot.set_cookie(c)
    with tempfile.NamedTemporaryFile(
        dir=COOKIES_PATH.parent, prefix="ytdl_cookies_", suffix=".txt", delete=False,
    ) as file:
        temporary_path = Path(file.name)
    try:
        snapshot.save(str(temporary_path))
        temporary_path.replace(COOKIES_PATH)
    finally:
        temporary_path.unlink(missing_ok=True)

    meta = {
        "browser": _EMBEDDED_BROWSER,
        "time": time.strftime("%Y-%m-%d %H:%M"),
        "count": len(cookies),
    }
    try:
        META_PATH.write_text(
            json.dumps(meta, ensure_ascii=False, indent=2),
            encoding="utf-8")
    except OSError as e:
        logger.warning("Не удалось записать метаданные куки: %s", e)
    logger.info("сессия Google сохранена во встроенном браузере (%d кук)",
                len(cookies))
    return meta


def delete_saved_session() -> None:
    """Удалить снапшот сессии и метаданные."""
    COOKIES_PATH.unlink(missing_ok=True)
    META_PATH.unlink(missing_ok=True)
    logger.info("сессия Google удалена пользователем")


# --- Общий код окон WebView2 -------------------------------------------------

def webview_storage_path() -> Path:
    """user-data-dir под app_paths (портативность)."""
    user_data_dir = app_paths.DATA_DIR / "youtube_auth2"
    user_data_dir.mkdir(parents=True, exist_ok=True)
    return user_data_dir


def _snapshot_cookies_as_dicts() -> list:
    """Снапшот Netscape → список dict для пуша в CookieManager."""
    try:
        jar = YoutubeDLCookieJar(str(COOKIES_PATH))
        jar.load(ignore_discard=True, ignore_expires=True)
    except Exception:
        return []
    out = []
    for c in jar:
        if not _domain_allowed(c.domain):
            continue
        out.append({
            "name": c.name,
            "value": c.value or "",
            "domain": c.domain,
            "path": c.path or "/",
            "secure": bool(c.secure),
            "httponly": "HttpOnly" in (c._rest or {}),
            "expires": (c.expires if c.expires else 0),
        })
    return out


def _consent_cookie() -> dict:
    """SOCS-кука согласия (D4: маркер добавляет сам)."""
    return {
        "name": _CONSENT_COOKIE_NAME,
        "value": _CONSENT_COOKIE_VALUE,
        "domain": ".youtube.com",
        "path": "/",
        "secure": False,
        "httponly": False,
        "expires": int(time.time()) + 365 * 24 * 3600,
    }


# JS: восстановить сессию — куки через pywebview js_api (CookieManager),
# не-httpOnly-куки идут document.cookie (domain-лидером).
_PUSH_COOKIES_JS = """
(function(cookies) {
    var api = window.pywebview && window.pywebview.api;
    if (!api) return JSON.stringify({ok: false, reason: 'no-api'});
    return api.restore_session(cookies)
        .then(function(r) { return JSON.stringify(r); });
})(%(payload)s)
"""

# JS: проверить вход через ytcfg (три-статус: true/false/null) + имя аккаунта.
# Null = страница ещё не дорисовалась — ретрай, а не «не вошёл».
_ACCOUNT_JS = """
(function() {
    var out = {signed_in: null, account: '', account_name: ''};
    var logged = null;
    try {
        var flag = window.ytcfg && ytcfg.get('LOGGED_IN');
        if (flag === true) logged = true;
        else if (flag === false) logged = false;
    } catch (e) {}
    try {
        var un = window.ytcfg && ytcfg.get('USER_ACCOUNT_NAME');
        if (un) out.account_name = String(un);
    } catch (e) {}
    var head = document.querySelector('ytd-masthead');
    var labels = [];
    if (head) {
        var avatar = head.querySelector('#avatar-btn')
            || head.querySelector('ytd-topbar-menu-button-renderer button')
            || head.querySelector('button[aria-label]');
        if (avatar) {
            labels.push(avatar.getAttribute('aria-label') || '');
            var inner = avatar.querySelector('img[alt]');
            if (inner) labels.push(inner.getAttribute('alt') || '');
        }
        var img = head.querySelector('img[alt]');
        if (img) labels.push(img.getAttribute('alt') || '');
    }
    var joined = labels.join(' ');
    var hasAccount = /@|Аккаунт|Account/i.test(joined)
        && !/Войти|Sign in|Вход/i.test(joined);
    if (logged !== null) {
        out.signed_in = logged;
    } else if (hasAccount) {
        out.signed_in = true;
    }
    for (var i = 0; i < labels.length; i++) {
        var s = (labels[i] || '').trim();
        if (s && /@|Аккаунт|Account/i.test(s) && !/Войти|Sign in|Вход/i.test(s)) {
            out.account = s;
            break;
        }
    }
    return JSON.stringify(out);
})()
"""

# JS: запустить плеер через API YouTube (seekTo к хвосту + playVideo).
# Путь seekSource=81 — внутренний аналог нажатия цифровой клавиши:
# пользовательская перемотка, YouTube записывает такую позицию в историю.
_KICK_JS = r"""
(function() {
    const expectedId = %(id)s;
    const tailS = %(tail)d;
    const getId = () => {
        try {
            const u = new URL(location.href);
            return u.searchParams.get('v') ||
                   ((u.pathname.match(/\/shorts\/([^/?]+)/) || [])[1]) || '';
        } catch (_) { return ''; }
    };
    const actualId = getId();
    if (actualId && actualId !== expectedId)
        return JSON.stringify({state: 'wrongvideo', id: actualId});
    const player = document.getElementById('movie_player');
    if (player && (player.classList.contains('ad-showing') ||
        player.querySelector('.ytp-ad-player-overlay, .ytp-ad-skip-button-container')))
        return JSON.stringify({state: 'ad'});
    if (!player) return JSON.stringify({state: 'novideo'});
    const v = player.querySelector('video.html5-main-video') ||
              player.querySelector('video');
    if (!v) return JSON.stringify({state: 'novideo'});
    try { v.muted = true; v.volume = 0; } catch (_) {}

    // getProgressState — источник seekableEnd: конец буферизуемой зоны
    // может быть меньше duration.
    let d = 0, seekableEnd = 0, seekableStart = 0;
    try {
        const ps = player.getProgressState();
        if (ps && typeof ps.duration === 'number' && isFinite(ps.duration))
            d = ps.duration;
        if (ps && typeof ps.seekableEnd === 'number' && isFinite(ps.seekableEnd))
            seekableEnd = ps.seekableEnd;
        if (ps && typeof ps.seekableStart === 'number')
            seekableStart = ps.seekableStart;
    } catch (_) {}
    if (!(d > 0)) {
        const dv = Number(v.duration);
        if (Number.isFinite(dv) && dv > 0) d = dv;
    }
    if (!(d > 0)) return JSON.stringify({state: 'noduration'});

    // Хвост: seekableEnd может отставать от duration — цель не дальше него.
    const target = Math.max(seekableStart,
        Math.min(Math.max(0, d - tailS), seekableEnd || d - tailS));

    window.__yt2Marker = {expectedId: expectedId, target: target,
                          duration: d, started: false, error: '',
                          muted_retry: false};

    const muteNow = () => {
        try { v.muted = true; v.volume = 0; } catch (_) {}
    };
    const startPlayback = () => {
        if (window.__yt2Marker.started || window.__yt2Marker.error) return;
        if (Math.abs(v.currentTime - target) > 4) {
            window.__yt2Marker.error = 'seek-position-mismatch';
            return;
        }
        window.__yt2Marker.started = true;
        muteNow();
        let result;
        try { result = player.playVideo(); } catch (e) {
            try { result = v.play(); } catch (e2) {
                window.__yt2Marker.error = 'play:' + String(e2);
                return;
            }
        }
        if (result && typeof result.catch === 'function') {
            result.catch(e => {
                const m = window.__yt2Marker;
                if (e && e.name === 'NotAllowedError' && !m.muted_retry) {
                    // Политика autoplay: одна повторная попытка с mute
                    m.muted_retry = true;
                    muteNow();
                    let again = null;
                    try { again = player.playVideo(); } catch (_) {}
                    if (again && typeof again.catch === 'function')
                        again.catch(e2 => { m.error = 'play:' + String(e2); });
                    return;
                }
                // AbortError — отмена пользователем (pause() прервал play()),
                // а не ошибка воспроизведения.
                if (e && e.name === 'AbortError') {
                    m.error = 'cancelled';
                    return;
                }
                m.error = 'play:' + String(e);
            });
        }
    };
    v.addEventListener('seeked', startPlayback, {once: true});
    try {
        // Внутренний путь seekSource=81 (аналог клавиши 0-9):
        // startSeekCsiAction() помечает следующий seek как пользовательский,
        // YouTube записывает такую позицию в историю. Публичный seekTo(t, true)
        // источник не передаёт, поэтому используем внутренний API.
        if (typeof player.startSeekCsiAction === 'function') {
            try { player.startSeekCsiAction(); } catch (_) {}
        }
        if (typeof player.seekTo === 'function') {
            player.seekTo(target, true);
        } else {
            v.currentTime = target;
        }
        if (v.seeking === false && Math.abs(v.currentTime - target) <= 1.5)
            startPlayback();
    } catch (e) {
        try { v.currentTime = target; } catch (_) {}
    }
    try { player.playVideo(); } catch (_) {}
    return JSON.stringify({state: window.__yt2Marker.error ? 'error' : 'seeking',
        id: actualId, d: d, target: target, t: Number(v.currentTime)});
})()
"""

# JS: опрос состояния плеера (vid/readyState/networkState, swap autoplay)
_POLL_JS = r"""
(function() {
    const m = window.__yt2Marker || {};
    const expectedId = m.expectedId || '';
    const p = document.getElementById('movie_player');
    if (!p) return JSON.stringify({state: 'novideo'});
    let id = '';
    try {
        const u = new URL(location.href);
        id = u.searchParams.get('v') ||
             ((u.pathname.match(/\/shorts\/([^/?]+)/) || [])[1]) || '';
    } catch (_) {}
    if (id && expectedId && id !== expectedId) {
        if (m.ended)
            return JSON.stringify({state: 'ended', id: expectedId,
                                   currentId: id, t: m.duration,
                                   d: m.duration});
        return JSON.stringify({state: 'wrongvideo', id: id});
    }
    if (p.classList.contains('ad-showing') ||
        p.querySelector('.ytp-ad-player-overlay, .ytp-ad-skip-button-container'))
        return JSON.stringify({state: 'ad', id: id});
    const v = p.querySelector('video.html5-main-video') || p.querySelector('video');
    if (!v) return JSON.stringify({state: 'novideo'});
    if (m.error)
        return JSON.stringify({state: 'error', error: m.error, id: id});
    if (v.ended || m.ended) {
        if (v.ended && !m.ended) {
            // Защёлка: YouTube может сменить видео до следующего опроса,
            // останавливаем плеер, чтобы autoplay не увёл со страницы.
            m.ended = true;
            try { p.stopVideo(); } catch (_) {}
        }
        return JSON.stringify({state: 'ended', id: id, t: v.currentTime,
                               d: v.duration});
    }
    if (!m.started || v.seeking)
        return JSON.stringify({state: 'seeking', id: id, t: v.currentTime,
                               d: v.duration, target: m.target});
    return JSON.stringify({
        state: v.paused ? 'paused' : 'playing',
        id: id, t: Number(v.currentTime), d: Number(v.duration),
        target: m.target,
        ready: v.readyState, network: v.networkState,
        playbackRate: v.playbackRate
    });
})()
"""

# JS: тихо закрыть страницу (пауза + mute перед скрытием окна)
_SHUTDOWN_JS = """
(function() {
    try {
        const p = document.getElementById('movie_player');
        if (p) { try { p.pauseVideo(); } catch (_) {} }
        const v = p && (p.querySelector('video.html5-main-video') || p.querySelector('video'));
        if (v) { try { v.pause(); } catch (_) {} try { v.muted = true; } catch (_) {} }
    } catch (_) {}
    return 'ok';
})()
"""


class _MarkerApi:
    """js_api маркера: восстановление сессии и чтение IsAudioMuted.

    Muting (D2 из верификации 6a): раньше get_audio_muted был
    заглушкой. Здесь реальное чтение CoreWebView2.IsAudioMuted
    через pythonnet-объект окна (edgechromium); если мост недоступен
    — честный ответ ok:False с уровнем «js», без выдуманных данных.
    """

    def __init__(self, marker):
        self._marker = marker

    def _core(self):
        """CoreWebView2 через pythonnet (объект окна платформы)."""
        window = self._marker._window
        if window is None:
            return None
        for attr in ("core", "browser", "webview"):
            native = getattr(window, attr, None)
            core = getattr(native, "CoreWebView2", None) \
                if native is not None else None
            if core is not None:
                return core
        return None

    def restore_session(self, cookies):
        """Куки снапшота: не-httpOnly — document.cookie, остальные
        ставит сам WebView2 (сессия живёт в user-data-dir)."""
        try:
            window = self._marker._window
            if window is None:
                return {"ok": False, "count": 0}
            js_cookies = [c for c in cookies if not c.get("httponly")]
            parts = []
            for c in js_cookies:
                parts.append("document.cookie=%s + '; Domain=%s; Path=%s'"
                             % (json.dumps(
                                 "%s=%s" % (c["name"], c["value"]),
                                 ensure_ascii=False),
                                c["domain"], c["path"]))
            if parts:
                window.evaluate_js("(function(){%s})()" % "; ".join(parts))
            return {"ok": True, "count": len(js_cookies),
                    "httponly_skipped": len(cookies) - len(js_cookies)}
        except Exception as exc:
            logger.warning("restore_session: %s", exc)
            return {"ok": False, "count": 0, "error": str(exc)}

    def get_audio_muted(self):
        """CoreWebView2.IsAudioMuted — реальное чтение (D2)."""
        core = self._core()
        if core is not None:
            try:
                return {"ok": True, "muted": bool(core.IsAudioMuted)}
            except Exception as exc:
                logger.warning("get_audio_muted: %s", exc)
        return {"ok": False, "muted": None, "level": "js_unavailable"}


class _LoginStrip:
    """Панель WinForms за пределами страницы входа."""

    def __init__(self, form, palette, on_saved):
        from System import Action

        self._form = form
        self._palette = palette
        self._on_saved = on_saved
        self._cookies = ()
        self._query = None
        self._saving = False
        self.write_finished = threading.Event()
        self.write_finished.set()
        self._save_failed = False
        self._closed = False
        if form.InvokeRequired:
            form.Invoke(Action(self._build))
        else:
            self._build()

    def _build(self):
        import System.Windows.Forms as forms
        from System.Drawing import ColorTranslator, ContentAlignment, Size

        p = self._palette
        self._color = ColorTranslator.FromHtml
        strip = forms.TableLayoutPanel()
        strip.Dock = forms.DockStyle.Bottom
        strip.Height = 44
        strip.Padding = forms.Padding(12, 4, 12, 4)
        strip.ColumnCount = 3
        strip.RowCount = 1
        strip.ColumnStyles.Add(forms.ColumnStyle(forms.SizeType.Percent, 100))
        strip.ColumnStyles.Add(forms.ColumnStyle(forms.SizeType.AutoSize))
        strip.ColumnStyles.Add(forms.ColumnStyle(forms.SizeType.AutoSize))
        strip.BackColor = self._color(p["panel"])

        self._status = forms.Label()
        self._status.Dock = forms.DockStyle.Fill
        self._status.TextAlign = ContentAlignment.MiddleLeft
        strip.Controls.Add(self._status, 0, 0)

        self._save = forms.Button()
        self._cancel = forms.Button()
        for button, text, color, background in (
            (self._save, "Сохранить", "#ffffff", p["accent"]),
            (self._cancel, "Отмена", p["text"], p["input"]),
        ):
            button.Text = tr(text)
            button.AutoSize = True
            button.MinimumSize = Size(82, 28)
            button.FlatStyle = forms.FlatStyle.Flat
            button.FlatAppearance.BorderSize = 0
            button.ForeColor = self._color(color)
            button.BackColor = self._color(background)
        self._save.Click += self._save_clicked
        self._cancel.Click += self._cancel_clicked
        strip.Controls.Add(self._save, 1, 0)
        strip.Controls.Add(self._cancel, 2, 0)
        self._form.Controls.Add(strip)
        strip.SendToBack()

        self._timer = forms.Timer()
        self._timer.Interval = 450
        self._timer.Tick += self._poll_cookies
        self._form.FormClosed += self._on_closed
        self._set_status("Проверяем куки YouTube…", "muted")
        self._timer.Start()

    def _set_status(self, text, color):
        self._status.Text = tr(text)
        self._status.ForeColor = self._color(self._palette[color])
        self._save.Enabled = bool(self._cookies) and not self._saving
        self._cancel.Enabled = not self._saving
        self._save.BackColor = self._color(self._palette["accent" if self._save.Enabled else "input"])
        self._save.ForeColor = self._color("#ffffff" if self._save.Enabled else self._palette["muted"])

    def _poll_cookies(self, *_):
        if self._saving:
            return
        try:
            if self._query is None:
                core = self._form.browser.webview.CoreWebView2
                if core is not None:
                    self._query = core.CookieManager.GetCookiesAsync(_YOUTUBE_URL)
                return
            if not self._query.IsCompleted:
                return
            query, self._query = self._query, None
            cookies = self._cookie_snapshot(query.Result)
        except Exception:
            self._cookies = ()
            self._set_status("Не удалось проверить куки YouTube.", "error_text")
            return

        self._cookies = cookies if any(c["name"] in _AUTH_COOKIE_NAMES for c in cookies) else ()
        if self._save_failed:
            self._set_status("Не удалось сохранить сессию YouTube.", "error_text")
        elif self._cookies:
            self._set_status("Куки для входа найдены", "success")
        else:
            self._set_status("Ожидаем куки YouTube", "muted")

    @staticmethod
    def _cookie_snapshot(cookies):
        from System import DateTimeOffset

        now = time.time()
        snapshot = []
        for cookie in cookies:
            domain = str(cookie.Domain)
            if not _domain_allowed(domain):
                continue
            expires = 0 if cookie.IsSession else DateTimeOffset(cookie.Expires).ToUnixTimeSeconds()
            if expires and expires <= now:
                continue
            snapshot.append({
                "name": str(cookie.Name),
                "value": str(cookie.Value),
                "domain": domain,
                "path": str(cookie.Path),
                "secure": bool(cookie.IsSecure),
                "httponly": bool(cookie.IsHttpOnly),
                "expires": int(expires),
            })
        return tuple(snapshot)

    def _save_clicked(self, *_):
        if not self._cookies or self._saving:
            return
        self._saving = True
        self.write_finished.clear()
        self._save_failed = False
        self._set_status("Сохранение сессии…", "muted")
        threading.Thread(target=self._save_session, args=(self._cookies,), daemon=True).start()

    def _save_session(self, cookies):
        from System import Action

        try:
            save_session_cookies(cookies)
        except Exception:
            logger.exception("Не удалось сохранить сессию YouTube")
            self._finish_save(Action(self._show_save_error))
            return
        finally:
            self.write_finished.set()
        self._finish_save(Action(self._form.Close))
        if self._on_saved is not None:
            try:
                self._on_saved()
            except Exception:
                logger.exception("Не удалось обновить статус сессии YouTube")

    def _finish_save(self, action):
        if not self._closed:
            try:
                self._form.BeginInvoke(action)
            except Exception:
                if not self._closed:
                    logger.exception("Не удалось обновить окно входа в YouTube")

    def _show_save_error(self):
        self._saving = False
        self._save_failed = True
        self._set_status("Не удалось сохранить сессию YouTube.", "error_text")

    def _cancel_clicked(self, *_):
        if not self._saving:
            self._form.Close()

    def _on_closed(self, *_):
        self._closed = True
        self._timer.Stop()
        self._timer.Dispose()
        self._cookies = ()
        self._query = None


class YoutubeLoginDialog2:
    """Окно входа в YouTube с локальной панелью сохранения сессии."""

    def __init__(self, on_saved=None, theme_name="auto"):
        self._done = False

        import webview
        self._window = webview.create_window(
            tr("Вход в YouTube"),
            html=self._status_page("Открывается страница входа в YouTube…"),
            width=920,
            height=680,
        )
        self._window.events.closed += self._on_closed
        palette = theme.THEMES[theme.resolve_theme(theme_name)]
        self._strip = _LoginStrip(self._window.native, palette, on_saved)
        threading.Thread(target=self._load_sign_in, daemon=True).start()

    def _on_closed(self):
        self._done = True

    def _load_sign_in(self):
        try:
            if not self._window.events.loaded.wait(10) or self._done:
                return
            self._window.load_url(_SIGN_IN_URL)
            if self._window.events.loaded.wait(25) or self._done:
                return
            logger.warning("Страница входа в YouTube не загрузилась за 25 с")
            self._window.load_html(self._status_page(
                "Не удалось загрузить страницу входа в YouTube. Проверьте подключение.",
                retry=True,
            ))
        except Exception:
            if not self._done:
                logger.exception("Не удалось открыть страницу входа в YouTube")

    @staticmethod
    def _status_page(message, retry=False):
        html = (
            '<!doctype html><meta charset="utf-8">'
            '<body style="font: 16px Segoe UI,sans-serif; margin: 32px">'
            f'<p>{escape(tr(message))}</p>'
        )
        if retry:
            html += f'<a href="{escape(_SIGN_IN_URL, quote=True)}">{escape(tr("Повторить"))}</a>'
        return html

    @property
    def current_url(self):
        return _SIGN_IN_URL

    def close_window(self):
        if not self._done:
            self._window.destroy()

    def wait_for_save(self):
        self._strip.write_finished.wait()

    def show(self):
        self._window.show()
        self._window.restore()

    def is_done(self) -> bool:
        return self._done


def _parse_account_js(raw) -> dict:
    """Ответ _ACCOUNT_JS → dict; raw None/пусто = страница не готова."""
    if raw is None or raw in ("", "null"):
        return {"ok": True, "signed_in": None, "account": "",
                "account_name": ""}
    try:
        state = json.loads(raw) if isinstance(raw, str) else raw
    except (json.JSONDecodeError, ValueError):
        return {"ok": True, "signed_in": None, "account": "",
                "account_name": ""}
    return {
        "ok": True,
        "signed_in": state.get("signed_in"),
        "account": state.get("account", ""),
        "account_name": state.get("account_name", ""),
    }


def _account_from_label(label: str) -> str:
    """Из подписи аватара «Аккаунт: Имя (e-mail)» достаём идентификатор."""
    labels = re.findall(r"\(([^()]+)\)", label or "")
    if labels:
        return labels[-1].strip()
    return (label or "").strip()


_GENERIC_ACCOUNT_LABELS = ("меню аккаунта", "account menu")


def _pick_account(state: dict) -> str:
    """Выбор идентификатора аккаунта из ответа _ACCOUNT_JS.

    Приоритет: e-mail из подписи аватара → имя из ytcfg.USER_ACCOUNT_NAME
    → любая не-безличная подпись шапки.
    """
    label = _account_from_label(state.get("account") or "")
    name = (state.get("account_name") or "").strip()
    if label and "@" in label:
        return label
    if name:
        return name
    if label and label.lower() not in _GENERIC_ACCOUNT_LABELS:
        return label
    return ""


# --- YoutubeWatchMarker2 (волна 6b) ------------------------------------------

class YoutubeWatchMarker2:
    """Очередь видео для отметки просмотра через скрытое WebView2-окно.

    Serial-очередь (_busy): по одному видео за раз. Строгий гейтинг
    signed_in: True — успех, False — неудача, None — ретрай (страница
    ещё не дорисовалась). Стадии: «Подготовка браузера…» → «Проверка
    сессии…» → «Запуск плеера…» → countdown → «Завершение просмотра…».
    """

    POLL_INTERVAL_S = 1.5
    NOVIDEO_LIMIT = 20
    PRECHECK_TRIES = 5
    SIGNED_TRIES = 4
    DEFAULT_TIMEOUT_S = 240
    STALL_FAIL_TICKS = 60
    SETTLE_MIN_S = 1
    SETTLE_MAX_S = 120

    def __init__(self):
        self._queue = []
        self._queue_lock = threading.Lock()
        self._busy = False
        self._cancel_requested = False
        self._window = None
        self._current_url = ""
        self._browser_visible = False
        self._ghost_active = False
        self._ghost_origin = None
        self._worker = None
        self._current_id = None
        self._stopped = False
        self._api = _MarkerApi(self)

    # --- публичный API ------------------------------------------------------

    def mark(self, video_id: str) -> bool:
        """Поставить видео в очередь отметки. False = уже в работе."""
        with self._queue_lock:
            if self._current_id == video_id or video_id in self._queue:
                return False
            self._queue.append(video_id)
        self._ensure_worker()
        return True

    def cancel_current(self) -> None:
        """Отменить текущую отметку."""
        self._cancel_requested = True

    def cancel_queued(self, video_id: str) -> bool:
        """Удалить конкретную отметку из очереди, не трогая текущую."""
        with self._queue_lock:
            if self._current_id == video_id:
                return False
            try:
                self._queue.remove(video_id)
            except ValueError:
                return False
            return True

    def cancel_all(self) -> None:
        """Отменить всё: очистить очередь и прервать текущую."""
        with self._queue_lock:
            self._queue.clear()
        self._cancel_requested = True

    def is_busy(self) -> bool:
        return self._busy or bool(self._queue)

    def current_id(self):
        return self._current_id

    def shutdown(self) -> None:
        """Остановить воркер и закрыть окно (при выходе приложения)."""
        self._stopped = True
        self.cancel_all()
        worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=3)

    # --- внутреннее ---------------------------------------------------------

    def _ensure_worker(self) -> None:
        worker = self._worker
        if worker is not None and worker.is_alive():
            return
        self._worker = threading.Thread(target=self._run_queue,
                                        name="yt2-watch-marker",
                                        daemon=True)
        self._worker.start()

    # --- «призрачный» режим окна --------------------------------------------

    # Скрытая форма (Form.Hide()) замораживает media-пайплайн WebView2:
    # readyState остаётся 0, currentTime не растёт (зонд probe_hidden_webview4:
    # kick принимает seek, но видео не декодируется). Обход — окно Win32-видимо,
    # но Opacity=0, за экраном, click-through и без панели задач: WebView2
    # считает страницу видимой, media и JS работают на полной скорости.

    _GWL_EXSTYLE = -20
    _EX_GHOST = 0x80 | 0x08000000 | 0x20  # TOOLWINDOW|NOACTIVATE|TRANSPARENT

    def _form_of(self):
        """WinForms-форма окна маркера (BrowserForm) или None."""
        window = self._window
        if window is None:
            return None
        try:
            from webview.platforms.winforms import BrowserView
            return BrowserView.instances.get(window.uid)
        except Exception:
            return None

    def _ghost_on(self) -> bool:
        """Невидимо для пользователя, видимо для WebView2."""
        if self._browser_visible:
            return False
        form = self._form_of()
        if form is None:
            logger.warning("yt2: ghost-режим недоступен (форма не найдена)")
            return False
        try:
            import ctypes
            import System.Windows.Forms as WinForms
            from System import Func, Type
            from System.Drawing import Point

            self._ghost_origin = form.Location

            def _show_ghost():
                form.ShowInTaskbar = False
                form.Opacity = 0
                form.Location = Point(-32000, -32000)
                form.Show()

            form.Invoke(Func[Type](_show_ghost))

            def _set_style():
                hwnd = int(form.Handle.ToInt64())
                user32 = ctypes.windll.user32
                old = user32.GetWindowLongPtrW(hwnd, self._GWL_EXSTYLE)
                user32.SetWindowLongPtrW(
                    hwnd, self._GWL_EXSTYLE, old | self._EX_GHOST)

            form.Invoke(Func[Type](_set_style))
            self._ghost_active = True
            return True
        except Exception as exc:
            logger.warning("yt2 ghost on: %s", exc)
            return False

    def _ghost_off(self) -> None:
        """Вернуть окно пользователю: снять стили и прозрачность."""
        if not self._ghost_active:
            return
        form = self._form_of()
        if form is None:
            return
        try:
            import ctypes
            from System import Func, Type

            def _restore():
                hwnd = int(form.Handle.ToInt64())
                user32 = ctypes.windll.user32
                old = user32.GetWindowLongPtrW(hwnd, self._GWL_EXSTYLE)
                user32.SetWindowLongPtrW(
                    hwnd, self._GWL_EXSTYLE,
                    old & ~self._EX_GHOST)
                form.ShowInTaskbar = True
                form.Opacity = 1
                if self._ghost_origin is not None:
                    form.Location = self._ghost_origin

            form.Invoke(Func[Type](_restore))
            self._ghost_active = False
        except Exception as exc:
            logger.warning("yt2 ghost off: %s", exc)

    def show_browser_window(self) -> None:
        """Показать окно маркера пользователю (статус-бар)."""
        self._browser_visible = True
        window = self._window
        if window is None:
            return
        self._ghost_off()
        try:
            window.show()
            window.restore()
        except Exception as exc:
            logger.warning("yt2 show window: %s", exc)

    def hide_browser_window(self) -> None:
        """Скрыть от пользователя: ghost-режим вместо Form.Hide().

        Обычное скрытие замораживает media в WebView2 и ломает идущую
        отметку (зонд probe_hidden_webview4, logs/app.log: отметки,
        «замороженные» на стадии «Перемотка к концу видео…»).
        """
        self._browser_visible = False
        self._ghost_on()

    def _run_queue(self) -> None:
        while not self._stopped:
            with self._queue_lock:
                if not self._queue:
                    return
                video_id = self._queue.pop(0)
                self._current_id = video_id
                self._cancel_requested = False
            self._mark_one(video_id)

    def _mark_one(self, video_id: str) -> None:
        self._busy = True
        self._on_started(video_id)
        try:
            self._mark_pipeline(video_id)
        except Exception as exc:
            logger.exception("yt2 mark error")
            self._on_finished(video_id, False, str(exc), "")
        finally:
            self._busy = False
            self._current_id = None

    def _mark_pipeline(self, video_id: str) -> None:
        if not cookies_present():
            self._on_finished(
                video_id, False,
                "Сессия Google не найдена — войдите на YouTube во "
                "встроенном браузере.", "")
            return

        self._on_stage(video_id, "Подготовка браузера…")
        if not self._ensure_window():
            self._on_finished(
                video_id, False, "Не удалось открыть окно WebView2.", "")
            return

        # Окно в ghost-режиме: скрыто от пользователя, но WebView2 видит
        # страницу как активную — иначе media-пайплайн заморожен и отметка
        # виснет на «Перемотка к концу видео…» (probe_hidden_webview4).
        if _config_bool("youtube_auth.show_browser_window"):
            self.show_browser_window()
        else:
            self._ghost_on()

        # Warmup нейтральной страницы: без неё первый load целевого видео
        # уходит анонимно (куки ещё не вставлены) и может попасть в историю
        # как «просмотрено только начало». Нейтральная youtube.com греет
        # сетевой контекст; куки пушатся ПОСЛЕ её loadFinished.
        warmup_url = "https://www.youtube.com/"
        if not self._load(warmup_url):
            self._on_finished(
                video_id, False, "Страница YouTube не загрузилась", "")
            return
        # Пуш кук только после loadFinished (до первого лоада куки
        # отбрасываются — сетевой контекст инициализируется лениво).
        self._push_cookies()

        url = f"https://www.youtube.com/watch?v={video_id}"
        # Целевое видео загружается уже под сессией.
        if not self._load(url):
            self._on_finished(
                video_id, False, "Страница YouTube не загрузилась", "")
            return

        # Строгий гейтинг: True — успех, False — провал, None — ретрай
        ok, message, account = self._wait_signed_in(
            video_id, tries=self.PRECHECK_TRIES)
        if not ok:
            self._on_finished(video_id, False, message, account)
            return
        self._on_stage(video_id, "Проверка сессии…")
        logger.info("yt2: сессия подтверждена, аккаунт %r (видео %s)",
                    account or "?", video_id)

        if self._cancel_requested:
            self._on_finished(video_id, False, "Отметка отменена", "")
            return

        self._on_stage(video_id, "Запуск плеера…")
        tail = _config_int("youtube_auth.mark_tail_seconds", 25)
        kick = self._kick(video_id, tail)
        if kick.get("state") == "wrongvideo":
            # Страница не та — перезагрузить и попробовать снова
            self._load(url)
            kick = self._kick(video_id, tail)
        if kick.get("state") == "error":
            err = kick.get("error", "?")
            if err == "cancelled":
                self._on_finished(
                    video_id, False, "Отменено пользователем", account)
                return
            self._on_finished(
                video_id, False,
                f"Ошибка воспроизведения: {err}", account)
            return
        if kick.get("state") not in ("seeking",):
            self._on_finished(
                video_id, False,
                f"Плеер не запущен ({kick.get('state', '?')})", account)
            return

        ok, message = self._wait_playback_end(video_id)
        self._on_finished(video_id, ok, message, account)

    def _ensure_window(self) -> bool:
        """Скрытое окно WebView2 с общим user-data-dir и js_api маркера."""
        if self._window is not None:
            return True
        try:
            import webview
            self._window = webview.create_window(
                "YouTube Watch Marker",
                url="about:blank",
                js_api=self._api,
                width=640, height=480,
                hidden=True,
            )
            self._browser_visible = False
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if self._cancel_requested:
                    break
                try:
                    if self._window.events.loaded.is_set():
                        break
                except Exception:
                    pass
                time.sleep(0.1)
            else:
                logger.warning("yt2: окно не завершило первичную загрузку за 10 с")
            return True
        except Exception as exc:
            logger.error("yt2: не удалось создать окно: %s", exc)
            self._window = None
            return False

    def _load(self, url: str, timeout: float = 60.0) -> bool:
        """Загрузить URL и дождаться события loaded."""
        window = self._window
        if window is None:
            return False
        self._current_url = str(url or "")
        for attempt in range(2):
            try:
                window.load_url(url)
            except Exception as exc:
                logger.warning("yt2 load_url: %s", exc)
                return False
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if self._cancel_requested:
                    return False
                try:
                    if window.events.loaded.is_set():
                        return True
                except Exception:
                    pass
                time.sleep(0.2)
            if attempt == 0:
                logger.warning("yt2: страница не загрузилась за %.0f с — повтор", timeout)
        logger.warning("yt2: страница не загрузилась за %.0f с", timeout)
        return False

    def _push_cookies(self) -> int:
        """Снапшот + SOCS через js_api (после loadFinished).

        D4: SOCS-кука добавляется маркером. httpOnly-куки через
        document.cookie недоступны — их ставит сам WebView2 при
        первом ответе сервера (сессия живёт в user-data-dir);
        не-httpOnly-куки идут через restore_session.
        """
        cookies = _snapshot_cookies_as_dicts()
        cookies.append(_consent_cookie())
        script = _PUSH_COOKIES_JS % {
            "payload": json.dumps(cookies, ensure_ascii=False)}
        try:
            self._window.evaluate_js(script)
            logger.info("yt2: снапшот отправлен в окно (%d кук)",
                        len(cookies))
            return len(cookies)
        except Exception as exc:
            logger.warning("yt2 push cookies: %s", exc)
            return 0

    def _wait_signed_in(self, video_id: str, tries: int) -> tuple:
        """Опрос _ACCOUNT_JS: True/False/None. None = ретрай."""
        for _attempt in range(tries):
            if self._cancel_requested:
                return False, "Отметка отменена", ""
            try:
                raw = self._window.evaluate_js(_ACCOUNT_JS)
            except Exception as exc:
                logger.warning("yt2 account_js: %s", exc)
                raw = None
            state = _parse_account_js(raw)
            signed = state.get("signed_in")
            if signed is True:
                return True, "", _pick_account(state)
            if signed is False:
                return False, "Не выполнен вход в YouTube", ""
            # None: страница ещё не готова — ретрай
            time.sleep(1.0)
        return False, "Не удалось подтвердить вход", ""

    def _kick(self, video_id: str, tail: int) -> dict:
        """Запуск плеера: seekTo(d-tail) + playVideo (seekSource=81)."""
        script = _KICK_JS % {"id": json.dumps(video_id), "tail": int(tail)}
        try:
            raw = self._window.evaluate_js(script)
        except Exception as exc:
            return {"state": "error", "error": str(exc)}
        try:
            return json.loads(raw) if isinstance(raw, str) else (raw or {})
        except (json.JSONDecodeError, ValueError):
            return {"state": "error", "error": "bad kick answer"}

    def _wait_playback_end(self, video_id: str) -> tuple:
        """Опрос _POLL_JS до ended/timeout/cancel/swap."""
        timeout = _config_int("youtube_auth.mark_settle_seconds",
                              self.DEFAULT_TIMEOUT_S)
        deadline = time.monotonic() + max(timeout, self.DEFAULT_TIMEOUT_S)
        last_t = 0.0
        last_d = 0.0
        stall_ticks = 0
        novideo_tries = 0
        last_state = ""
        seek_streak = 0
        ad_streak = 0
        seek_stage = False
        ad_stage = False
        while time.monotonic() < deadline:
            if self._cancel_requested:
                return False, "Отметка отменена"
            try:
                raw = self._window.evaluate_js(_POLL_JS)
            except Exception as exc:
                logger.warning("yt2 poll: %s", exc)
                raw = None
            poll = self._parse_poll(raw)
            state = poll.get("state", "")
            if state != last_state:
                logger.debug("yt2 poll: %s (t=%s d=%s)", state,
                             poll.get("t"), poll.get("d"))
                last_state = state
            if state == "seeking":
                seek_streak += 1
                if seek_streak >= 20 and not seek_stage:
                    self._on_stage(video_id, "Перемотка к концу видео…")
                    seek_stage = True
            else:
                seek_streak = 0
            if state == "ad":
                ad_streak += 1
                if ad_streak >= 5 and not ad_stage:
                    self._on_stage(video_id, "Ожидание окончания рекламы…")
                    ad_stage = True
            else:
                ad_streak = 0
            if state == "ended":
                break
            if state == "error":
                return False, f"Ошибка воспроизведения: {poll.get('error')}"
            if state == "wrongvideo":
                return False, "Плеер переключился на другое видео"
            d = float(poll.get("d") or 0)
            if d > 0:
                last_d = d
            if state == "novideo":
                novideo_tries += 1
                # Страница сменилась у самого хвоста (autoplay next):
                # позиция была в хвосте — считаем просмотр оконченным
                # Маркер считает переход на следующее видео завершением.
                if last_d > 0 and last_t >= last_d - 40:
                    logger.info(
                        "yt2: страница сменилась в хвосте видео — "
                        "принято за окончание просмотра (%s)", video_id)
                    break
                if novideo_tries >= self.NOVIDEO_LIMIT:
                    return False, "Плеер не найден на странице"
            elif state in ("playing", "paused"):
                t_now = float(poll.get("t") or 0)
                if abs(t_now - last_t) < 0.5:
                    stall_ticks += 1
                    if stall_ticks >= self.STALL_FAIL_TICKS:
                        return False, "Плеер остановился"
                else:
                    stall_ticks = 0
                last_t = t_now
                if d > 0:
                    self._on_progress(video_id, max(1, int(d - t_now)))
            time.sleep(self.POLL_INTERVAL_S)
        else:
            if last_state == "seeking":
                return False, "Не удалось перемотать видео к концу — медленная сеть"
            if last_state == "ad":
                return False, "Реклама не завершилась за отведённое время"
            return False, "Истекло время ожидания окончания видео"

        # Строгий пост-чек: only signed_in is True
        self._on_stage(video_id, "Завершение просмотра…")
        settle = _config_int("youtube_auth.mark_settle_seconds", 10)
        settle = max(self.SETTLE_MIN_S, min(settle, self.SETTLE_MAX_S))
        time.sleep(settle)
        ok, message, _acc = self._wait_signed_in(
            video_id, tries=self.SIGNED_TRIES)
        if not ok:
            return False, message
        return True, ""

    @staticmethod
    def _parse_poll(raw) -> dict:
        if raw is None or raw in ("", "null"):
            return {"state": "novideo"}
        try:
            return json.loads(raw) if isinstance(raw, str) else (raw or {})
        except (json.JSONDecodeError, ValueError):
            return {"state": "novideo"}

    def _close_window(self) -> None:
        window = self._window
        self._window = None
        self._current_url = ""
        self._browser_visible = False
        self._ghost_active = False
        self._ghost_origin = None
        if window is None:
            return
        try:
            window.evaluate_js(_SHUTDOWN_JS)
        except Exception:
            pass
        try:
            window.destroy()
        except Exception:
            pass

    # --- хуки событий (мост подписывается/переопределяет) -------------------

    def _on_started(self, video_id: str) -> None:
        logger.info("yt2: отметка начата (%s)", video_id)

    def _on_stage(self, video_id: str, text: str) -> None:
        logger.info("yt2: стадия %r (%s)", text, video_id)

    def _on_progress(self, video_id: str, seconds_left: int) -> None:
        logger.debug("yt2: осталось %d с (%s)", seconds_left, video_id)

    def _on_finished(self, video_id: str, ok: bool, message: str,
                     account: str) -> None:
        if ok:
            logger.info("yt2: отметка ok (%s, аккаунт %r)",
                        video_id, account or "?")
        else:
            logger.info("yt2: отметка НЕ выполнена (%s): %s",
                        video_id, message)
        self._close_window()


# --- Маркер уровня приложения ------------------------------------------------

_MARKER2 = None
_MARKER2_LOCK = threading.Lock()


def get_watch_marker2() -> YoutubeWatchMarker2:
    """Единственный экземпляр маркера (ленивая инициализация)."""
    global _MARKER2
    with _MARKER2_LOCK:
        if _MARKER2 is None:
            _MARKER2 = YoutubeWatchMarker2()
        return _MARKER2


# --- Интеграция в webview_app -----------------------------------------------

def show_login_window() -> None:
    """Совместимость с волной 6a: окно создаёт webview_app."""
    pass


def hide_login_window() -> None:
    """Совместимость с волной 6a: окно закрывает webview_app."""
    pass


# --- Экспорт для webapp_bridge ----------------------------------------------

__all__ = [
    "YoutubeLoginDialog2",
    "YoutubeWatchMarker2",
    "get_watch_marker2",
    "cookies_present",
    "cookie_meta",
    "save_session_cookies",
    "delete_saved_session",
    "apply_ui_config",
    "show_login_window",
    "hide_login_window",
]

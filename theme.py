"""Палитры WebView2 и определение системной темы."""

DARK = {
    "bg": "#1e1e1e", "panel": "#252526", "input": "#2d2d2d",
    "border": "#3c3c3c", "text": "#d4d4d4", "title": "#f1f1f1",
    "muted": "#aaaaaa", "hint": "#888888", "dim": "#717171",
    "placeholder": "#555555", "overlay_bg": "rgba(30, 30, 30, 220)",
    "overlay_text": "#cfcfcf", "accent": "#007acc",
    "accent_hover": "#005a9e", "selection": "#264f78",
    "alt_row": "#252526", "link": "#58a6ff", "desc_idle": "#b8b8b8",
    "avatar_bg": "#3c3c3c", "avatar_fg": "#aaaaaa",
    "error_strong": "#c0392b", "error_text": "#e55555",
    "success": "#57ab5a", "card_hover": "#2a2a2a",
    "dialog_hint": "#666666",
}

LIGHT = {
    "bg": "#eef0f2", "panel": "#e6e9ec", "input": "#f8f9fa",
    "border": "#c8ced5", "text": "#24292f", "title": "#1f2328",
    "muted": "#57606a", "hint": "#6e7781", "dim": "#8c959f",
    "placeholder": "#8c959f", "overlay_bg": "rgba(248, 249, 250, 235)",
    "overlay_text": "#3b3f45", "accent": "#007acc",
    "accent_hover": "#005a9e", "selection": "#c5ddf5",
    "alt_row": "#f4f5f7", "link": "#0969da", "desc_idle": "#424a53",
    "avatar_bg": "#dfe3e7", "avatar_fg": "#6b7280",
    "error_strong": "#b3261e", "error_text": "#c0392b",
    "success": "#1a7f37", "card_hover": "#e0e4e8",
    "dialog_hint": "#8c959f",
}

THEMES = {"dark": DARK, "light": LIGHT}
THEME_CHOICES = (("dark", "Тёмная"), ("light", "Светлая"),
                 ("auto", "Как в системе"))


def detect_system_theme() -> str:
    """Определить тему Windows по пользовательской настройке ОС."""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        try:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if int(value) else "dark"
        finally:
            winreg.CloseKey(key)
    except (ImportError, OSError, ValueError, TypeError):
        return "dark"


def resolve_theme(preference: str) -> str:
    """Разрешить явную или автоматическую тему в `dark`/`light`."""
    value = str(preference or "auto").lower()
    if value in THEMES:
        return value
    return detect_system_theme()

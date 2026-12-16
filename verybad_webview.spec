# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec для VeryBad Youtube Downloader (WebView2, onedir, без консоли).
# Сборка: pyinstaller verybad_webview.spec --noconfirm

import hashlib
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

node_bin = os.environ.get("VERYBAD_NODE_EXE")
node_license = os.environ.get("VERYBAD_NODE_LICENSE")
node_files = []
if node_bin and node_license:
    node_files = [(node_bin, 'runtime'), (node_license, 'licenses/node')]

# ffmpeg essentials — только ffmpeg.exe + ffprobe.exe (~40 МБ вместо 163 МБ)
ffmpeg_essentials_dir = Path(os.environ.get(
    "VERYBAD_FFMPEG_ESSENTIALS_DIR",
    os.environ.get("VERYBAD_FFMPEG_DIR", "build/ffmpeg-essentials")
)).resolve()

if not (ffmpeg_essentials_dir / "ffmpeg.exe").is_file():
    raise SystemExit(
        "FFmpeg essentials not found; expected ffmpeg.exe in "
        f"{ffmpeg_essentials_dir}. Download from gyan.dev ffmpeg-release-essentials.zip "
        "and extract to build/ffmpeg-essentials/"
    )

# ffprobe опционален: приложение его не вызывает, yt-dlp использует fallback на ffmpeg
_ffprobe_path = ffmpeg_essentials_dir / "ffprobe.exe"
_has_ffprobe = _ffprobe_path.is_file() and _ffprobe_path.stat().st_size > 0

ffmpeg_files = [
    (str(ffmpeg_essentials_dir / "FFmpeg-GPL-3.0.txt"), "licenses/ffmpeg")
    if (ffmpeg_essentials_dir / "FFmpeg-GPL-3.0.txt").is_file() else None,
    (str(ffmpeg_essentials_dir / "ffmpeg.exe"), "resources/ffmpeg"),
    (str(_ffprobe_path), "resources/ffmpeg") if _has_ffprobe else None,
    (str(ffmpeg_essentials_dir / "SHA256SUMS"), "licenses/ffmpeg")
    if (ffmpeg_essentials_dir / "SHA256SUMS").is_file() else None,
    (str(ffmpeg_essentials_dir / "LICENSE.txt"), "licenses/ffmpeg") if (ffmpeg_essentials_dir / "LICENSE.txt").is_file() else None,
    (str(ffmpeg_essentials_dir / "README.txt"), "licenses/ffmpeg") if (ffmpeg_essentials_dir / "README.txt").is_file() else None,
]
ffmpeg_files = [f for f in ffmpeg_files if f is not None]

# Приложение принимает только YouTube-ссылки (validate_video_url), поэтому из
# ~900 экстракторов yt-dlp собираем только нужные. Все экстракторы грузятся
# лениво через lazy_extractors (_module), а единственное место, откуда
# статический анализ тянет ВЕСЬ список — _extractors.py (fallback, в рантайме
# не выполняется, пока lazy_extractors доступен). Исключаем только его, тогда
# в сборку попадают лишь реально импортируемые модули.
_yt_hidden = [
    # YouTube-экстрактор целиком (пакет yt_dlp/extractor/youtube/).
    *collect_submodules('yt_dlp.extractor.youtube'),
    # Экстракторы, на которые ядро yt-dlp ссылается статически:
    # __init__.py — adobepass (MSO_INFO) и generic, YoutubeDL.py — openload,
    # downloader/soop.py — afreecatv.
    'yt_dlp.extractor.adobepass',
    'yt_dlp.extractor.afreecatv',
    'yt_dlp.extractor.openload',
    # fallback-и для прямых ссылок и нестандартных протоколов.
    'yt_dlp.extractor.generic',
    'yt_dlp.extractor.genericembeds',
    'yt_dlp.extractor.common',
    'yt_dlp.extractor.commonmistakes',
    'yt_dlp.extractor.commonprotocols',
]

a = Analysis(
    ['webview_app.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('webapp', 'webapp'),
        ('resources/icons', 'resources/icons'),
        ('resources/app.ico', 'resources'),
        ('resources/snail-icon-dark.svg', 'resources'),
        ('resources/snail-icon-light.svg', 'resources'),
        ('locales/en.json', 'locales'),
        ('CHANGELOG.md', '.'),
        ('licenses', 'licenses'),
        # Транзакционная установка обновления (updater.handoff).
        ('scripts/self_update.ps1', 'scripts'),
    ] + node_files + ffmpeg_files,
    # pywebview + системные зависимости + yt-dlp hidden
    hiddenimports=_yt_hidden + [
        'webview',
        'winotify',
        'pystray',
        'PIL.Image',
        'ctypes',
        'app_paths',
        'config',
        'downloader',
        'i18n',
        'download_state',
        'download_statuses',
        'app_logger',
        'vot_client',
        'site_limit',
        'paste_links',
        'single_instance',
        'tray',
        'notifications2',
        'youtube_auth2',
        'webapp_bridge',
        'webview_app',
        'updater',
        'theme',
        'table_columns',
        'webapp_cache',
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        'tkinter', 'matplotlib', 'numpy',
        'yt_dlp.extractor._extractors',
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='VeryBadYoutubeDownloader',
    icon='resources/app.ico',
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name='VeryBadYoutubeDownloader',
)
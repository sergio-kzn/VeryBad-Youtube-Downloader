[🇷🇺 Русский](README.md) · [🇬🇧 English](README_EN.md)

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="resources/snail-icon-light.svg">
    <img src="resources/snail-icon-dark.svg" width="120" alt="VeryBad Youtube Downloader">
  </picture>
</p>

<h1 align="center">VeryBad Youtube Downloader</h1>

<p align="center">
  A minimalist YouTube video downloader for Windows.<br>
  Download queue, pause &amp; resume after connection drops, proxy support, marking videos as watched on YouTube.
</p>

> [!TIP]
> ### ⬇️ [Download the latest release][latest-release]
> Ready-to-run build for Windows 10/11 (x64): just unzip and run — no installation required.


## ✨ Features

- **Download queue** — configurable parallel downloads, pause and resume, automatic retries, resuming from the point of interruption
- **Video and audio** — quality selection, maximum resolution limit, audio-only mode, audio track and dub language selection
- **File names** — templates with two dozen fields (`{author} - {title}`, date, channel, quality…), emoji and special character cleanup
- **Speed** — global speed limit plus a one-click temporary «snail mode»
- **Proxy** — none / system / custom (HTTPS and SOCKS5, with authentication), YouTube connectivity indicator in the status bar
- **YouTube account** — sign in inside the embedded browser window, automatic "watched" marking after download (experimental feature)
- **Notifications** — a center with full event history and flexible popup settings
- **2 view modes** — table and thumbnail cards
- **Themes & languages** — dark/light/system theme, Russian and English UI with live switching
- **Portability** — all settings and data live inside the app folder, ffmpeg is bundled with the build

## 📸 Screenshots

- [![Application main window](docs/screenshots/main.png)](docs/screenshots/main.png)
- [![Application settings](docs/screenshots/settings.png)](docs/screenshots/settings.png)
- [![About dialog with application information](docs/screenshots/about.png)](docs/screenshots/about.png)

## 🚀 Running from source

Requires Windows 10/11, Python 3.11+, and the WebView2 Runtime (normally included with Windows). To run from source, install Node.js 22+ or put `node.exe` next to `webview_app.py`. Windows builds from Releases include Node.js.

```bash
git clone <repository>
cd "VeryBad Youtube Downloader"
python -m venv .venv
.venv/Scripts/activate
pip install -r requirements.txt
python webview_app.py
```

Running from source requires FFmpeg. Set `VERYBAD_FFMPEG_DIR` to the folder containing `ffmpeg.exe` and `ffprobe.exe` or add both tools to `PATH`.
To build the release FFmpeg on Ubuntu or WSL, install `gcc-mingw-w64-x86-64-win32 nasm meson ninja-build pkg-config`, then run `bash scripts/build-ffmpeg.sh build/release-ffmpeg`.

For a local Windows build, create `.venv`, install dependencies with `.venv\Scripts\python.exe -m pip install -r requirements-build.txt`, then run `scripts\build.bat` to build without installing. To install, close the app and run `scripts\build.bat install`. This replaces the EXE and `_internal` in `C:\Install\VeryBadYoutubeDownloader` while preserving `data` and `logs`. If the release bundle is missing from `build\release-ffmpeg`, the script uses `build\local-ffmpeg` (which needs only `ffmpeg.exe` and `FFmpeg-GPL-3.0.txt`). Set `VERYBAD_FFMPEG_DIR` to use another directory and `VERYBAD_FFMPEG_MODE` to choose `local` or `release`. To include Node.js, set `VERYBAD_NODE_EXE` and `VERYBAD_NODE_LICENSE` to the official executable and license paths.

## 💛 Support the author

The app is free. If you find it useful — [support the author on Boosty][donate].

## 📄 License

MIT. [Third-party software notices](licenses/NOTICE.md)

[latest-release]: ../../releases/latest
[donate]: https://boosty.to/verybad-downloader

[🇷🇺 Русский](README.md) · [🇬🇧 English](README_EN.md)

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="resources/snail-icon-light.svg">
    <img src="resources/snail-icon-dark.svg" width="120" alt="VeryBad Youtube Downloader">
  </picture>
</p>

<h1 align="center">VeryBad Youtube Downloader</h1>

<p align="center">
  Минималистичный загрузчик YouTube-видео для Windows.<br>
  Очередь загрузок, пауза и докачка после обрыва, прокси, отметка «просмотрено» на YouTube.
</p>

> [!TIP]
> ### ⬇️ [Скачать последнюю версию][latest-release]
> Готовая сборка для Windows 10/11 (x64): распаковать и запустить — установка не нужна.


## ✨ Возможности

- **Очередь загрузок** — параллельная загрузка (настраивается), пауза и продолжение, автоповторы при сбоях, докачка с места обрыва
- **Видео и аудио** — выбор качества, ограничение максимального разрешения, режим «только аудио», выбор аудиодорожки и языка озвучки
- **Имена файлов** — шаблоны с двумя десятками полей (`{author} - {title}`, дата, канал, качество…), очистка эмодзи и спецсимволов
- **Скорость** — глобальный лимит и временный «режим улитки» одной кнопкой
- **Прокси** — без прокси / системный / свой (HTTPS и SOCKS5, с авторизацией), индикатор доступности YouTube в статус-баре
- **Аккаунт YouTube** — вход во встроенном окне браузера, автоматическая отметка видео просмотренным после загрузки (экспериментальная функция)
- **Уведомления** — центр с полной историей событий, гибкие настройки всплывающих окон
- **2 режима отображения** — таблица и карточки с эскизами
- **Темы и языки** — тёмная/светлая/системная тема, русский и английский интерфейс с переключением на лету
- **Портативность** — все настройки и данные хранятся внутри папки приложения, ffmpeg встроен в сборку

## 📸 Скриншоты / Screenshots

- [![Главное окно приложения](docs/screenshots/main.png)](docs/screenshots/main.png)
- [![Настройки приложения](docs/screenshots/settings.png)](docs/screenshots/settings.png)
- [![О программе — сведения о приложении](docs/screenshots/about.png)](docs/screenshots/about.png)

## 🚀 Запуск из исходников

Требуется Windows 10/11, Python 3.11+ и WebView2 Runtime (обычно уже установлен вместе с Windows). Для запуска из исходников установите Node.js 22+ или положите `node.exe` рядом с `webview_app.py`. Готовые сборки из Releases включают Node.js.

```bash
git clone <репозиторий>
cd "VeryBad Youtube Downloader"
python -m venv .venv
.venv/Scripts/activate
pip install -r requirements.txt
python webview_app.py
```

Для запуска из исходников нужен FFmpeg. Можно указать каталог с `ffmpeg.exe` и `ffprobe.exe` через `VERYBAD_FFMPEG_DIR` или добавить оба инструмента в `PATH`.
Для сборки релизного FFmpeg на Ubuntu или WSL установите `gcc-mingw-w64-x86-64-win32 nasm meson ninja-build pkg-config`, затем запустите `bash scripts/build-ffmpeg.sh build/release-ffmpeg`.

Для локальной сборки Windows создайте `.venv`, установите `.venv\Scripts\python.exe -m pip install -r requirements-build.txt` и запустите `scripts\build.bat` для сборки без установки. Для установки закройте программу и выполните `scripts\build.bat install`: в `C:\Install\VeryBadYoutubeDownloader` будут заменены EXE и `_internal`, а `data` и `logs` сохранятся. Если релизный комплект отсутствует в `build\release-ffmpeg`, скрипт использует `build\local-ffmpeg` (достаточно `ffmpeg.exe` и `FFmpeg-GPL-3.0.txt`). Другой каталог укажите через `VERYBAD_FFMPEG_DIR`; режим `local` или `release` можно задать переменной `VERYBAD_FFMPEG_MODE`. Для включения Node.js задайте `VERYBAD_NODE_EXE` и `VERYBAD_NODE_LICENSE` с путями к официальному бинарнику и его лицензии.

## 💛 Поддержать автора

Приложение бесплатное. Если оно вам пригодилось — [поддержать автора на Boosty][donate].

## 📄 Лицензия

MIT. [Лицензии сторонних компонентов](licenses/NOTICE.md)

[latest-release]: ../../releases/latest
[donate]: https://boosty.to/verybad-downloader

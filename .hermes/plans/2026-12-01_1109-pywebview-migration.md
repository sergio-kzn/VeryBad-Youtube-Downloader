# План переезда VeryBad YouTube Downloader на pywebview + WebView2

> **Для агента:** выполняется в новой сессии. Сначала прочитай `AGENTS.md` и загрузи скилл
> `verybad-youtube-downloader` — в нём правила зондов, изоляции `data/`, i18n и конвейера
> «аналитик → исполнитель → верификатор». Этот план — архитектурный документ; гранулярность
> задач здесь фазовая (не 2-минутные шаги), внутри фазы агент сам нарезает подзадачи
> по конвейеру из скилла.

**Цель:** заменить PySide6-интерфейс на HTML/CSS/JS в окне WebView2 (pywebview), сохранив
Python-ядро загрузок, и сократить дистрибутив с ~836 МБ до ~60–100 МБ.

**Главный факт, на котором строится план:** ядро уже частично готово к жизни без Qt.
В `downloader.py:211-215` импорт Qt сделан условным (`try: from PySide6.QtCore import
QObject, Signal / except ImportError: Signal = None`), все сигналы движка объявлены как
`Signal(...) if Signal else None` (`downloader.py:854-861`). То есть `DownloadEngine` уже
умеет импортироваться без Qt — нужна только замена сигналов на callback-мост.

---

## 1. Текущее состояние (что наследуем)

| Модуль | Строк | Роль | Судьба при переезде |
|---|---|---|---|
| `main.py` | 10444 | MainWindow, тулбар, фильтры, контекстное меню, диалоги, трей | **Не переносится.** Поведение переизобретается в JS, код остаётся в истории git |
| `downloader.py` | 4838 | DownloadEngine, yt-dlp, очередь, отмена, .part, копии | **Наследуем.** Снять Qt-зависимость сигналов до конца |
| `youtube_auth.py` | 2214 | Вход в YouTube (QWebEngineView), куки, маркер просмотра | **Переписывается** на WebView2-окно |
| `settings_dialog.py` | 1786 | Диалог настроек | Поведение → JS-страница настроек |
| `thumbnail_grid.py` | 1475 | Сетка карточек | → JS/CSS |
| `theme.py` | 919 | QSS-тема | → CSS (Fluent на vars) |
| `template_editor.py` | 726 | Редактор шаблонов имён | → JS-страница |
| `toolbar_panel.py` / `filter_bar.py` | 697/207 | Тулбар/полоса фильтра | → JS/CSS |
| `config.py` | 474 | Конфиг + миграции `_schema_version` | **Наследуем без изменений** |
| `vot_client.py`, `site_limit.py`, `download_state.py`, `download_statuses.py`, `app_paths.py`, `single_instance.py`, `app_logger.py`, `i18n.py`, `thumbnail_loader.py`, `channel_avatar_cache.py` | мелкие | Инфраструктура | **Наследуем** (проверить каждый на Qt-импорты) |
| `notifications.py` | 294 | NotificationCenter (тосты через Qt/трей) | **Переписывается**: тосты Windows напрямую |
| `locales/*.json` | — | RU/EN словари | **Наследуем как есть** — отдаются в JS |

Важно: нет тестового набора; верификация = `py_compile` + зонды в scratch-каталоге с
изоляцией `app_paths.STATE_PATH` (правила в скилле — соблюдать неукоснительно).

## 2. Целевая архитектура

```
┌──────────────────────────── WebView2 (окно pywebview) ────────────────────────────┐
│  webapp/            index.html + js/ + css/        ← Fluent-дизайн на CSS-переменных │
└──────────────▲──────────────────────────────────────▼──────────────────────────────┘
        js_api (методы Python)                     window.evaluate_js (события → UI)
┌──────────────┴──────────────────────────────────────▲──────────────────────────────┐
│  webapp_bridge.py  ← ЕДИНСТВЕННАЯ точка стыка                                                       │
│  • Api-класс: методы, которые вызывает JS (add_url, pause, cancel, get_tasks, ...)               │
│  • подписка на события движка: cb = движок-сигнал → evaluate_js("onTaskEvent(...)")              │
│  • throttle прогресса (не чаще ~5 Гц, чтобы не душить мост)                                       │
├───────────────────────────────────────────────────────────────────────────────────────────────┤
│  Ядро (наследуется, без Qt): downloader.py, config.py, i18n.py, download_state.py,              │
│  download_statuses.py, vot_client.py, site_limit.py, app_paths.py, app_logger.py                │
├───────────────────────────────────────────────────────────────────────────────────────────────┤
│  Системная обвязка (заменяет Qt-обвязку):                                                       │
│  • трей — pystray (иконка resources/app.ico)                                                    │
│  • тосты — Windows App Notifications (winrt/winsdk) или winsdk-эквивалент                        │
│  • одиночный экземпляр — существующий single_instance.py                                         │
│  • вход в YouTube — отдельное WebView2-окно (youtube_auth2.py)                                   │
└───────────────────────────────────────────────────────────────────────────────────────────────┘
```

Ключевые решения (приняты заранее, агенту не переигрывать без согласия пользователя):

1. **Стратегия — параллельная, не «big bang».** Qt-версия остаётся рабочей до самого конца.
   Веб-версия живёт в **отдельной ветке git** (`webview-ui`) + новых файлах; `main.py` и
   Qt-модули не удаляются до фазы 9. Ядро правим только обратно-совместимыми изменениями.
2. **Мост вместо сигналов.** В `downloader.py` сигналы объявлены условно. Добавляем
   callback-слой: `DownloadEngine.add_listener(event_name, fn)` / `emit(event, payload)`,
   а Qt-сигналы при наличии Qt эмитятся **вместе с** колбэками (период совместимости).
   Вызовы колбэков — из worker-потока движка; мост сам решает, как доставить в UI
   (`evaluate_js` потокобезопасен в pywebview, но нужен throttle).
3. **Прогресс — батчами.** Мост копит обновления задач и шлёт снимок (список id →
   статус/проценты) не чаще 5 раз/сек; детали (логи, ошибки) — по требованию JS через
   `get_task_log(id)`.
4. **Файлы веб-UI — `webapp/` в корне проекта** (правило «всё внутри проекта»).
5. **Вход в YouTube — через WebView2.** Куки: читать из профиля WebView2 (user data dir
   под `app_paths`); экспорт в cookies.txt для yt-dlp — конвертация Netscape-формата.
   Маркер «отметить просмотр» — скрытое WebView2-окно (аналог нынешнего YoutubeWatchMarker).
   Это **самая рискованная фаза** — детально читать `references/watch-history.md` скилла.
6. **Сборка — PyInstaller** по образцу `verybad_youtube.spec`, но без PySide6:
   bundlе = python + pywebview + yt_dlp + ffmpeg. Ожидаемый вес 60–100 МБ.

## 3. Фазы и задачи

### Фаза 0 — подготовка (0.5 дня)
- [x] `git checkout -b webview-ui` — правки после 1.55.0 (версия 1.57.0) закоммичены
      в master по разрешению пользователя (коммит 3050809), ветка создана от него.
- [x] Зависимости установлены в venv (разрешено пользователем): `pywebview 6.2.1`,
      `pystray 0.19.5`, `winotify 1.1.0` (+ транзитивные).
- [x] Спайк-прототип (scratch/spike_pywebview.py): окно pywebview открылось,
      js_api вызывается из JS, 3 события `evaluate_js` из фонового потока дошли до UI,
      JS подтвердил получение через api.record. Скриншот: scratch/spike_pywebview.png.
- [x] **Верификация фазы 0:** прототип открылся, метод API вызывается из JS, событие
      дошло в UI из фонового потока. Скриншот в отчёт.

### Фаза 1 — ядро без Qt + мост (1–2 дня)
- [x] Аудит Qt-импортов: все условные или вне пути ядра; жёсткий только
      `single_instance.py` (используется лишь main.py) — замена на win32-мьютекс в фазе 5.
- [x] `downloader.py`: callback-слой `add_listener`/`remove_listener`/`emit` +
      `_EVENT_SIGNAL_ARGS` + шим `_TaskCompletedBridge` (21 точка Downloader не тронута);
      41 emit-точка движка переведена на `self.emit`. Прогресс — без нового сигнала,
      снимок моста ≤5 Гц.
- [x] `webapp_bridge.py`: Api-класс (`get_tasks`, `add_url`, `paste_clipboard`,
      `start/pause/stop/remove_task`, `pause_all/resume_all`, `get_task_log`,
      `get_stats`) + Bridge (dispatch-поток, throttle 5 Гц, дедуп, снимки диффом).
      Дополнительно: `paste_links.py` (перенос из main.py),
      `DownloadEngine.delete_partial_files` (перенос из main.py).
- [x] **Верификация:** независимый верификатор — зонды A (без Qt) и B (Qt offscreen)
      PASS, burst 200 событий → 6 вызовов JS (throttle), дедуп, JSON-сериализация;
      изоляция STATE_PATH; `data/downloads_state.json` и `data/config.json` не изменены
      (size+mtime трижды); pytest 44 passed; py_compile OK. Дефектов blocker/major нет;
      minor (канал лога очистки) исправлен родителем и перепроверен зондом.
- [x] Один `bump_version.py patch`: 1.57.0 → 1.57.1 «callback-слой движка, без
      UI-изменений».

### Фаза 2 — каркас веб-приложения (1 день)
- [x] `webapp/`: `index.html`, `css/fluent.css` (палитры из theme.py DARK/LIGHT,
      `--accent: #007acc`, скругления 4–6 px, классы по objectName-аналогам),
      `js/api.js` (очередь готовности + экспорт Api 1:1), `js/store.js`
      (Map video_id→snapshot, дифф-мерж, порт filter_bucket),
      `js/i18n.js` (t(key)=dict[key]??key, кеш словарей).
- [x] `webview_app.py`: логирование+i18n → single instance (канал активации в
      daemon-потоке, fallback без сервера) → Config+движок+restore → Bridge → окно
      (http_server=True); closing → hide при minimizeToTrayOnClose / confirmQuit при
      активных загрузках; minimized → hide; paste_link на реюзе моста; CLI --debug и
      --remote-debugging-port. Bootstrap темы/языка внедряется по events.loaded.
- [x] Мост: дефект `auto_start_download` → `auto_download`/`audio_only_mode`;
      `Api.get_locales`; `_SNAPSHOT_FIELDS` += probe_state/mark_cancelled/deletion_queued;
      **блокер-фикс ctypes-буфера** (argtypes/restype — access violation на Win64).
- [x] **Верификация:** независимый верификатор, 3 цикла: контракты моста не изменены;
      скрытое окно (window.App, __jsErrors пуст); темы dark↔light и RU/EN на лету оба
      пути; closing → False+hide; буфер — 4/4 точных чтения без AV (было детерминированное
      access violation); pytest 44 passed; data/ не изменены (size+mtime во всех зондах).
- [x] Один `bump_version.py patch`: 1.57.1 → 1.57.2.

### Фаза 3 — главный интерфейс (2–4 дня)
- [x] Тулбар: большая кнопка «Вставить ссылку» + всплывающая панель настроек вставки,
      иконки действий над выделением (иконки Lucide — те же SVG из `resources/icons/`,
      инлайн-спрайт через `webapp/build_icons.py`, stroke=currentColor).
- [x] Полоса фильтра: 4 вкладки «Все · N / Активные / Завершены / Ошибки» (как в Qt —
      «Загружаются/В очереди» это подстатусы «Активных») + поиск по названию/каналу;
      изоморфный тест filter.js ↔ filter_bar.py — 0 расхождений.
- [x] Список задач: карточки (основной вид) И таблица — обе, по решению пользователя;
      колонки из `config.table_columns`, сортировка — порт `_sort_key_for_task`,
      очередь move_up/down, все статусы из `download_statuses.py`, .part, ошибки, live.
- [x] Контекстное меню — `get_context_menu`/`context_action` (состав из main.py
      с FakeMenu-эталоном, 19 сценариев, паритет с Qt); пункты фаз 4/6 disabled
      с тултипами; «Проверить файл» отложен в фазу 4 явно.
- [x] **Все 8 сценариев кнопки «Вставить ссылку»** — матрица пройдена в реальном окне
      WebView2 (2/6/8 со скрытым окном, show_window разворачивает), Shift-клик,
      мульти-подтверждение, дубликат → add_copy.
- [x] **Верификация:** две волны, каждая через независимого верификатора: паритет
      фильтра (512 комбинаций, 0 расхождений), матрица действий (17→20 состояний),
      паритет меню и сортировки, 5 major-дефектов волны 3a исправлены и перепроверены;
      end-to-end с реальной загрузкой (вставка → пауза → докачка; стоп → .part удалён;
      очередь 3 задачи max_concurrent=1; копия задачи; перезапуск → восстановление);
      pytest 44 passed; `data/` не изменены (size+mtime трижды в каждом зонде).
- [x] Один `bump_version.py minor`: 1.57.2 → 1.58.0.

### Фаза 4 — настройки и диалоги (2 дня)
- [x] Страница настроек (JS): перенос всех групп из `settings_dialog.py` (качество,
      аудио, субтитры, VOT, шаблоны имён, уведомления, аккаунт YouTube). Сохранение через
      `config.py` **без изменения схемы** (`_schema_version` не трогаем).
- [x] Редактор шаблонов имён (`template_editor.py`) → JS.
- [x] Диалог настройки столбцов → JS (если остаётся таблица).
- [x] Обновляющие действия (refresh_*), качество/аудио (set_quality/set_audio_lang),
      rename_task, «Проверить файл» (MediaProbeWorker-порт), JS-диалоги качества/аудио/
      rename/probe-confirm и wiring в contextmenu.js.
- [x] **Верификация:** конфиг старого формата загружается веб-версией; ручной прогон
      «изменил → сохранил → перезапустил → применилось»; бэкап `data/config.json` в
      scratch перед зондами. Независимый верификатор: 44 passed, data/ не изменены.
- [x] Один `bump_version.py minor`: 1.58.0 → 1.59.0.

### Фаза 5 — трей и уведомления (1–1.5 дня)
- [x] `tray.py`: pystray-иконка, меню = текущее меню трея Qt-версии
      (показать, 4 вставки + титры disabled до поддержки subtitles, пауза всех
      динамическая, папка, выход).
- [x] `notifications2.py`: Windows-тосты (winotify) с теми же KINDS и
      переключателями настроек, что в `notifications.py`. **Эмодзи запрещены.**
      Клик по кнопке тоста «Показать» -> `show_window` (Notifier + Registry +
      register_callback + callback_to_url + add_actions).
- [x] Одиночный экземпляр: `single_instance.py` без Qt (win32-мьютекс
      `CreateMutexW` + активация `FindWindowW`+`PostMessageW`).
- [x] **Верификация:** уведомление «началась загрузка» (сценарий 2) и «ссылка
      добавлена» (сценарий 3) — без двойных; клик по тосту разворачивает окно;
      config-флаг «уведомления выкл» гасит тосты, логику не меняя; single
      instance (второй экземпляр будит первый); 6 дефектов верификатора
      исправлены и перепроверены; pytest 44 passed; data/ не изменены.
- [x] Один `bump_version.py minor`: 1.59.0 → 1.60.0.

### Фаза 6 — вход в YouTube через WebView2 (2–4 дня, самый высокий риск)
- [x] Прочитать `references/watch-history.md` скилла ДО начала.
- [x] `youtube_auth2.py`: окно входа (WebView2), снимок кук по доменам YouTube/Google →
      cookies.txt (Netscape) для yt-dlp; скрытый маркер-плеер; статус в UI.
      Спайк-гейт пройден: evaluate_js ytcfg, CookieManager, IsAudioMuted работают.
- [x] user-data-dir профиля WebView2: `app_paths.DATA_DIR / "youtube_auth2"` (портативность).
- [x] `YoutubeWatchMarker2`: warmup youtube.com → push кук → _ACCOUNT_JS (три-статус +
      USER_ACCOUNT_NAME) → _KICK_JS (startSeekCsiAction + seekTo(d-25)) → _POLL_JS →
      строгий signed_in → mark_finished; стадии; отмена; AbortError → «Отменено»;
      mark_and_delete → удаление файла только после ok.
- [x] **Верификация:** независимый верификатор — 32 ассерта + 12 фиксовых PASS;
      6 дефектов (warmup, seekSource, AbortError, mark_and_delete, get_cookies
      конвертер, muting) исправлены и перепроверены; pytest 44 passed; data/ не
      изменены (включая youtube_cookies.txt). Ручной тест пользователем: реальный
      вход + проверка позиции в истории YouTube («запись есть» ≠ «правильная позиция»).
- [x] Один `bump_version.py minor`: 1.60.0 → 1.61.0.

### Фаза 7 — сборка и вес (1–2 дня)
- [x] `verybad_webview.spec`: PyInstaller без PySide6 (entry point `webview_app.py`,
      datas: webapp/icons/ico/locales/CHANGELOG/licenses, excludes: PySide6 и все
      Qt-модули, --onedir, console=False, upx=False); `verybad_youtube.spec` не тронут.
- [x] ffmpeg: сборка из исходников не удалась (C11-компилятор в MSYS2, 5 попыток
      configure) — применён fallback по согласованию: essentials с gyan.dev +
      **UPX-сжатие ffmpeg.exe 110 → 34.5 МБ**; ffprobe исключён (приложение его не
      вызывает, yt-dlp имеет fallback на ffmpeg). Кодеки проверены на
      `tests/fixtures/av1-opus.mp4`: merge `-c copy`, probe `-f null`, duration,
      ExtractAudio (transcode AAC + copy opus→ogg) — все OK.
- [x] `webview_app.py`: `multiprocessing.freeze_support()`, `WEBAPP_DIR` через
      `sys._MEIPASS` в frozen-режиме; `app_paths.ffmpeg_executable()` ищет
      `build/ffmpeg-essentials/`.
- [x] Проверка запуска exe: окно открывается, HTTP-сервер pywebview слушает порт,
      все JS/CSS webapp/ загружены (200 OK), лог без повторяющихся ошибок.
- [x] **Замер веса: dist = 76 МБ** (цель 60–100 МБ достигнута; было 830 МБ).
- [x] Обновить сборку в `C:\Install\VeryBadYoutubeDownloader` — заменены артефакты
      сборки, пользовательские `data/` и `logs/` сохранены.
- [x] **Верификация:** py_compile, запуск exe, тесты операций ffmpeg, вес.
- [x] Один `bump_version.py minor`: 1.61.0 → 1.62.0.

### Фаза 8 — параллельный прогон и переключение (1 день)
- [ ] **Прогон идёт с 02.12.2026, срок — 10 дней (до ~12.12.2026).** Пользователь
      работает на веб-версии (`python webview_app.py` или exe из
      `C:\Install\VeryBadYoutubeDownloader`) как основной; Qt-версия доступна через
      `python main.py`. Правки расхождений — в новых сессиях.
- [ ] Список расхождений → правки в веб-версии.
- [ ] Ручной тест пользователя: вход в аккаунт YouTube, отметка просмотра,
      проверка позиции в истории YouTube.
- [ ] **Верификация:** все 8 сценариев вставки повторно; лог `logs/app.log` без
      повторяющихся ошибок.
- [ ] **12.12.2026 (или раньше при «ок» пользователя): фаза 9 — слияние `webview-ui`
      в master, удаление Qt-модулей и PySide6, major-версия.**

### Фаза 9 — зачистка (0.5 дня, только после явного «ок» пользователя)
- [ ] Слияние `webview-ui` в master, удаление Qt-модулей и PySide6 из зависимостей
      (main.py, settings_dialog.py, thumbnail_grid.py, theme.py, toolbar_panel.py,
      filter_bar.py, splash_screen.py, notifications.py, youtube_auth.py, PySide6 из
      requirements).
- [ ] Обновить `AGENTS.md` (раздел Fluent/QSS → раздел веб-UI), скилл
      `verybad-youtube-downloader`, `locales/README.md`.
- [ ] Один `bump_version.py major` («перевод интерфейса на WebView2, удаление Qt»).
- [ ] Финальная сборка + замер веса.

## 4. Риски

| Риск | Влияние | Смягчение |
|---|---|---|
| Куки/маркер YouTube через WebView2 работают иначе, чем QWebEngine | Фаза 6 может не сойтись по функциональности | Фаза изолирована; fallback — вход через системный браузер + ручной импорт cookies (ухудшение UX, решение за пользователем) |
| `evaluate_js` из фоновых потоков движка | Потеря событий, гонки | Throttle 5 Гц, очередь в мосте, нагрузочный зонд (500 обновлений/с → UI) |
| pywebview + PyInstaller тонкости | Сломанная сборка на фазе 7 | Спайк в фазе 0 покрывает запуск; если не взлетит — альтернатив сборки мало, эскалация к пользователю |
| Qt-сигналы ещё где-то нужны (QTimer-циклы UI) | Скрытые зависимости в ядре | Аудит-греп фазы 1 до всякого кода |
| Пользовательские данные: config/state/notifications.json | Потеря настроек | Схема config не меняется; все зонды с подменой путей по правилам скилла; бэкапы в scratch |
| ffmpeg-сборка essentials не тянет нужные кодеки | Упавшие загрузки | Проверить на наборе тестовых видео до фазы 7 |

## 5. Открытые вопросы к пользователю (решены 2026-12-01)

1. **Список или карточки?** — решено: переносятся **оба вида** (карточки и таблица),
   карточки как основной вид по умолчанию.
2. **ffmpeg:** решено — переход на essentials-сборку **в этой же миграции**.
3. **Срок параллельного прогона** (фаза 8): не решён, уточнить до фазы 8.

## 6. Приёмочные критерии переезда в целом

- Все 8 сценариев кнопки «Вставить ссылку» работают (таблица AGENTS.md — спецификация).
- RU/EN переключаются на лету, ключи реюзятся из `locales/*.json` без дублирования.
- Дистрибутив ≤ 150 МБ (цель 60–100).
- Вход в YouTube и отметка просмотра — функциональный паритет с текущей версией.
- VOT, субтитры, шаблоны имён, очередь, копии, отмена, .part — функциональный паритет.
- Ни одного обращения к PySide6 в итоговом коде.

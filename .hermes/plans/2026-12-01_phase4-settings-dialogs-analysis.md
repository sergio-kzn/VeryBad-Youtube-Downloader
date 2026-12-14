# Фаза 4 — настройки и диалоги (аналитический план, file:line)

> ТОЛЬКО АНАЛИЗ, правок нет. Ветка `webview-ui`. Фазы 1–3 закрыты (1.58.0).
> Все пути от корня репо `C:\Users\sergio\PycharmProjects\VeryBad Youtube Downloader`.

## 0. Рекомендуемая разбивка на волны

- **Волна 4a — Api настроек + страница настроек** (п.1): `get_settings` / `set_settings`
  с серверной валидацией, особые кнопки (кеш, .part, тест прокси, папка загрузок),
  apply-цепочка после сохранения.
- **Волна 4b — редактор шаблона + диалог столбцов** (п.2, п.3).
- **Волна 4c — обновляющие действия, качество/аудио, rename, «Проверить файл»** (п.4).
- Верификация (п.6) — на каждую волну свой цикл «реализатор → верификатор».

---

## 1. Страница настроек

### 1.1 Карта «вкладка → поля → config-ключи → типы/валидация»

Источники: `settings_dialog.py` (1786 строк), валидация в `_load_settings` (924–1066),
`_save_and_close` (1373–1490). Диапазоны чисел заданы в `_setup_ui` через setRange.

**Вкладка «Общие»** (`_setup_ui` 253–336):
| Поле | config-ключ | Тип / валидация |
|---|---|---|
| Сворачивать в трей при закрытии (257) | `minimizeToTrayOnClose` | bool |
| Сворачивать в трей (260) | `minimizeToTrayOnMinimize` | bool |
| Ctrl+V = вставить ссылку (266) | `paste_on_hotkey` | bool |
| Режим отладки (275) | `debug_logging` | bool |
| Тема (287–298) | `theme` | enum `dark/light/auto` (`app_theme.THEME_CHOICES`, machine-ключи, 933–937) |
| Язык (303–312) | `language` | machine-ключ из `i18n.get_available_languages()` (939–943) |
| Проверка подключения, сек (315–323) | `connection.check_interval_seconds` | int, 3..600 (setRange 316) |
| Не давать спать (326–334) | `prevent_sleep` | bool |

**Вкладка «Загрузки»** (339–502):
| Поле | config-ключ | Тип / валидация |
|---|---|---|
| Одновременных загрузок (347–355) | `max_concurrent_downloads` | int 1..10 |
| Подключений к сайту (360–375) | `max_site_connections` | int 1..30 |
| Глобальный лимит (389–403) | `global_speed_limit_bps` | int байт/с 0..MAX_SPEED_BPS=`1000*1024*1024` (27, SpeedLimitRow.speed_bps 184–200: float×units→int, clamp); UI — число + единицы (SPEED_UNITS 27–32) |
| Временный лимит (406–436) | `temporary_speed_limit_bps` | int байт/с, те же ограничения. Галочка — НЕ часть ключа: живое состояние окна (`_live_temporary_limit_on` 912–914), применяется через `MainWindow._set_temporary_speed_limit` (1481–1488). В вебе: сохранять только значение; включение улитки — отдельное Api-действие или engine.set_temporary_speed_limit (downloader.py:~2896) |
| Повторов (446–453) | `retry_count` | int 0..999 |
| Пауза между попытками (456–463) | `retry_delay_seconds` | int 1..600 |
| Все варианты превью (468–476) | `download_all_thumbnails` | bool |
| Доп. информация автоматом (480–488) | `extra_info_autoload` | bool |
| Проверка эфира, мин (491–500) | `live_check_interval_minutes` | int 1..60 |

**Вкладка «Видео»** (504–593):
| Поле | config-ключ | Тип / валидация |
|---|---|---|
| Мин. разрешение (508–511) | `max_resolution` | enum `720p/1080p/1440p/2160p` |
| Папка загрузки (514–523) | `download_dir` | строка; выбор — QFileDialog (1608–1615) |
| Предпочитаемый язык аудио (530–536) | `audio_language.preferred` | enum `PREFERRED_LANGUAGES` (39–43); региональный код → базовый (974–982) |
| Автодубляж (538–546) | `audio_language.auto_dub` | bool |
| Субтитры: автоматом (560) | `subtitles.auto_download` | bool |
| VOT-fallback (563–568) | `subtitles.vot.auto_fallback` | bool |
| Язык субтитров (569–576) | `subtitles.preferred_language` | строка, editable combo: если код из списка — machine-код, иначе сохраняется как введён (990–997, 1387–1392), fallback `'' → 'ru'` |
| Хранение (577–581) | `subtitles.storage_mode` | enum `data/video/custom` |
| Папка субтитров (582–589) | `subtitles.custom_dir` | строка; **кросс-валидация**: mode=custom и пустой путь → отказ сохранения (1375–1379) |

**Вкладка «Прокси»** (595–652):
| Поле | config-ключ | Тип / валидация |
|---|---|---|
| Режим (600–609) | `proxy.mode` | enum `none/system/custom` (get_proxy_mode → radio 1004–1010, запись 1432–1438) |
| Тип (611–613) | `proxy.type` | enum `https/socks5`; legacy `'none'` показывается как https (1013–1017) |
| Адрес (615–617) | `proxy.address` | строка; запрет пробелов и `/?#@` (config.get_proxy_url 432) |
| Порт (619–622) | `proxy.port` | строка-число 1..65535 (QIntValidator 621) |
| Авторизация (624) | `proxy.auth` | bool |
| Логин / Пароль (627–634) | `proxy.username` / `proxy.password` | строки |
| Валидация режима custom | — | `get_proxy_url()` должен быть непустым (1380–1382); сборка URL — `config.py:412–462` |
| Кнопка «Тестировать подключение» (647–650) | — | `_test_proxy` 1723–1761: GET `https://www.youtube.com/generate_204` через `config.request` + `site_limiter` в daemon-потоке → Qt-free, переносится в мост как есть |
| **Важно**: поля custom сохраняются ВСЕГДА, даже в режимах none/system (1440–1449); `proxy.enabled` (legacy v1) синхронизируется как `mode == 'custom'` (1443) |

**Вкладка «Файлы»** (654–715):
| Поле | config-ключ | Тип / валидация |
|---|---|---|
| Шаблон имени (663–672) | `filename_template` | строка; валидация неизвестных переменных — `template_editor.unknown_variables` (template_editor.py:93–96) |
| Удалять эмодзи (681) | `remove_emojis` | bool |
| Формат (684–689) | `format` | enum `mp4/mkv/webm` |
| «Очистить весь кеш» (696–704) | — | см. 1.3 |
| «Удалить временные файлы» (707–713) | — | см. 1.3 |

**Вкладка «Уведомления»** (717–773): `notifications.enabled`, `on_started`,
`on_link_added`, `on_watched_marked`, `on_watched_mark_error`, `on_success`,
`on_error`, `on_warning`, `on_info` — все bool (загрузка 1036–1053, запись 1457–1465).

**Вкладка «Аккаунт YouTube»** (775–894):
| Поле | config-ключ | Тип / валидация |
|---|---|---|
| Автопометка (837–842) | `youtube_auth.auto_mark` | bool; UI-гейт: `youtube_auth.cookies_present()` (1505) |
| Показывать браузер (844–850) | `youtube_auth.show_browser_window` | bool |
| Время до конца ролика, сек (852–865) | `youtube_auth.mark_tail_seconds` | int 1..300 (1060–1062) |
| Пауза после завершения, сек (867–880) | `youtube_auth.mark_settle_seconds` | int 1..120 (1063–1065) |
| Кнопки входа/проверки/удаления данных | — | **фаза 6**: отключить с тултипом (как `mark_watched` в меню webapp_bridge.py:690–699); статус сессии показывать через `youtube_auth.cookies_present()/cookie_meta()` (1492–1513) — Qt-free, можно отдать в `get_settings` |

**Ключи DEFAULT_CONFIG, НЕ входящие в диалог (не переносить):**
`_schema_version`, `view_mode`, `table_columns`, `table_sort`, `youtube_auth.browser`,
`audio_language.auto_dub` — входит; legacy `global_speed_limit`/`speed_limit_mode`
синхронизирует сам `Config.save()` (config.py:329–332), в UI не показывать.
`auto_download`/`audio_only_mode` — тумблеры тулбара (уже есть).

### 1.2 Формат обмена с JS

**Рекомендация: один `get_settings()` + один `set_settings(dict)` с серверной
валидацией** (зеркало `_save_and_close`), а не set_config_value по ключам.

- `Api.get_settings()` → плоский dict всех ключей из карты 1.1 + `auth_status`
  (`{present: bool, time, count}`) + `temporary_limit_on` (живое состояние улитки
  из Bridge/engine). **Секреты: `proxy.password` (и `proxy.username`) НЕ отдаются** —
  JS рисует пустое поле; правило задачи п.5. Полный dict не отдаётся (в отличие от
  `get_config`), чтобы паритет проверялся списком.
- `Api.set_settings(values: dict)`:
  - валидация на Python: таблица-спека `{ключ: (тип, min, max, enum, кастом-правило)}`
    в мосте; кастом-правила: subtitles custom_dir (1375–1379), прокси custom
    (1380–1382 через `Config.__new__`-фейк как в `_proxy_config` 1763–1774),
    диапазоны чисел, enums. Неизвестный ключ → ошибка (никаких свободных ключей).
  - **all-or-nothing**: при любой ошибке — `{"ok": False, "errors": {ключ: сообщение}}`,
    config НЕ пишется (как Qt: QMessageBox и return до `config.save()`);
  - при успехе: `config.set(...)` по всем ключам + `config.save()` (атомарно,
    config.py:292–333), sync legacy-полей делает save.
- После сохранения — **apply-цепочка, зеркало `MainWindow._on_settings_changed`
  (main.py:9076–9124)**, Qt-free-часть: `engine.set_max_concurrent` (downloader.py:1009),
  `site_limiter.set_limit`, `engine.refresh_audio_auto_lang` (downloader.py:2581),
  `engine.speed_controller.reset()`, `app_logger.setup(debug_logging)`,
  временный лимит — `engine.set_temporary_speed_limit` при смене состояния.
  Тема/язык: мост шлёт JS-событие `config_changed` (evaluate_js) — предпросмотр
  при выборе до сохранения можно сделать так же, как Qt `theme_preview`/`language_preview`
  (settings_dialog.py:210–211): отдельное Api-действие `preview_theme/preview_language`,
  меняющее текущий рендер, но не конфиг.
- Файловые диалоги: `download_dir` и `subtitles.custom_dir` — через
  `window.create_file_dialog(webview.FOLDER_DIALOG)` в `Bridge._window`
  (webview_app.py), fallback — ручной ввод + серверная проверка пути.

### 1.3 Особые кнопки-действия (без Qt)

- **«Очистить весь кеш»** — зеркало `_clear_all_caches` (settings_dialog.py:1624–1683):
  `ThumbnailLoader.cache_size_bytes()/clear_cache()`, `ChannelAvatarCache` — проверить
  Qt-импорты этих модулей перед переносом (ожидаемо чистые); плюс stale-лог
  `~/.verybad_yt_downloader/app_messages.log` (1646–1650). Мосту — вместо
  QMessageBox: подтверждение на JS-стороне; Api возвращает `{removed, bytes}`
  до подтверждения (метод `get_cache_stats`) и после (`clear_all_caches`).
- **«Удалить временные файлы»** — в Qt это `MainWindow.cleanup_partial_files`
  (main.py; bulk-защита активных задач: downloading/retrying/paused/error/cancelled
  и pending+queued, три источника стемов — правило скилла). **Портировать bulk-логику
  в движок/мост без Qt** (по одному файлу уже есть `DownloadEngine.delete_partial_files`,
  downloader.py:2886) — защита активных задач обязательна.
- **Тест прокси** — `_test_proxy` 1723–1761 без изменений логики (threading +
  site_limiter), результат через Api-ответ или событие в JS.

---

## 2. Редактор шаблонов имён

- Чистая (без Qt) логика уже есть: `split_template` (template_editor.py:74–90),
  `unknown_variables` (93–96), `preview_template` (99–110). Единственная Qt-точка —
  `_default_sample_values` (113–147: QLocale/QDate для дат) — в мост НЕ переносится.
- **Рекомендация: предпросмотр целиком в JS** (замена `{key}` — тривиальный replace
  в строке, как preview_template), без Api-вызова на каждое изменение.
- **Api разово отдаёт метаданные**: `get_template_meta()` →
  `{variables: FILENAME_TEMPLATE_VARIABLES (config.py:16–41; значения — ключи i18n,
  перевести через tr перед отдачей), categories: _BLOCK_CATEGORY
  (template_editor.py:44–53) для цвета блоков, sample_values: статические примеры
  (без QLocale: даты строкой, `date` — текущая дата в формате пользователя на JS)}`.
- **Сохранение**: строка шаблона уходит обычным `set_settings({filename_template: ...})`;
  серверная валидация — `unknown_variables` → предупреждение/ошибка (Qt не блокирует,
  показывает в превью, 664–666 — сохранять так же: не блокировать, вернуть warnings).
- JS-редактор: палитра блоков (по категориям/цветам), строка сборки, HTML5 drag&drop
  (до/после блока, аналогично `move_or_insert` 556–570 — дубликат ключа удаляется),
  «+ Текст» (590–601), «По умолчанию» (584–588 → `DEFAULT_CONFIG['filename_template']`),
  «Очистить», дваждый клик по блоку — удалить (324–333).

## 3. Диалог настройки столбцов

- `normalize_columns` (column_settings_dialog.py:43–72) — чистая функция, **перенести
  1:1 в Python-сторону моста** (валидация при сохранении), `COLUMN_LABELS` (19–30) —
  в JS для меток (ключи i18n). `DEFAULT_COLUMNS` (37–40) и дефолт в
  `config.py:120–131` — источник сброса.
- `Api.set_table_columns(list)` → `normalize_columns` → `config.set("table_columns", ...)`
  → `save()`. Неизвестные/дубли id отбрасываются сервером, порядок и видимость
  известных сохраняются. JS-диалог: drag-сортировка + чекбоксы (зеркало Qt-диалога).

---

## 4. Обновляющие действия, качество/аудио, rename, «Проверить файл»

### 4.1 Обновляющий блок контекстного меню

Движок уже Qt-free, все четыре — фоновые потоки с emit:
- `refresh_preview_info` — downloader.py:2762 (поток 2782; emit `task_info_fetched`
  / `preview_refresh_failed`);
- `refresh_channel_info` — 2802 (emit `task_info_fetched` / `preview_refresh_failed`;
  аватар в Qt качает UI force — в вебе JS перекачивает превью/аватар по событию);
- `refresh_extra_info` — 2726 (emit `task_info_fetched` / `extra_info_failed`);
- `refresh_quality_info` — 2836 (emit `task_info_fetched` / `quality_info_failed`;
  сохраняет выбор качества, если ещё доступен, 2868–2873).

Все: синхронный запуск (bool = «запущено»), результат — асинхронно событием.
**Мост**: добавить ветки в `context_action` (webapp_bridge.py:749–816):
`refresh_preview/refresh_channel/refresh_extra/refresh_quality` → `engine.refresh_*`;
включить пункты в `get_context_menu` (сейчас disabled: 708–724), сохранив
условия показа (extra_loaded 716, статус/fetching/missing 720–724, VOT 725–732).
Флаг `quality_refresh_pending` уже в `_SNAPSHOT_FIELDS` (webapp_bridge.py:35) —
«...» в ячейке качества заработает без нового кода. Проверить: `Bridge.on_engine_event`
(905) пересылает ли в JS события-ошибки (`*_failed`) для тостов, а не только
снапшот-триггеры; если нет — расширить.

### 4.2 Качество и аудиодорожка

- В Qt выбор — запись в поля задачи в MainWindow: качество
  `_show_quality_menu` (main.py:~7240–7276): `task.selected_quality = selected`;
  AUDIO_ONLY_QUALITY → `task.audio_only=True, audio_added_as=True,
  audio_only_lang=selected_audio_language`; возврат к видео — сброс всех трёх
  (7258–7275). Аудио `_show_audio_menu` (7278–7325): `task.selected_audio_language =
  lang`; для audio_only-задач также `task.audio_only_lang = lang` (7318–7321).
  Текущая метка аудио-задачи — `audio_only_lang`, не `selected_audio_language` (7299–7303).
- Статусные гейты Qt: пункт «Выбрать качество» — только
  `pending/fetching/error/paused/cancelled` (webapp_bridge.py:736–738 зеркалит).
  Для `completed` смена дорожки — отдельный сценарий
  `_prompt_completed_audio_change` (7327+ → `engine.download_audio_track`,
  downloader.py:2091) — **рекомендация: в волне 4c переносить с этим сценарием
  или явно отключить пункт для completed; не молчать**.
- **Api**: `set_quality(video_id, quality, audio_only=None)` — валидация quality по
  `task.qualities`; `set_audio_lang(video_id, lang)` — lang по кодам `task.audio_tracks`
  или `""` (авто). После записи: `engine.save_state()` (поля в SERIALIZABLE_FIELDS,
  downloader.py:4868–4869) + немедленный `Bridge._push_snapshot(force=True)`.
- Предпоказ данных для меню JS берёт из снапшота (`qualities`, `audio_tracks`,
  `audio_sizes` уже в `_SNAPSHOT_FIELDS`).

### 4.3 Переименование записи

- В Qt заголовок редактируется инлайн в статусах `fetching/pending`
  (main.py:2340–2342, editable_statuses), **но обработчик сохранения отредактированного
  текста в main.py не найден** (`itemChanged`/`cellChanged` — 0 вхождений):
  отредактированное название, вероятно, затирается перерисовкой — латентный дефект
  Qt-версии. Реализатору: проверить фактический путь сохранения (прогон зонда),
  расхождение зафиксировать в отчёте, в веб не копировать дефект.
- **Api.rename_task(video_id, new_title)**: статусы как в Qt (fetching/pending),
  `task.title = new_title.strip()`, непустая проверка, `engine.save_state()`,
  force-снапшот. В JS: инлайн-редактирование названия карточки/строки.

### 4.4 «Проверить файл»

- Qt: `MediaProbeWorker` (main.py:177–260) на QThread; запуск `_start_probe`
  (8551–8585): гейт «одна проверка за раз» через `_probe_token` (8571–8585,
  токен-паспорт файла: результат применяется только если файл не менялся —
  `_on_probe_finished` 8591–8645, stale/invalid отбрасываются); промежуточный
  прогресс `_on_probe_progress` (8650+). ffmpeg-сабпроцесс уже Qt-free
  (subprocess, `app_paths.ffmpeg_executable()`).
- **Порт без Qt**: threading-воркер в мосте (или в downloader как метод движка —
  лучше движок: доступ к task и состоянию), состояние в `task.probe_state/probe_text`
  (уже в `_SNAPSHOT_FIELDS`, webapp_bridge.py:37) → ячейка прогресса JS отрисует
  как в Qt (main.py:2499–2508 — краткая строка + полный текст в tooltip).
- Api: `probe_file(video_id)` → `{ok}` или `{error: "busy"}`; результат — событие
  `probe_finished {video_id, ok, text, repairable, kind}` + force-снапшот;
  `repairable` (kind video/audio/both) вешает ссылку «Исправить» —
  `context_action("probe_repair")` уже реализована (webapp_bridge.py:813–815).
  Сохранить критерий ремонта: признак приходит воркером по длительностям декода,
  не по тексту (правило «worker даёт DATA, UI рисует WORDS»).

---

## 5. Правила (обязательные)

- Схема конфига НЕ меняется: `_schema_version` не трогать (config.py:44, 204),
  миграции не добавлять; старые конфиги грузятся через `_deep_merge`
  (config.py:189–198, 221) — новые значения UI берут из `config.get(key, default)`.
- Валидация только на Python-стороне (спека ключей в мосте); JS не решает,
  что валидно.
- Секреты: `proxy.password`/`username` не возвращаются в `get_settings`/`get_config`;
  принимаются через `set_settings`.
- Не трогать чужие (незакоммиченные) правки; перед правками — mtime-сверка файлов
  (правило скилла).
- Версию повышать один раз на волну 4 (скорее всего `minor` по совокупности).

## 6. План верификации

1. **Бэкапы перед зондами** (правило скилла): `data/config.json` и
   `data/downloads_state.json` → scratch, изоляция `app_paths.CONFIG_PATH` и
   `STATE_PATH` на временный каталог ДО создания Config/engine; проверка
   size+mtime исходников после каждого зонда.
2. **Старый конфиг**: зонд с `CONFIG_PATH` на копию конфига v1/v2/v3 (без новых
   ключей) → `Config()` → `get_settings()` возвращает дефолты deep-merge для всех
   ключей карты 1.1; `set_settings` на нём сохраняется и файл остаётся читаемым.
3. **Паритет настроек (зонд-обход)**: обход `DEFAULT_CONFIG` (config.py:43–186) —
   каждый пользовательский ключ либо входит в спеку `set_settings`, либо явно в
   списке исключений (1.1 «не переносить»); assert: 0 непокрытых.
4. **Валидация**: невалидное значение (retry_count=-1, port=70000, unknown key,
   enum вне списка, custom_dir пуст при mode=custom, прокси custom без адреса)
   → `{ok: False}`, конфиг на диске байт-в-байт равен бэкапу; валидное → ok,
   значения в файле совпадают.
5. **Ручной прогон** «изменил → сохранил → перезапустил → применилось»
   (веб-окно или headless-зонд моста): max_concurrent_downloads →
   `engine.set_max_concurrent` отработал; theme/language → JS-событие пришло.
6. **Обновляющие действия/качество/аудио/rename/probe**: зонд с фейковым
   `_fetch_video_info` (без сети) → refresh_* эмитит `task_info_fetched`, поля
   обновились; set_quality/set_audio_lang — валидация и отклонение чужих значений;
   rename — save_state записал title; probe — на сгенерированном mp4 из
   references/media-probe-and-cleanup.md (если доступно) или на отключённом ffmpeg
   → probe_state="error", повторный вызов во время проверки → busy.
7. **py_compile** каждого затронутого файла + транзитивных импортов
   (`webapp_bridge.py`, `webview_app.py`, новые модули, `downloader.py` если тронут).

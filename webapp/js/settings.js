// Страница настроек: 7 вкладок.
// Валидация — только на Python (Api.set_settings, all-or-nothing);
// секреты прокси не приходят в get_settings и не отправляются пустыми.
var Settings = (function () {
  var SPEED_UNITS = [
    { key: 'б/с', factor: 1 },
    { key: 'КБ/с', factor: 1024 },
    { key: 'МБ/с', factor: 1024 * 1024 },
    { key: 'ГБ/с', factor: 1024 * 1024 * 1024 },
  ];
  var MAX_SPEED_BPS = 1000 * 1024 * 1024;
  var PREFERRED_LANGUAGES = [
    'ru', 'en', 'uk', 'de', 'fr', 'es', 'it', 'pt', 'pl', 'nl',
    'tr', 'ar', 'hi', 'ja', 'ko', 'zh', 'sv', 'cs', 'ro', 'el',
    'th', 'vi', 'id', 'ms',
  ];
  var TOOLTIP_BY_KEY = {
    minimizeToTrayOnMinimize: 'При сворачивании окно скрывается в трей, а не остаётся на панели задач.',
    paste_on_hotkey: 'Ctrl+V и Shift+Insert в главном окне работают как\nкнопка «Вставить ссылку». В полях ввода текста\nвсегда работает обычная вставка.',
    debug_logging: 'Записывать в logs/app.log все действия пользователя, события интерфейса и фоновые операции (метаданные, превью, закачки).\nФайл ограничен 10 МБ (старая копия хранится как app.log.1).\nКогда выключено — пишутся только критические ошибки.',
    theme: '«Как в системе» подстраивается под тему Windows.\nПрименяется сразу при выборе, «Отмена» возвращает прежнюю.',
    language: 'Доступные языки: файлы locales/<код>.json.\nПрименяется сразу при выборе, «Отмена» возвращает прежний.',
    'connection.check_interval_seconds': 'Как часто проверять доступность YouTube для лампочки в статус-баре.\nПроверка идёт в фоне и не влияет на интерфейс.',
    prevent_sleep: 'Пока идут загрузки, компьютер не переходит\nв спящий режим — загрузки не прерываются. Экран\nпри этом может гаснуть.\nКогда загрузок нет (или программа закрыта) — компьютер\nзасыпает по обычным настройкам электропитания.',
    max_concurrent_downloads: 'При уменьшении лишние активные загрузки встанут на паузу\nи продолжатся сами, когда освободятся слоты.',
    max_site_connections: 'Максимальное количество подключений к сайту,\nоткрытых одновременно: загрузки видео, получение\nинформации, превью и аватары каналов в сумме.\nСлишком много параллельных запросов сайт считает\nподозрительной активностью и может заблокировать\nдоступ. Каждая загрузка занимает одно подключение\nна всё время скачивания.\nПрименяется сразу и сохраняется после перезапуска.',
    global_speed_limit_bps: 'Постоянное ограничение скорости всех загрузок.\nПрименяется сразу и сохраняется после перезапуска программы.\n0 — без ограничений.',
    temporary_speed_limit_bps: 'Включает временный лимит сразу — это то же переключение, что кнопка в статус-баре и пункт меню трея.\nДействует, пока включён; после перезапуска программы всегда выключен.\nЗначение ниже сохраняется и при выключенном лимите.',
    retry_count: '0 = отключить автоповтор',
    download_all_thumbnails: 'Все кадры-варианты превью (для галереи) скачиваются сразу\nпри получении данных видео и кешируются на диске.\n\nЕсли галочка снята — скачается только основное превью.\nОстальные варианты можно догрузить в любой момент пунктом\nконтекстного меню «Загрузить все варианты превью».',
    extra_info_autoload: 'Просмотры, лайки, комментарии, дата публикации и описание\nзаполняются сразу при получении данных видео.\n\nЕсли галочка снята — в колонке «Дополнительно» появится кнопка\n«Загрузить доп. инфо», а обновить данные можно в любой момент\nпунктом контекстного меню.',
    live_check_interval_minutes: 'Когда добавлена ссылка на онлайн-трансляцию, программа\nпредупредит и будет периодически проверять, закончился\nли эфир. Как только запись станет доступна — загрузка\nначнётся автоматически.',
    'audio_language.preferred': 'Язык, который вы предпочитаете слышать в видео.',
    'audio_language.auto_dub': 'Если у видео есть аудиодорожка на предпочитаемом языке (в том числе автоперевод с ИИ-озвучкой) — скачивается она.\n\nДорожки на этом языке нет — скачается оригинальная.\nДля конкретного видео дорожку можно выбрать отдельно:\nклик по строке «Аудио» в колонке «Качество / Аудио».',
    'subtitles.vot.auto_fallback': 'Ставить задачу получения субтитров VOT (Яндекс), когда у видео нет субтитров YouTube. Ссылка на видео уходит в сторонний сервис.',
    'subtitles.preferred_language': 'Язык, на котором скачиваются субтитры. Можно ввести код вручную.',
    'proxy.mode': 'Использовать прокси, заданный в настройках Windows\n(Параметры Windows: Сеть, Прокси) или переменных окружения.',
    'proxy.auth': 'Загрузки авторизуются на прокси по логину и паролю.\nВстроенный браузер (отметка просмотром, окно входа) такой\nавторизации не поддерживает — через прокси с логином\nи паролем он работать не будет.',
    'notifications.enabled': 'Главный выключатель всех всплывающих уведомлений — тот же, что и колокольчик в статус-баре. История уведомлений ведётся всегда, независимо от этой галочки.',
    'notifications.on_watched_mark_error': 'Показывать всплывающее уведомление, когда отметку просмотра не удалось выполнить. История уведомлений ведётся всегда.',
    'notifications.on_warning': 'Когда файл на сервере изменился и докачка невозможна —\nзагрузка начинается с нуля.',
    'youtube_auth.auto_mark': 'После успешной загрузки видео отмечается просмотренным автоматически.',
    'youtube_auth.show_browser_window': 'Показывать окно встроенного браузера при отметке видео и проверке сессии.\nВыключено — браузер работает скрытно, окно видно только при входе в аккаунт.',
    'youtube_auth.mark_tail_seconds': 'Сколько последних секунд ролика досматривать перед отметкой.\nМеньше значение — быстрее, но YouTube может не записать просмотр.',
    'youtube_auth.mark_settle_seconds': 'Пауза после окончания видео: даёт YouTube время отправить\nпрогресс просмотра на сервер перед закрытием страницы.'
  };
  var BUTTON_TIPS = {
    'Войти на YouTube': 'Открыть встроенный браузер для входа в аккаунт Google.',
    'Проверить сессию': 'Проверить наличие сохранённых куки YouTube.',
    'Удалить все собранные данные': 'Удалить всё, что собрал встроенный браузер: сессию Google, куки и кэш.\nДля автопометки потребуется войти заново.',
    'Редактор…': 'Открыть визуальный блочный редактор шаблона',
    'Очистить весь кеш': 'Удалить с диска и из памяти все превью видео, аватары каналов\nи временные файлы кеша.\nСкачанные видео и список загрузок не затрагиваются.\nПревью и аватары подгрузятся заново при необходимости.',
    'Удалить временные файлы': 'Удалить из папки загрузок все недокачанные .part/.fpart/.ytdl.\nФайлы задач, которые сейчас загружаются, в очереди или в ошибке — не трогаются.\nСкачанные видео и список загрузок не затрагиваются.'
  };
  // machine-значения -> ключи i18n.
  var SUBS_STORAGE = [
    { v: 'data', label: 'В папке программы (data/subtitles)' },
    { v: 'video', label: 'Рядом с видео' },
    { v: 'custom', label: 'Выбрать папку...' },
  ];
  var values = {};           // последние полученные с Python значения
  var temporaryOn = false;
  var authStatus = { present: false, time: '', count: null };
  var authCheckMessage = '';
  var availableLanguages = {};
  var audioLanguageNames = {};

  function el(id) { return document.getElementById(id); }
  function t(key) { return I18n.t(key); }

  // --- Описание вкладок: [ключ, тип, опции] -----------------------------
  var TABS = [
    { id: 'general', title: 'Общие', rows: [
      { type: 'group', label: 'Окно и ввод' },
      { k: 'minimizeToTrayOnClose', type: 'bool', label: 'Сворачивать в трей при закрытии' },
      { k: 'minimizeToTrayOnMinimize', type: 'bool', label: 'Сворачивать в трей' },
      { k: 'paste_on_hotkey', type: 'bool', label: 'Вставлять ссылки при нажатии CTRL+V в окне программы' },
      { k: 'debug_logging', type: 'bool', label: 'Режим отладки (логи в папке logs)' },
      { type: 'group', label: 'Внешний вид и язык' },
      { k: 'theme', type: 'theme', label: 'Тема оформления:',
        opts: [['dark', 'Тёмная'], ['light', 'Светлая'], ['auto', 'Как в системе']] },
      { k: 'language', type: 'language', label: 'Язык интерфейса:' },
      { type: 'group', label: 'Подключение' },
      { k: 'connection.check_interval_seconds', type: 'int', label: 'Проверка подключения каждые:', min: 3, max: 600, suffix: ' сек' },
      { k: 'prevent_sleep', type: 'bool', label: 'Не давать компьютеру спать во время загрузок' },
      { type: 'group', label: 'Обновления' },
      { k: 'updates.mode', type: 'enum', label: 'Проверять обновления:',
        opts: [['startup', 'При запуске'], ['manual', 'Вручную']] },
      { k: 'updates.use_proxy', type: 'bool', label: 'Использовать настроенный прокси для обновлений' },
      { k: 'updates.auto_install', type: 'bool', label: 'Автоматически скачивать и устанавливать обновления' },
      { type: 'update_check' },
    ] },
    { id: 'downloads', title: 'Загрузки', rows: [
      { k: 'max_concurrent_downloads', type: 'int', label: 'Одновременных загрузок:', min: 1, max: 10 },
      { k: 'max_site_connections', type: 'int', label: 'Подключений к сайту:', min: 1, max: 30 },
      { type: 'group', label: 'Ограничение скорости' },
      { k: 'global_speed_limit_bps', type: 'speed', label: 'Глобальный лимит (0 — без ограничений):' },
      { type: 'hint', label: 'Ограничивает все загрузки, пока не включён временный лимит. Сохраняется между запусками.' },
      { k: 'temporary_speed_limit_bps', type: 'temp_speed', label: 'Временный лимит скорости' },
      { type: 'hint', label: 'Галочка включает лимит сразу после сохранения, как кнопка в статус-баре. Значение сохраняется; после перезапуска лимит всегда выключен.' },
      { type: 'group', label: 'Автодокачка при ошибке' },
      { k: 'retry_count', type: 'int', label: 'Повторов:', min: 0, max: 999 },
      { k: 'retry_delay_seconds', type: 'int', label: 'Пауза между попытками:', min: 1, max: 600, suffix: ' сек' },
      { k: 'download_all_thumbnails', type: 'bool', label: 'Скачивать все варианты превью автоматически' },
      { k: 'extra_info_autoload', type: 'bool', label: 'Загружать доп. информацию автоматически' },
      { k: 'live_check_interval_minutes', type: 'int', label: 'Проверять окончание эфира каждые:', min: 1, max: 60, suffix: ' мин' },
    ] },
    { id: 'video', title: 'Видео', rows: [
      { k: 'max_resolution', type: 'enum', label: 'Минимальное разрешение:',
        opts: ['720p', '1080p', '1440p', '2160p'] },
      { k: 'download_dir', type: 'folder', label: 'Папка загрузки:' },
      { type: 'group', label: 'Язык аудио и автодубляж' },
      { k: 'audio_language.preferred', type: 'enum', label: 'Предпочитаемый язык:', opts: PREFERRED_LANGUAGES },
      { k: 'audio_language.auto_dub', type: 'bool', label: 'Скачивать автодубляж для выбранного языка' },
      { type: 'hint', label: 'Автоперевод YouTube работает не для всех видео. Если дорожки нет, скачается оригинальный звук.' },
      { type: 'group', label: 'Субтитры' },
      { k: 'subtitles.auto_download', type: 'bool', label: 'Автоматически загружать субтитры' },
      { k: 'subtitles.vot.auto_fallback', type: 'bool', label: 'Если субтитров нет — пробовать VOT' },
      { k: 'subtitles.preferred_language', type: 'text', label: 'Предпочитаемый язык:', datalist: PREFERRED_LANGUAGES },
      { k: 'subtitles.storage_mode', type: 'enum', label: 'Хранение субтитров', opts: SUBS_STORAGE },
      { k: 'subtitles.custom_dir', type: 'folder', label: 'Папка субтитров:', disabledUnless: 'subtitles.storage_mode', disabledValue: 'custom' },
    ] },
    { id: 'proxy', title: 'Прокси', rows: [
      { k: 'proxy.mode', type: 'proxy_mode', label: '' },
      { k: 'proxy.type', type: 'enum', label: 'Тип прокси:', opts: ['https', 'http', 'socks5'], customOnly: 'proxy.mode' },
      { k: 'proxy.address', type: 'text', label: 'Адрес:', customOnly: 'proxy.mode' },
      { k: 'proxy.port', type: 'text', label: 'Порт:', customOnly: 'proxy.mode' },
      { k: 'proxy.auth', type: 'bool', label: 'Требуется авторизация', customOnly: 'proxy.mode' },
      { k: 'proxy.username', type: 'text', label: 'Логин:', customOnly: 'proxy.mode' },
      { k: 'proxy.password', type: 'password', label: 'Пароль:', customOnly: 'proxy.mode' },
      { type: 'proxy_test' },
    ] },
    { id: 'files', title: 'Файлы', rows: [
      { k: 'filename_template', type: 'text', label: 'Шаблон имени:' },
      { type: 'template_editor' },
      { k: 'remove_emojis', type: 'bool', label: 'Удалять эмодзи и спецсимволы' },
      { k: 'format', type: 'enum', label: 'Формат видео:', opts: ['mp4', 'mkv', 'webm'] },
      { type: 'columns_button' },
      { type: 'cache_buttons' },
    ] },
    { id: 'notifications', title: 'Уведомления', rows: [
      { k: 'notifications.enabled', type: 'bool', label: 'Включить уведомления (колокольчик в статус-баре)' },
      { k: 'notifications.on_started', type: 'bool', label: 'Уведомлять о начале загрузки' },
      { k: 'notifications.on_link_added', type: 'bool', label: 'Уведомлять об успешном добавлении ссылки' },
      { k: 'notifications.on_watched_marked', type: 'bool', label: 'Уведомлять об успешной отметке просмотра' },
      { k: 'notifications.on_watched_mark_error', type: 'bool', label: 'Уведомлять об ошибке отметки просмотра' },
      { k: 'notifications.on_success', type: 'bool', label: 'Уведомлять об успешном завершении загрузки' },
      { k: 'notifications.on_error', type: 'bool', label: 'Уведомлять при ошибке загрузки' },
      { k: 'notifications.on_warning', type: 'bool', label: 'Уведомлять при перезапуске загрузки заново' },
      { k: 'notifications.on_info', type: 'bool', label: 'Прочие информационные уведомления' },
      { type: 'hint', label: 'Все уведомления сохраняются в журнал: посмотреть историю можно\nчерез кнопку «Уведомления» в главном меню.' },
    ] },
    { id: 'account', title: 'Аккаунт YouTube', rows: [
      { type: 'hint', label: 'Программа отметит видео просмотренным от вашего имени. Для этого войдите в Google во встроенном браузере программы — нажмите «Войти на YouTube». Сессия хранится только внутри программы и устаревает — примерно раз в неделю повторяйте вход.' },
      { type: 'warning', label: 'Экспериментальная функция. Может работать нестабильно или не работать вообще — YouTube часто меняет защиту. Используйте на свой риск: лучше не использовать.' },
      { type: 'account_status' },
      { type: 'account_buttons' },
      { k: 'youtube_auth.auto_mark', type: 'bool', label: 'Автоматически отмечать видео как просмотренное после закачки', gate: 'auth' },
      { k: 'youtube_auth.show_browser_window', type: 'bool', label: 'Всегда отображать окно браузера, когда он используется' },
      { k: 'youtube_auth.mark_tail_seconds', type: 'int', label: 'Время до конца ролика (секунд):', min: 1, max: 300, suffix: ' сек' },
      { k: 'youtube_auth.mark_settle_seconds', type: 'int', label: 'Пауза после завершения (секунд):', min: 1, max: 120, suffix: ' сек' },
      { type: 'hint', label: 'Как это работает: видео открывается в скрытом браузере, перематывается на заданное число секунд до конца и домотается до конца без звука. Время перемотки и паузу после завершения можно поменять здесь же.' },
    ] },
  ];

  function fmtSize(numBytes) {
    var num = Math.max(0, numBytes || 0);
    if (num < 1024) return I18n.t('{} Б', num);
    if (num < 1024 * 1024) {
      return I18n.t('{} КБ', (num / 1024).toFixed(1).replace(/\.?0+$/, ''));
    }
    return I18n.t('{} МБ', (num / 1024 / 1024).toFixed(1).replace(/\.?0+$/, ''));
  }

  function pickUnit(bps) {
    if (bps <= 0) return 1;
    if (bps < 1024) return 0;
    if (bps < 1024 * 1024) return 1;
    if (bps < 1024 * 1024 * 1024) return 2;
    return 3;
  }

  // --- Построение DOM ----------------------------------------------------
  function build() {
    var root = el('settingsTabs');
    root.textContent = '';
    TABS.forEach(function (tab, idx) {
      var page = document.createElement('div');
      page.className = 'settingsPage' + (idx === 0 ? '' : ' hidden');
      page.setAttribute('data-page', tab.id);
      tab.rows.forEach(function (row) { page.appendChild(buildRow(row)); });
      root.appendChild(page);

      var btn = document.createElement('button');
      btn.className = 'settingsTab' + (idx === 0 ? ' active' : '');
      btn.setAttribute('data-tab', tab.id);
      btn.textContent = t(tab.title);
      btn.addEventListener('click', function () { activateTab(tab.id); });
      el('settingsTabBar').appendChild(btn);
    });
  }

  function activateTab(id) {
    document.querySelectorAll('#settingsTabBar .settingsTab').forEach(function (b) {
      b.classList.toggle('active', b.getAttribute('data-tab') === id);
    });
    document.querySelectorAll('#settingsTabs .settingsPage').forEach(function (p) {
      p.classList.toggle('hidden', p.getAttribute('data-page') !== id);
    });
    el('settingsTabs').scrollTop = 0;
  }

  function labeled(labelText, control, suffix) {
    var wrap = document.createElement('div');
    wrap.className = 'settingsRow';
    if (labelText) {
      var lbl = document.createElement('span');
      lbl.className = 'settingsLabel';
      lbl.textContent = t(labelText);
      wrap.appendChild(lbl);
    }
    if (control) wrap.appendChild(control);
    if (suffix) {
      var sfx = document.createElement('span');
      sfx.className = 'settingsSuffix';
      sfx.textContent = t(suffix);
      wrap.appendChild(sfx);
    }
    return wrap;
  }

  function buildRow(row) {
    var node;
    if (row.type === 'group') {
      var g = document.createElement('div');
      g.className = 'settingsGroupTitle';
      g.textContent = t(row.label);
      node = g;
    }
    else if (row.type === 'hint' || row.type === 'warning') {
      node = document.createElement('div');
      node.className = row.type === 'warning' ? 'settingsWarning' : 'settingsHint';
      node.textContent = t(row.label);
      if (row.type === 'warning') node.setAttribute('role', 'alert');
    }
    else if (row.type === 'proxy_mode') node = buildProxyMode();
    else if (row.type === 'proxy_test') node = buildProxyTest();
    else if (row.type === 'update_check') node = buildUpdateCheck();
    else if (row.type === 'cache_buttons') node = buildCacheButtons();
    else if (row.type === 'account_status') {
      var st = document.createElement('div');
      st.className = 'settingsHint';
      st.id = 'settingsAuthStatus';
      st.setAttribute('role', 'status');
      node = st;
    }
    else if (row.type === 'account_buttons') node = buildAccountButtons();
    else if (row.type === 'temp_speed') node = buildTempSpeed(row);
    else if (row.type === 'speed') node = buildSpeed(row);
    else if (row.type === 'template_editor') node = buildTemplateEditor();
    else if (row.type === 'columns_button') node = buildColumnsButton();
    else if (row.type === 'bool') node = buildBool(row);
    else if (row.type === 'int') node = buildInt(row);
    else if (row.type === 'enum') node = buildEnum(row);
    else if (row.type === 'theme') node = buildTheme(row);
    else if (row.type === 'language') node = buildLanguage(row);
    else if (row.type === 'folder') node = buildFolder(row);
    else if (row.type === 'text' || row.type === 'password') node = buildText(row);
    if (!node) node = document.createElement('div');
    var tip = row.tip || (row.k && TOOLTIP_BY_KEY[row.k]);
    if (tip) node.title = t(tip);
    // Честное сообщение: лимит скорости не распространяется на трафик
    // скрытого браузера отметки просмотром (он вне счётчика yt-dlp).
    if (row.k === 'global_speed_limit_bps'
        || row.k === 'temporary_speed_limit_bps') {
      node.title += (node.title ? '\n' : '')
        + t('Трафик браузера отметки просмотром не учитывается и не ограничивается');
    }
    return node;
  }

  function buildBool(row) {
    var input = document.createElement('input');
    input.type = 'checkbox';
    input.className = 'fluentToggle';
    input.setAttribute('data-key', row.k);
    var lbl = document.createElement('label');
    lbl.className = 'settingsCheckRow';
    lbl.appendChild(input);
    var span = document.createElement('span');
    span.textContent = t(row.label);
    lbl.appendChild(span);
    var wrap = document.createElement('div');
    wrap.className = 'settingsRow';
    wrap.appendChild(lbl);
    return wrap;
  }

  function buildSelect(opts, key) {
    var sel = document.createElement('select');
    sel.className = 'fluentSelect';
    sel.setAttribute('data-key', key);
    opts.forEach(function (o) {
      var v = Array.isArray(o) ? o[0] : o;
      var label = Array.isArray(o) ? o[1] : o;
      var opt = document.createElement('option');
      opt.value = v;
      opt.textContent = t(label);
      sel.appendChild(opt);
    });
    return sel;
  }

  function buildEnum(row) {
    var opts = row.opts.map(function (v) {
      if (row.k === 'audio_language.preferred') {
        return [v, audioLanguageNames[v] || v];
      }
      // объекты {v,label} из SUBS_STORAGE и подобных
      if (v && typeof v === 'object' && !Array.isArray(v) && 'v' in v) {
        return [v.v, v.label];
      }
      return Array.isArray(v) ? v : [v, v];
    });
    return labeled(row.label, buildSelect(opts, row.k));
  }

  function buildTheme(row) {
    var sel = buildSelect(row.opts, row.k);
    sel.id = 'settingsThemeSelect';
    sel.addEventListener('change', function () {
      Api.preview_theme(sel.value);
    });
    return labeled(row.label, sel);
  }

  function buildLanguage(row) {
    var sel = document.createElement('select');
    sel.className = 'fluentSelect';
    sel.id = 'settingsLangSelect';
    sel.addEventListener('change', function () {
      Api.get_locales(sel.value).then(function (loc) {
        I18n.load(loc.current, loc.dict);
        retranslate();
      });
      Api.preview_language(sel.value);
    });
    return labeled(row.label, sel);
  }

  function buildInt(row) {
    var input = document.createElement('input');
    input.type = 'number';
    input.className = 'settingsNumber';
    input.min = row.min;
    input.max = row.max;
    input.setAttribute('data-key', row.k);
    return labeled(row.label, input, row.suffix);
  }

  function buildText(row) {
    var input = document.createElement('input');
    input.type = row.type === 'password' ? 'password' : 'text';
    input.className = 'settingsInput';
    input.setAttribute('data-key', row.k);
    input.autocomplete = 'off';
    if (row.type === 'password') {
      // Пустое поле = «пароль не менять» (секреты с Python не приходят)
      input.setAttribute('placeholder', '');
      input.setAttribute('data-secret', '1');
    }
    var wrap = labeled(row.label, input);
    if (row.datalist) {
      var dl = document.createElement('datalist');
      dl.id = 'dl_' + row.k.replace(/\./g, '_');
      row.datalist.forEach(function (c) {
        var o = document.createElement('option');
        o.value = audioLanguageNames[c] ? t(audioLanguageNames[c]) : c;
        o.setAttribute('data-code', c);
        dl.appendChild(o);
      });
      input.setAttribute('list', dl.id);
      wrap.appendChild(dl);
    }
    return wrap;
  }

  function buildFolder(row) {
    var wrap = document.createElement('div');
    wrap.className = 'settingsRow';
    var input = document.createElement('input');
    input.type = 'text';
    input.className = 'settingsInput settingsInputGrow';
    input.setAttribute('data-key', row.k);
    var btn = document.createElement('button');
    btn.className = 'dialogBtn';
    btn.textContent = t('Обзор...');
    btn.addEventListener('click', function () {
      Api.choose_folder(row.k).then(function (res) {
        if (res && res.ok && res.path) input.value = res.path;
      });
    });
    var lbl = document.createElement('span');
    lbl.className = 'settingsLabel';
    lbl.textContent = t(row.label);
    wrap.appendChild(lbl);
    var pair = document.createElement('span');
    pair.className = 'settingsPair';
    pair.appendChild(input);
    pair.appendChild(btn);
    wrap.appendChild(pair);
    return wrap;
  }

  function buildSpeed(row) {
    var pair = document.createElement('span');
    pair.className = 'settingsPair';
    var input = document.createElement('input');
    input.type = 'number';
    input.min = 0;
    input.className = 'settingsNumber';
    input.setAttribute('data-speed', row.k);
    var sel = buildSelect(SPEED_UNITS.map(function (u) { return u.key; }), '');
    sel.setAttribute('data-speed-unit', row.k);
    pair.appendChild(input);
    pair.appendChild(sel);
    return labeled(row.label, pair);
  }

  function buildTempSpeed(row) {
    var wrap = document.createElement('div');
    wrap.className = 'settingsRow';
    var check = document.createElement('input');
    check.type = 'checkbox';
    check.className = 'fluentToggle';
    check.id = 'settingsTempLimitOn';
    var lbl = document.createElement('label');
    lbl.className = 'settingsCheckRow';
    lbl.appendChild(check);
    var span = document.createElement('span');
    span.textContent = t(row.label);
    lbl.appendChild(span);
    wrap.appendChild(lbl);
    check.title = t(TOOLTIP_BY_KEY.temporary_speed_limit_bps);
    // Трафик браузера отметки не входит в лимит — честное сообщение (пакет I).
    check.title += '\n' + t('Трафик браузера отметки просмотром не учитывается и не ограничивается');
    lbl.title = check.title;
    var speed = buildSpeed({ k: 'temporary_speed_limit_bps', label: '' });
    speed.classList.add('settingsNested');
    wrap.appendChild(speed);
    var warn = document.createElement('div');
    warn.className = 'settingsWarning hidden';
    warn.id = 'settingsTempWarning';
    warn.textContent = t('Значение 0 — включать нечего. Задайте скорость больше нуля.');
    wrap.appendChild(warn);
    check.addEventListener('change', updateTempWarning);
    return wrap;
  }

  function buildProxyMode() {
    var wrap = document.createElement('div');
    [['none', 'Без прокси (прямое подключение)'],
     ['system', 'Системный прокси (как настроено в ОС)'],
     ['custom', 'Свои настройки']].forEach(function (pairArr) {
      var radio = document.createElement('input');
      radio.type = 'radio';
      radio.name = 'proxyMode';
      radio.value = pairArr[0];
      if (pairArr[0] === 'system') radio.title = t(TOOLTIP_BY_KEY['proxy.mode']);
      var lbl = document.createElement('label');
      lbl.className = 'settingsCheckRow';
      lbl.appendChild(radio);
      var span = document.createElement('span');
      span.textContent = t(pairArr[1]);
      lbl.appendChild(span);
      var row = document.createElement('div');
      row.className = 'settingsRow';
      row.appendChild(lbl);
      wrap.appendChild(row);
      radio.addEventListener('change', function () { syncProxyCustom(); });
    });
    return wrap;
  }

  // Кнопка «Проверить обновления» (вкладка «Общие»): действие зависит от
  // состояния — проверка, скачивание за одно подтверждение или установка
  // готового обновления; опрос идёт до терминального состояния.
  var updateCheckTimer = null;
  var updateFlowApproval = null;

  function clearUpdateApproval() { updateFlowApproval = null; }

  function stopUpdatePoll() {
    if (updateCheckTimer) { clearInterval(updateCheckTimer); updateCheckTimer = null; }
  }

  function describeUpdateState(st) {
    if (!st) return '';
    if (st.status === 'checking') return t('Проверка обновлений…');
    if (st.status === 'downloading') return t('Скачивание…');
    if (st.status === 'installing') return t('Установка…');
    if (st.status === 'staged' || st.staged) {
      return t('Скачано обновление: {} → {}').replace('{}', 'v' + st.current)
        .replace('{}', 'v' + st.latest);
    }
    if (st.status === 'error') {
      return t('Не удалось проверить обновления: {}').replace('{}', st.error || '');
    }
    if (st.available) {
      return t('Обновление доступно: {} → {}')
        .replace('{}', 'v' + st.current).replace('{}', 'v' + (st.latest || ''));
    }
    return t('У вас последняя версия');
  }

  function pollUpdateState(resultEl, onState) {
    stopUpdatePoll();
    var polls = 0;
    updateCheckTimer = setInterval(function () {
      polls += 1;
      // Автоустановка ждёт занятые загрузки с шагом 5 с — прежние 45 с
      // обрывали опрос раньше, чем появлялся staged. Потолок 30 мин.
      if (polls > 1800) { stopUpdatePoll(); return; }
      Api.updates_state().then(function (st) {
        if (!st) return;
        if (st.status !== 'checking' && st.status !== 'downloading') stopUpdatePoll();
        resultEl.textContent = describeUpdateState(st);
        if (onState) onState(st);
      }).catch(function () {});
    }, 1000);
  }

  function runUpdateCheck(resultEl, onState) {
    resultEl.textContent = t('Проверка обновлений…');
    Api.updates_check().then(function (res) {
      if (!res || !res.ok) {
        stopUpdatePoll();
        resultEl.textContent = t('Не удалось начать проверку обновлений');
      }
    }).catch(function () {
      stopUpdatePoll();
      resultEl.textContent = t('Не удалось начать проверку обновлений');
    });
    pollUpdateState(resultEl, onState);
  }

  function installUpdate() {
    Api.updates_install_once().then(function (r) {
      if (r && r.duplicate) return;
      if (!r || !r.ok) Dialogs.toast(t('Не удалось запустить установщик обновления'));
    }).catch(function () { Dialogs.toast(t('Не удалось запустить установщик обновления')); });
  }

  function buildUpdateCheck() {
    var row = document.createElement('div');
    row.className = 'settingsRow';
    var btn = document.createElement('button');
    btn.className = 'dialogBtn';
    btn.id = 'settingsUpdateCheckBtn';
    btn.classList.add('updateActionBtn');
    btn.innerHTML = '<svg class="icon" aria-hidden="true"><use></use></svg>'
      + '<span class="updateActionLabel"></span>';
    var btnIcon = btn.querySelector('use');
    var btnLabel = btn.querySelector('.updateActionLabel');
    var result = document.createElement('span');
    result.className = 'settingsHint';
    result.id = 'settingsUpdateResult';
    var notes = document.createElement('details');
    notes.className = 'updateNotes';
    notes.hidden = true;
    var summary = document.createElement('summary');
    summary.textContent = t('Что нового');
    var noteText = document.createElement('pre');
    noteText.className = 'dialogLog';
    notes.appendChild(summary);
    notes.appendChild(noteText);
    function applyNotes(st) {
      if (noteText.textContent !== (st && st.release_notes || '')) notes.open = true;
      noteText.textContent = st && st.release_notes || '';
      summary.textContent = t('Что нового') + ' · v' + (st && (st.staged || st.available ? st.latest : st.current) || '');
      notes.hidden = !noteText.textContent;
    }
    function applyButton(st) {
      var staged = st && st.status !== 'installing'
        && (st.status === 'staged' || st.staged);
      var busy = st && ['checking', 'downloading', 'installing'].indexOf(st.status) >= 0;
      var label = busy ? describeUpdateState(st)
        : staged ? t('Установить обновление')
        : st && st.available ? t('Скачать и установить')
        : st && st.status === 'error' ? t('Не удалось проверить обновления')
        : t('Проверить обновления');
      btn.disabled = !!busy;
      btnLabel.textContent = label;
      btnIcon.setAttribute('href', '#icon-' + (staged ? 'rotate-ccw' : 'download'));
      btnIcon.parentNode.classList.toggle('hidden',
        !(staged || (st && st.available && !busy)));
    }
    function applyState(st) {
      applyNotes(st);
      applyButton(st);
      // Одно подтверждение на цикл: staged после одобренного скачивания
      // ставится без второго вопроса.
      if (st && st.status === 'error') clearUpdateApproval();
      if (updateFlowApproval && st && st.status !== 'installing'
          && (st.status === 'staged' || st.staged)) {
        if (String(st.latest || '') === updateFlowApproval.version) {
          clearUpdateApproval();
          installUpdate();
        } else clearUpdateApproval();
      } else if (updateFlowApproval && st && st.status !== 'downloading'
                 && st.status !== 'checking') {
        clearUpdateApproval();
      }
    }
    btn.addEventListener('click', function () {
      Api.updates_state().then(function (st) {
        if (st && ['checking', 'downloading', 'installing'].includes(st.status)) {
          result.textContent = describeUpdateState(st);
          pollUpdateState(result, applyState);
          return;
        }
        if (st && (st.status === 'staged' || st.staged)) {
          if (updateFlowApproval && updateFlowApproval.version === String(st.latest || '')) {
            clearUpdateApproval(); installUpdate(); return;
          }
          Dialogs.confirm(
            t('Обновление до {} скачано. Перезапустить приложение сейчас?')
              .replace('{}', st.latest || st.current || ''),
            t('Приложение закроется, обновится и запустится заново.'))
            .then(function (ok) { if (ok) installUpdate(); });
          return;
        }
        if (st && st.available && st.status !== 'staged' && !st.staged) {
          Dialogs.confirm(
            t('Доступна новая версия {}. Установить сейчас?').replace('{}', st.latest || ''),
            t('Приложение закроется, обновится и запустится заново.'))
            .then(function (ok) {
              if (!ok) return;
              updateFlowApproval = { version: String(st.latest || '') };
              result.textContent = t('Скачивание…');
              Api.updates_apply().then(function (r) {
                if (!r || !r.ok) {
                  clearUpdateApproval();
                  result.textContent = t('Не удалось начать загрузку обновления');
                  return;
                }
                pollUpdateState(result, applyState);
              }).catch(function () {
                clearUpdateApproval();
                result.textContent = t('Не удалось начать загрузку обновления');
              });
            });
          return;
        }
        runUpdateCheck(result, applyState);
      }).catch(function () { runUpdateCheck(result, applyState); });
    });
    row.appendChild(btn);
    row.appendChild(result);
    row.appendChild(notes);
    // Актуальный статус при открытии страницы.
    Api.updates_state().then(function (st) {
      if (st) result.textContent = describeUpdateState(st);
      applyState(st);
      if (st && ['checking', 'downloading'].includes(st.status)) pollUpdateState(result, applyState);
    }).catch(function () {});
    return row;
  }

  function buildProxyTest() {
    var row = document.createElement('div');
    row.className = 'settingsRow';
    var btn = document.createElement('button');
    btn.className = 'dialogBtn';
    btn.id = 'settingsProxyTestBtn';
    btn.textContent = t('Тестировать подключение');
    btn.addEventListener('click', runProxyTest);
    row.appendChild(btn);
    var result = document.createElement('span');
    result.className = 'settingsHint';
    result.id = 'settingsProxyResult';
    row.appendChild(result);
    return row;
  }

  function buildCacheButtons() {
    var wrap = document.createElement('div');
    var b1 = document.createElement('button');
    b1.className = 'dialogBtn';
    b1.id = 'settingsClearCacheBtn';
    b1.textContent = t('Очистить весь кеш');
    b1.title = t(BUTTON_TIPS['Очистить весь кеш']);
    b1.addEventListener('click', clearCaches);
    var b2 = document.createElement('button');
    b2.className = 'dialogBtn';
    b2.id = 'settingsCleanupBtn';
    b2.textContent = t('Удалить временные файлы');
    b2.title = t(BUTTON_TIPS['Удалить временные файлы']);
    b2.addEventListener('click', cleanupPartials);
    var row = document.createElement('div');
    row.className = 'settingsRow settingsButtonsRow';
    row.appendChild(b1);
    row.appendChild(b2);
    wrap.appendChild(row);
    return wrap;
  }

  function buildAccountButtons() {
    var row = document.createElement('div');
    row.className = 'settingsRow settingsButtonsRow';
    var btns = [];
    ['Войти на YouTube', 'Проверить сессию', 'Удалить все собранные данные']
      .forEach(function (label) {
        var b = document.createElement('button');
        b.className = 'dialogBtn';
        b.textContent = t(label);
        b.title = t(BUTTON_TIPS[label] || '');
        if (label === 'Проверить сессию') b.id = 'settingsCheckSessionBtn';
        row.appendChild(b);
        btns.push({ el: b, label: label });
      });
    // Привязка действий
    btns.forEach(function (item) {
      item.el.addEventListener('click', function () {
        if (item.label === 'Войти на YouTube') {
          item.el.disabled = true;
          Api.youtube_login_open().then(function (res) {
            if (!res || !res.ok) {
              Dialogs.toast(t('Не удалось открыть окно входа в YouTube.'));
              return;
            }
          }).finally(function () {
            item.el.disabled = false;
          });
        } else if (item.label === 'Проверить сессию') {
          checkSession();
        } else if (item.label === 'Удалить все собранные данные') {
          if (!window.confirm(t('Удалить сохранённую сессию YouTube?'))) return;
          Api.youtube_delete_session().then(function (res) {
            if (!res || !res.ok) {
              Dialogs.toast(t('Не удалось удалить сессию YouTube.'));
              return;
            }
            Dialogs.toast(t('Сессия удалена'));
            applyYoutubeStatus({ cookies_present: false });
          });
        }
      });
    });
    return row;
  }

  function buildTemplateEditor() {
    var wrap = document.createElement('div');
    wrap.className = 'settingsRow';
    var btn = document.createElement('button');
    btn.className = 'dialogBtn';
    btn.textContent = t('Редактор…');
    btn.title = t(BUTTON_TIPS['Редактор…']);
    btn.addEventListener('click', function () { TemplateEditor.open(); });
    wrap.appendChild(btn);
    return wrap;
  }

  function buildColumnsButton() {
    var wrap = document.createElement('div');
    wrap.className = 'settingsRow';
    var btn = document.createElement('button');
    btn.className = 'dialogBtn';
    btn.textContent = t('Настроить столбцы');
    btn.addEventListener('click', function () { ColumnsDialog.open(); });
    wrap.appendChild(btn);
    return wrap;
  }

  // --- Заполнение и сбор значений -----------------------------------------
  function fill(data) {
    values = data.values || {};
    temporaryOn = !!values.temporary_limit_on;
    authStatus = data.auth_status || { present: false };
    audioLanguageNames = data.audio_language_names || audioLanguageNames;
    // theme/language списки
    var langSel = el('settingsLangSelect');
    langSel.textContent = '';
    var langs = data.languages || {};
    if (Object.keys(langs).length) availableLanguages = langs;
    if (!Object.keys(availableLanguages).length) {
      availableLanguages = { ru: 'Русский', en: 'English' };
    }
    langs = availableLanguages;
    Object.keys(langs).sort().forEach(function (code) {
      var opt = document.createElement('option');
      opt.value = code;
      opt.textContent = langs[code];
      langSel.appendChild(opt);
    });
    langSel.value = values.language || 'ru';
    var preferredAudio = document.querySelector('[data-key="audio_language.preferred"]');
    if (preferredAudio) {
      Array.prototype.forEach.call(preferredAudio.options, function (opt) {
        opt.textContent = t(audioLanguageNames[opt.value] || opt.value);
      });
    }
    var subtitleList = el('dl_subtitles_preferred_language');
    if (subtitleList) {
      Array.prototype.forEach.call(subtitleList.options, function (opt) {
        var code = opt.getAttribute('data-code');
        opt.value = audioLanguageNames[code] ? t(audioLanguageNames[code]) : code;
      });
    }
    el('settingsThemeSelect').value = values.theme || 'auto';
    document.querySelectorAll('#settingsTabs [data-key]').forEach(function (n) {
      var k = n.getAttribute('data-key');
      if (!(k in values)) return;
      if (n.type === 'checkbox') n.checked = !!values[k];
      else n.value = values[k] === null || values[k] === undefined ? '' : values[k];
    });
    var subtitleLanguage = el('settingsTabs').querySelector(
      '[data-key="subtitles.preferred_language"]');
    if (subtitleLanguage) subtitleLanguage.value = audioLanguageNames[values['subtitles.preferred_language']]
      ? t(audioLanguageNames[values['subtitles.preferred_language']])
      : (values['subtitles.preferred_language'] || 'ru');
    // Секреты: поля всегда пустые (Python не отдаёт)
    document.querySelectorAll('#settingsTabs [data-secret]').forEach(function (n) {
      n.value = '';
    });
    // Скорость: байт/с -> число + единицы
    ['global_speed_limit_bps', 'temporary_speed_limit_bps'].forEach(function (k) {
      var bps = Number(values[k] || 0);
      var idx = pickUnit(bps);
      var input = document.querySelector('[data-speed="' + k + '"]');
      var unit = document.querySelector('[data-speed-unit="' + k + '"]');
      if (!input || !unit) return;
      var factor = SPEED_UNITS[idx].factor;
      var v = bps > 0 ? bps / factor : 0;
      input.value = (v === Math.floor(v)) ? String(Math.floor(v)) : v.toFixed(3);
      unit.value = SPEED_UNITS[idx].key;
    });
    var modeRadio = document.querySelector(
      '#settingsTabs input[name="proxyMode"][value="' + (values['proxy.mode'] || 'none') + '"]');
    if (modeRadio) modeRadio.checked = true;
    el('settingsTempLimitOn').checked = temporaryOn;
    updateTempWarning();
    updateAuthStatus();
    syncProxyCustom();
    syncSubsStorage();
  }

  function syncProxyCustom() {
    var mode = proxyModeValue();
    var custom = mode === 'custom';
    document.querySelectorAll('#settingsTabs [data-key^="proxy."]').forEach(function (n) {
      var row = n.closest('.settingsRow');
      if (row) row.classList.toggle('settingsDisabled', !custom);
      n.disabled = !custom;
    });
  }

  function syncSubsStorage() {
    var sel = document.querySelector('[data-key="subtitles.storage_mode"]');
    var dir = document.querySelector('[data-key="subtitles.custom_dir"]');
    if (!sel || !dir) return;
    var custom = sel.value === 'custom';
    var row = dir.closest('.settingsRow');
    if (row) row.classList.toggle('settingsDisabled', !custom);
    dir.disabled = !custom;
  }

  function proxyModeValue() {
    var r = document.querySelector('#settingsTabs input[name="proxyMode"]:checked');
    return r ? r.value : 'none';
  }

  function updateTempWarning() {
    var bps = speedBps('temporary_speed_limit_bps');
    var bad = el('settingsTempLimitOn').checked && bps <= 0;
    el('settingsTempWarning').classList.toggle('hidden', !bad);
  }

  function speedBps(key) {
    var input = document.querySelector('[data-speed="' + key + '"]');
    var unit = document.querySelector('[data-speed-unit="' + key + '"]');
    if (!input || !unit) return 0;
    var v = parseFloat(input.value);
    if (!v || v <= 0) return 0;
    var u = SPEED_UNITS.filter(function (x) { return x.key === unit.value; })[0] || SPEED_UNITS[1];
    return Math.min(Math.round(v * u.factor), MAX_SPEED_BPS);
  }

  function applyYoutubeStatus(res, message) {
    var meta = res.meta || {};
    authStatus = { present: res.cookies_present, time: meta.time, count: meta.count };
    authCheckMessage = message || '';
    updateAuthStatus();
  }

  async function checkSession() {
    var pending = 'Проверка сессии…';
    authCheckMessage = pending;
    updateAuthStatus();
    try {
      var res = await Api.youtube_check_session();
      if (authCheckMessage !== pending) return;
      if (!res || !res.ok) throw new Error('YouTube cookie status unavailable');
      applyYoutubeStatus(res, 'Проверка завершена.');
    } catch (err) {
      if (authCheckMessage !== pending) return;
      authCheckMessage = 'Не удалось проверить куки YouTube.';
      updateAuthStatus();
    }
  }

  function updateAuthStatus() {
    var node = el('settingsAuthStatus');
    if (!node) return;
    var status = t('Сессия не сохранена');
    if (authStatus.present) {
      status = I18n.t('Сессия сохранена: {} (кук: {})', authStatus.time || '?',
                      authStatus.count == null ? '?' : authStatus.count);
    }
    node.textContent = authCheckMessage ? t(authCheckMessage) + ' ' + status : status;
    var gate = document.querySelector('[data-key="youtube_auth.auto_mark"]');
    if (gate) {
      gate.disabled = !authStatus.present;
      gate.title = t(authStatus.present ? TOOLTIP_BY_KEY['youtube_auth.auto_mark']
        : 'Сначала войдите на YouTube во встроенном браузере');
    }
    var checkButton = el('settingsCheckSessionBtn');
    if (checkButton) {
      checkButton.disabled = !authStatus.present || authCheckMessage === 'Проверка сессии…';
    }
  }

  // Сбор: только ключи спеки; секреты — только если пользователь ввёл.
  function collect() {
    var out = {};
    Object.keys(_SPEC_KEYS).forEach(function (k) { out[k] = values[k]; });
    document.querySelectorAll('#settingsTabs [data-key]').forEach(function (n) {
      var k = n.getAttribute('data-key');
      if (!k) return; // селект единиц скорости: data-key="" — не настройка
      if (n.type === 'checkbox') { out[k] = !!n.checked; return; }
      if (n.getAttribute('data-secret') && n.value === '') return; // не менять
      out[k] = n.value;
    });
    var subtitleValue = String(out['subtitles.preferred_language'] || '').trim();
    Object.keys(audioLanguageNames).some(function (code) {
      if (t(audioLanguageNames[code]) === subtitleValue) {
        out['subtitles.preferred_language'] = code;
        return true;
      }
      return false;
    });
    ['global_speed_limit_bps', 'temporary_speed_limit_bps'].forEach(function (k) {
      out[k] = speedBps(k);
    });
    out['proxy.mode'] = proxyModeValue();
    out['temporary_limit_on'] = !!el('settingsTempLimitOn').checked;
    // Язык субтитров: пустое -> ру (зеркало _save_and_close)
    if (!String(out['subtitles.preferred_language'] || '').trim()) {
      out['subtitles.preferred_language'] = 'ru';
    }
    return out;
  }

  // --- Действия ------------------------------------------------------------
  function runProxyTest() {
    var btn = el('settingsProxyTestBtn');
    var result = el('settingsProxyResult');
    var mode = proxyModeValue();
    if (mode === 'none') {
      result.textContent = t('Прокси отключён — проверять нечего: подключение идёт напрямую.');
      return;
    }
    btn.disabled = true;
    result.textContent = '';
    var args = {
      mode: mode,
      ptype: document.querySelector('[data-key="proxy.type"]').value,
      address: document.querySelector('[data-key="proxy.address"]').value,
      port: document.querySelector('[data-key="proxy.port"]').value,
      auth: !!document.querySelector('[data-key="proxy.auth"]').checked,
      username: document.querySelector('[data-key="proxy.username"]').value,
      password: document.querySelector('[data-key="proxy.password"]').value,
    };
    Api.test_proxy(args.mode, args.ptype, args.address, args.port,
                   args.auth, args.username, args.password)
      .then(function (res) {
        btn.disabled = false;
        if (res && res.code === 'invalid') {
          result.textContent = t('Не задан действующий адрес прокси.');
        } else if (res && res.ok) {
          result.textContent = t('Прокси доступен.');
        } else {
          result.textContent = t('Не удалось подключиться через прокси.');
        }
      }, function () { btn.disabled = false; });
  }

  function clearCaches() {
    Api.get_cache_stats().then(function (stats) {
      var bytes = (stats && stats.bytes) || 0;
      if (bytes <= 0) {
        Dialogs.toast(t('Кеш пуст, нечего удалять.'));
        return;
      }
      var msg = t('Будет освобождено {} — превью видео, аватары каналов и временные файлы кеша.\n\nСкачанные видео и список загрузок не затрагиваются.\nОчистить кеш?', fmtSize(bytes));
      if (!window.confirm(msg)) return;
      Api.clear_all_caches().then(function (res) {
        if (res && res.ok) {
          Dialogs.toast(t('Кеш очищен: удалено {} файлов, освобождено {}.',
                          res.removed, fmtSize(res.bytes)));
        }
      });
    });
  }

  function cleanupPartials() {
    var msg = t('Удалить все недокачанные файлы (.part, .fpart, .ytdl) в папке загрузок?\nЗадачи, которые сейчас загружаются, в очереди или в ошибке, не затрагиваются.\nСкачанные видео останутся.');
    if (!window.confirm(msg)) return;
    Api.cleanup_temp_files().then(function (res) {
      if (!res || !res.ok) return;
      if (!res.removed) {
        Dialogs.toast(t('Временных файлов для удаления нет.')
                      + (res.skipped ? ' ' + t('Защищено активных: {}.', res.skipped) : ''));
        return;
      }
      Dialogs.toast(t('Удалено файлов: {}. Освобождено: {}.\nЗащищено активных: {}.',
                      res.removed, fmtSize(res.freed), res.skipped));
    });
  }

  function save() {
    var payload = collect();
    Api.set_settings(payload).then(function (res) {
      var hint = el('settingsErrors');
      if (res && res.ok) {
        hint.classList.add('hidden');
        // Тост не нужен: окно закрывается, главное окно получает
        // config_changed и перерисовывается само
        close();
        return;
      }
      var lines = [];
      var errors = (res && res.errors) || {};
      Object.keys(errors).forEach(function (k) { lines.push(errors[k]); });
      hint.textContent = lines.join('\n');
      hint.classList.remove('hidden');
    });
  }

  function open() {
    var dlg = el('settingsDialog');
    if (dlg) dlg.classList.remove('hidden');
    el('settingsErrors').classList.add('hidden');
    Api.get_settings().then(function (data) {
      if (!data) return;
      fill(data);
      if (!dlg) {
        var frame = document.querySelector('.settingsWindow');
        var tabs = el('settingsTabs');
        var height = frame.offsetHeight + tabs.scrollHeight - tabs.clientHeight;
        Api.fit_settings_window(height, window.innerHeight, screen.availHeight,
                                screen.availTop || 0);
      }
    });
  }

  function close() {
    stopUpdatePoll();
    clearUpdateApproval();
    var dlg = el('settingsDialog');
    if (dlg) { dlg.classList.add('hidden'); return; }
    // Отдельное окно настроек: закрытие через мост
    Api.close_settings_window();
  }

  function retranslate() {
    // Полная перестройка страниц под новый словарь + перезаполнение
    stopUpdatePoll(); // старый опрос ссылается на пересобранные элементы
    clearUpdateApproval();
    var bar = el('settingsTabBar');
    bar.textContent = '';
    build();
    document.querySelectorAll('#settingsTabBar .settingsTab').forEach(function (b) {
      b.textContent = t(TABS.filter(function (tb) {
        return tb.id === b.getAttribute('data-tab');
      })[0].title);
    });
    fill({ values: values, auth_status: authStatus,
           languages: availableLanguages, audio_language_names: audioLanguageNames });
  }

  // Спека ключей для collect: PAGE_KEYS (плоский список из TABS)
  var _SPEC_KEYS = TABS.reduce(function (acc, tab) {
    tab.rows.forEach(function (r) { if (r.k) acc[r.k] = true; });
    return acc;
  }, {});

  function init() {
    build();
    // Кнопка #btnSettings живёт в главном окне и зовёт Api.open_settings_window
    // (index.html); здесь — только кнопки самого окна, если они есть.
    var cancelBtn = el('settingsCancelBtn');
    if (cancelBtn) cancelBtn.addEventListener('click', close);
    var saveBtn = el('settingsSaveBtn');
    if (saveBtn) saveBtn.addEventListener('click', save);
    App.onYoutubeSessionSaved = function (res) {
      if (!res || !res.ok) return;
      applyYoutubeStatus(res);
    };
    // Хук Python-стороны: смена темы/языка (preview + после сохранения);
    // работает и в отдельном окне настроек (без Toolbar и #settingsDialog)
    App.onConfigChanged = function (cfg) {
      // Флаг хоткея живёт в кэше Toolbar главного окна; в окне настроек
      // Toolbar не загружен — отсюда typeof-гард.
      if (cfg && 'paste_on_hotkey' in cfg
          && typeof Toolbar !== 'undefined' && Toolbar.setPasteHotkey) {
        Toolbar.setPasteHotkey(cfg.paste_on_hotkey);
      }
      var autoT = document.getElementById('autoToggle');
      if (autoT && 'auto_download' in cfg) autoT.checked = !!cfg.auto_download;
      var audioT = document.getElementById('audioToggle');
      if (audioT && 'audio_only_mode' in cfg) audioT.checked = !!cfg.audio_only_mode;
      if (cfg && cfg.theme) {
        document.documentElement.setAttribute('data-theme', cfg.theme);
        var sts = el('settingsThemeSelect');
        var dlg = document.getElementById('settingsDialog');
        if (sts && dlg && !dlg.classList.contains('hidden')) {
          sts.value = values.theme || 'auto';
        }
      }
      if (cfg && cfg.language) {
        Api.get_locales(cfg.language).then(function (loc) {
          I18n.load(loc.current, loc.dict);
          if (typeof Toolbar !== 'undefined' && Toolbar.applyI18n) {
            Toolbar.applyI18n();
          }
          if (window.__applyStaticI18n) window.__applyStaticI18n();
          var dlg = document.getElementById('settingsDialog');
          if (!dlg || !dlg.classList.contains('hidden')) {
            retranslate();
          }
        });
      }
    };
    // Перезаполнение storage-зависимости при смене режима
    var tabs = el('settingsTabs');
    if (tabs) tabs.addEventListener('change', function (e) {
      if (e.target.getAttribute && e.target.getAttribute('data-key') === 'subtitles.storage_mode') {
        syncSubsStorage();
      }
      if (e.target.getAttribute && e.target.getAttribute('data-speed')) {
        updateTempWarning();
      }
    });
  }

  return { init: init, open: open, close: close, retranslate: retranslate,
           collect: collect };
})();

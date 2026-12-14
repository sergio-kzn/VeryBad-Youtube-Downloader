// Статус-бар: кнопка общей паузы,
// скорость, индикатор лимита, статус прокси, индикатор браузера,
// лампочка подключения, счётчик «Скачано: N видео · ЧЧ:ММ ч».
// Данные — из meta снапшота (webapp_bridge._status_meta).
var StatusBar = (function () {
  var root = null;
  var pauseBanner = null;
  var pauseBtn = null, speedLabel = null, limitLabel = null, snailBtn = null;
  var proxyLabel = null, browserIcon = null, connDot = null, statsLabel = null;
  var versionBtn = null;
  var lastMeta = null, menuEl = null;
  var updateFlowApproval = null;

  function build() {
    root = document.getElementById('statusBar');
    if (!root) return;
    pauseBanner = document.getElementById('pauseBanner');
    pauseBtn = document.createElement('button');
    pauseBtn.id = 'pauseAllBtn';
    pauseBtn.className = 'statusBtn';
    pauseBtn.type = 'button';
    pauseBtn.innerHTML =
      '<svg class="icon"><use href="#icon-pause"></use></svg>';
    pauseBtn.addEventListener('click', function () {
      var paused = !root.classList.contains('globalPaused');
      Api.set_global_pause(paused).then(function (res) {
        if (res && res.ok) applyPause(!!res.paused, res.pause_message);
      });
    });
    root.appendChild(pauseBtn);

    connDot = document.createElement('button');
    connDot.id = 'connIndicator';
    connDot.className = 'connDot';
    connDot.type = 'button';
    connDot.title = I18n.t('Статус подключения · ЛКМ — проверить сейчас');
    connDot.addEventListener('click', function () {
      connDot.classList.add('checking');
      Api.check_connectivity();
    });
    root.appendChild(connDot);

    speedLabel = document.createElement('span');
    speedLabel.id = 'speedLabel';
    speedLabel.className = 'statusText';
    root.appendChild(speedLabel);

    snailBtn = document.createElement('button');
    snailBtn.id = 'speedLimitBtn';
    snailBtn.className = 'statusBtn speedLimitBtn';
    snailBtn.type = 'button';
    snailBtn.innerHTML = '<svg class="icon"><use href="#icon-snail"></use></svg>';
    snailBtn.addEventListener('click', function () {
      var limit = (lastMeta && lastMeta.speed_limit) || {};
      if (!limit.active && !(limit.temporary_bps > 0)) {
        Dialogs.showSpeedLimit(limit, true);
        return;
      }
      var active = !!(lastMeta && lastMeta.speed_limit
        && lastMeta.speed_limit.active);
      Api.set_temporary_speed_limit(!active).then(function (res) {
        if (res && res.ok) {
          snailBtn.classList.toggle('active', !!res.active);
          snailBtn.setAttribute('aria-pressed', res.active ? 'true' : 'false');
        }
      });
    });
    snailBtn.addEventListener('contextmenu', function (e) {
      e.preventDefault();
      openSpeedLimitMenu(e.clientX, e.clientY);
    });
    root.appendChild(snailBtn);

    limitLabel = document.createElement('span');
    limitLabel.id = 'speedLimitLabel';
    limitLabel.className = 'statusText';
    limitLabel.tabIndex = 0;
    limitLabel.title = I18n.t('Настроить временное ограничение скорости');
    limitLabel.addEventListener('click', function () {
      Dialogs.showSpeedLimit(lastMeta && lastMeta.speed_limit);
    });
    root.appendChild(limitLabel);

    proxyLabel = document.createElement('span');
    proxyLabel.id = 'proxyLabel';
    proxyLabel.className = 'statusText';
    proxyLabel.title = I18n.t('Текущий прокси · ПКМ — быстрое переключение режима');
    proxyLabel.addEventListener('contextmenu', function (e) {
      e.preventDefault();
      openProxyMenu(e.clientX, e.clientY);
    });
    root.appendChild(proxyLabel);

    browserIcon = document.createElement('span');
    browserIcon.id = 'browserIndicator';
    browserIcon.className = 'statusBrowser hidden';
    browserIcon.innerHTML =
      '<svg class="icon"><use href="#icon-globe"></use></svg>';
    browserIcon.title = I18n.t('ПКМ — действия');
    browserIcon.addEventListener('contextmenu', function (e) {
      e.preventDefault();
      openBrowserMenu(e.clientX, e.clientY);
    });
    root.appendChild(browserIcon);

    statsLabel = document.createElement('span');
    statsLabel.id = 'statsLabel';
    statsLabel.className = 'statusText';
    root.appendChild(statsLabel);

    versionBtn = document.createElement('button');
    versionBtn.id = 'versionBtn';
    versionBtn.className = 'statusBtn versionBtn';
    versionBtn.type = 'button';
    // Иконку/подпись ставит update(meta) из meta.update; в хроме SVG-ссылка
    // не существует до первого use — держим заглушку.
    versionBtn.innerHTML =
      '<span class="versionText"></span><svg class="icon hidden"></svg>';
    versionBtn.addEventListener('click', onVersionClick);
    root.appendChild(versionBtn);

    function syncSelectionOffset() {
      document.documentElement.style.setProperty('--statusbar-height',
        Math.ceil(root.getBoundingClientRect().height) + 'px');
    }
    syncSelectionOffset();
    window.addEventListener('resize', syncSelectionOffset);
    if (window.ResizeObserver) new ResizeObserver(syncSelectionOffset).observe(root);

    document.addEventListener('click', closeMenu);
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') closeMenu();
    });
  }

  function applyPause(paused, message) {
    if (!root) return;
    var text = paused ? (message || I18n.t('Все загрузки на паузе')) : '';
    if (pauseBanner.textContent !== text) pauseBanner.textContent = text;
    document.body.classList.toggle('downloadsPaused', paused);
    root.classList.toggle('globalPaused', paused);
    pauseBtn.classList.toggle('active', paused);
    pauseBtn.setAttribute('aria-pressed', String(paused));
    pauseBtn.innerHTML = '<svg class="icon"><use href="#icon-'
      + (paused ? 'play' : 'pause') + '"></use></svg>';
    pauseBtn.title = I18n.t(paused
      ? 'Общая пауза включена: все загрузки и очередь стоят.\nОтжать кнопку, чтобы продолжить всё.'
      : 'Общая пауза: приостановить все загрузки и очередь.\nПовторное нажатие продолжает всё. Пока нажата — любые\nзапуски (в т.ч. новые ссылки) ждут снятия паузы.');
  }

  // ЧЧ:ММ из суммарных секунд (порт счётчика stats_label)
  function fmtHours(totalSeconds) {
    var sec = Math.max(0, Math.floor(totalSeconds || 0));
    var h = Math.floor(sec / 3600);
    var m = Math.floor((sec % 3600) / 60);
    if (h >= 24) {
      var d = Math.floor(h / 24);
      h = h % 24;
      return d + I18n.t('д') + ' ' + String(h).padStart(2, '0')
        + ':' + String(m).padStart(2, '0');
    }
    return h + ':' + String(m).padStart(2, '0');
  }

  function closeMenu() {
    if (menuEl) { menuEl.remove(); menuEl = null; }
  }

  function showMenu(items, x, y) {
    closeMenu();
    menuEl = document.createElement('div');
    menuEl.className = 'ctxMenu';
    items.forEach(function (item) {
      if (item.separator) {
        var sep = document.createElement('div');
        sep.className = 'ctxSep';
        menuEl.appendChild(sep);
        return;
      }
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'ctxItem' + (item.disabled ? ' disabled' : '')
        + (item.checked ? ' selected' : '');
      button.textContent = item.label;
      button.setAttribute('aria-checked', item.checked ? 'true' : 'false');
      button.disabled = !!item.disabled;
      if (!item.disabled) {
        button.addEventListener('click', function (e) {
          e.stopPropagation();
          closeMenu();
          if (item.action) item.action();
        });
      }
      menuEl.appendChild(button);
    });
    document.body.appendChild(menuEl);
    var rect = menuEl.getBoundingClientRect();
    menuEl.style.left = Math.max(0, Math.min(x,
      window.innerWidth - rect.width - 4)) + 'px';
    menuEl.style.top = Math.max(0, Math.min(y,
      window.innerHeight - rect.height - 4)) + 'px';
  }

  function openProxyMenu(x, y) {
    var proxy = (lastMeta && lastMeta.proxy) || {};
    var modes = [
      ['none', 'Нет прокси'],
      ['system', 'Системный'],
      ['custom', 'Ручной']
    ];
    showMenu(modes.map(function (entry) {
      return { label: I18n.t(entry[1]), checked: proxy.mode === entry[0],
        action: function () { Api.set_proxy_mode(entry[0]); } };
    }), x, y);
  }

  function openSpeedLimitMenu(x, y) {
    var active = !!(lastMeta && lastMeta.speed_limit
      && lastMeta.speed_limit.active);
    showMenu([
      {label: I18n.t(active ? 'Выключить временный лимит' : 'Включить временный лимит'),
        checked: active, action: function () { Api.set_temporary_speed_limit(!active); }},
      {label: I18n.t('Настроить временный лимит…'),
        action: function () { Dialogs.showSpeedLimit(lastMeta && lastMeta.speed_limit); }},
      {separator: true},
      // Честное сообщение: лимит применяется только к yt-dlp (progress
      // hooks); трафик скрытого браузера отметки вне счётчика и лимита.
      {label: I18n.t('Трафик браузера отметки просмотром не учитывается и не ограничивается'),
        disabled: true}
    ], x, y);
  }

  function openBrowserMenu(x, y) {
    Api.get_browser_status().then(function (state) {
      if (!state || !state.active) return;
      var items = [];
      if (state.kind !== 'login') {
        items.push({label: I18n.t(state.visible
          ? 'Скрыть браузер' : 'Показать браузер'),
          action: function () {
            Api.browser_action(state.visible ? 'hide' : 'show');
          }});
      }
      items.push({label: I18n.t('Закрыть и отменить задачу'),
        action: function () { Api.browser_action('close'); }});
      items.push({label: I18n.t('Скопировать URL'),
        disabled: !state.url || state.url.indexOf('about:') === 0,
        action: function () { Api.browser_action('copy_url'); }});
      showMenu(items, x, y);
    });
  }

  function updateConnection(connection) {
    connection = connection || {};
    var state = connection.state || 'checking';
    var offline = state === 'no_internet' || state === 'youtube_unreachable';
    connDot.classList.toggle('offline', offline);
    connDot.classList.toggle('checking', !!connection.checking
      || state === 'checking');
    var label = state === 'online' ? I18n.t('Статус подключения')
      : state === 'no_internet' ? I18n.t('Нет подключения к интернету')
      : state === 'youtube_unreachable' ? I18n.t('YouTube недоступен')
      : I18n.t('Проверка подключения…');
    if (connection.tooltip) label = connection.tooltip;
    else if (connection.detail) label += '\n' + connection.detail;
    if (connDot.title !== label) connDot.title = label;
  }

  function statsTooltip(stats) {
    var lines = [I18n.t('Статистика загрузок'), '',
      I18n.t('Всего скачано: {} видео').replace('{}',
        stats.total_downloaded || stats.completed_tasks || 0),
      I18n.t('Общая длительность: {}').replace('{}',
        fmtHours(stats.total_seconds) + I18n.t(' ч'))];
    var active = Number(stats.active_tasks || 0);
    if (active) lines.push(I18n.t('Активных загрузок: {}').replace('{}', active));
    var top = stats.top_authors || [];
    if (top.length) {
      lines.push('', I18n.t('Топ каналов по длительности'));
      top.forEach(function (row) {
        lines.push(I18n.t('{} — {} видео, {}')
          .replace('{}', row[0]).replace('{}', row[1])
          .replace('{}', fmtHours(row[2]) + I18n.t(' ч')));
      });
    }
    return lines.join('\n');
  }

  // Единая установка на цикл: статус-бар, «О программе» и настройки могут
  // увидеть staged одновременно — window-гард не даёт слать updates_install
  // дважды (двойной _force_quit).
  function installUpdate() {
    Api.updates_install_once().then(function (r) {
      if (r && r.duplicate) return;
      if (!r || !r.ok) Dialogs.toast(I18n.t('Не удалось запустить установщик обновления'));
      else if (lastMeta && lastMeta.update) {
        lastMeta.update.status = 'installing';
        updateVersionButton(lastMeta.update);
      }
    }).catch(function () { Dialogs.toast(I18n.t('Не удалось запустить установщик обновления')); });
  }

  // Клик по версии: есть готовое/доступное обновление — предлагаем
  // установку, иначе запускаем проверку (молча при check в процессе).
  function onVersionClick() {
    var upd = (lastMeta && lastMeta.update) || {};
    if (upd.status === 'installing') return;
    if (upd.status === 'staged' || upd.staged) {
      Dialogs.confirm(
        I18n.t('Обновление до {} скачано. Перезапустить приложение сейчас?')
          .replace('{}', upd.latest || upd.current),
        I18n.t('Приложение закроется, обновится и запустится заново.'))
        .then(function (ok) {
          if (ok) installUpdate();
        });
      return;
    }
    if (upd.available) {
      Dialogs.confirm(
        I18n.t('Доступна новая версия {}. Установить сейчас?')
          .replace('{}', upd.latest),
        I18n.t('Приложение закроется, обновится и запустится заново.'))
        .then(function (ok) {
          if (ok) {
            updateFlowApproval = { version: String(upd.latest || '') };
            Api.updates_apply().then(function (r) {
              if (!r || !r.ok) {
                updateFlowApproval = null;
                Dialogs.toast(I18n.t('Не удалось начать загрузку обновления'));
              }
            }).catch(function () { updateFlowApproval = null; Dialogs.toast(I18n.t('Не удалось начать загрузку обновления')); });
          }
        });
      return;
    }
    // В том числе при installing: установка уже идёт — новый check не запускаем.
    if (upd.status === 'checking' || upd.status === 'downloading'
        || upd.status === 'installing') return;
    Dialogs.toast(I18n.t('Проверка обновлений…'));
    Api.updates_check();
  }

  function updateVersionButton(update) {
    var upd = update || {};
    if (upd.status === 'error' || upd.status === 'installing') {
      updateFlowApproval = null;
    }
    var textEl = versionBtn.querySelector('.versionText');
    var iconEl = versionBtn.querySelector('.icon');
    var current = upd.current ? 'v' + upd.current : '';
    var latest = upd.latest ? 'v' + upd.latest : '';
    var busy = upd.status === 'checking' || upd.status === 'downloading';
    var staged = upd.status !== 'installing'
      && (upd.status === 'staged' || !!upd.staged);
    var text;
    if (busy) text = I18n.t(upd.status === 'downloading' ? 'Скачивание…' : 'Проверка…');
    else if (upd.status === 'installing') text = I18n.t('Установка…');
    else if (staged && latest) text = current + ' → ' + latest + ' · ' + I18n.t('Установить');
    else if (upd.available && latest) text = current + ' → ' + latest;
    else text = current;
    if (textEl.textContent !== text) textEl.textContent = text;
    // Иконка видна и у staged: rotate-ccw = «установить/перезапуститься»,
    // download остаётся для доступного, но ещё не скачанного обновления.
    var showIcon = !!latest && upd.status !== 'installing'
      && (staged || (!!upd.available && !staged));
    iconEl.classList.toggle('hidden', !showIcon);
    if (showIcon) {
      iconEl.innerHTML = '<use href="#icon-'
        + (staged ? 'rotate-ccw' : 'download') + '"></use>';
    }
    versionBtn.classList.toggle('updateReady',
      staged || (!!upd.available && upd.status !== 'installing'));
    versionBtn.classList.toggle('checking', busy);
    // Ошибка отличима от «есть действие»: отдельный warning-цвет.
    versionBtn.classList.toggle('updateError',
      upd.status === 'error' && !!upd.error);
    var title;
    if (staged) {
      title = I18n.t('Обновление скачано и готово к установке');
      if (updateFlowApproval) {
        if (String(upd.latest || '') === updateFlowApproval.version) {
          updateFlowApproval = null;
          setTimeout(installUpdate, 0);
        } else updateFlowApproval = null;
      }
    } else if (upd.status === 'installing') {
      title = I18n.t('Установщик запущен. Приложение закроется для обновления.');
    } else if (upd.available) {
      title = I18n.t('Обновление доступно: {} → {} · клик — установить')
        .replace('{}', current).replace('{}', latest);
    } else if (busy) {
      title = I18n.t(upd.status === 'downloading' ? 'Скачивание…' : 'Проверка обновлений…');
    } else {
      title = I18n.t('Версия {} · клик — проверить обновления')
        .replace('{}', current);
    }
    if (upd.status === 'error' && upd.error) {
      title += '\n' + I18n.t('Не удалось проверить обновления: {}')
        .replace('{}', upd.error);
    }
    // «Что нового» показываем и у staged: заметки остаются в состоянии.
    if ((upd.available || staged) && upd.release_notes) {
      title += '\n\n' + I18n.t('Что нового') + ':\n' + upd.release_notes;
    }
    if (versionBtn.title !== title) versionBtn.title = title;
  }

  function update(meta) {
    if (!root) build();
    if (!root || !meta) return;
    lastMeta = meta;
    applyPause(!!meta.global_paused, meta.pause_message);
    var speed = meta.current_speed_bps || 0;
    speedLabel.textContent = speed > 0
      ? I18n.t('Скорость: {:.1f} КБ/с').replace('{:.1f}', (speed / 1024).toFixed(1))
      : I18n.t('Скорость: 0 КБ/с');
    var limit = meta.speed_limit || {};
    limitLabel.textContent = limit.effective_bps > 0 ? (limit.text || '') : '';
    limitLabel.style.display = limit.effective_bps > 0 ? '' : 'none';
    limitLabel.title = limit.tooltip || '';
    snailBtn.classList.toggle('active', !!limit.active);
    snailBtn.setAttribute('aria-pressed', limit.active ? 'true' : 'false');
    snailBtn.title = I18n.t(limit.active
      ? 'Выключить временное ограничение скорости'
      : 'Включить временное ограничение скорости');
    if (limit.tooltip) snailBtn.title += '\n\n' + limit.tooltip;
    proxyLabel.textContent = (meta.proxy && meta.proxy.text) || '';
    proxyLabel.title = I18n.t('Текущий прокси · ПКМ — быстрое переключение режима');
    var browser = meta.browser || {};
    browserIcon.classList.toggle('hidden', !meta.browser_active);
    browserIcon.title = I18n.t(browser.loading
      ? 'Страница загружается…' : 'ПКМ — действия');
    updateConnection(meta.connection);
    var stats = meta.stats || {};
    statsLabel.textContent = I18n.t('Скачано: {} видео · {}')
      .replace('{}', stats.total_downloaded || 0)
      .replace('{}', fmtHours(stats.total_seconds));
    statsLabel.title = statsTooltip(stats);
    updateVersionButton(meta.update);
  }

  return { update: update, installUpdate: installUpdate };
})();

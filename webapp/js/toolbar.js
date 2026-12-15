// Тулбар, фильтр и выделение задач на главной странице.
// Флаги действий вычисляет Python через Api.get_selection_actions.
var Toolbar = (function () {
  var selected = [];      // порядок кликов пользователя
  var anchor = null;      // якорь shift-диапазона
  var filterKey = 'all';
  var searchQuery = '';
  var searchTimer = null;

  function el(id) { return document.getElementById(id); }

  // --- Выделение -------------------------------------------------------
  function visibleIds() {
    return viewMode === 'table' ? Table.visibleIds() : Cards.visibleIds();
  }

  function select(id, ctrl, shift) {
    // Семантика сетки UI:8214-8220 (references/action-panel-and-selection.md:94-101):
    // shift с якорем — диапазон (при ctrl — объединение с выделением);
    // shift без якоря деградирует до обычного клика;
    // ctrl по выделенной — снять и СБРОСИТЬ якорь; ctrl по невыделенной — добавить.
    if (shift && anchor) {
      var order = visibleIds();
      var a = order.indexOf(anchor);
      var b = order.indexOf(id);
      if (a >= 0 && b >= 0) {
        var range = order.slice(Math.min(a, b), Math.max(a, b) + 1);
        if (ctrl) {
          range.forEach(function (rid) {
            if (selected.indexOf(rid) < 0) selected.push(rid);
          });
        } else {
          selected = range.slice();
        }
      } else {
        selected = [id];
        anchor = id;
      }
    } else if (ctrl) {
      var i = selected.indexOf(id);
      if (i >= 0) {
        selected.splice(i, 1);
        anchor = null;   // ctrl-deselect сбрасывает якорь
      } else {
        selected.push(id);
        anchor = id;
      }
    } else {
      selected = [id];
      anchor = id;
    }
    refresh();
  }

  // ПКМ по невыделенной карточке сначала выделяет её (UI:8214-8220)
  function contextSelect(id) {
    if (selected.indexOf(id) < 0) {
      selected = [id];
      anchor = id;
      refresh();
    }
  }

  function clear() {
    selected = [];
    anchor = null;
    refresh();
  }

  function refresh() {
    selectedRing(selected);
    var badge = el('selectionBadge');
    if (selected.length) {
      badge.classList.remove('hidden');
      badge.textContent = I18n.t('Выбрано: {}', selected.length);
    } else {
      badge.classList.add('hidden');
    }
    Api.get_selection_actions(selected.slice()).then(function (flags) {
      applyFlags(flags || {});
    });
    updateExtraActions();
  }

  function applyFlags(flags) {
    setEnabled('btnRun', flags.run);
    setEnabled('btnPause', flags.pause);
    setEnabled('btnStop', flags.stop);
    setEnabled('btnOpenFolder', flags.open_folder);
    setEnabled('btnDeleteFile', flags.delete_file);
    // Тултип run: «Воспроизвести» для скачанного видео (webapp/js/toolbar.js:617-623)
    el('btnRun').title = I18n.t(flags.run_playback ? 'Воспроизвести'
                                                   : 'Продолжить / Запустить');
  }

  function selectedRing(ids) {
    Cards.selectedRing(ids);
    Table.markSelected(ids);
  }

  function setEnabled(id, enabled) {
    var btn = el(id);
    btn.disabled = !enabled;
  }

  // «Стоп»: подтверждение на стороне JS, зеркально main
  // (_stop_task_with_confirm — свой текст, _confirm_bulk_action — агрегированный)
  function confirmStop(ids, count, cb) {
    var msg;
    if (count === 1) {
      msg = I18n.t('Остановить загрузку?\n\nВсе загруженные данные будут удалены,\nи видео придётся скачивать заново с нуля.');
    } else {
      msg = I18n.t('Остановить загрузки выбранных видео ({})?\n\nВсе загруженные данные будут удалены, скачивать придётся заново с нуля.',
                   count);
    }
    if (!window.confirm(msg)) return;
    Api.selection_action(ids, 'stop', true).then(cb);
  }

  function fmtSize(numBytes) {
    var num = Math.max(0, numBytes || 0);
    if (num < 1024) return I18n.t('{} Б', num);
    if (num < 1024 * 1024) {
      return I18n.t('{} КБ', (num / 1024).toFixed(1).replace(/\.?0+$/, ''));
    }
    if (num < 1024 * 1024 * 1024) {
      return I18n.t('{} МБ', (num / 1024 / 1024).toFixed(1).replace(/\.?0+$/, ''));
    }
    return I18n.t('{} ГБ', (num / 1024 / 1024 / 1024).toFixed(1).replace(/\.?0+$/, ''));
  }

  function runAction(action) {
    if (!selected.length) return;
    if (action === 'delete_file') {
      var total = 0;
      selected.slice().forEach(function (id) {
        var t = Store.get(id);
        total += (t && t.file_size) || 0;
      });
      var msg = I18n.t('Удалить файлы выбранных видео ({}) с диска?\n\nЗаписи исчезнут из программы, а файлы будут удалены безвозвратно.',
                       selected.length);
      if (total > 0) {
        msg += '\n\n' + I18n.t('Общий размер файлов: {}', fmtSize(total));
      }
      Dialogs.confirm(I18n.t('Удаление файлов'), msg).then(function (ok) {
        if (!ok) return;
        Api.selection_action(selected.slice(), action, true).then(function (res) {
          if (res && res.ok) {
            selected.slice().forEach(function (id) { Store.remove(id); });
            clear();
          }
        });
      });
      return;
    }
    if (action === 'stop') {
      Api.selection_action(selected.slice(), 'stop').then(function (res) {
        if (res && res.needs_confirm) {
          // Python исполняет только после подтверждения (needs_confirm
          // содержит только перечень задач с данными на диске)
          confirmStop(selected.slice(), res.count || selected.length,
            function (res2) { if (res2 && res2.ok) refresh(); });
        } else if (res && res.ok) {
          refresh();
        }
      });
      return;
    }
    Api.selection_action(selected.slice(), action).then(function (res) {
      // Обновление придёт снапшотом моста; карточки перерисуются сами
    });
  }

  // --- Попап настроек вставки ------------------------------------------
  function initPastePopup() {
    var popup = el('pastePopup');
    el('pasteArrowBtn').addEventListener('click', function (e) {
      e.stopPropagation();
      popup.classList.toggle('hidden');
    });
    document.addEventListener('click', function (e) {
      if (!popup.classList.contains('hidden')
          && !popup.contains(e.target)
          && !e.target.closest('#pasteArrowBtn')) {
        popup.classList.add('hidden');
      }
    });
    Api.get_config().then(function (cfg) {
      if (!cfg) return;
      el('autoToggle').checked = !!cfg.auto_download;
      el('audioToggle').checked = !!cfg.audio_only_mode;
      if ('paste_on_hotkey' in cfg) pasteHotkeyEnabled = !!cfg.paste_on_hotkey;
    });
    el('autoToggle').addEventListener('change', function (e) {
      Api.set_paste_options(!!e.target.checked, !!el('audioToggle').checked);
    });
    el('audioToggle').addEventListener('change', function (e) {
      Api.set_paste_options(!!el('autoToggle').checked, !!e.target.checked);
    });
  }

  // --- Хоткей Ctrl+V / Shift+Insert --------------------------------------
  // Матч по e.code (не зависит от раскладки: Ctrl+V на русской даёт key='м').
  // Порядок проверок: e.repeat → фокус в текстовом вводе → открытый
  // модальный диалог (overlay); флаг читаем из синхронного кэша, только
  // реальный запуск глотает событие.
  var pasteInFlight = false;
  var pasteHotkeyEnabled = true;   // синхронный кэш config.paste_on_hotkey (обновляется push-каналом config_changed)

  function triggerPaste(shiftKey) {
    // pywebview передаёт аргументы позиционно: (auto_start, audio_only, force_dialog)
    if (pasteInFlight) return;   // дебаунс: без второго окна вставки
    pasteInFlight = true;
    Api.paste_clipboard(null, null, !!shiftKey).then(function (res) {
      pasteInFlight = false;
      Dialogs.handlePasteResult(res);
    }, function () {
      pasteInFlight = false;
    });
  }

  function initPasteHotkey() {
    document.addEventListener('keydown', function (e) {
      var isPaste = (e.ctrlKey && !e.shiftKey && !e.altKey && e.code === 'KeyV')
        || (e.shiftKey && !e.ctrlKey && !e.altKey && e.code === 'Insert');
      if (!isPaste) return;
      if (e.repeat) return;
      var t = e.target;
      var tag = t && (t.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select'
          || (t && t.isContentEditable)) return;
      // Модальный диалог открыт — окно «деактивировано».
      if (document.querySelector('.overlay:not(.hidden)')) return;
      if (!pasteHotkeyEnabled) return;   // настройка выключена — не глотаем сочетание
      e.preventDefault();
      triggerPaste(false);               // синхронно: гонки с pasteInFlight нет
    });
  }

  // --- Полоса фильтра ---------------------------------------------------
  function initFilter() {
    el('filterTabs').addEventListener('click', function (e) {
      var tab = e.target.closest('.filterTab');
      if (!tab) return;
      filterKey = tab.getAttribute('data-filter');
      document.querySelectorAll('.filterTab').forEach(function (t) {
        t.classList.toggle('active', t === tab);
      });
      render();
    });
    el('taskSearch').addEventListener('input', function (e) {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(function () {
        searchQuery = e.target.value;
        render();
      }, 150);
    });
  }

  function updateCounts() {
    var counts = Store.counts();
    document.querySelectorAll('#filterTabs .filterTab').forEach(function (tab) {
      var label = I18n.t(tab.getAttribute('data-i18n'));
      tab.textContent = label + ' \u00b7 ' + (counts[tab.getAttribute('data-filter')] || 0);
    });
  }

  var viewMode = 'grid';   // grid | table (из config.view_mode)
  var thumbSize = 'large'; // large | small (из config.table_thumb_size)

  function applyThumbSize(size) {
    if (size !== 'large' && size !== 'small') size = 'large';
    thumbSize = size;
    applyViewMode(viewMode);
  }

  function applyViewMode(mode) {
    if (mode !== 'grid' && mode !== 'table') mode = 'grid';
    viewMode = mode;
    document.getElementById('taskList').className =
      'taskList ' + (mode === 'table' ? 'tableMode' : 'cardGrid')
      + (mode === 'table' && thumbSize === 'small' ? ' thumbSmall' : '');
    // Пункт «Размер эскизов» доступен только в табличном виде
    var thumbItem = el('viewThumbSizeItem');
    if (thumbItem) thumbItem.style.display = mode === 'table' ? '' : 'none';
    if (mode === 'table') Cards.setMode('table');
    else { Cards.setMode('grid'); Table.hide(); }
    render();
  }

  function render() {
    updateCounts();
    if (viewMode === 'table') {
      Table.render(searchQuery, filterKey);
    } else {
      Cards.syncAll(searchQuery, filterKey);
    }
    refresh();
  }

  function applyI18n() {
    document.querySelectorAll('[data-i18n]').forEach(function (n) {
      n.textContent = I18n.t(n.getAttribute('data-i18n'));
    });
    document.querySelectorAll('[data-i18n-placeholder]').forEach(function (n) {
      n.placeholder = I18n.t(n.getAttribute('data-i18n-placeholder'));
    });
    document.querySelectorAll('[data-i18n-title]').forEach(function (n) {
      n.title = I18n.t(n.getAttribute('data-i18n-title'));
    });
    document.title = I18n.t('Загрузки');
    updateCounts();
    Table.applyI18n();
    // Перерисовка с учётом режима: в таблице карточки не создаются
    render();
    refresh();
  }

  // --- Меню «Вид» (порт view_menu webapp/js/toolbar.js:491-506) -------------
  function closeViewMenus() {
    el('viewPopup').classList.add('hidden');
    el('viewSortPopup').classList.add('hidden');
    el('viewThemePopup').classList.add('hidden');
    el('viewThumbSizePopup').classList.add('hidden');
  }

  // Подменю — fixed-позиционирование справа от пункта меню (Fluent),
  // при нехватке места справа — фолбэк влево от главного popup
  function positionSub(sub, main, item) {
    sub.classList.remove('hidden');
    var r = sub.getBoundingClientRect();
    var m = main.getBoundingClientRect();
    var ir = item.getBoundingClientRect();
    var left = m.right + 6;
    if (left + r.width > window.innerWidth - 8) {
      left = Math.max(8, m.left - r.width - 6);
    }
    var top = Math.min(ir.top, window.innerHeight - r.height - 8);
    sub.style.top = Math.max(8, top) + 'px';
    sub.style.left = left + 'px';
  }

  // radio-отметка текущего значения: data-check на значке-галочке
  function markCheck(container, value) {
    container.querySelectorAll('[data-check]').forEach(function (n) {
      n.style.display = n.getAttribute('data-check') === value ? '' : 'none';
    });
  }

  function menuCheckIcon() {
    var s = document.createElement('span');
    s.className = 'viewMenuCheck';
    return s;
  }

  function menuRow(labelText) {
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'pasteOptionRow';
    var lbl = document.createElement('span');
    lbl.className = 'pasteOptionLabel';
    lbl.textContent = labelText;
    b.appendChild(lbl);
    return b;
  }

  function applySort(column, order) {
    Table.setSort(column, order);
    Api.set_table_sort(column, order);
    render();
  }

  function currentSort() {
    return Table.currentSort();
  }

  function buildSortPopup() {
    var sub = el('viewSortPopup');
    sub.textContent = '';
    var labels = Table.labels();
    var s = currentSort();
    Object.keys(labels).forEach(function (cid) {
      var b = menuRow(I18n.t(labels[cid]));
      var check = menuCheckIcon();
      check.style.display = s.column === cid ? '' : 'none';
      b.appendChild(check);
      b.addEventListener('click', function (e) {
        e.stopPropagation();
        applySort(cid, s.order || 'asc');
        buildSortPopup();
      });
      sub.appendChild(b);
    });
    sub.appendChild(document.createElement('div')).className = 'pasteMenuSeparator';
    [['asc', 'По возрастанию'], ['desc', 'По убыванию']].forEach(function (pair) {
      var b = menuRow(I18n.t(pair[1]));
      var check = menuCheckIcon();
      check.style.display = s.column && s.order === pair[1] ? '' : 'none';
      b.appendChild(check);
      b.addEventListener('click', function (e) {
        e.stopPropagation();
        applySort(s.column || 'title', pair[0]);
        buildSortPopup();
      });
      sub.appendChild(b);
    });
  }

  var themeChoice = null;  // сохранённый выбор: auto | light | dark

  function applyThemeChoice(choice) {
    // 'auto' разрешается локально через prefers-color-scheme,
    // Python хранит исходный выбор (auto/light/dark)
    var resolved = choice;
    if (choice === 'auto') {
      resolved = window.matchMedia
        && window.matchMedia('(prefers-color-scheme: light)').matches
        ? 'light' : 'dark';
    }
    themeChoice = choice;
    App.setTheme(resolved);
    Api.set_theme(choice);
  }

  function buildThemePopup() {
    var sub = el('viewThemePopup');
    sub.textContent = '';
    var current = themeChoice || window.__themeRaw
      || document.documentElement.getAttribute('data-theme');
    [['Системная', 'auto'], ['Светлая', 'light'], ['Тёмная', 'dark']]
      .forEach(function (pair) {
        var b = menuRow(I18n.t(pair[0]));
        var check = menuCheckIcon();
        check.style.display = pair[1] === current ? '' : 'none';
        b.appendChild(check);
        b.addEventListener('click', function (e) {
          e.stopPropagation();
          applyThemeChoice(pair[1]);
          closeViewMenus();
        });
        sub.appendChild(b);
      });
  }

  function buildThumbSizePopup() {
    var sub = el('viewThumbSizePopup');
    sub.textContent = '';
    [['Большой', 'large'], ['Маленький', 'small']]
      .forEach(function (pair) {
        var b = menuRow(I18n.t(pair[0]));
        var check = menuCheckIcon();
        check.style.display = pair[1] === thumbSize ? '' : 'none';
        b.appendChild(check);
        b.addEventListener('click', function (e) {
          e.stopPropagation();
          applyThumbSize(pair[1]);
          Api.set_table_thumb_size(pair[1]);
          closeViewMenus();
        });
        sub.appendChild(b);
      });
  }

  function initViewMenu() {
    var popup = el('viewPopup');
    el('btnViewMode').addEventListener('click', function (e) {
      e.stopPropagation();
      var opening = popup.classList.contains('hidden');
      closeViewMenus();
      closeToolbarPopups();
      if (opening) {
        markCheck(popup, viewMode);
        popup.classList.remove('hidden');
        popup.style.position = 'fixed';
        var btn = el('btnViewMode').getBoundingClientRect();
        var box = popup.getBoundingClientRect();
        popup.style.left = Math.max(4, Math.min(btn.left,
          window.innerWidth - box.width - 4)) + 'px';
        popup.style.top = Math.max(4, Math.min(btn.bottom,
          window.innerHeight - box.height - 4)) + 'px';
      }
    });
    document.addEventListener('click', function (e) {
      if (popup.classList.contains('hidden')) return;
      if (popup.contains(e.target) || subPopupTarget(e.target)) return;
      if (e.target.closest('#btnViewMode')) return;
      closeViewMenus();
    });
    function subPopupTarget(t) {
      return el('viewSortPopup').contains(t) || el('viewThemePopup').contains(t)
        || el('viewThumbSizePopup').contains(t);
    }
    popup.addEventListener('click', function (e) {
      var item = e.target.closest('[data-view-mode]');
      if (!item) return;
      var mode = item.getAttribute('data-view-mode');
      applyViewMode(mode);
      Api.set_view_mode(mode);
      closeViewMenus();
    });
    el('viewColumnsItem').addEventListener('click', function () {
      closeViewMenus();
      ColumnsDialog.open();
    });
    el('viewSortItem').addEventListener('click', function (e) {
      e.stopPropagation();
      el('viewThemePopup').classList.add('hidden');
      buildSortPopup();
      positionSub(el('viewSortPopup'), popup, el('viewSortItem'));
    });
    el('viewThemeItem').addEventListener('click', function (e) {
      e.stopPropagation();
      el('viewSortPopup').classList.add('hidden');
      el('viewThumbSizePopup').classList.add('hidden');
      buildThemePopup();
      positionSub(el('viewThemePopup'), popup, el('viewThemeItem'));
    });
    el('viewThumbSizeItem').addEventListener('click', function (e) {
      e.stopPropagation();
      el('viewSortPopup').classList.add('hidden');
      el('viewThemePopup').classList.add('hidden');
      buildThumbSizePopup();
      positionSub(el('viewThumbSizePopup'), popup, el('viewThumbSizeItem'));
    });
  }

  // --- Центр уведомлений (колокольчик) -----------------------------------
  function kindIcon(kind) {
    if (kind === 'success') return 'circle-check';
    if (kind === 'error' || kind === 'warning') return 'alert-triangle';
    return 'info';
  }

  function setBellBadge(unread) {
    var badge = el('bellBadge');
    if (badge) badge.style.display = unread > 0 ? '' : 'none';
  }

  // Опрос счётчика непрочитанных; mark_read=False — только чтение
  function refreshBell() {
    Api.get_notification_history(false).then(function (res) {
      if (res && res.ok) setBellBadge(res.unread || 0);
    }).catch(function () {});
  }

  function renderBellList() {
    Api.get_notification_history(true).then(function (res) {
      setBellBadge(0);
      var list = el('bellList');
      list.textContent = '';
      var items = (res && res.items) || [];
      if (!items.length) {
        var empty = document.createElement('div');
        empty.className = 'bellEmpty';
        empty.textContent = I18n.t('Нет уведомлений');
        list.appendChild(empty);
        return;
      }
      items.slice().reverse().forEach(function (it) {
        var row = document.createElement('div');
        row.className = 'bellItem';
        var ic = document.createElement('span');
        ic.className = 'pasteOptionIcon bellIcon_' + (it.kind || 'info');
        ic.innerHTML = '<svg class="icon"><use href="#icon-'
          + kindIcon(it.kind) + '"></use></svg>';
        var body = document.createElement('div');
        body.className = 'bellBody';
        var t = document.createElement('div');
        t.className = 'bellTitle';
        t.textContent = it.title || '';
        var m = document.createElement('div');
        m.className = 'bellMsg';
        m.textContent = it.message || '';
        body.appendChild(t);
        body.appendChild(m);
        var time = document.createElement('div');
        time.className = 'bellTime';
        time.textContent = new Date((it.ts || 0) * 1000).toLocaleString();
        row.appendChild(ic);
        row.appendChild(body);
        row.appendChild(time);
        list.appendChild(row);
      });
    }).catch(function () {});
  }

  function closeToolbarPopups() {
    el('bellPopup').classList.add('hidden');
    el('morePopup').classList.add('hidden');
  }

  function openBellCenter() {
    closeViewMenus();
    closeToolbarPopups();
    var popup = el('bellPopup');
    var btn = el('btnBell');
    popup.classList.remove('hidden');
    // Правый край popup по правому краю кнопки (кнопки у правого края окна)
    var left = btn.offsetLeft + btn.offsetWidth - popup.offsetWidth;
    popup.style.left = Math.max(8, left) + 'px';
    renderBellList();
  }

  function initBellPopup() {
    el('btnBell').addEventListener('click', function (e) {
      e.stopPropagation();
      if (el('bellPopup').classList.contains('hidden')) openBellCenter();
      else closeToolbarPopups();
    });
    document.addEventListener('click', function (e) {
      var popup = el('bellPopup');
      if (popup.classList.contains('hidden')) return;
      if (popup.contains(e.target) || e.target.closest('#btnBell')) return;
      closeToolbarPopups();
    });
    el('bellClear').addEventListener('click', function () {
      Api.clear_notifications().then(function () { renderBellList(); });
    });
  }

  // --- Меню «…» (порт _build_extra_menu webapp/js/toolbar.js) ----------------
  function updateExtraActions() {
    var has = selected.length > 0;
    el('morePopup').querySelectorAll('[data-extra-action]').forEach(function (row) {
      row.disabled = !has;
    });
  }

  function runExtraAction(action) {
    if (!selected.length) return;
    var ids = selected.slice();
    if ((action === 'restart' || action === 'stop') && ids.length === 1) {
      ContextMenu.runAction(ids[0], action);
      return;
    }
    if ((action === 'restart' || action === 'stop') && ids.length > 1) {
      var title = action === 'restart'
        ? I18n.t('Скачать заново')
        : I18n.t('Остановка загрузки');
      var text = action === 'restart'
        ? I18n.t(`Сбросить выбранные видео ({}) для повторного скачивания?

Прогресс и недокачанные части будут удалены, файлы скачанных видео — тоже.`, ids.length)
        : I18n.t(`Остановить загрузки выбранных видео ({})?

Все загруженные данные будут удалены, скачивать придётся заново с нуля.`, ids.length);
      Dialogs.confirm(title, text).then(function (ok) {
        if (!ok) return;
        var actionChain = Promise.resolve();
        ids.forEach(function (id) {
          actionChain = actionChain.then(function () {
            return Api.context_action(id, action);
          });
        });
        actionChain.then(function () { render(); }).catch(function () {});
      });
      return;
    }
    if (action === 'remove') {
      Dialogs.confirm(
        I18n.t('Убрать из списка'),
        I18n.t('Убрать выбранные видео ({}) из списка?\n\nФайлы останутся в папке видео.', ids.length)
      ).then(function (ok) {
        if (!ok) return;
        // Удаляем по одному через context_action.
        var chain = Promise.resolve();
        ids.forEach(function (id) {
          chain = chain.then(function () {
            return Api.context_action(id, 'remove').then(function (res) {
              if (res && res.ok) Store.remove(id);
            });
          });
        });
        chain.then(function () { clear(); }).catch(function () {});
      });
      return;
    }
    if (action === 'move_up' || action === 'move_down') {
      var chain2 = Promise.resolve();
      ids.forEach(function (id) {
        chain2 = chain2.then(function () {
          return Api.context_action(id, action);
        });
      });
      chain2.then(function () { render(); }).catch(function () {});
      return;
    }
    ids.forEach(function (id) { Api.context_action(id, action); });
  }

  function openChangelogDialog() {
    Api.get_config().then(function (cfg) {
      el('changelogTitle').textContent = 'Changelog — VeryBad Youtube Downloader'
        + (cfg && cfg.version ? ' v' + cfg.version : '');
    });
    Api.get_changelog().then(function (res) {
      el('changelogText').textContent = res && res.content ? res.content : '';
      el('changelogDialog').classList.remove('hidden');
    });
  }

  // --- Обновления в «О программе» -----------------------------------------
  var aboutPollTimer = null;
  var aboutUpdateApproval = null;

  function describeUpdateState(st) {
    if (!st) return '';
    if (st.status === 'checking') return I18n.t('Проверка обновлений…');
    if (st.status === 'downloading') return I18n.t('Скачивание…');
    if (st.status === 'installing') return I18n.t('Установка…');
    if (st.status === 'staged' || st.staged) {
      return I18n.t('Скачано обновление: {} → {}').replace('{}', 'v' + st.current)
        .replace('{}', 'v' + st.latest);
    }
    if (st.status === 'error') {
      return I18n.t('Не удалось проверить обновления: {}')
        .replace('{}', st.error || '');
    }
    if (st.available) {
      return I18n.t('Обновление доступно: {} → {}')
        .replace('{}', 'v' + st.current)
        .replace('{}', 'v' + (st.latest || ''));
    }
    return I18n.t('У вас последняя версия');
  }

  function stopAboutPoll() {
    if (aboutPollTimer) { clearInterval(aboutPollTimer); aboutPollTimer = null; }
  }

  // Установка через общий guard статус-бара: один вызов updates_install
  // на цикл, даже если staged одновременно увидели диалог и статус-бар.
  function installUpdate() {
    Api.updates_install_once().then(function (r) {
      if (r && r.duplicate) return;
      if (!r || !r.ok) Dialogs.toast(I18n.t('Не удалось запустить установщик обновления'));
      else refreshAboutUpdateStatus({ status: 'installing' });
    }).catch(function () { Dialogs.toast(I18n.t('Не удалось запустить установщик обновления')); });
  }

  // Клик по строке статуса: доступно/готово — предлагаем установку,
  // иначе запускаем проверку и опрашиваем результат, пока диалог открыт.
  function onAboutUpdateClick() {
    Api.updates_state().then(function (st) {
      if (st && ['checking', 'downloading', 'installing'].includes(st.status)) return;
      if (st && (st.status === 'staged' || st.staged)) {
        Dialogs.confirm(
          I18n.t('Обновление до {} скачано. Перезапустить приложение сейчас?')
            .replace('{}', st.latest || st.current),
          I18n.t('Приложение закроется, обновится и запустится заново.'))
          .then(function (ok) {
            if (ok) installUpdate();
          });
        return;
      }
      if (st && st.available && st.status !== 'staged' && !st.staged) {
        Dialogs.confirm(
          I18n.t('Доступна новая версия {}. Установить сейчас?')
            .replace('{}', st.latest),
          I18n.t('Приложение закроется, обновится и запустится заново.'))
          .then(function (ok) {
            if (ok) {
              aboutUpdateApproval = { version: String(st.latest || '') };
              Api.updates_apply().then(function (r) {
                if (!r || !r.ok) {
                  aboutUpdateApproval = null;
                  Dialogs.toast(I18n.t('Не удалось начать загрузку обновления'));
                  return;
                }
                // Одобренный цикл: сами доводим до staged и ставим
                // (handoff refreshAboutUpdateStatus), а не ждём статус-бар.
                startAboutPoll();
              }).catch(function () {
                aboutUpdateApproval = null;
                Dialogs.toast(I18n.t('Не удалось начать загрузку обновления'));
              });
            }
          });
        return;
      }
      Api.updates_check();
      Api.updates_state().then(refreshAboutUpdateStatus);
      startAboutPoll();
    }).catch(function () {});
  }

  function startAboutPoll() {
    stopAboutPoll();
    aboutPollTimer = setInterval(function () {
      Api.updates_state().then(function (st) {
        refreshAboutUpdateStatus(st);
        if (st && st.status !== 'checking' && st.status !== 'downloading') {
          stopAboutPoll();
        }
      }).catch(function () {});
    }, 1000);
  }

  function refreshAboutUpdateStatus(st) {
    var statusEl = document.getElementById('aboutUpdateStatus');
    if (!statusEl) return;
    if (st && st.status === 'error') aboutUpdateApproval = null;
    var text = describeUpdateState(st);
    if (statusEl.textContent !== text) statusEl.textContent = text;
    var notes = document.getElementById('aboutUpdateNotes');
    if (notes) {
      var body = notes.querySelector('pre');
      if (body.textContent !== (st && st.release_notes || '')) notes.open = true;
      notes.querySelector('summary').textContent = I18n.t('Что нового') + ' · v'
        + (st && (st.staged || st.available ? st.latest : st.current) || '');
      body.textContent = st && st.release_notes || '';
      notes.hidden = !body.textContent;
    }
    var btn = document.getElementById('aboutCheckUpdateBtn');
    if (btn) {
      var staged = st && st.status !== 'installing'
        && (st.status === 'staged' || st.staged);
      var busy = st && ['checking', 'downloading', 'installing'].indexOf(st.status) >= 0;
      var label = busy ? describeUpdateState(st)
        : staged ? I18n.t('Установить обновление')
        : st && st.available ? I18n.t('Скачать и установить')
        : st && st.status === 'error' ? I18n.t('Не удалось проверить обновления')
        : I18n.t('Проверить обновления');
      var labelEl = btn.querySelector('.updateActionLabel');
      var use = btn.querySelector('use');
      btn.disabled = !!busy;
      labelEl.textContent = label;
      use.setAttribute('href', '#icon-' + (staged ? 'rotate-ccw' : 'download'));
      use.parentNode.classList.toggle('hidden',
        !(staged || (st && st.available && !busy)));
    }
    if (aboutUpdateApproval && st && st.status !== 'installing'
        && (st.status === 'staged' || st.staged)) {
      if (String(st.latest || '') === aboutUpdateApproval.version) {
        aboutUpdateApproval = null;
        installUpdate();
      } else aboutUpdateApproval = null;
    } else if (aboutUpdateApproval && st
               && st.status !== 'checking' && st.status !== 'downloading') {
      aboutUpdateApproval = null;
    }
  }

  function openAboutDialog() {
    closeToolbarPopups();
    Api.get_config().then(function (cfg) {
      var name = 'VeryBad Youtube Downloader';
      el('aboutTitle').textContent = name
        + (cfg && cfg.version ? ' — v' + cfg.version : '');
      var text = el('aboutText');
      text.textContent = '';
      var lines = [
        I18n.t('Приложение для загрузки видео с YouTube.'),
        I18n.t('Отслеживает очередь загрузок, позволяет ставить загрузки на паузу и докачивать их позже, управлять скоростью и настроить прокси.'),
        '© 2026 VeryBadYouTubeDownloader'
      ];
      lines.forEach(function (line, i) {
        var div = document.createElement('div');
        if (i) div.style.marginTop = '4px';
        div.textContent = line;
        text.appendChild(div);
      });
      el('aboutDialog').classList.remove('hidden');
      // Строка состояния обновлений + запуск по клику (правая часть текста).
      var updRow = document.createElement('div');
      updRow.className = 'aboutUpdateRow';
      updRow.style.marginTop = '8px';
      var updStatus = document.createElement('span');
      updStatus.id = 'aboutUpdateStatus';
      updStatus.className = 'aboutUpdateStatus';
      var updBtn = document.createElement('button');
      updBtn.type = 'button';
      updBtn.className = 'dialogBtn';
      updBtn.id = 'aboutCheckUpdateBtn';
      updBtn.classList.add('updateActionBtn');
      updBtn.innerHTML = '<svg class="icon" aria-hidden="true"><use></use></svg>'
        + '<span class="updateActionLabel"></span>';
      updBtn.addEventListener('click', onAboutUpdateClick);
      updRow.appendChild(updStatus);
      updRow.appendChild(updBtn);
      var notes = document.createElement('details');
      notes.id = 'aboutUpdateNotes';
      notes.className = 'updateNotes';
      notes.hidden = true;
      var notesSummary = document.createElement('summary');
      notesSummary.textContent = I18n.t('Что нового');
      var notesText = document.createElement('pre');
      notesText.className = 'dialogLog';
      notes.appendChild(notesSummary);
      notes.appendChild(notesText);
      updRow.appendChild(notes);
      text.appendChild(updRow);
      Api.updates_state().then(function (st) {
        refreshAboutUpdateStatus(st);
        if (st && (st.status === 'checking' || st.status === 'downloading')) {
          startAboutPoll();
        }
      }).catch(function () {});
    });
    Api.get_about_assets().then(function (res) {
      if (!res || !res.ok) return;
      el('aboutDonate').href = res.donate_url || '';
      el('aboutDonate').textContent = I18n.t('Поддержать автора на Boosty');
      // data-theme уже разрешён (auto→light/dark) в bootstrap-скрипте.
      var theme = document.documentElement.getAttribute('data-theme') === 'dark'
        ? 'dark' : 'light';
      if (res[theme]) el('aboutLogo').src = res[theme];
    });
  }

  function initMorePopup() {
    var popup = el('morePopup');
    el('btnMore').addEventListener('click', function (e) {
      e.stopPropagation();
      var opening = popup.classList.contains('hidden');
      closeViewMenus();
      closeToolbarPopups();
      if (opening) {
        updateExtraActions();
        var btn = el('btnMore');
        popup.classList.remove('hidden');
        var left = btn.offsetLeft + btn.offsetWidth - popup.offsetWidth;
        popup.style.left = Math.max(8, left) + 'px';
      }
    });
    document.addEventListener('click', function (e) {
      if (popup.classList.contains('hidden')) return;
      if (popup.contains(e.target) || e.target.closest('#btnMore')) return;
      closeToolbarPopups();
    });
    el('moreHistoryItem').addEventListener('click', function () {
      openBellCenter();
    });
    el('moreAboutItem').addEventListener('click', function () {
      openAboutDialog();
    });
    popup.querySelectorAll('[data-extra-action]').forEach(function (row) {
      row.addEventListener('click', function () {
        if (row.disabled) return;
        closeToolbarPopups();
        runExtraAction(row.getAttribute('data-extra-action'));
      });
    });
    el('aboutChangelog').addEventListener('click', function () {
      openChangelogDialog();
    });
    el('aboutLog').addEventListener('click', function () {
      Api.open_log_file();
    });
    el('aboutOk').addEventListener('click', function () {
      el('aboutDialog').classList.add('hidden');
      stopAboutPoll();
      aboutUpdateApproval = null;
    });
    el('changelogClose').addEventListener('click', function () {
      el('changelogDialog').classList.add('hidden');
    });
    ['aboutDialog', 'changelogDialog'].forEach(function (id) {
      el(id).addEventListener('click', function (e) {
        // Клик по затемнению (не по диалогу) закрывает.
        if (e.target === el(id)) {
          el(id).classList.add('hidden');
          if (id === 'aboutDialog') { stopAboutPoll(); aboutUpdateApproval = null; }
        }
      });
    });
  }

  function init() {
    initPastePopup();
    initPasteHotkey();
    initFilter();
    initViewMenu();
    initBellPopup();
    initMorePopup();
    refreshBell();
    setInterval(refreshBell, 10000);
    Api.get_config().then(function (cfg) {
      if (cfg) {
        Table.configure(cfg);
        if (cfg.table_thumb_size === 'small') thumbSize = 'small';
        if (cfg.view_mode === 'table') applyViewMode('table');
      }
    });
    // Кнопка «Вид» — слушатель в initViewMenu
    Cards.onCardClick = select;
    Cards.onCardContext = function (id, x, y) {
      contextSelect(id);
      ContextMenu.open(id, x, y);
    };
    Cards.onOverlayAction = function (id, action) {
      if (action === 'pause') { Api.pause_task(id); return; }
      if (action === 'open_file') {
        // Готовое видео: «play» открывает файл, не перезапускает загрузку
        Api.selection_action([id], 'open_file');
        return;
      }
      Api.start_task(id);
    };
    el('btnRun').addEventListener('click', function () { runAction('run'); });
    el('btnPause').addEventListener('click', function () { runAction('pause'); });
    el('btnStop').addEventListener('click', function () { runAction('stop'); });
    el('btnOpenFolder').addEventListener('click', function () { runAction('open_folder'); });
    el('btnDeleteFile').addEventListener('click', function () { runAction('delete_file'); });
    // Клик по пустому месту списка снимает выделение
    el('taskList').addEventListener('click', function (e) {
      if (e.target === el('taskList')) clear();
    });
  }

  return {
    init: init,
    render: render,
    applyI18n: applyI18n,
    select: select,
    contextSelect: contextSelect,
    clear: clear,
    refresh: refresh,
    selected: function () { return selected.slice(); },
    filterKey: function () { return filterKey; },
    searchQuery: function () { return searchQuery; },
    viewMode: function () { return viewMode; },
    triggerPaste: triggerPaste,
    setPasteHotkey: function (v) { pasteHotkeyEnabled = !!v; },
    openChangelog: openChangelogDialog,
  };
})();

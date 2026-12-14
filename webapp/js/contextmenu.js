// Контекстное меню: состав приходит из Python (Api.get_context_menu —
// зеркало main._show_context_menu), исполнение через Api.context_action.
var ContextMenu = (function () {
  var menuEl = null;

  function close() {
    if (menuEl) { menuEl.remove(); menuEl = null; }
  }

  function open(videoId, x, y) {
    close();
    Api.get_context_menu(videoId).then(function (res) {
      render(res && res.items || [], videoId, x, y);
    });
  }

  function render(items, videoId, x, y) {
    if (!items.length) return;
    menuEl = document.createElement('div');
    menuEl.className = 'ctxMenu';
    items.forEach(function (item) {
      if (item.separator) {
        var sep = document.createElement('div');
        sep.className = 'ctxSep';
        menuEl.appendChild(sep);
        return;
      }
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'ctxItem' + (item.enabled ? '' : ' disabled');
      b.textContent = item.label;
      if (item.tooltip) b.title = item.tooltip;
      if (item.enabled) {
        b.addEventListener('click', function (e) {
          e.stopPropagation();
          close();
          run(videoId, item.id);
        });
      }
      menuEl.appendChild(b);
    });
    document.body.appendChild(menuEl);
    // Не вылезать за край окна
    var rect = menuEl.getBoundingClientRect();
    var px = Math.min(x, window.innerWidth - rect.width - 4);
    var py = Math.min(y, window.innerHeight - rect.height - 4);
    menuEl.style.left = Math.max(0, px) + 'px';
    menuEl.style.top = Math.max(0, py) + 'px';
  }

  function run(videoId, action) {
    function proceed() {
      Api.context_action(videoId, action).then(function (res) {
        handleResult(res, videoId, action);
      });
    }
    // Подтверждения показываются на стороне JS.
    if (action === 'restart') {
      var t = Store.get(videoId);
      var msg = I18n.t('Начать загрузку «{}» заново?\n\nПрогресс и недокачанные части будут удалены.')
        .replace('{}', (t && t.title) || I18n.t('видео'));
      if (!window.confirm(msg)) return;
    }
    if (action === 'remove') {
      var t = Store.get(videoId);
      Dialogs.confirm(
        I18n.t('Убрать из списка'),
        I18n.t('Убрать «{}» из списка?\n\nФайл останется в папке видео, а запись исчезнет из программы.')
          .replace('{}', (t && t.title) || I18n.t('видео'))
      ).then(function (ok) {
        if (ok) proceed();
      });
      return;
    }
    // Диалоги, не требующие round-trip в context_action
    if (action === 'set_quality' || action === 'quality') { Dialogs.showQuality(videoId); return; }
    if (action === 'set_audio_lang') { Dialogs.showAudio(videoId); return; }
    if (action === 'download_subtitles') { Dialogs.showSubtitles(videoId); return; }
    if (action === 'rename') { Dialogs.showRename(videoId); return; }
    if (action === 'probe_file') { Dialogs.showProbe(videoId); return; }
    if (action.indexOf('refresh_') === 0) { Dialogs.doRefresh(videoId, action); return; }
    if (action === 're_download') {
      if (!window.confirm(I18n.t('Файл будет удалён с диска. Видео вернётся в состояние «как только что добавленное»: выберите качество и аудиодорожку, затем нажмите «Скачать»'))) return;
    }
    if (action === 'delete_file') {
      if (!window.confirm(I18n.t('Удалить файлы выбранных видео ({}) с диска?\n\nЗаписи исчезнут из программы, а файлы будут удалены безвозвратно.')
          .replace('{}', 1))) return;
    }
    proceed();
  }

  function handleResult(res, videoId, action) {
    if (!res) return;
    if (action === 'probe_repair' && !res.ok && res.code === 'needs_repair_confirm') {
      // Выполняем ремонт только после подтверждения плана.
      Dialogs.showRepairPlan(videoId, res);
      return;
    }
    if (action === 'probe_repair' && !res.ok) {
      Dialogs.showRepairError(res.code);
      return;
    }
    if (!res.ok && res.error === 'global_paused') {
      // Не скрываем отказ запуска отметки при общей паузе.
      Dialogs.information(
        I18n.t('Общая пауза включена'),
        I18n.t('Включена общая пауза — снимите её, чтобы отметить видео просмотренным'));
      return;
    }
    if (res.needs_confirm) {
      // «Стоп» с данными на диске: подтверждение, затем исполнение
      var msg = I18n.t('Остановить загрузку?\n\nВсе загруженные данные будут удалены,\nи видео придётся скачивать заново с нуля.');
      if (window.confirm(msg)) {
        Api.context_action(videoId, action, true).then(function (res2) {
          handleResult(res2, videoId, action);
        });
      }
      return;
    }
    if (action === 'show_log' && res.ok) openLog(videoId);
    if (action === 'copy_mark_error' && res.ok) {
      Dialogs.toast(I18n.t('Скопировано'));
    }
    if ((action === 'remove' || action === 'delete_file') && res.ok) {
      Store.remove(videoId);
      Toolbar.refresh();
    }
  }

  function formatLogEntry(entry) {
    if (typeof entry === 'string') return entry;
    if (!entry || typeof entry !== 'object') return '';
    var data = entry.data && typeof entry.data === 'object' ? entry.data : {};
    var text = '';
    if (entry.kind === 'mark_error') text = I18n.t('Отметка не выполнена: {}').replace('{}', data.error || '');
    else if (entry.kind === 'mark_cancelled') text = I18n.t('Отметка отменена');
    else if (entry.kind === 'error' || entry.kind === 'metadata_error'
             || entry.kind === 'probe_error') text = I18n.t('Ошибка: {}').replace('{}', data.error || '');
    else if (entry.kind === 'attempt') text = I18n.t('Попытка {}').replace('{}', data.n || 1);
    else if (entry.kind === 'retry') text = I18n.t('Автоповтор {}/{} через {} с').replace('{}', data.n || 0).replace('{}', data.max || 0).replace('{}', data.delay || 0);
    else if (entry.kind === 'completed') text = I18n.t('Загрузка завершена: попыток {}').replace('{}', data.attempts || 0);
    else if (entry.kind === 'cancelled') text = I18n.t('Отменено');
    else if (entry.kind === 'stopped') text = I18n.t('Остановлено пользователем');
    if (!text) return '';
    var stamp = Number(entry.ts) > 0 ? '[' + new Date(Number(entry.ts) * 1000).toLocaleString() + '] ' : '';
    return stamp + text;
  }

  // История ошибок: простой модальный просмотр download_log
  function openLog(videoId) {
    Api.get_task_log(videoId).then(function (lines) {
      var ov = document.getElementById('logDialog');
      var pre = document.getElementById('logText');
      pre.textContent = (lines || []).map(formatLogEntry).filter(Boolean).join('\n') || I18n.t('Ошибка');
      ov.classList.remove('hidden');
    });
  }

  document.addEventListener('click', function (e) {
    if (menuEl && !menuEl.contains(e.target)) close();
  });
  document.addEventListener('contextmenu', function (e) {
    if (menuEl && !menuEl.contains(e.target)) close();
  });

  return { open: open, close: close, runAction: run };
})();

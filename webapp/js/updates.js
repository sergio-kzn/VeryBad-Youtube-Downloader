// Обе WebView получают один и тот же снимок обновления от движка.
var Updates = (function () {
  var latest = null, pending = false;
  var t = I18n.t;

  function view(st) {
    var from = 'v' + st.current, to = 'v' + st.latest;
    var versions = from + (st.latest && (st.available || st.staged) ? ' → ' + to : '');
    var action = 'check', label, detail = '';
    if (st.status === 'checking') label = t('Проверка обновлений…');
    else if (st.status === 'downloading') {
      var bytes = st.downloaded || 0;
      label = t('Скачивание…') + ' ' + (st.total
        ? Math.min(100, Math.floor(bytes * 100 / st.total)) + '%'
        : t('{} МБ', (bytes / 1048576).toFixed(1)));
    } else if (st.status === 'preparing') label = t('Проверка и распаковка…');
    else if (st.status === 'waiting') label = t('Ожидание завершения загрузок…');
    else if (st.status === 'installing') label = t('Установка…');
    if (label) return { versions: versions, label: label, detail: '', action: '' };

    if (st.status === 'error') {
      if (st.error_stage === 'download') {
        action = 'download';
        label = t('Повторить скачивание');
        detail = t('Не удалось скачать или подготовить обновление: {}', st.error);
      } else if (st.error_stage === 'check') {
        label = t('Повторить проверку');
        detail = t('Не удалось проверить обновления: {}', st.error);
      } else {
        action = st.staged ? 'install' : 'check';
        label = st.staged ? t('Повторить установку') : t('Повторить проверку');
        detail = t('Ошибка обновления: {}', st.error);
      }
    } else if (st.staged) {
      action = 'install';
      label = t('Установить обновление');
      detail = t('Скачано обновление: {} → {}', from, to);
    } else if (st.available) {
      action = 'download';
      label = t('Обновить');
      detail = t('Обновление доступно: {} → {}', from, to);
    } else {
      label = t('Проверить обновления');
      if (st.latest) detail = t('У вас последняя версия');
    }
    return { versions: versions, action: action, label: label, detail: detail };
  }

  function paint(btn, st, item) {
    var bar = btn.id === 'versionBtn';
    var icon = btn.querySelector('.icon');
    var label = btn.querySelector(bar ? '.versionText' : '.updateActionLabel');
    var text = item.label;
    if (bar) {
      var versionOnly = item.action === 'check' && st.status !== 'error';
      text = versionOnly ? item.versions : item.versions + ' · ' + item.label;
    }
    if (label.textContent !== text) label.textContent = text;
    btn.disabled = pending || !item.action;
    icon.classList.toggle('hidden', !item.action || item.action === 'check');
    icon.querySelector('use').setAttribute('href', '#icon-' + (item.action === 'install' ? 'rotate-ccw' : 'download'));
    var title = (item.detail ? item.detail + '\n' : '') + item.label;
    if (bar) {
      btn.classList.toggle('updateReady', item.action === 'download' || item.action === 'install');
      btn.classList.toggle('checking', !item.action);
      btn.classList.toggle('updateError', st.status === 'error');
      if ((st.available || st.staged) && st.release_notes) title += '\n\n' + t('Что нового') + ':\n' + st.release_notes;
    }
    if (btn.title !== title) btn.title = title;
  }

  function render() {
    if (!latest) return;
    var item = view(latest);
    var bar = document.getElementById('versionBtn');
    if (bar) paint(bar, latest, item);
    document.querySelectorAll('.updateActionBtn').forEach(function (btn) {
      paint(btn, latest, item);
      var row = btn.parentNode;
      var result = row.querySelector('#settingsUpdateResult, #aboutUpdateStatus');
      if (result.textContent !== item.detail) result.textContent = item.detail;
      var notes = row.querySelector('.updateNotes');
      var body = notes.querySelector('pre');
      var text = latest.release_notes || '';
      if (body.textContent !== text) {
        body.textContent = text;
        notes.open = !!text;
      }
      notes.hidden = !text;
      var summary = t('Что нового') + ' · v' + (latest.staged || latest.available ? latest.latest : latest.current);
      if (notes.querySelector('summary').textContent !== summary) notes.querySelector('summary').textContent = summary;
    });
  }

  async function run(token) {
    if (pending) return;
    pending = true;
    render();
    try {
      var st = await Api.updates_state();
      receive(st);
      var action = view(st).action;
      if (!action) return;
      if (token && (action !== 'install' || !(await Api.updates_claim_prompt(token)))) return;
      var result;
      if (action === 'install') {
        if (!st.auto_install && !(await Dialogs.confirm(
          t('Обновление до v{} готово. Установить сейчас?', st.latest),
          t('Приложение закроется, обновится и запустится заново.')))) return;
        result = await Api.updates_install(st.latest);
      } else if (action === 'download') result = await Api.updates_apply();
      else result = await Api.updates_check();
      if (!result || (!result.ok && result.error !== 'busy')) throw new Error();
      receive(await Api.updates_state());
    } catch (err) {
      Dialogs.toast(t('Не удалось выполнить действие обновления'));
    } finally {
      pending = false;
      render();
    }
  }

  function receive(st) {
    if (!st || !st.current || (latest && st.seq < latest.seq)) return;
    latest = st;
    render();
    var settings = !!document.querySelector('.settingsWindow');
    if (st.prompt && st.staged && st.status === 'staged' && settings === st.settings_open
        && document.getElementById('confirmDialog').classList.contains('hidden')) run(st.prompt);
  }

  function bind(btn) {
    btn.disabled = true;
    btn.addEventListener('click', function () { run(); });
    Api.updates_state().then(receive).catch(function () {});
  }

  return { bind: bind, receive: receive };
})();

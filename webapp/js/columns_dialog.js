// Диалог настройки столбцов таблицы (волна 4b): порядок + видимость.
// Валидация на Python (normalize_columns через Api.set_table_columns);
// здесь — только чекбоксы и кнопки вверх/вниз.
var ColumnsDialog = (function () {
  var columns = []; // [{id, visible}] — локальное состояние до сохранения

  function el(id) { return document.getElementById(id); }
  function t(key) { return I18n.t(key); }

  // Метки столбцов (table_columns.py COLUMN_LABELS) —
  // только существующие i18n-ключи; для отсутствующих русский ключ через t().
  var COLUMN_LABELS = {
    preview: 'Превью',
    title: 'Название',
    channel: 'Канал',
    extra: 'Дополнительно',
    extra_short: 'Дополнительно сокр.',
    quality: 'Качество / Аудио',
    status: 'Статус',
    queue: 'Очередь',
    subtitles: 'Субтитры',
    progress: 'Прогресс',
  };

  function label(id) {
    return t(COLUMN_LABELS[id] || id);
  }

  function build() {
    var dialog = el('columnsDialog');
    if (!dialog) return;
    dialog.innerHTML = '';

    var box = document.createElement('div');
    box.className = 'dialog';

    var title = document.createElement('div');
    title.className = 'dialogTitle';
    title.textContent = t('Настроить столбцы');
    box.appendChild(title);

    var hint = document.createElement('div');
    hint.className = 'dialogText';
    hint.textContent = t('Перетащите элементы для изменения порядка.');
    box.appendChild(hint);

    var list = document.createElement('div');
    list.className = 'columnsList';
    list.id = 'columnsList';
    box.appendChild(list);

    renderList(list);

    var btnRow = document.createElement('div');
    btnRow.className = 'dialogButtons';

    var defBtn = document.createElement('button');
    defBtn.className = 'dialogBtn';
    defBtn.textContent = t('По умолчанию');
    defBtn.addEventListener('click', function () {
      Api.get_default_columns().then(function (res) {
        if (res && res.columns && res.columns.length) {
          columns = JSON.parse(JSON.stringify(res.columns));
          renderList(list);
        }
      });
    });
    btnRow.appendChild(defBtn);

    var spacer = document.createElement('span');
    spacer.className = 'toolbarSpacer';
    btnRow.appendChild(spacer);

    var cancelBtn = document.createElement('button');
    cancelBtn.className = 'dialogBtn';
    cancelBtn.textContent = t('Отмена');
    cancelBtn.addEventListener('click', close);
    var saveBtn = document.createElement('button');
    saveBtn.className = 'pasteMainButton';
    saveBtn.textContent = t('Сохранить');
    saveBtn.addEventListener('click', function () {
      Api.set_table_columns(columns.slice()).then(function () {
        close();
        Dialogs.toast(t('Настройки сохранены'));
      });
    });
    btnRow.appendChild(cancelBtn);
    btnRow.appendChild(saveBtn);
    box.appendChild(btnRow);

    dialog.appendChild(box);
  }

  function renderList(list) {
    list.textContent = '';
    columns.forEach(function (col, idx) {
      var row = document.createElement('div');
      row.className = 'columnsRow';
      row.setAttribute('draggable', 'true');
      row.setAttribute('data-id', col.id);

      var up = document.createElement('button');
      up.className = 'fluentIconButton';
      up.innerHTML = '<svg class="icon"><use href="#icon-arrow-up"></use></svg>';
      up.disabled = idx === 0;
      up.addEventListener('click', function () {
        if (idx > 0) {
          var tmp = columns[idx - 1];
          columns[idx - 1] = columns[idx];
          columns[idx] = tmp;
          renderList(list);
        }
      });

      var down = document.createElement('button');
      down.className = 'fluentIconButton';
      down.innerHTML = '<svg class="icon"><use href="#icon-arrow-down"></use></svg>';
      down.disabled = idx === columns.length - 1;
      down.addEventListener('click', function () {
        if (idx < columns.length - 1) {
          var tmp = columns[idx + 1];
          columns[idx + 1] = columns[idx];
          columns[idx] = tmp;
          renderList(list);
        }
      });

      var check = document.createElement('input');
      check.type = 'checkbox';
      check.className = 'fluentToggle';
      check.checked = !!col.visible;
      check.addEventListener('change', function () {
        col.visible = !!check.checked;
      });

      var lbl = document.createElement('span');
      lbl.className = 'columnsLabel';
      lbl.textContent = label(col.id);

      row.appendChild(up);
      row.appendChild(down);
      row.appendChild(check);
      row.appendChild(lbl);

      row.addEventListener('dragstart', function (e) {
        e.dataTransfer.setData('text/plain', String(idx));
      });
      row.addEventListener('dragover', function (e) { e.preventDefault(); });
      row.addEventListener('drop', function (e) {
        e.preventDefault();
        var from = parseInt(e.dataTransfer.getData('text/plain'), 10);
        if (isNaN(from) || from === idx) return;
        var moved = columns.splice(from, 1)[0];
        columns.splice(idx, 0, moved);
        renderList(list);
      });

      list.appendChild(row);
    });
  }

  function open() {
    Api.get_config().then(function (cfg) {
      columns = (cfg && cfg.table_columns) ? JSON.parse(JSON.stringify(cfg.table_columns)) : [];
      build();
      el('columnsDialog').classList.remove('hidden');
    });
  }

  function close() {
    el('columnsDialog').classList.add('hidden');
  }

  // init — no-op: диалог строится при первом открытии (open)
  return { init: function () {}, open: open, close: close };
})();
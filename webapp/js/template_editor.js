// Редактор шаблона имени файла (волна 4b): блоки, drag&drop, предпросмотр.
// Предпросмотр — локально в JS (замена {key} на значение), без Api.
// Метаданные (переменные, категории, сэмплы) — Api.get_template_meta().
var TemplateEditor = (function () {
  var meta = null;   // {variables: [...], categories: {...}, sample_values: {...}}
  var template = ''; // текущий шаблон
  var selectedBlock = null;

  function el(id) { return document.getElementById(id); }
  function t(key) { return I18n.t(key); }

  // Цвета категорий (зеркало _CATEGORY_COLORS template_editor.py:36-42)
  var CATEGORY_COLORS = {
    content: '#4f46e5',
    dates: '#0e7490',
    stats: '#059669',
    identity: '#b45309',
    other: '#6b7280',
  };

  // --- Предпросмотр: замена {key} на значение (порт preview_template) ---
  // meta передаётся параметром (тестируемость вне UI); по умолчанию —
  // состояние модуля, загруженное в open()
  function preview(tmpl, m) {
    m = m || meta;
    if (!m || !m.sample_values) return tmpl;
    var result = tmpl;
    Object.keys(m.sample_values).forEach(function (key) {
      result = result.replace(new RegExp('\\{' + key + '\\}', 'g'),
                               m.sample_values[key]);
    });
    return result;
  }

  // --- Неизвестные переменные (порт unknown_variables) -------------------
  function unknownVariables(tmpl, m) {
    m = m || meta;
    if (!m || !m.variables) return [];
    var known = {};
    m.variables.forEach(function (v) { known[v.key] = true; });
    var used = {};
    var re = /\{([a-z0-9_]+)\}/g;
    var match;
    while ((match = re.exec(tmpl)) !== null) used[match[1]] = true;
    return Object.keys(used).filter(function (k) { return !known[k]; });
  }

  // --- Построение UI -----------------------------------------------------
  function build() {
    var dialog = el('templateEditorDialog');
    if (!dialog) return;
    dialog.innerHTML = '';

    var box = document.createElement('div');
    box.className = 'dialog';

    var title = document.createElement('div');
    title.className = 'dialogTitle';
    title.textContent = t('Шаблон имени файла — редактор');
    box.appendChild(title);

    var hint = document.createElement('div');
    hint.className = 'dialogText';
    hint.textContent = t('Соберите шаблон из блоков — перетащите мышью или кликните');
    box.appendChild(hint);

    // Палитра блоков
    var palette = document.createElement('div');
    palette.className = 'templatePalette';
    if (meta && meta.variables) {
      meta.variables.forEach(function (v) {
        var cat = (meta.categories && meta.categories[v.key]) || 'other';
        var color = CATEGORY_COLORS[cat] || CATEGORY_COLORS.other;
        var block = document.createElement('span');
        block.className = 'templateBlock';
        block.style.background = color;
        block.setAttribute('data-key', v.key);
        block.setAttribute('draggable', 'true');
        block.textContent = '{' + v.key + '}';
        block.title = v.description;
        block.addEventListener('click', function () { insertBlock(v.key); });
        block.addEventListener('dragstart', function (e) {
          e.dataTransfer.setData('text/plain', v.key);
        });
        palette.appendChild(block);
      });
    }
    box.appendChild(palette);

    // Строка сборки
    var rowLabel = document.createElement('div');
    rowLabel.className = 'settingsLabel';
    rowLabel.textContent = t('Шаблон:');
    box.appendChild(rowLabel);

    var row = document.createElement('div');
    row.className = 'templateRow';
    row.setAttribute('data-dropzone', 'true');
    row.addEventListener('dragover', function (e) {
      e.preventDefault();
      row.classList.add('dragover');
    });
    row.addEventListener('dragleave', function () {
      row.classList.remove('dragover');
    });
    row.addEventListener('drop', function (e) {
      e.preventDefault();
      row.classList.remove('dragover');
      var key = e.dataTransfer.getData('text/plain');
      if (key) insertBlock(key);
    });
    box.appendChild(row);

    // Кнопка «+ Текст»
    var textBtn = document.createElement('button');
    textBtn.className = 'dialogBtn';
    textBtn.textContent = t('+ Текст');
    textBtn.addEventListener('click', function () {
      var text = window.prompt(t('Текст (пробелы, разделители, символы):'));
      if (text !== null) {
        template += text;
        renderRow(row);
      }
    });
    box.appendChild(textBtn);

    // Кнопки «По умолчанию» и «Очистить»
    var btnRow = document.createElement('div');
    btnRow.className = 'dialogButtons';
    var defBtn = document.createElement('button');
    defBtn.className = 'dialogBtn';
    defBtn.textContent = t('По умолчанию');
    defBtn.addEventListener('click', function () {
      template = '{author} - {title}';
      renderRow(row);
    });
    var clearBtn = document.createElement('button');
    clearBtn.className = 'dialogBtn';
    clearBtn.textContent = t('Очистить');
    clearBtn.addEventListener('click', function () {
      template = '';
      renderRow(row);
    });
    btnRow.appendChild(defBtn);
    btnRow.appendChild(clearBtn);
    box.appendChild(btnRow);

    // Предпросмотр
    var prevLabel = document.createElement('div');
    prevLabel.className = 'settingsLabel';
    prevLabel.textContent = t('Предпросмотр: {}');
    box.appendChild(prevLabel);

    var prev = document.createElement('div');
    prev.className = 'templatePreview';
    prev.id = 'templatePreview';
    box.appendChild(prev);

    // Предупреждение о неизвестных переменных
    var warn = document.createElement('div');
    warn.className = 'settingsWarning hidden';
    warn.id = 'templateWarning';
    box.appendChild(warn);

    // Кнопки Сохранить/Отмена
    var saveRow = document.createElement('div');
    saveRow.className = 'dialogButtons';
    var cancelBtn = document.createElement('button');
    cancelBtn.className = 'dialogBtn';
    cancelBtn.textContent = t('Отмена');
    cancelBtn.addEventListener('click', close);
    var saveBtn = document.createElement('button');
    saveBtn.className = 'pasteMainButton';
    saveBtn.textContent = t('Сохранить');
    saveBtn.addEventListener('click', function () {
      var input = document.querySelector('[data-key="filename_template"]');
      if (input) input.value = template;
      close();
    });
    saveRow.appendChild(cancelBtn);
    saveRow.appendChild(saveBtn);
    box.appendChild(saveRow);

    dialog.appendChild(box);
    renderRow(row);
  }

  function renderRow(row) {
    if (!row) row = document.querySelector('.templateRow');
    if (!row) return;
    row.textContent = '';
    var parts = template.match(/\{[a-z0-9_]+\}|[^{]+/g) || [];
    if (!parts.length) {
      var empty = document.createElement('span');
      empty.className = 'templateEmpty';
      empty.textContent = t('Перетащите блоки сюда или кликните по ним…');
      row.appendChild(empty);
    }
    parts.forEach(function (part, idx) {
      var m = part.match(/^\{([a-z0-9_]+)\}$/);
      if (m && meta && meta.variables) {
        var known = meta.variables.some(function (v) { return v.key === m[1]; });
        if (known) {
          var cat = (meta.categories && meta.categories[m[1]]) || 'other';
          var color = CATEGORY_COLORS[cat] || CATEGORY_COLORS.other;
          var block = document.createElement('span');
          block.className = 'templateBlock';
          block.style.background = color;
          block.textContent = part;
          block.title = part;

          var leftBtn = document.createElement('button');
          leftBtn.className = 'fluentIconButton templateMoveBtn';
          leftBtn.innerHTML = '<svg class="icon"><use href="#icon-arrow-left"></use></svg>';
          leftBtn.disabled = idx === 0;
          leftBtn.addEventListener('click', function (e) {
            e.stopPropagation();
            if (idx > 0) moveBlock(idx, -1);
          });

          var rightBtn = document.createElement('button');
          rightBtn.className = 'fluentIconButton templateMoveBtn';
          rightBtn.innerHTML = '<svg class="icon"><use href="#icon-arrow-right"></use></svg>';
          rightBtn.disabled = idx === parts.length - 1;
          rightBtn.addEventListener('click', function (e) {
            e.stopPropagation();
            if (idx < parts.length - 1) moveBlock(idx, 1);
          });

          block.appendChild(leftBtn);
          block.appendChild(rightBtn);

          block.addEventListener('dblclick', function () {
            template = template.replace(part, '');
            renderRow(row);
          });
          row.appendChild(block);
          return;
        }
      }
      var text = document.createElement('span');
      text.className = 'templateText';
      text.textContent = part;
      row.appendChild(text);
    });
    // Предпросмотр + предупреждение
    var prev = el('templatePreview');
    if (prev) prev.textContent = preview(template);
    var warn = el('templateWarning');
    if (warn) {
      var unknown = unknownVariables(template);
      if (unknown.length) {
        warn.textContent = t('Неизвестные переменные шаблона: {}', unknown.join(', '));
        warn.classList.remove('hidden');
      } else {
        warn.classList.add('hidden');
      }
    }
  }

  function partsOf(tmpl) {
    return tmpl.match(/\{[a-z0-9_]+\}|[^{]+/g) || [];
  }

  function movePart(tmpl, idx, dir) {
    var parts = partsOf(tmpl);
    if (idx < 0 || idx >= parts.length) return tmpl;
    var target = idx + dir;
    if (target < 0 || target >= parts.length) return tmpl;
    var tmp = parts[idx];
    parts[idx] = parts[target];
    parts[target] = tmp;
    return parts.join('');
  }

  function moveBlock(idx, dir) {
    template = movePart(template, idx, dir);
    renderRow();
  }

  function insertBlock(key) {
    template += '{' + key + '}';
    renderRow();
  }

  function open() {
    var input = document.querySelector('[data-key="filename_template"]');
    template = input ? input.value : '';
    if (!meta) {
      Api.get_template_meta().then(function (m) {
        meta = m;
        build();
        el('templateEditorDialog').classList.remove('hidden');
      });
    } else {
      build();
      el('templateEditorDialog').classList.remove('hidden');
    }
  }

  function close() {
    el('templateEditorDialog').classList.add('hidden');
  }

  function init() {
    // Диалог создаётся при первом открытии
  }

  return {
    init: init, open: open, close: close,
    // экспорт для изолированных зондов (node): логика без UI
    _preview: preview, _unknownVariables: unknownVariables,
    _movePart: movePart, _partsOf: partsOf
  };
})();

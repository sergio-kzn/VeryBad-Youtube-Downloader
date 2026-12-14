// Таблица задач (порт табличного вида web UI, колонки из config.table_columns).
// Сортировка — порт _sort_key_for_task (web UI:9291); сохранение через
// Api.set_table_sort. Ячейки 3b текстовые (полная длина — фаза 4).
var Table = (function () {
  var LABELS = {
    preview: 'Превью', title: 'Название', channel: 'Канал',
    extra: 'Дополнительно', extra_short: 'Дополнительно сокр.',
    quality: 'Качество / Аудио', status: 'Статус', queue: 'Очередь',
    subtitles: 'Субтитры', progress: 'Прогресс',
  };
  var columns = [];                 // видимые колонки в сохранённом порядке
  var sort = { column: '', order: 'asc' };
  var root = null;

  function configure(cfg) {
    if (!cfg) return;
    var cols = cfg.table_columns || [];
    columns = cols.filter(function (c) { return c && c.visible !== false; })
      .map(function (c) { return c.id; })
      .filter(function (id) { return LABELS[id]; });
    if (!columns.length) columns = ['title', 'status', 'progress'];
    var s = cfg.table_sort || {};
    sort = { column: s.column || '', order: s.order === 'desc' ? 'desc' : 'asc' };
  }

  // Порт _sort_key_for_task (web UI:9291-9337)
  function sortKey(t, col) {
    if (col === 'title') return (t.title || '').toLowerCase();
    if (col === 'channel') return (t.author || '').toLowerCase();
    if (col === 'quality') {
      var q = t.selected_quality || '';
      var a = t.selected_audio_language || '';
      return (q + '|' + a).toLowerCase();
    }
    if (col === 'status') {
      var order = { downloading: 0, merging: 1, retrying: 2, waiting_live: 3,
                    paused: 5, error: 6, completed: 7, cancelled: 8, fetching: 9 };
      if (t.status === 'pending') return t.queued ? 4 : 5;
      return order[t.status] !== undefined ? order[t.status] : 99;
    }
    if (col === 'progress') return parseFloat(t.progress) || 0;
    if (col === 'extra' || col === 'extra_short')
      return [parseInt(t.duration, 10) || 0, parseInt(t.view_count, 10) || 0];
    if (col === 'preview')
      return [t.thumbnail ? 0 : 1, (t.title || '').toLowerCase()];
    if (col === 'queue') {
      var pos = parseInt(t.queue_position, 10) || 0;
      return pos > 0 ? [0, pos] : [1, 0];
    }
    if (col === 'subtitles') {
      var downloaded = parseInt(t.subtitles_downloaded, 10) || 0;
      var available = parseInt(t.subtitles_available, 10) || 0;
      if (downloaded > 0) return [0, -downloaded];
      if (available > 0) return [1, -available];
      return [2, 0];
    }
    return 0;
  }

  // Пустой column = порядок словаря engine.tasks (порядок прихода снапшота)
  function orderedTasks() {
    var list = Store.tasks();
    if (!sort.column) return list;
    var col = sort.column;
    list.sort(function (a, b) {
      var ka = sortKey(a, col), kb = sortKey(b, col);
      var cmp;
      if (Array.isArray(ka) || Array.isArray(kb)) {
        ka = Array.isArray(ka) ? ka : [ka];
        kb = Array.isArray(kb) ? kb : [kb];
        for (var i = 0; i < Math.max(ka.length, kb.length); i++) {
          var x = ka[i] || 0, y = kb[i] || 0;
          if (x < y) { cmp = -1; break; }
          if (x > y) { cmp = 1; break; }
          cmp = 0;
        }
      } else {
        cmp = ka < kb ? -1 : (ka > kb ? 1 : 0);
      }
      return sort.order === 'desc' ? -cmp : cmp;
    });
    return list;
  }

  function el(tag, cls) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    return e;
  }
  function icon(name) {
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'icon');
    var use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', '#icon-' + name);
    svg.appendChild(use);
    return svg;
  }

  function ensureBuilt() {
    if (root && root.parentNode) return;
    var list = document.getElementById('taskList');
    // Удалить только корень таблицы (в т.ч. сироту после applyI18n),
    // не трогая DOM карточек
    var old = list.querySelector('table.taskTable');
    if (old) old.remove();
    list.className = 'taskList tableMode';
    root = el('table', 'taskTable');
    var thead = el('thead');
    var hr = el('tr');
    columns.forEach(function (cid) {
      var th = el('th');
      th.textContent = I18n.t(LABELS[cid]);
      th.setAttribute('data-col', cid);
      if (sort.column === cid) {
        th.classList.add('sorted');
        th.appendChild(icon(sort.order === 'asc' ? 'arrow-up' : 'arrow-down'));
      }
      if (cid === 'preview') th.classList.add('colPreview');
      th.addEventListener('click', function () { onHeaderClick(cid); });
      hr.appendChild(th);
    });
    thead.appendChild(hr);
    root.appendChild(thead);
    root.appendChild(el('tbody'));
    list.appendChild(root);
  }

  function onHeaderClick(cid) {
    if (sort.column === cid) {
      sort.order = sort.order === 'asc' ? 'desc' : 'asc';
    } else {
      sort.column = cid;
      sort.order = 'asc';
    }
    Api.set_table_sort(sort.column, sort.order);
    if (root && root.parentNode) root.remove();
    root = null;
    render(Toolbar.searchQuery(), Toolbar.filterKey());
  }

  // Текст ячейки «Субтитры» (3b): скачано: N / Доступно: N языков / Нет
  function subtitlesText(t) {
    var downloaded = parseInt(t.subtitles_downloaded, 10) || 0;
    var available = parseInt(t.subtitles_available, 10) || 0;
    if (downloaded > 0) return I18n.t('скачано') + ': ' + downloaded;
    if (available > 0) return I18n.t('Доступно: {} языков').replace('{}', available);
    return I18n.t('Нет');
  }

  // === Задача 1: ячейка «Дополнительно» — две строки ===
  // Строка 1: длительность (как сейчас, extraText).
  // Строка 2 (muted, класс cellExtraMeta): 1,2 млн просмотров · 830 · 45 комм.
  // Описание — в тултипе (extraTooltip), НЕ в ячейку.
  // === Задача 8: инлайн-выбор качества прямо в ячейке ===
  // Порт _show_quality_menu (web UI:7206-7271): «Лучшее доступное»,
  // качества с размерами, «Только аудио» → Api.set_quality.
  // Пока качеств нет (fetching) — текст «Получаем качества…».
  function qualitySelect(t) {
    var qs = t.qualities || [];
    var cur = t.selected_quality || '';
    var sel = el('select', 'cellQualitySelect');
    var best = el('option');
    best.value = '';
    best.textContent = I18n.t('Лучшее доступное');
    sel.appendChild(best);
    qs.forEach(function (q) {
      var o = el('option');
      o.value = q.quality;
      o.textContent = q.quality + (q.size ? '  (' + q.size + ')' : '');
      sel.appendChild(o);
    });
    var ao = el('option');
    ao.value = '__audio_only__';
    ao.textContent = I18n.t('Только аудио');
    sel.appendChild(ao);
    sel.value = cur || '';
    sel.addEventListener('change', function (e) {
      e.stopPropagation();
      Api.set_quality(t.video_id, sel.value).then(function (res) {
        if (res && res.ok) Dialogs.toast(I18n.t('Качество изменено'));
      });
    });
    // Клик/нажатие не должны выделять строку (паттерн table.js:158, 502-503)
    sel.addEventListener('click', function (e) { e.stopPropagation(); });
    return sel;
  }

  // Колонка «Качество / Аудио»: две строки, тексты приходят готовыми
  // с сервера (порт _row_data); клик по строке — диалог выбора (fallback
  // контекстного меню), инлайн-select — основной способ выбора.
  function qualityCell(td, t) {
    td.textContent = '';
    var qs = t.qualities || [];
    var status = t.status || '';
    var selectable = qs.length > 0 && !t.quality_refresh_pending;
    if (t.quality_clickable && selectable) {
      // Инлайн-select вместо диалога
      td.appendChild(qualitySelect(t));
    } else {
      var q = el('div', 'cellQuality' + (t.quality_clickable ? ' clickable' : ''));
      q.textContent = t.quality_display || '—';
      if (t.quality_tip) q.title = t.quality_tip;
      if (t.quality_clickable) {
        q.addEventListener('click', function (e) {
          e.stopPropagation();
          Dialogs.showQuality(t.video_id);
        });
      }
      td.appendChild(q);
      // Пока качеств нет — приглушённый текст вместо «непонятно, что делать»
      if (status === 'fetching' && !qs.length) {
        var hint = el('div', 'cellQualityHint');
        hint.textContent = I18n.t('Получаем качества…');
        td.appendChild(hint);
      }
    }
    if (t.audio_display) {
      // === Задача 9: инлайн-выбор аудиодорожки (2-я строка ячейки) ===
      // >1 дорожки → select; ≤1 — текст как раньше. Для completed смена
      // дорожки → подтверждение (логика dialogs.js:59-69).
      var tracks = t.audio_tracks || [];
      var curAudio = t.selected_audio_language || t.audio_only_lang || '';
      if (t.audio_clickable && tracks.length > 1) {
        var sel = el('select', 'cellAudioSelect');
        tracks.forEach(function (trk) {
          var o = el('option');
          o.value = trk.code;
          o.textContent = trk.name || trk.code;
          sel.appendChild(o);
        });
        sel.value = curAudio || '';
        sel.addEventListener('change', function (e) {
          e.stopPropagation();
          applyAudioLang(t, sel.value, sel);
        });
        sel.addEventListener('click', function (e) { e.stopPropagation(); });
        td.appendChild(sel);
      } else {
        var a = el('div', 'cellAudio' + (t.audio_clickable ? ' clickable' : ''));
        a.textContent = t.audio_display;
        if (t.audio_tip) a.title = t.audio_tip;
        if (t.audio_clickable) {
          a.addEventListener('click', function (e) {
            e.stopPropagation();
            Dialogs.showAudio(t.video_id);
          });
        }
        td.appendChild(a);
      }
    }
  }

  // Доступная дорожка выбирается до загрузки; завершённые показывают список.
  function applyAudioLang(t, code, sel) {
    Api.set_audio_lang(t.video_id, code).then(function (res) {
      if (res && res.ok) Dialogs.toast(I18n.t('Аудиодорожка изменена'));
    });
  }

  function extraMetaText(t) {
    var views = t.view_count ? Number(t.view_count).toLocaleString() : '';
    var likes = t.like_count ? Number(t.like_count).toLocaleString() : '';
    var parts = [];
    if (views) parts.push(views + I18n.t(' просмотров'));
    if (likes) parts.push(likes + I18n.t(' лайков'));
    return parts.join(I18n.t(' · ')) || '—';
  }

  // CSS-класс для второй строки уже добавлен в fluent.css (см. задача 1)

  // === Субтитры в ячейке таблицы ===
  // Состояния: скачанные (счётчик), доступные (компактный select + «Скачать»),
  // «Нет» + ссылка «Получить (VOT)» при vot_enabled.
  // Список языков лениво через Api.get_subtitles; кэш в Table по video_id.
  var subsLangCache = new Map();   // video_id -> {key, res}
  var subsLangInflight = new Map(); // video_id -> Promise (дедуп запросов)

  function subsCacheKey(t) {
    // Инвалидация по счётчикам из снапшота
    return (t.subtitles_downloaded || 0) + ':' + (t.subtitles_available || 0);
  }

  function subsFetch(videoId) {
    if (subsLangInflight.has(videoId)) return subsLangInflight.get(videoId);
    var p = Api.get_subtitles(videoId).then(function (res) {
      subsLangInflight.delete(videoId);
      return res;
    }).catch(function () {
      subsLangInflight.delete(videoId);
      return null;
    });
    subsLangInflight.set(videoId, p);
    return p;
  }

  // Гейт VOT (контекстное меню webapp_bridge.py:1500-1503): не live,
  // не копия «::», метаданные получены, не subtitles_only
  function subsVotAllowed(t) {
    return !!t.vot_enabled && !t.subtitles_only &&
      t.status !== 'fetching' && t.video_id.indexOf('::') < 0 && !t.is_live;
  }

  function subtitlesCell(td, t) {
    td.textContent = '';
    var downloaded = parseInt(t.subtitles_downloaded, 10) || 0;
    var available = parseInt(t.subtitles_available, 10) || 0;

    // 1) Скачанные — счётчик
    if (downloaded > 0) {
      var cnt = el('div', 'cellSubsCount');
      cnt.textContent = I18n.t('скачано') + ': ' + downloaded;
      td.appendChild(cnt);
    }

    // 2) Доступные (не subtitles_only) — компактный select + «Скачать»
    if (available > 0 && !t.subtitles_only) {
      var row = el('div', 'cellSubsRow');
      var sel = el('select', 'cellSubsCombo');
      var fetched = subsLangCache.get(t.video_id);
      // Неудача загрузки кэшируется на 30 с — иначе ретрай-петля до 5 Гц
      var failFresh = fetched && fetched.failAt && (Date.now() - fetched.failAt < 30000);
      var loaded = fetched && fetched.key === subsCacheKey(t) && (fetched.res || failFresh);
      if (loaded) {
        fillSubsOptions(sel, t, fetched.res);
        sel.value = pickedSubsCode(sel, t);
      } else {
        // Ленивая загрузка списка: пустой пункт, наполнится по приходе данных
        var empty = el('option');
        empty.value = '';
        empty.textContent = I18n.t('Загрузка…');
        sel.appendChild(empty);
        sel.disabled = true;
        subsFetch(t.video_id).then(function (res) {
          var entry = { key: subsCacheKey(t), res: res };
          if (!res) entry.failAt = Date.now();
          subsLangCache.set(t.video_id, entry);
          // Перерисовать ячейку целиком, когда данные пришли
          Table.render(Toolbar.searchQuery(), Toolbar.filterKey());
        });
      }
      sel.addEventListener('change', function (e) { e.stopPropagation(); });
      sel.addEventListener('click', function (e) { e.stopPropagation(); });
      row.appendChild(sel);
      var btn = el('button', 'tableLink cellSubsBtn');
      btn.type = 'button';
      btn.textContent = I18n.t('Скачать');
      btn.addEventListener('click', function (e) {
        e.stopPropagation();
        var code = sel.value;
        if (!code) return;
        Api.download_subtitles(t.video_id, code).then(function (r) {
          if (r && r.ok) {
            Dialogs.toast(I18n.t('Субтитры добавлены в очередь'));
            Toolbar.refresh();
          } else {
            Dialogs.toast((r && r.error) || I18n.t('Ошибка'));
          }
        });
      });
      td.appendChild(row);
      td.appendChild(btn);
    }

    // 3) 0/0 — «Нет» + ссылка «Получить (VOT)»
    if (downloaded === 0 && available === 0) {
      var none = el('div', 'cellSubsNone');
      none.textContent = I18n.t('Нет');
      td.appendChild(none);
      if (subsVotAllowed(t)) {
        td.appendChild(linkBtn('Получить (VOT)', function () {
          Api.download_subtitles_vot(t.video_id).then(function (r) {
            if (r && r.ok) {
              Dialogs.toast(I18n.t('Субтитры добавлены в очередь'));
              Toolbar.refresh();
            } else {
              Dialogs.toast((r && r.error) || I18n.t('Ошибка'));
            }
          });
        }));
      }
    }
  }

  function fillSubsOptions(sel, t, res) {
    sel.textContent = '';
    sel.disabled = false;
    if (!res || !res.ok) return;
    var langs = res.downloaded || {};
    (res.available || []).forEach(function (opt) {
      var o = el('option');
      o.value = opt.code;
      var label = opt.name || opt.code;
      if (opt.auto) label += I18n.t(' (авто)');
      if (langs[opt.code]) label += I18n.t(' — скачано');
      o.textContent = label;
      sel.appendChild(o);
    });
  }

  // Текущий выбор: скачанный язык, preferred_language или первый доступный
  function pickedSubsCode(sel, t) {
    var res = (subsLangCache.get(t.video_id) || {}).res || {};
    var codes = Array.prototype.map.call(sel.options, function (o) {
      return o.value;
    });
    if (res.selected && codes.indexOf(res.selected) >= 0) return res.selected;
    if (res.preferred) {
      var preferred = String(res.preferred).toLowerCase();
      var match = codes.find(function (code) {
        code = String(code || '').toLowerCase();
        return code === preferred || code.indexOf(preferred + '-') === 0
          || preferred.indexOf(code + '-') === 0;
      });
      if (match) return match;
    }
    return codes[0] || '';
  }

  function extraText(t) {
    var d = Cards.fmtDuration(t.duration);
    return d || '—';
  }

  // Тултип ячейки «Дополнительно»: просмотры/лайки/комментарии/описание
  // (порт web-app-колонки «Дополнительно», web UI 1750-1831)
  function extraTooltip(t) {
    if (!t.extra_info_loaded) return '';
    var lines = [];
    var d = Cards.fmtDuration(t.duration);
    if (d) lines.push(d);
    if (t.view_count)
      lines.push(I18n.t('Просмотры') + ': ' + Number(t.view_count).toLocaleString());
    if (t.like_count)
      lines.push(I18n.t('Лайки') + ': ' + Number(t.like_count).toLocaleString());
    if (t.comment_count)
      lines.push(I18n.t('Комментарии') + ': ' + Number(t.comment_count).toLocaleString());
    if (t.description) {
      if (lines.length) lines.push('');
      lines.push(t.description);
    }
    return lines.join('\n');
  }

  // Сокращение посередине (порт web UI 2369-2373)
  function elideMiddle(s, maxLen) {
    s = String(s || '');
    if (s.length <= maxLen) return s;
    var keep = Math.floor((maxLen - 3) / 2);
    return s.slice(0, keep) + '...' + s.slice(s.length - keep);
  }

  // Порт format_subscriber_count (card view 250-271)
  function fmtSubs(count) {
    var n = parseInt(count, 10) || 0;
    if (n <= 0) return '';
    function fmt(x) {
      return (Math.round(x * 10) / 10).toFixed(1).replace('.', ',');
    }
    if (n >= 1000000)
      return I18n.t('{} млн подписчиков').replace('{}', fmt(n / 1000000));
    if (n >= 1000) {
      var k = fmt(n / 1000);
      if (k === '1000,0') return I18n.t('1,0 млн подписчиков');
      return I18n.t('{} тыс. подписчиков').replace('{}', k);
    }
    return I18n.t('{} подписчиков').replace('{}', String(n));
  }

  // Порт _fmt_elapsed (web UI:2737): «ч:мм:сс»
  function fmtClock(sec) {
    var total = Math.max(0, Math.floor(sec || 0));
    var m = Math.floor(total / 60), s = total % 60;
    var h = Math.floor(m / 60); m = m % 60;
    return h + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
  }

  function pLine(td, text, cls) {
    var d = el('div', cls || 'pLine');
    d.textContent = text;
    td.appendChild(d);
    return d;
  }

  function probeLine(td, text) {
    var full = String(text || '');
    var limit = 80;
    var chars = Array.from(full);
    var shown = full;
    if (chars.length > limit) {
      var words = full.trim().split(/\s+/).filter(Boolean);
      shown = '';
      while (words.length) {
        var candidate = (shown ? shown + ' ' : '') + words[0];
        if (Array.from(candidate + '…').length > limit) break;
        shown = candidate;
        words.shift();
      }
      if (!shown) {
        // Один токен длиннее строки: режем только по code point.
        var first = words[0] || full;
        shown = Array.from(first).slice(0, limit - 1).join('');
      }
      shown += '…';
    }
    var line = pLine(td, shown, 'pDim');
    line.title = full;
    return line;
  }

  // HTML-полоса прогресса (не текстовые █░)
  function pBar(pct) {
    var w = el('div', 'pbar');
    var f = el('div', 'pbarFill');
    f.style.width = Math.max(0, Math.min(100, pct || 0)) + '%';
    w.appendChild(f);
    return w;
  }

  // Порт _stats_line (web UI:2744): «ч:мм:сс · попытка N»
  function statsLine(t) {
    return I18n.t('{} · попытка {}')
      .replace('{}', fmtClock(t.elapsed))
      .replace('{}', parseInt(t.attempt_count, 10) || 0);
  }

  // Строка сегмента: имя + мини-бар + процент (+ байты у текущего)
  function segRow(name, pct, downloaded, total) {
    var row = el('div', 'segRow');
    var n = el('span', 'segName');
    n.textContent = name;
    row.appendChild(n);
    var b = el('div', 'segBar');
    var f = el('div', 'segFill');
    f.style.width = Math.max(0, Math.min(100, pct || 0)) + '%';
    b.appendChild(f);
    row.appendChild(b);
    var info = Math.round(pct) + '%';
    if (downloaded || total)
      info += ' · ' + Cards.formatSize(downloaded) + '/' + Cards.formatSize(total);
    var s = el('span', 'segInfo');
    s.textContent = info;
    row.appendChild(s);
    return row;
  }

  // Порт _build_progress_lines (web UI:2650-2734)
  function progressCell(td, t) {
    td.textContent = '';
    var status = t.status;
    var pct = t.progress || 0;

    if (status === 'waiting_live') {
      var liveLeft = Math.max(0, Math.floor((t.live_check_at || 0) - Date.now() / 1000));
      pLine(td, I18n.t('Онлайн-трансляция — ждём окончания эфира'));
      pLine(td, I18n.t('Проверка через {} с. Запись начнётся автоматически, как только эфир завершится')
        .replace('{}', liveLeft), 'pDim');
    } else if (status === 'retrying' && t.retry_phase === 'waiting') {
      // Ожидание между автоповторами: ошибка + отсчёт, вместо баров
      pLine(td, String(t.last_error || I18n.t('Произошла ошибка')).slice(0, 120), 'pDim');
      var until = (t.retry_waiting_until || 0) * 1000;
      var waitLeft = until > 0 ? Math.max(0, Math.floor((until - Date.now()) / 1000)) : 0;
      pLine(td, I18n.t('Ждём {}с — повтор {}')
        .replace('{}', waitLeft)
        .replace('{}', parseInt(t.retry_attempt, 10) || 0), 'pDim');
      pLine(td, statsLine(t), 'pDim');
      pLine(td, I18n.t('Общее: {:.0f}%').replace('{:.0f}', Math.round(pct)));
    } else {
      if (t.media_stage) {
        pLine(td, t.media_stage);
        if (t.total_bytes && t.video_id.endsWith('::repair'))
          pLine(td, Cards.formatSize(t.downloaded_bytes || 0) + ' / ' + Cards.formatSize(t.total_bytes), 'pDim');
      }
      // Заголовок: общий процент + полоса
      if (status === 'paused')
        pLine(td, I18n.t('Пауза — общее {:.0f}%').replace('{:.0f}', Math.round(pct)));
      else if (t.is_merging)
        pLine(td, I18n.t('Объединение видео и аудио… {:.0f}%')
          .replace('{:.0f}', Math.round(t.merge_progress || 0)));
      else
        pLine(td, I18n.t('Общее: {:.0f}%').replace('{:.0f}', Math.round(pct)));
      td.appendChild(pBar(pct));

      // Сегменты (видео/аудио) — только когда их больше одного
      var segCount = parseInt(t.segment_count, 10) || 0;
      if (segCount > 1) {
        var segNames = [I18n.t('Видео'), I18n.t('Аудио')];
        var cur = parseInt(t.segment_current, 10) || 0;
        for (var i = 0; i < segCount; i++) {
          var sp, dl = 0, tot = 0;
          if (i < cur) sp = 100;
          else if (i === cur) {
            sp = t.segment_progress || 0;
            dl = parseInt(t.segment_downloaded, 10) || 0;
            tot = parseInt(t.segment_total, 10) || 0;
          } else sp = 0;
          td.appendChild(segRow(segNames[i] || ('#' + (i + 1)), sp, dl, tot));
        }
      }

      if (t.is_merging) pLine(td, I18n.t('Слияние через ffmpeg…'), 'pDim');
      if (status === 'retrying' && t.retry_phase === 'downloading')
        pLine(td, I18n.t('Повтор {} — докачка с места')
          .replace('{}', parseInt(t.retry_attempt, 10) || 0), 'pDim');

      // Скорость · осталось · ETA
      if ((status === 'downloading' || status === 'retrying') && !t.is_merging) {
        var bits = [];
        if (t.speed) bits.push(Cards.formatSize(t.speed) + I18n.t('/с'));
        var left = (parseInt(t.total_bytes, 10) || 0) - (parseInt(t.downloaded_bytes, 10) || 0);
        if (left > 0) bits.push(I18n.t('Осталось: {}').replace('{}', Cards.formatSize(left)));
        bits.push(t.eta_seconds ? Cards.fmtEta(t.eta_seconds) : '--:--');
        pLine(td, bits.join(' · '), 'pDim');
      }

      // Статистика: время и попытка
      if (status === 'downloading' || status === 'retrying' || status === 'paused')
        pLine(td, statsLine(t), 'pDim');

      if (status === 'paused')
        pLine(td, I18n.t('Загрузка остановлена — можно продолжить.'), 'pDim');
    }

    // Строки отметки просмотра — под основным прогрессом
    if (t.marking_youtube) {
      var left2 = parseInt(t.marking_left, 10) || 0;
      var stage = t.marking_stage
        ? I18n.t('Отметка просмотра на YouTube — {}', t.marking_stage)
        : I18n.t('Отметка просмотра на YouTube (~{} с)', left2);
      pLine(td, stage, 'pDim');
    } else if (t.watched_on_youtube) {
      var acc = t.watched_account && t.watched_account !== t.author
        ? t.watched_account : '';
      pLine(td, acc ? I18n.t('Просмотрено на YouTube ({})', acc)
                    : I18n.t('Просмотрено на YouTube'), 'pDim');
    } else if (t.mark_error && !t.mark_cancelled) {
      pLine(td, I18n.t('Отметка не выполнена: {}', t.mark_error), 'pDim');
    } else if (t.mark_cancelled) {
      pLine(td, I18n.t('Отметка отменена'), 'pDim');
    }
    if (t.repair_feedback_code === 'repair_failed')
      pLine(td, I18n.t('Исправление не завершилось. Повторите «Исправить»: задача ремонта сохранена для повтора.'), 'pDim');
    // Результат проверки — под основным прогрессом, как в web-app.
    if (t.probe_state === 'checking') {
      probeLine(td, t.probe_text || I18n.t('Проверяем файл…'));
    } else if ((t.probe_state === 'ok' || t.probe_state === 'error') && t.probe_text) {
      probeLine(td, t.probe_text);
    }
    // Ссылки под процентом: «Исправить» / «Отменить удаление»
    if (t.probe_repairable && t.status === 'completed') {
      td.appendChild(el('br'));
      td.appendChild(linkBtn('Исправить', function () {
        Api.context_action(t.video_id, 'probe_repair').then(function (res) {
          if (res && !res.ok && res.code === 'needs_repair_confirm') {
            Dialogs.showRepairPlan(t.video_id, res);
          } else if (res && !res.ok) {
            Dialogs.showRepairError(res.code);
          }
        });
      }));
    }
    if (t.deletion_queued) {
      td.appendChild(el('br'));
      td.appendChild(linkBtn('Отменить удаление', function () {
        Api.context_action(t.video_id, 'cancel_deletion');
      }));
    }
  }

  function linkBtn(text, cb) {
    var b = el('button', 'tableLink');
    b.type = 'button';
    b.textContent = I18n.t(text);
    b.addEventListener('click', function (e) {
      e.stopPropagation();
      cb();
    });
    return b;
  }

  // === Задача 2: дифф-обновление ячеек ===
  // Каждая td хранит сигнатуру своих данных (td._sig): при неизменных
  // данных ячейка и её <img> не пересоздаются — это убирает мигание
  // превью/аватара и лишние layout-ы на 5-Гц тиках снапшота.
  function sameSig(td, sig) {
    if (td._sig === sig) return true;
    td._sig = sig;
    return false;
  }

  function extraCell(td, t, cid) {
    var sig = [t.duration, t.view_count, t.like_count, t.comment_count,
               t.extra_info_loaded, t.description, t.description_preview].join('\u0001');
    if (sameSig(td, sig)) return;
    td.textContent = '';
    var duration = el('div', 'cellExtraDuration');
    duration.textContent = extraText(t);
    td.appendChild(duration);
    if (cid === 'extra') {
      var metaTd = el('div', 'cellExtraMeta');
      var stats = el('span');
      stats.textContent = extraMetaText(t);
      metaTd.appendChild(stats);
      if (t.comment_count) {
        var comments = linkBtn(I18n.t('{} комментариев').replace('{}',
          Number(t.comment_count).toLocaleString()), function () {
          Api.open_video_comments(t.video_id);
        });
        comments.classList.add('cellCommentsLink');
        metaTd.appendChild(comments);
      }
      td.appendChild(metaTd);
      if (t.description_preview) {
        var description = el('button', 'cellDescription');
        description.type = 'button';
        description.textContent = t.description_preview;
        description.title = I18n.t('Открыть полное описание');
        description.addEventListener('click', function (e) {
          e.stopPropagation();
          Dialogs.showDescription(t.video_id);
        });
        td.appendChild(description);
      }
    }
    var tip = extraTooltip(t);
    if (tip) td.title = tip;
    else td.removeAttribute('title');
  }

  var CELL_UPDATERS = {
    preview: function (td, t) {
      var sig = [t.thumbnail, JSON.stringify(t.thumbnail_variants || []),
        t.selected_thumbnail_variant].join('\u0001');
      if (sameSig(td, sig)) return;
      td.textContent = '';
      if (t.thumbnail) {
        var img = el('img', 'tablePreview');
        img.loading = 'lazy';
        img.alt = '';
        img.onerror = function () { img.src = t.thumbnail; };
        Api.get_thumbnail(t.video_id).then(function (src) {
          img.src = src || t.thumbnail;
        });
        td.appendChild(img);
        td.classList.add('cellPreviewClickable');
        td.title = I18n.t('Открыть галерею превью');
        td.onclick = function (e) {
          e.stopPropagation();
          Dialogs.showThumbnailGallery(t.video_id);
        };
      } else {
        td.classList.remove('cellPreviewClickable');
        td.onclick = null;
        td.appendChild(icon('file-video'));
      }
    },
    title: function (td, t) {
      var sig = [t.title, t.status, t.file_path, t.file_missing].join('\u0001');
      if (sameSig(td, sig)) return;
      td.textContent = t.title || t.video_id;
      td.title = t.title || '';
      td.className = 'cellTitle';
      // Вторая строка: путь к файлу (только для завершённых)
      if (t.status === 'completed') {
        if (t.file_path) {
          var fp = el('div', 'cellFilePath');
          fp.textContent = elideMiddle(t.file_path, 70);
          fp.title = t.file_path;
          td.appendChild(fp);
        } else if (t.file_missing) {
          var miss = el('div', 'cellFilePath');
          miss.textContent = I18n.t('(файл удалён с диска)');
          td.appendChild(miss);
        }
      }
    },
    channel: function (td, t) {
      var sig = [t.author, t.channel_url, t.channel_avatar_url,
                 t.subscriber_count].join('\u0001');
      if (sameSig(td, sig)) return;
      td.textContent = '';
      var wrap = el('div', 'cellChannel');
      var av = el('div', 'channelAvatar');
      av.title = t.channel_url || '';
      av.appendChild(icon('user'));
      if (t.channel_avatar_url || t.channel_url) {
        Api.get_channel_avatar(t.video_id).then(function (src) {
          function loadImage(url, allowFallback) {
            if (!url) return;
            var avImg = el('img', 'channelAvatarImg');
            avImg.alt = '';
            avImg.onload = function () {
              av.textContent = '';
              av.appendChild(avImg);
            };
            avImg.onerror = function () {
              if (allowFallback && t.channel_avatar_url &&
                  url !== t.channel_avatar_url)
                loadImage(t.channel_avatar_url, false);
            };
            avImg.src = url;
          }
          loadImage(src, true);
        });
      }
      var chText = el('div', 'channelText');
      var name = el('div', 'channelName');
      name.textContent = t.author || '';
      name.title = t.channel_url || '';
      function channelAnchor(content, className) {
        if (!t.channel_url) return content;
        var anchor = el('a', className);
        anchor.href = t.channel_url;
        anchor.target = '_blank';
        anchor.rel = 'noopener noreferrer';
        anchor.addEventListener('click', function (e) {
          e.preventDefault();
          e.stopPropagation();
          Api.context_action(t.video_id, 'open_channel');
        });
        anchor.appendChild(content);
        return anchor;
      }
      var avatarLink = channelAnchor(av, 'channelAvatarLink');
      var nameLink = channelAnchor(name, 'channelNameLink');
      chText.appendChild(nameLink);
      var subs = fmtSubs(t.subscriber_count);
      if (subs) {
        var sub = el('div', 'channelSubs');
        sub.textContent = subs;
        chText.appendChild(sub);
      }
      wrap.appendChild(avatarLink);
      wrap.appendChild(chText);
      // Старые записи без аватара/подписчиков — ссылка «Обновить»
      if (!subs && !t.channel_avatar_url) {
        wrap.appendChild(linkBtn('Обновить', function () {
          Api.context_action(t.video_id, 'refresh_channel');
        }));
      }
      td.appendChild(wrap);
    },
    extra: function (td, t) { extraCell(td, t, 'extra'); },
    extra_short: function (td, t) { extraCell(td, t, 'extra_short'); },
    quality: function (td, t) {
      // Инлайн-select'ы качества/аудио пересобираем только при изменении
      // их входов — иначе выбранный пункт сбрасывается каждый тик
      var sig = JSON.stringify([t.qualities, t.selected_quality,
        t.quality_refresh_pending, t.quality_clickable, t.quality_display,
        t.quality_tip, t.audio_tracks, t.selected_audio_language,
        t.audio_only_lang, t.audio_clickable, t.audio_display, t.audio_tip,
        t.status, t.subtitles_only]);
      if (sameSig(td, sig)) return;
      td.textContent = '';
      qualityCell(td, t);
    },
    status: function (td, t) {
      var txt = Cards.statusText(t);
      var errorText = t.error_message || t.last_error || '';
      var sig = txt + '\u0001' + errorText;
      if (sameSig(td, sig)) return;
      td.textContent = txt;
      td.title = errorText;
      td.className = errorText ? 'cellError' : '';
      if (t.status === 'error' || (t.status === 'retrying' && errorText)) {
        var copy = el('button', 'tableLink statusCopyError');
        copy.type = 'button';
        copy.title = I18n.t('Скопировать ошибку');
        copy.setAttribute('aria-label', copy.title);
        copy.appendChild(document.createTextNode(I18n.t('Копировать')));
        copy.addEventListener('click', function (e) {
          e.stopPropagation();
          Api.copy_text(errorText || txt).then(function (r) {
            Dialogs.toast(r && r.ok ? I18n.t('Ошибка скопирована')
                                    : I18n.t('Не удалось скопировать ошибку'));
          });
        });
        td.appendChild(copy);
      }
    },
    queue: function (td, t) {
      var p = parseInt(t.queue_position, 10) || 0;
      var txt = p > 0 ? String(p) : '';
      if (sameSig(td, txt)) return;
      td.textContent = txt;
    },
    subtitles: function (td, t) {
      // «Загружено» в сигнатуре: когда ленивый список языков придёт,
      // ячейка пересоберётся с реальными пунктами select'а
      var fetched = subsLangCache.get(t.video_id);
      var loaded = !!(fetched && fetched.key === subsCacheKey(t) && fetched.res);
      var sig = [t.subtitles_downloaded, t.subtitles_available,
                 t.subtitles_only, t.vot_enabled, t.status, t.is_live,
                 loaded ? '1' : '0'].join('\u0001');
      if (sameSig(td, sig)) return;
      td.textContent = '';
      subtitlesCell(td, t);
    },
    progress: function (td, t) {
      var sig = JSON.stringify([t.status, t.progress, t.live_check_at,
        t.retry_phase, t.last_error, t.retry_waiting_until, t.retry_attempt,
        t.is_merging, t.merge_progress, t.segment_count, t.segment_current,
        t.segment_progress, t.segment_downloaded, t.segment_total, t.speed,
        t.total_bytes, t.downloaded_bytes, t.eta_seconds, t.elapsed,
        t.attempt_count, t.marking_youtube, t.marking_left, t.marking_stage,
        t.watched_on_youtube, t.watched_account, t.mark_error,
        t.media_stage, t.mark_cancelled, t.probe_state, t.probe_text, t.probe_repairable,
        t.repair_feedback_code,
        t.deletion_queued,
        // Обратный отсчёт (эфир/повтор) должен тикать раз в секунду
        (t.status === 'waiting_live' ||
         (t.status === 'retrying' && t.retry_phase === 'waiting'))
          ? Math.floor(Date.now() / 1000) : 0]);
      if (sameSig(td, sig)) return;
      td.textContent = '';
      progressCell(td, t);
    },
  };

  function fillRow(tr, t) {
    tr.setAttribute('data-id', t.video_id);
    var cells = tr._cells;
    if (!cells || cells.length !== columns.length) {
      tr.textContent = '';
      cells = tr._cells = [];
      for (var i = 0; i < columns.length; i++) {
        var td = el('td');
        tr.appendChild(td);
        cells.push(td);
      }
    }
    for (var j = 0; j < columns.length; j++) {
      CELL_UPDATERS[columns[j]](cells[j], t);
    }
  }

  var rows = new Map();   // video_id -> tr
  var visibleIds = [];
  function markSelected(ids) {
    var set = new Set(ids || []);
    rows.forEach(function (tr) {
      tr.classList.toggle('selected', set.has(tr.getAttribute('data-id')));
    });
  }

  function attachRowListeners(tr) {
    tr.addEventListener('click', function (e) {
      if (e.target.closest('.tableLink')) return;
      var id = tr.getAttribute('data-id');
      Toolbar.select(id, e.ctrlKey, e.shiftKey);
    });
    // Двойной клик по названию/файлу — открыть видео в плеере
    // (порт _on_title_cell_double_clicked, web UI 5831-5847)
    tr.addEventListener('dblclick', function (e) {
      if (e.target.closest('.tableLink')) return;
      if (!e.target.closest('.cellTitle, .cellFilePath')) return;
      var id = tr.getAttribute('data-id');
      var task = Store.tasks().find(function (t) {
        return t.video_id === id;
      });
      if (task && task.status === 'completed') Api.open_file(id);
    });
    tr.addEventListener('contextmenu', function (e) {
      e.preventDefault();
      e.stopPropagation();
      var id = tr.getAttribute('data-id');
      Toolbar.contextSelect(id);
      ContextMenu.open(id, e.clientX, e.clientY);
    });
  }

  function render(query, filterKey) {
    ensureBuilt();
    var tbody = root.querySelector('tbody');
    var alive = new Set();
    visibleIds = [];
    var prev = null;
    orderedTasks().forEach(function (t) {
      alive.add(t.video_id);
      var tr = rows.get(t.video_id);
      if (!tr || tr.parentNode !== tbody) {
        tr = el('tr', 'tableRow');
        tr.setAttribute('data-id', t.video_id);
        attachRowListeners(tr);
        rows.set(t.video_id, tr);
      }
      fillRow(tr, t);
      // Переставляем строку только при реальной смене порядка:
      // remove+insert под курсором сбрасывает :hover (мигание таблицы)
      if (tr.previousElementSibling !== prev) {
        tbody.insertBefore(tr, prev ? prev.nextSibling : tbody.firstChild);
      }
      prev = tr;
      var visible = Filter.matches(t, filterKey, query);
      tr.classList.toggle('hidden', !visible);
      if (visible) visibleIds.push(t.video_id);
      tr.classList.toggle('selected',
        Toolbar.selected().indexOf(t.video_id) >= 0);
    });
    // Строки исчезнувших задач
    rows.forEach(function (tr, id) {
      if (!alive.has(id)) { tr.remove(); rows.delete(id); }
    });
  }

  function hide() {
    if (root && root.parentNode) { root.remove(); return; }
    // Сирота после обнуления root (applyI18n/смена языка): снять с DOM
    var old = document.querySelector('#taskList table.taskTable');
    if (old) old.remove();
  }

  function applyI18n() {
    // Сначала снять узел с DOM: обнуление без remove оставляет сироту,
    // которую hide() с root===null уже не спрячет
    if (root && root.parentNode) root.remove();
    root = null;   // пересобрать заголовок с переводом
  }

  function setSort(column, order) {
    sort = { column: column || '', order: order === 'desc' ? 'desc' : 'asc' };
    if (root && root.parentNode) root.remove();
    root = null;
  }

  return {
    configure: configure,
    render: render,
    hide: hide,
    applyI18n: applyI18n,
    setSort: setSort,
    labels: function () { return LABELS; },
    currentSort: function () {
      return { column: sort.column, order: sort.order };
    },
    orderedTasks: orderedTasks,
    sortKey: sortKey,
    visibleIds: function () { return visibleIds.slice(); },
    markSelected: markSelected,
  };
})();

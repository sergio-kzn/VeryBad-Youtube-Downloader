// Карточки задач.
// Эскиз <img> из снапшота, бейджи состояний, оверлей по статусу,
// прогресс-бар, выделение. Анимации (spin/pulse) — только в активных
// состояниях; idle-карточка не содержит animation-классов (zero CPU).
var Cards = (function () {
  // Названия статусов загрузки.
  var STATUS_NAMES = {
    fetching: 'Загрузка данных',
    pending: 'Ожидание',
    waiting_live: 'Ожидание эфира',
    downloading: 'Загрузка',
    retrying: 'Повтор…',
    paused: 'Пауза',
    completed: 'Готово',
    error: 'Ошибка',
    cancelled: 'Отменено',
  };

  // Признак пользовательской паузы.
  function isUserPaused(t) {
    return t.status === 'paused' || (t.status === 'pending' && !t.queued);
  }

  // Текст состояния карточки.
  function statusText(t) {
    if (!t) return I18n.t('Ожидание');
    if (t.probe_state === 'checking' || t.probe_state === 'ok'
        || t.probe_state === 'error') {
      if (t.probe_text) return t.probe_text;
      if (t.probe_state === 'checking') return I18n.t('Проверяем файл…');
      if (t.probe_state === 'ok') return I18n.t('Проверка пройдена');
      return I18n.t('Проверка не пройдена');
    }
    if (t.status === 'completed' && t.file_missing) return I18n.t('Файл удалён');
    if (isUserPaused(t)) return I18n.t('Пауза');
    if (t.status === 'pending' && t.queued) {
      var pos = parseInt(t.queue_position, 10) || 0;
      return pos > 0
        ? I18n.t('В очереди (позиция {})', pos)
        : I18n.t('В очереди');
    }
    return I18n.t(STATUS_NAMES[t.status] || t.status || '');
  }

  // Действие на превью выбирается по статусу задачи.
  function overlayFor(t) {
    var status = t.status || '';
    if (status === 'completed') {
      // Готовое видео: клик по «play» открывает файл, а не перезапускает
      // загрузку — клик открывает скачанный файл.
      return { icon: 'play', tip: 'Воспроизвести', action: 'open_file' };
    }
    if (status === 'downloading' || status === 'retrying')
      return { icon: 'pause', tip: 'Пауза', action: 'pause' };
    if (status === 'paused' || isUserPaused(t))
      return { icon: 'play', tip: 'Продолжить', action: 'resume' };
    if (status === 'error')
      return { icon: 'rotate-ccw', tip: 'Продолжить', retry: true, action: 'resume' };
    if (status === 'cancelled')
      // Отмена: «Продолжить» с докачкой.
      return { icon: 'rotate-ccw', tip: 'Продолжить', retry: true, action: 'resume' };
    if (status === 'fetching')
      return { icon: 'loader-circle', tip: 'Получение данных...', spin: true, action: 'resume' };
    if (status === 'pending') return { icon: 'clock', tip: 'Ожидание', action: 'resume' };
    if (status === 'waiting_live')
      // Онлайн-эфир: ждём окончания, спиннер «Ожидание» здесь неверен
      return { icon: 'clock', tip: 'Ожидание эфира', action: 'resume' };
    return { icon: 'loader-circle', tip: 'Ожидание', action: 'resume' };
  }

  // Значки статуса на карточке.
  function badgesFor(t) {
    var out = [];
    var probe = t.probe_state || '';
    if (t.status === 'downloading' || t.status === 'retrying')
      out.push({ icon: 'download', cls: 'badgeAccent anim-pulse',
                 tip: I18n.t('Загрузка') });
    if (probe === 'checking')
      out.push({ icon: 'loader-circle', cls: 'badgeAccent anim-spin',
                 tip: I18n.t('Идёт проверка файла') + (t.probe_text ? '\n' + t.probe_text : '') });
    if (t.marking_youtube)
      out.push({ icon: 'eye', cls: 'badgeAccent anim-pulse',
                 tip: I18n.t('Отметка просмотра на YouTube') });
    if (t.status === 'pending' && t.queued) {
      var pos = parseInt(t.queue_position, 10) || 0;
      out.push({ icon: 'clock', cls: 'badgeLight anim-pulse', num: pos > 0 ? pos : '',
                 tip: pos > 0 ? I18n.t('В очереди (позиция {})', pos)
                              : I18n.t('В очереди') });
    }
    if (probe === 'ok')
      out.push({ icon: 'file-check', cls: 'badgeSuccess',
                 tip: I18n.t('Проверка пройдена') + (t.probe_text ? '\n' + t.probe_text : '') });
    else if (probe === 'error')
      out.push({ icon: 'alert-triangle', cls: 'badgeError',
                 tip: I18n.t('Проверка не пройдена') + (t.probe_text ? '\n' + t.probe_text : '') });
    if (t.watched_on_youtube)
      out.push({ icon: 'eye', cls: 'badgeLight',
                 tip: I18n.t('Просмотрено на YouTube') });
    else if (t.mark_error && !t.mark_cancelled)
      out.push({ icon: 'eye-off', cls: 'badgeError',
                 tip: I18n.t('Отметка не выполнена: {}', t.mark_error) });
    else if (t.mark_cancelled)
      out.push({ icon: 'eye-off', cls: 'badgeDim',
                 tip: I18n.t('Отметка отменена') });
    if (t.deletion_queued)
      out.push({ icon: 'trash-2', cls: 'badgeError',
                 tip: I18n.t('В очереди на удаление') });
    if (t.file_missing)
      out.push({ icon: 'file-x', cls: 'badgeDim',
                 tip: I18n.t('Файл удалён с диска') });
    return out;
  }

  // Текст аудио-бейджа.
  function audioTip(t) {
    if (!t.audio_only) return '';
    return t.audio_added_as ? I18n.t('Только аудио')
                            : I18n.t('Аудиодорожка отдельным файлом');
  }

  // Приближение is_metadata_missing (download_statuses.py 187-205):
  // поля qualities в снапшоте нет — пустые title/author/duration/thumbnail.
  function metadataMissing(t) {
    if (!t || t.status === 'fetching' || t.status === 'completed') return false;
    var title = (t.title || '').trim();
    if (title && title !== 'Получение информации...' && title !== 'Fetching info...')
      return false;
    return !t.duration && !(t.author || '').trim() && !(t.thumbnail || '').trim();
  }

  function el(tag, cls) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    return e;
  }
  function icon(name, cls) {
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'icon' + (cls ? ' ' + cls : ''));
    var use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', '#icon-' + name);
    svg.appendChild(use);
    return svg;
  }

  var cards = new Map();     // video_id -> {root, sig}
  var visibleIds = [];       // видимый (после фильтра) порядок для shift
  var cardsVisible = true;   // false в табличном режиме: syncAll не создаёт карточки

  // Строка скорости/ETA/сегментов — порт мета-строки таблицы (упрощённо)
  function progressMeta(t) {
    var parts = [];
    if (t.speed) parts.push(formatSize(t.speed) + I18n.t('/с'));
    if (t.eta_seconds) parts.push(fmtEta(t.eta_seconds));
    if (t.is_merging) parts.push(I18n.t('Объединение файлов...'));
    else if (t.retry_phase)
      parts.push(I18n.t('Повтор…') + (t.retry_attempt
        ? ' ' + t.retry_attempt : ''));
    return parts.join(' · ');
  }
  function formatSize(n) {
    n = Number(n) || 0;
    var units = ['Б', 'КБ', 'МБ', 'ГБ'];
    var i = 0;
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
    return (i ? n.toFixed(1) : n) + ' ' + units[i];
  }
  // Формат длительности: после часа — ч:мм:сс.
  function fmtDuration(sec) {
    sec = parseInt(sec, 10) || 0;
    if (sec <= 0) return '';
    var h = Math.floor(sec / 3600),
        m = Math.floor((sec % 3600) / 60),
        s = sec % 60;
    return h > 0
      ? h + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0')
      : m + ':' + String(s).padStart(2, '0');
  }
  function fmtEta(sec) {
    return fmtDuration(sec);
  }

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

  function build(task) {
    var root = el('div', 'taskCard');
    root.setAttribute('data-id', task.video_id);

    var thumb = el('div', 'cardThumb');
    var img = el('img', 'cardThumbImg');
    img.alt = '';
    img.loading = 'lazy';
    img.addEventListener('error', function () {
      img.style.display = 'none';
      ph.style.display = '';
    });
    var ph = el('div', 'cardThumbPlaceholder');
    ph.appendChild(icon('file-video'));
    var badgeRow = el('div', 'cardBadges');
    var corner = el('div', 'cardCorner');
    var duration = el('span', 'cardPill cardDuration');
    var liveDot = el('div', 'cardLiveDot');
    liveDot.setAttribute('data-tip', I18n.t('Прямой эфир'));
    var overlay = el('div', 'cardOverlay');
    var actionBtn = el('button', 'cardActionBtn');
    actionBtn.type = 'button';
    var retryLink = el('button', 'cardRetryLink');
    retryLink.type = 'button';
    var progress = el('div', 'cardProgress');
    var progressFill = el('div', 'cardProgressFill');
    progress.appendChild(progressFill);
    overlay.appendChild(actionBtn);
    overlay.appendChild(retryLink);
    thumb.appendChild(img);
    thumb.appendChild(ph);
    thumb.appendChild(badgeRow);
    thumb.appendChild(corner);
    thumb.appendChild(duration);
    thumb.appendChild(liveDot);
    thumb.appendChild(overlay);
    thumb.appendChild(progress);

    var info = el('div', 'cardInfo');
    var avatar = el('div', 'cardAvatar');
    avatar.appendChild(icon('user'));
    var text = el('div', 'cardText');
    var title = el('div', 'cardTitle');
    var author = el('div', 'cardAuthor');
    var subs = el('div', 'cardSubs');
    var meta = el('div', 'cardMeta');
    text.appendChild(title);
    text.appendChild(author);
    text.appendChild(subs);
    text.appendChild(meta);
    info.appendChild(avatar);
    info.appendChild(text);

    root.appendChild(thumb);
    root.appendChild(info);

    root.addEventListener('click', function (e) {
      if (e.target.closest('.cardActionBtn') || e.target.closest('.cardRetryLink'))
        return;
      Cards.onCardClick(task.video_id, e.ctrlKey, e.shiftKey);
    });
    root.addEventListener('contextmenu', function (e) {
      e.preventDefault();
      e.stopPropagation();
      Cards.onCardContext(task.video_id, e.clientX, e.clientY);
    });
    actionBtn.addEventListener('click', function () {
      Cards.onOverlayAction(task.video_id, actionBtn.getAttribute('data-action'));
    });
    retryLink.addEventListener('click', function () {
      Cards.onOverlayAction(task.video_id, 'resume');
    });
    return { root: root, img: img, ph: ph, badgeRow: badgeRow,
             corner: corner, duration: duration, liveDot: liveDot, overlay: overlay,
             actionBtn: actionBtn, retryLink: retryLink,
             progress: progress, progressFill: progressFill,
             avatar: avatar, title: title, author: author, subs: subs,
             meta: meta };
  }

  function renderBadgeRow(container, items, entry) {
    var sig = JSON.stringify(items.map(function (b) {
      return [b.icon, b.cls, b.tip, b.num || ''];
    }));
    if (entry.badgeSig === sig) return;
    entry.badgeSig = sig;
    container.textContent = '';
    if (!items.length) { container.style.display = 'none'; return; }
    container.style.display = '';
    items.forEach(function (b) {
      var s = el('span', 'cardPill ' + (b.cls || ''));
      s.setAttribute('data-tip', b.tip);
      s.appendChild(icon(b.icon));
      if (b.num) s.appendChild(document.createTextNode(String(b.num)));
      container.appendChild(s);
    });
  }

  function update(task, query, filterKey) {
    var entry = cards.get(task.video_id);
    if (!entry) {
      entry = build(task);
      cards.set(task.video_id, entry);
    }
    var missing = metadataMissing(task);
    // Сигнатура отображения: перерисовка только при реальном изменении
    var sig = JSON.stringify([
      task.status, task.queued, task.queue_position, task.progress,
      task.speed, task.eta_seconds, task.error_message, task.last_error, task.title,
      task.author, task.subscriber_count, task.channel_avatar_url,
      task.channel_url, task.thumbnail, task.probe_state, task.probe_text,
      task.media_stage, task.downloaded_bytes, task.total_bytes, task.probe_repairable, task.repair_feedback_code, task.file_missing,
      task.marking_youtube, task.marking_left, task.marking_stage,
      task.mark_error, task.mark_cancelled,
      task.watched_on_youtube, task.deletion_queued, task.audio_only,
      task.duration, task.subtitles_downloaded, task.selected_quality,
      task.quality_tip, task.is_live, task.is_merging, task.retry_phase, task.retry_attempt,
      missing, I18n.current(), document.documentElement.getAttribute('data-theme'),
    ]);
    if (entry.sig !== sig) {
      entry.sig = sig;
      apply(entry, task, missing);
    }
    // Видимость: фильтр + поиск (пересчитывается всегда — дёшево)
    var visible = Filter.matches(task, filterKey, query);
    entry.root.classList.toggle('hidden', !visible);
    return visible;
  }

  function apply(entry, task, missing) {
    if (missing) {
      entry.avatarKey = '';
      entry.avatarPendingKey = '';
      if (entry.avatar.querySelector('.cardAvatarImg')) {
        entry.avatar.textContent = '';
        entry.avatar.appendChild(icon('user'));
      }
      entry.img.style.display = 'none';
      entry.ph.style.display = 'none';
      entry.overlay.style.display = 'none';
      entry.progress.style.display = 'none';
      entry.badgeRow.style.display = 'none';
      entry.badgeSig = null;
      entry.corner.style.display = 'none';
      entry.cornerSig = null;
      entry.duration.style.display = 'none';
      entry.liveDot.style.display = 'none';
      entry.title.textContent = task.url || task.video_id;
      entry.title.classList.add('cardTitleLink');
      entry.title.title = task.url || '';
      entry.author.textContent = '';
      entry.subs.textContent = '';
      entry.meta.textContent = '';
      var link = el('span', 'cardMetaLink');
      link.textContent = I18n.t('Загрузить информацию');
      link.title = I18n.t('Перезапросить название, канал и качества по ссылке. Загрузка не начнётся.');
      entry.meta.appendChild(link);
      return;
    }
    entry.title.classList.remove('cardTitleLink');
    entry.title.textContent = task.title || task.video_id;
    entry.title.title = task.title || '';
    entry.author.textContent = task.author || '';
    entry.subs.textContent = fmtSubs(task.subscriber_count);
    var avatarKey = task.channel_url || task.channel_avatar_url || '';
    if (!avatarKey) {
      entry.avatarKey = '';
      entry.avatarPendingKey = '';
      if (entry.avatar.querySelector('.cardAvatarImg')) {
        entry.avatar.textContent = '';
        entry.avatar.appendChild(icon('user'));
      }
    } else if (entry.avatarKey !== avatarKey && entry.avatarPendingKey !== avatarKey) {
      entry.avatarPendingKey = avatarKey;
      Api.get_channel_avatar(task.video_id).then(function (res) {
        if (!res || !res.data_url || entry.avatarPendingKey !== avatarKey) return;
        var image = el('img', 'cardAvatarImg');
        image.alt = '';
        image.onload = function () {
          if (entry.avatarPendingKey !== avatarKey) return;
          entry.avatar.textContent = '';
          entry.avatar.appendChild(image);
          entry.avatarKey = avatarKey;
          entry.avatarPendingKey = '';
        };
        image.onerror = function () {
          if (entry.avatarPendingKey === avatarKey) entry.avatarPendingKey = '';
        };
        image.src = res.data_url;
      });
    }
    if (task.thumbnail) {
      entry.img.style.display = '';
      entry.ph.style.display = 'none';
      Api.get_thumbnail(task.video_id).then(function (src) {
        if (src) {
          if (entry.img.getAttribute('src') !== src) entry.img.src = src;
          entry.img.style.display = '';
          entry.ph.style.display = 'none';
        } else {
          entry.img.style.display = 'none';
          entry.ph.style.display = '';
        }
      });
    } else {
      entry.img.style.display = 'none';
      entry.ph.style.display = '';
    }

    // Мета-строка: статус · прогресс-детали (длительность — пилюлей на превью)
    var parts = [];
    parts.push(task.media_stage || statusText(task));
    if (task.media_stage && task.total_bytes && task.video_id.endsWith('::repair')) {
      parts.push(formatSize(task.downloaded_bytes || 0) + ' / ' + formatSize(task.total_bytes));
    }
    var extra = progressMeta(task);
    if (extra) parts.push(extra);
    var errorText = task.error_message || task.last_error || '';
    if (errorText) parts.push(errorText);
    if (task.repair_feedback_code === 'repair_failed')
      parts.push(I18n.t('Исправление не завершилось. Повторите «Исправить»: задача ремонта сохранена для повтора.'));
    // Строки отметки просмотра — под основным прогрессом (правило UI)
    if (task.marking_youtube) {
      var left = parseInt(task.marking_left, 10) || 0;
      var stage = task.marking_stage
        ? I18n.t('Отметка просмотра на YouTube — {}', task.marking_stage)
        : I18n.t('Отметка просмотра на YouTube (~{} с)', left);
      parts.push(stage);
    } else if (task.watched_on_youtube) {
      var acc = task.watched_account && task.watched_account !== task.author
        ? task.watched_account : '';
      parts.push(acc
        ? I18n.t('Просмотрено на YouTube ({})', acc)
        : I18n.t('Просмотрено на YouTube'));
    } else if (task.mark_error && !task.mark_cancelled) {
      parts.push(I18n.t('Отметка не выполнена: {}', task.mark_error));
    } else if (task.mark_cancelled) {
      parts.push(I18n.t('Отметка отменена'));
    }
    entry.meta.textContent = parts.join(' · ');
    if (task.status === 'error' || (task.status === 'retrying' && errorText)) {
      var copyError = el('button', 'copyErrorBtn');
      copyError.type = 'button';
      copyError.title = I18n.t('Скопировать ошибку');
      copyError.setAttribute('aria-label', copyError.title);
      copyError.appendChild(document.createTextNode(I18n.t('Копировать')));
      copyError.addEventListener('click', function (e) {
        e.stopPropagation();
        Api.copy_text(errorText || statusText(task)).then(function (res) {
          Dialogs.toast(res && res.ok ? I18n.t('Ошибка скопирована')
                                      : I18n.t('Не удалось скопировать ошибку'));
        });
      });
      entry.meta.appendChild(copyError);
    }

    // Бейджи в верхнем левом углу
    renderBadgeRow(entry.badgeRow, badgesFor(task), entry);

    var audioTipText = audioTip(task);
    var qualityMatch = String(task.selected_quality || '').match(/^(\d+)p/i);
    var cornerSig = JSON.stringify([
      audioTipText, (parseInt(task.subtitles_downloaded, 10) || 0) > 0,
      qualityMatch ? qualityMatch[1] : '',
      task.audio_only, task.quality_tip || '', I18n.current(),
    ]);
    if (entry.cornerSig !== cornerSig) {
      entry.cornerSig = cornerSig;
      entry.corner.textContent = '';
      if (audioTipText) {
        var audioPill = el('span', 'cardPill badgeLight');
        audioPill.setAttribute('data-tip', audioTipText);
        audioPill.appendChild(icon('audio-lines'));
        entry.corner.appendChild(audioPill);
      }
      if ((parseInt(task.subtitles_downloaded, 10) || 0) > 0) {
        var subtitlesPill = el('span', 'cardPill badgeLight');
        subtitlesPill.setAttribute('data-tip', I18n.t('Субтитры скачаны'));
        subtitlesPill.appendChild(icon('captions'));
        entry.corner.appendChild(subtitlesPill);
      }
      if (qualityMatch && !task.audio_only) {
        var qualityPill = el('span', 'cardPill badgeLight cardHoverOnly');
        qualityPill.textContent = qualityMatch[1] + 'p';
        qualityPill.setAttribute('data-tip',
          task.quality_tip || I18n.t('Качество'));
        entry.corner.appendChild(qualityPill);
      }
    }
    var cornerDisplay = entry.corner.children.length ? '' : 'none';
    if (entry.corner.style.display !== cornerDisplay) entry.corner.style.display = cornerDisplay;

    // Длительность видна всегда (когда известна)
    var durationText = fmtDuration(task.duration);
    if (entry.duration.textContent !== durationText) entry.duration.textContent = durationText;
    entry.duration.setAttribute('data-tip', I18n.t('Длительность'));
    var durationDisplay = durationText ? '' : 'none';
    if (entry.duration.style.display !== durationDisplay) entry.duration.style.display = durationDisplay;

    var liveTip = I18n.t('Прямой эфир');
    if (entry.liveDot.getAttribute('data-tip') !== liveTip) {
      entry.liveDot.setAttribute('data-tip', liveTip);
    }
    var liveDisplay = !!task.is_live && task.status === 'waiting_live' ? 'block' : 'none';
    if (entry.liveDot.style.display !== liveDisplay) entry.liveDot.style.display = liveDisplay;

    // Оверлей по статусу
    var ov = overlayFor(task);
    entry.overlay.style.display = '';
    var actionIcon = ov.icon || 'play';
    if (entry.actionBtn.getAttribute('data-icon') !== actionIcon) {
      entry.actionBtn.textContent = '';
      entry.actionBtn.appendChild(icon(actionIcon));
      entry.actionBtn.setAttribute('data-icon', actionIcon);
    }
    entry.actionBtn.setAttribute('data-action', ov.action || 'resume');
    var actionTip = I18n.t(ov.tip);
    if (entry.actionBtn.getAttribute('data-tip') !== actionTip) {
      entry.actionBtn.setAttribute('data-tip', actionTip);
    }
    entry.actionBtn.classList.toggle('anim-spin', !!ov.spin);
    entry.retryLink.style.display = ov.retry ? '' : 'none';
    entry.retryLink.textContent = I18n.t('Продолжить');

    // Прогресс-бар: активные статусы/пауза; completed — только «просмотрено»
    var showBar = (['downloading', 'paused', 'retrying'].indexOf(task.status) >= 0
                   || isUserPaused(task)) && task.status !== 'completed';
    if (showBar) {
      entry.progress.style.display = '';
      entry.progressFill.style.width =
        Math.max(0, Math.min(100, task.progress || 0)) + '%';
    } else if (task.status === 'completed' && task.watched_on_youtube) {
      entry.progress.style.display = '';
      entry.progressFill.style.width = '100%';
    } else {
      entry.progress.style.display = 'none';
    }
  }

  function syncAll(query, filterKey) {
    // В табличном режиме контейнер занят таблицей — только спрятать
    if (!cardsVisible) {
      hideAll();
      return [];
    }
    // Порядок карточек = порядок таблицы (table_sort); без сортировки —
    // порядок словаря задач
    var tasks = Table.orderedTasks();
    var visible = [];
    tasks.forEach(function (t) {
      if (update(t, query, filterKey)) visible.push(t.video_id);
    });
    visibleIds = visible;
    // Удалить карточки исчезнувших задач
    var alive = new Set(tasks.map(function (t) { return t.video_id; }));
    cards.forEach(function (entry, id) {
      if (!alive.has(id)) {
        entry.root.remove();
        cards.delete(id);
      }
    });
    var list = document.getElementById('taskList');
    var desired = tasks.map(function (t) { return cards.get(t.video_id).root; });
    var current = Array.prototype.filter.call(list.children, function (node) {
      return node.classList.contains('taskCard');
    });
    var sameOrder = current.length === desired.length && desired.every(function (node, index) {
      return current[index] === node;
    });
    if (!sameOrder) desired.forEach(function (node) { list.appendChild(node); });
    return visible;
  }

  function selectedRing(ids) {
    var set = new Set(ids);
    cards.forEach(function (entry, id) {
      entry.root.classList.toggle('selected', set.has(id));
    });
  }

  // Вид таблицы временно занимает контейнер: спрятать карточки
  function hideAll() {
    cards.forEach(function (entry) { entry.root.classList.add('hidden'); });
  }

  // Режим списка: 'table' — карточки не создаются/не показываются
  function setMode(mode) {
    cardsVisible = mode !== 'table';
    if (!cardsVisible) hideAll();
  }

  function cardElement(id) {
    var entry = cards.get(id);
    return entry ? entry.root : null;
  }

  // Плавающий тултип пилюль превью: нативный title в WebView2 показывается
  // ненадёжно, поэтому текст живёт в data-tip и рисуется одним общим div.
  var tipEl = null, tipTarget = null;
  function hideCardTip() {
    tipTarget = null;
    if (tipEl) tipEl.style.display = 'none';
  }
  function placeCardTip(e) {
    var x = e.clientX + 12, y = e.clientY + 16;
    var r = tipEl.getBoundingClientRect();
    if (x + r.width > window.innerWidth - 8) x = e.clientX - r.width - 12;
    if (y + r.height > window.innerHeight - 8) y = e.clientY - r.height - 12;
    tipEl.style.left = x + 'px';
    tipEl.style.top = y + 'px';
  }
  function initCardTips() {
    if (initCardTips.done) return;
    initCardTips.done = true;
    tipEl = el('div', 'cardTip');
    document.body.appendChild(tipEl);
    document.addEventListener('mouseover', function (e) {
      var t = e.target.closest('.cardPill, .cardLiveDot, .cardActionBtn');
      if (!t || t === tipTarget) return;
      var text = t.getAttribute('data-tip') || '';
      tipTarget = t;
      if (!text) { hideCardTip(); return; }
      tipEl.textContent = text;
      tipEl.style.display = 'block';
      placeCardTip(e);
    });
    document.addEventListener('mousemove', function (e) {
      if (!tipTarget) return;
      if (!tipTarget.isConnected || !tipTarget.matches(':hover')) {
        hideCardTip();
        return;
      }
      placeCardTip(e);
    });
    document.addEventListener('mouseout', function (e) {
      if (tipTarget && (!e.relatedTarget || !tipTarget.contains(e.relatedTarget)))
        hideCardTip();
    });
    window.addEventListener('scroll', hideCardTip, true);
  }
  initCardTips();

  return {
    statusText: statusText,
    bucketHelpers: { isUserPaused: isUserPaused, metadataMissing: metadataMissing },
    syncAll: syncAll,
    setMode: setMode,
    selectedRing: selectedRing,
    hideAll: hideAll,
    cardElement: cardElement,
    formatSize: formatSize,
    fmtEta: fmtEta,
    fmtDuration: fmtDuration,
    visibleIds: function () { return visibleIds.slice(); },
    // Хуки, назначаемые в index.html (модуль выделения)
    onCardClick: function () {},
    onCardContext: function () {},
    onOverlayAction: function () {},
  };
})();

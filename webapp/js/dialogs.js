// Диалоги вставки: paste-диалог (сценарии 5-8), multi-confirm (Да/Нет/
// Подробности), дубликат («Добавить ещё раз»), тосты уведомлений.
// Тексты — только существующие ключи locales/*.json.
var Dialogs = (function () {
  function el(id) { return document.getElementById(id); }
  var currentSubtitlesVideo = '';   // видео открытого диалога субтитров
  var confirmResolve = null;

  function confirmAction(title, text) {
    if (confirmResolve) confirmResolve(false);
    el('confirmTitle').textContent = title;
    el('confirmText').textContent = text;
    el('confirmDialog').classList.remove('hidden');
    return new Promise(function (resolve) { confirmResolve = resolve; });
  }

  function closeConfirm(result) {
    el('confirmDialog').classList.add('hidden');
    var r = confirmResolve;
    confirmResolve = null;
    if (r) r(result);
  }

  // Информационное окно (одно действие OK) на разметке confirmDialog:
  // кнопка «Отмена» временно скрывается, результат всегда true.
  function informationAction(title, text) {
    var cc = el('confirmCancel');
    if (cc) cc.classList.add('hidden');
    return confirmAction(title, text).then(function (ok) {
      if (cc) cc.classList.remove('hidden');
      return ok;
    });
  }

  // --- Диалог выбора качества ---------------------------------------------
  function showQuality(videoId) {
    var t = Store.get(videoId);
    if (!t) return;
    var qs = t.qualities || [];
    // Паритет main._show_quality_menu: пустой список — сообщение, а не пустое меню.
    if (!qs.length) {
      informationAction(I18n.t('Выбор качества'),
                        I18n.t('Качества ещё не получены. Попробуйте позже.'));
      return;
    }
    var cur = t.selected_quality || '';
    var body = el('qualityBody');
    body.innerHTML = '';
    qs.forEach(function (q) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'dialogBtn' + (q.quality === cur ? ' selected' : '');
      b.textContent = q.quality + (q.size ? '  (' + q.size + ')' : '');
      b.addEventListener('click', function () {
        el('qualityDialog').classList.add('hidden');
        Api.set_quality(videoId, q.quality).then(function (res) {
          if (res && res.ok) toast(I18n.t('Качество изменено'));
        });
      });
      body.appendChild(b);
    });
    // Только аудио
    var ab = document.createElement('button');
    ab.type = 'button';
    ab.className = 'dialogBtn' + (cur === '__audio_only__' ? ' selected' : '');
    ab.textContent = I18n.t('Только аудио');
    ab.addEventListener('click', function () {
      el('qualityDialog').classList.add('hidden');
      Api.set_quality(videoId, '__audio_only__').then(function (res) {
        if (res && res.ok) toast(I18n.t('Качество изменено'));
      });
    });
    body.appendChild(ab);
    el('qualityDialog').classList.remove('hidden');
  }

  // --- Диалог выбора аудиодорожки ----------------------------------------
  function showAudio(videoId) {
    var t = Store.get(videoId);
    if (!t) return;
    var tracks = t.audio_tracks || [];
    var cur = t.selected_audio_language || t.audio_only_lang || '';
    var body = el('audioBody');
    body.innerHTML = '';
    if (t.status === 'completed') {
      var hint = document.createElement('div');
      hint.className = 'dialogHint';
      hint.textContent = I18n.t('Добавьте ссылку ещё раз и выберите нужный язык');
      body.appendChild(hint);
    }
    tracks.forEach(function (trk) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'dialogBtn' + (trk.code === cur ? ' selected' : '');
      b.textContent = trk.name || trk.code;
      if (t.status === 'completed') {
        b.disabled = true;
        body.appendChild(b);
        return;
      }
      b.addEventListener('click', function () {
        el('audioDialog').classList.add('hidden');
        Api.set_audio_lang(videoId, trk.code).then(function (res) {
          if (res && res.ok) toast(I18n.t('Аудиодорожка изменена'));
        });
      });
      body.appendChild(b);
    });
    el('audioDialog').classList.remove('hidden');
  }

  function showDescription(videoId) {
    Api.get_description(videoId).then(function (res) {
      if (!res || !res.ok) return toast(I18n.t('Ошибка'));
      el('descriptionTitle').textContent = res.title || I18n.t('Описание видео');
      el('descriptionText').textContent = res.description || I18n.t('Описание отсутствует');
      el('descriptionDialog').classList.remove('hidden');
    });
  }

  function showThumbnailGallery(videoId) {
    var t = Store.get(videoId);
    if (!t) return;
    var body = el('thumbnailGalleryBody');
    body.textContent = '';
    var variants = t.thumbnail_variants || [];
    var observer = ('IntersectionObserver' in window)
      ? new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            loadVariant(Number(entry.target.dataset.variantIndex));
            observer.unobserve(entry.target);
          }
        });
      }, { root: body, rootMargin: '120px' }) : null;
    function loadVariant(index) {
      var button = body.querySelector('[data-variant-index="' + index + '"]');
      if (!button) return Promise.resolve(null);
      var img = button.querySelector('img');
      if (img.dataset.loaded === '1') return Promise.resolve(img.src);
      if (img._loading) return img._loading;
      img._loading = Api.get_thumbnail_variant(videoId, index).then(function (url) {
        if (url) {
          img.src = url;
          img.dataset.loaded = '1';
        }
        return url;
      }).catch(function () { return null; });
      return img._loading;
    }
    variants.forEach(function (variant, index) {
      if (!variant.url) return;
      var button = document.createElement('button');
      button.type = 'button';
      button.dataset.variantIndex = String(index);
      button.className = 'thumbnailGalleryItem'
        + (Number(t.selected_thumbnail_variant) === index ? ' selected' : '');
      var img = document.createElement('img');
      img.alt = variant.name || '';
      var label = document.createElement('span');
      label.textContent = variant.name || I18n.t('Вариант {}').replace('{}', index + 1);
      button.appendChild(img);
      button.appendChild(label);
      button.addEventListener('click', function () {
        loadVariant(index).then(function () {
          return Api.set_thumbnail_variant(videoId, index);
        }).then(function (res) {
          if (!res || !res.ok) return;
          el('thumbnailGalleryDialog').classList.add('hidden');
          if (observer) observer.disconnect();
          Toolbar.refresh();
        });
      });
      body.appendChild(button);
      if (observer) observer.observe(button);
      else loadVariant(index);
    });
    if (!body.children.length && t.thumbnail) {
      var img = document.createElement('img');
      img.className = 'thumbnailGalleryMain';
      img.src = t.thumbnail;
      img.alt = '';
      body.appendChild(img);
    }
    el('thumbnailGalleryDialog').classList.remove('hidden');
    if (Number.isInteger(Number(t.selected_thumbnail_variant))
        && Number(t.selected_thumbnail_variant) >= 0) {
      loadVariant(Number(t.selected_thumbnail_variant));
    }
  }

  function showSpeedLimit(meta, enableAfterSave) {
    Api.get_config().then(function (cfg) {
      var value = (cfg && cfg.temporary_speed_limit_bps)
        || (meta && meta.temporary_bps) || 0;
      el('speedLimitInput').value = value ? Math.round(value / 1024) : '';
      el('speedLimitDialog').dataset.enableAfterSave = enableAfterSave ? '1' : '0';
      el('speedLimitDialog').classList.remove('hidden');
    });
  }

  // --- Диалог выбора языка субтитров ---------------------------------------
  // Данные — по требованию через Api.get_subtitles (снапшот не раздуваем);
  // скачивание — готовые engine.download_subtitles / _vot через мост.
  function showSubtitles(videoId) {
    currentSubtitlesVideo = videoId;
    var body = el('subtitlesBody');
    var votBtn = el('subtitlesVot');
    body.innerHTML = '';
    votBtn.classList.add('hidden');
    Api.get_subtitles(videoId).then(function (res) {
      if (!res || !res.ok) {
        toast((res && res.error) || I18n.t('Ошибка'));
        return;
      }
      var langs = res.downloaded || {};
      (res.available || []).forEach(function (opt) {
        var b = document.createElement('button');
        b.type = 'button';
        b.className = 'dialogBtn' + (opt.code === res.selected ? ' selected' : '');
        var label = opt.name || opt.code;
        if (opt.auto) label += I18n.t(' (авто)');
        if (langs[opt.code]) label += I18n.t(' — скачано');
        b.textContent = label;
        b.addEventListener('click', function () {
          el('subtitlesDialog').classList.add('hidden');
          Api.download_subtitles(videoId, opt.code).then(function (r) {
            if (r && r.ok) {
              toast(I18n.t('Субтитры добавлены в очередь'));
              Toolbar.refresh();
            } else {
              toast((r && r.error) || I18n.t('Ошибка'));
            }
          });
        });
        body.appendChild(b);
      });
      // Своих субтитров нет — предлагаем VOT (Яндекс)
      if (!(res.available || []).length && res.vot_enabled &&
          !res.subtitles_only) {
        votBtn.classList.remove('hidden');
      }
      el('subtitlesDialog').classList.remove('hidden');
    });
  }

  // --- Переименование -----------------------------------------------------
  function showRename(videoId) {
    var t = Store.get(videoId);
    var cur = (t && t.title) || '';
    var name = window.prompt(I18n.t('Новое название:'), cur);
    if (name === null) return;
    name = name.trim();
    if (!name) return;
    Api.rename_task(videoId, name).then(function (res) {
      if (res && res.ok) toast(I18n.t('Ссылка добавлена'));
    });
  }

  // --- Проверка файла -----------------------------------------------------
  function showProbe(videoId) {
    Api.probe_file(videoId);
  }

  // --- Обновляющие действия (refresh_*) -----------------------------------
  function doRefresh(videoId, kind) {
    Api.context_action(videoId, kind).then(function (res) {
      if (res && res.ok) toast(I18n.t('Обновлено'));
    });
  }

  // --- Тосты (in-app; системные — фаза 5) --------------------------------
  function toast(text) {
    var stack = el('toasts');
    var t = document.createElement('div');
    t.className = 'toast';
    t.textContent = text;
    stack.appendChild(t);
    setTimeout(function () { t.classList.add('shown'); }, 10);
    setTimeout(function () {
      t.classList.remove('shown');
      setTimeout(function () { t.remove(); }, 300);
    }, 3000);
  }

  // --- Диалог вставки ссылки ---------------------------------------------
  var pasteMode;

  function showPaste(prefill, invalidCount, mode) {
    pasteMode = mode;
    el('pasteInput').value = prefill || '';
    var hint = el('pasteHint');
    hint.textContent = invalidCount
      ? I18n.t('Не распознаны как ссылки: {}').replace('{}', invalidCount)
      : '';
    hint.classList.toggle('hidden', !invalidCount);
    el('pasteDialog').classList.remove('hidden');
    el('pasteInput').focus();
  }

  function hidePaste() { el('pasteDialog').classList.add('hidden'); }

  function acceptPaste() {
    var text = el('pasteInput').value.trim();
    if (!text) {
      var hint = el('pasteHint');
      hint.textContent = I18n.t('Введите ссылку');
      hint.classList.remove('hidden');
      return;
    }
    // pywebview передаёт аргументы позиционно
    var mode = pasteMode;
    Api.submit_paste_text(text, mode ? mode.autoStart : null, mode ? mode.audioOnly : null)
      .then(function (res) { handlePasteResult(res, mode); });
    hidePaste();
  }

  // --- Единая обработка результатов вставки ------------------------------
  function handlePasteResult(res, mode) {
    if (!res) return;
    if (res.needs_dialog) {
      // Сценарии 6/8: окно скрыто — развернуть перед диалогом
      Api.show_window().then(function () {
        showPaste(res.prefill, res.invalid || 0, mode);
      });
      return;
    }
    if (res.needs_confirm) {
      showMultiConfirm(res.links, res.auto_start, res.audio_only,
                       res.invalid, res.existing, res.overflow);
      return;
    }
    if (res.code === 'all_existing') {
      toast(I18n.t('Все эти видео уже есть в списке загрузок.'));
      return;
    }
    if (res.code === 'no_links') {
      Api.show_window().then(function () { showPaste('', res.invalid || 0, mode); });
      return;
    }
    if (res.ok && res.video_id) {
      if (res.duplicate) {
        showDuplicate(res.video_id);
        return;
      }
      // auto_start приходит из моста (сценарии 1-4 различаются флагом)
      toast(I18n.t(res.auto_start ? 'Загрузка началась'
                                  : 'Ссылка добавлена'));
      return;
    }
    if (res.ok === false && res.error) {
      Api.show_window().then(function () {
        showPaste('', res.invalid || 0, mode);
        el('pasteHint').textContent = res.error;
        el('pasteHint').classList.remove('hidden');
      });
    }
  }

  // --- Multi-confirm (Да / Нет / Подробности) -----------------------------
  function pluralLinks(count) {
    // Порт _plural_ru: три ПОЛНЫХ ключа, без склейки переведённых частей
    var mod10 = count % 10, mod100 = count % 100;
    var key;
    if (mod10 === 1 && mod100 !== 11) key = 'Будет добавлена {} ссылка';
    else if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14))
      key = 'Будет добавлено {} ссылки';
    else key = 'Будет добавлено {} ссылок';
    return I18n.t(key).replace('{}', count);
  }

  function showMultiConfirm(links, autoStart, audioOnly,
                            invalidCount, existingCount, overflow) {
    el('multiSummary').textContent = pluralLinks((links || []).length);
    var notes = [];
    if (existingCount) notes.push(I18n.t('Уже в списке: {}').replace('{}', existingCount));
    if (invalidCount) notes.push(I18n.t('Не распознаны как ссылки: {}').replace('{}', invalidCount));
    if (overflow) notes.push(I18n.t('Сверх лимита: {}').replace('{}', overflow));
    var hint = el('multiHint');
    hint.textContent = notes.join(' · ');
    hint.classList.toggle('hidden', !notes.length);
    el('multiDetails').textContent = (links || []).join('\n');
    el('multiDetails').classList.add('hidden');
    el('multiDetailsBtn').textContent = I18n.t('Подробности');
    el('multiDialog').classList.remove('hidden');
    el('multiYes').onclick = function () {
      el('multiDialog').classList.add('hidden');
      Api.add_urls(links, !!autoStart, !!audioOnly).then(function (res) {
        if (res && res.ok) {
          var n = (res.added || []).length;
          toast(autoStart ? I18n.t('Загрузка началась')
                          : I18n.t('Ссылки добавлены'));
        }
      });
    };
    el('multiNo').onclick = function () {
      el('multiDialog').classList.add('hidden');
    };
    el('multiDetailsBtn').onclick = function () {
      var d = el('multiDetails');
      var shown = d.classList.toggle('hidden');
      el('multiDetailsBtn').textContent =
        I18n.t(shown ? 'Подробности' : 'Скрыть подробности');
    };
  }

  // --- Дубликат одиночной ссылки -----------------------------------------
  function showDuplicate(videoId) {
    var t = Store.get(videoId);
    el('dupText').textContent =
      I18n.t('«{}» уже добавлено в список загрузок.')
        .replace('{}', (t && t.title) || videoId);
    el('dupDialog').classList.remove('hidden');
    el('dupAgain').onclick = function () {
      el('dupDialog').classList.add('hidden');
      Api.add_copy(videoId).then(function (res) {
        if (res && res.ok) toast(I18n.t('Ссылка добавлена'));
      });
    };
    el('dupOk').onclick = function () {
      el('dupDialog').classList.add('hidden');
    };
  }

  // --- Диалог плана ремонта («Исправить») --------------------------------
  // Формулировки используются во всех диалогах приложения.
  function showRepairPlan(videoId, res) {
    var kind = (res && res.kind) === 'both' ? 'both'
      : ((res && res.kind) === 'audio' ? 'audio' : 'video');
    var t = Store.get(videoId);
    var probeText = (res && res.probe_text) || '';
    var msg;
    if (kind === 'both') {
      msg = I18n.t('Проверка нашла повреждение в ОБОИХ потоках:\n\n{}\n\nДокачать один поток нельзя — целого нет. План:\n1. Файл удалится с диска;\n2. Видео скачается заново целиком (выбранное качество\n   и аудиодорожка сохранятся);\n3. Потребуется трафик на весь файл.')
        .replace('{}', probeText);
    } else {
      msg = I18n.t('Проверка нашла обрыв потока в скачанном файле:\n\n{}\n\nПлан исправления:\n1. В очередь встанет служебная задача «{} — исправление»;\n2. Будет докачан только {}-поток (аудио уже цело в файле);\n3. Файл пересоберётся без перекодирования и заменится.\n\nТребуется трафик: только недостающий поток.')
        .replace('{}', probeText)
        .replace('{}', (t && t.title) || videoId)
        .replace('{}', I18n.t(kind === 'audio' ? 'аудио' : 'видео'));
    }
    Dialogs.confirm(I18n.t('Исправление файла'), msg).then(function (ok) {
      if (!ok) return;
      Api.context_action(videoId, 'probe_repair_go', true, kind).then(function (res2) {
        if (res2 && res2.ok) {
          if (window.Toolbar && Toolbar.refresh) Toolbar.refresh();
        } else {
          showRepairError(res2 && res2.code || 'repair_start_failed');
        }
      });
    });
  }

  function showRepairError(code) {
    var keys = {
      repair_source_missing: 'Файл для исправления не найден. Проверьте, что он доступен.',
      repair_task_unavailable: 'Задача недоступна для исправления. Обновите проверку файла.',
      repair_not_available: 'Диагноз больше не подходит для исправления. Проверьте файл повторно.',
      repair_diagnosis_changed: 'Диагноз изменился. Проверьте файл повторно.',
      repair_start_failed: 'Не удалось добавить исправление в очередь. Повторите попытку.',
    };
    toast(I18n.t(keys[code] || 'Не удалось запустить исправление. Повторите попытку.'));
  }

  function init() {
    el('pasteOk').addEventListener('click', acceptPaste);
    el('pasteCancel').addEventListener('click', hidePaste);
    el('logClose').addEventListener('click', function () {
      el('logDialog').classList.add('hidden');
    });
    // Хуки Python-стороны (webview_app.py: трей/вторая копия)
    App.openPasteDialog = function (prefill, autoStart, audioOnly) {
      showPaste(prefill, 0, { autoStart: autoStart, audioOnly: audioOnly });
    };
    App.confirmMultiPaste = function (links, autoStart, audioOnly) {
      showMultiConfirm(links, autoStart, audioOnly, 0, 0, 0);
    };
  }

  function init2() {
    init();
    var cc = el('confirmCancel');
    if (cc) cc.addEventListener('click', function () { closeConfirm(false); });
    var ck = el('confirmOk');
    if (ck) ck.addEventListener('click', function () { closeConfirm(true); });
    var qc = el('qualityCancel');
    if (qc) qc.addEventListener('click', function () { el('qualityDialog').classList.add('hidden'); });
    var ac = el('audioCancel');
    if (ac) ac.addEventListener('click', function () { el('audioDialog').classList.add('hidden'); });
    el('descriptionClose').addEventListener('click', function () { el('descriptionDialog').classList.add('hidden'); });
    el('thumbnailGalleryClose').addEventListener('click', function () { el('thumbnailGalleryDialog').classList.add('hidden'); });
    el('speedLimitCancel').addEventListener('click', function () { el('speedLimitDialog').classList.add('hidden'); });
    el('speedLimitSave').addEventListener('click', function () {
      var kb = Math.max(0, parseInt(el('speedLimitInput').value, 10) || 0);
      Api.set_temporary_speed_limit_bps(kb * 1024).then(function (res) {
        if (res && res.ok) {
          var enable = el('speedLimitDialog').dataset.enableAfterSave === '1';
          el('speedLimitDialog').dataset.enableAfterSave = '0';
          el('speedLimitDialog').classList.add('hidden');
          if (enable && kb > 0) Api.set_temporary_speed_limit(true);
        }
      });
    });
    var sc = el('subtitlesCancel');
    if (sc) sc.addEventListener('click', function () { el('subtitlesDialog').classList.add('hidden'); });
    var sv = el('subtitlesVot');
    if (sv) sv.addEventListener('click', function () {
      el('subtitlesDialog').classList.add('hidden');
      Api.download_subtitles_vot(currentSubtitlesVideo).then(function (r) {
        if (r && r.ok) {
          toast(I18n.t('Субтитры добавлены в очередь'));
          Toolbar.refresh();
        } else {
          toast((r && r.error) || I18n.t('Ошибка'));
        }
      });
    });
  }

  return {
    init: init2,
    toast: toast,
    handlePasteResult: handlePasteResult,
    showQuality: showQuality,
    showAudio: showAudio,
    showDescription: showDescription,
    showThumbnailGallery: showThumbnailGallery,
    showSpeedLimit: showSpeedLimit,
    showSubtitles: showSubtitles,
    showRename: showRename,
    showProbe: showProbe,
    showRepairPlan: showRepairPlan,
    showRepairError: showRepairError,
    confirm: confirmAction,
    information: informationAction,
    doRefresh: doRefresh,
  };
})();

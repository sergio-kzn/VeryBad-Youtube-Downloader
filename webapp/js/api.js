// Обёртка над window.pywebview.api с очередью готовности.
var Api = (function () {
  var pending = [];   // вызовы до готовности pywebview
  var api = null;

  // Методы Api Python-стороны 1:1 (webapp_bridge.py)
  var METHODS = [
    'get_tasks', 'get_task_log', 'get_stats', 'get_locales', 'add_url',
    'paste_clipboard', 'start_task', 'pause_task', 'stop_task',
    'remove_task', 'pause_all', 'resume_all', 'set_global_pause', 'set_temporary_speed_limit',
    'set_temporary_speed_limit_bps', 'set_proxy_mode', 'check_connectivity', 'get_browser_status', 'browser_action',
    'force_quit', 'set_theme',
    'get_selection_actions', 'selection_action', 'set_paste_options',
    'get_config',
    // Волна 3b
    'queue_move', 'add_copy', 'open_file', 'open_folder', 'set_table_sort',
    'set_view_mode', 'set_table_thumb_size', 'validate_url', 'add_urls', 'submit_paste_text',
    'show_window', 'get_context_menu', 'context_action',
    // Волна 4a: страница настроек
    'get_settings', 'set_settings', 'preview_theme', 'preview_language',
    'get_cache_stats', 'clear_all_caches', 'cleanup_temp_files',
    'test_proxy', 'choose_folder',
    // Волна 4b: редактор шаблонов + столбцы таблицы
    'get_template_meta', 'set_table_columns', 'get_default_columns',
    // Волна 4c: обновляющие действия, качество/аудио, rename, probe
    'set_quality', 'set_audio_lang', 'set_completed_audio_change',
    'rename_task', 'probe_file',
    // Субтитры: диалог выбора языка + скачивание (задача 8)
    'get_subtitles', 'download_subtitles', 'download_subtitles_vot',
    // Аватар канала в таблице (ремонт файла — обёртка ниже, через context_action)
    'get_channel_avatar',
    'get_description', 'open_video_comments', 'get_thumbnail_variant', 'set_thumbnail_variant', 'copy_text',
    // Отдельное окно настроек
    'open_settings_window', 'fit_settings_window', 'close_settings_window',
    // Центр уведомлений (колокольчик)
    'get_notification_history', 'clear_notifications',
    // Аккаунт YouTube (settings.js)
    'youtube_status', 'youtube_login_open', 'youtube_check_session',
    'youtube_delete_session', 'youtube_mark', 'youtube_mark_cancel',
    'youtube_mark_cancel_current',
    // «О программе»
    'get_about_assets', 'get_changelog', 'open_log_file',
    // Обновления (GitHub Releases)
    'updates_state', 'updates_check', 'updates_apply', 'updates_install',
    'updates_mark_seen',
  ];

  function call(method) {
    var args = Array.prototype.slice.call(arguments, 1);
    if (api) return api[method].apply(api, args);
    return new Promise(function (resolve, reject) {
      pending.push({ method: method, args: args, resolve: resolve, reject: reject });
    });
  }

  function init() {
    function tryReady() {
      var pyapi = window.pywebview && window.pywebview.api;
      if (!pyapi) { setTimeout(tryReady, 100); return; }
      api = pyapi;
      var q = pending.splice(0);
      q.forEach(function (item) {
        try {
          Promise.resolve(api[item.method].apply(api, item.args))
            .then(item.resolve, item.reject);
        } catch (err) { item.reject(err); }
      });
      if (window.App && App._resolveReady) App._resolveReady();
    }
    if (document.readyState === 'complete') tryReady();
    else window.addEventListener('load', tryReady);
    // pywebviewready может прийти раньше load — подстраховка
    window.addEventListener('pywebviewready', tryReady);
  }

  var installInFlight = false;
  var installAccepted = false;

  function updatesInstallOnce() {
    if (installAccepted || installInFlight) {
      return Promise.resolve({ ok: false, duplicate: true });
    }
    installInFlight = true;
    return Promise.resolve().then(function () { return exports.updates_install(); })
      .then(function (res) {
        installInFlight = false;
        if (res && res.ok) installAccepted = true;
        return res;
      }, function (err) {
        installInFlight = false;
        throw err;
      });
  }

  var exports = { call: call, updates_install_once: updatesInstallOnce };
  METHODS.forEach(function (m) {
    exports[m] = function () { return call.apply(null, [m].concat(Array.prototype.slice.call(arguments))); };
  });

  // Превью через bridge: data-URL из дискового кэша (data/thumb_cache),
  // JS-Map по video_id — не дёргать bridge на каждую перерисовку.
  var thumbCache = new Map();
  exports.get_thumbnail = function (video_id) {
    var cached = thumbCache.get(video_id);
    if (cached) return Promise.resolve(cached);
    return call('get_thumbnail', video_id).then(function (res) {
      if (res && res.ok && res.data_url) {
        thumbCache.set(video_id, res.data_url);
        return res.data_url;
      }
      return null;
    }).catch(function () { return null; });
  };

  var variantThumbCache = new Map();
  var variantThumbPending = new Map();
  exports.get_thumbnail_variant = function (video_id, index) {
    var key = video_id + ':' + index;
    if (variantThumbCache.has(key)) return Promise.resolve(variantThumbCache.get(key));
    if (variantThumbPending.has(key)) return variantThumbPending.get(key);
    var pending = call('get_thumbnail_variant', video_id, index).then(function (res) {
      var url = (res && res.ok && res.data_url) ? res.data_url : null;
      if (url) variantThumbCache.set(key, url);
      return url;
    }).catch(function () { return null; }).then(function (url) {
      variantThumbPending.delete(key);
      return url;
    });
    variantThumbPending.set(key, pending);
    return pending;
  };

  // Аватар канала: JS-Map по video_id — не дёргать bridge на каждую
  // перерисовку (5 Гц тик); ошибки кратко кэшируются для повторной попытки.
  var avatarCache = new Map();
  var avatarPending = new Map();
  var avatarFailures = new Map();
  exports.get_channel_avatar = function (video_id) {
    if (avatarCache.has(video_id)) {
      return Promise.resolve(avatarCache.get(video_id));
    }
    if (avatarPending.has(video_id)) return avatarPending.get(video_id);
    var failedAt = avatarFailures.get(video_id) || 0;
    if (Date.now() - failedAt < 30000) return Promise.resolve(null);
    var pending = call('get_channel_avatar', video_id).then(function (res) {
      var url = (res && res.ok && res.data_url) ? res.data_url : null;
      if (url) {
        avatarCache.set(video_id, url);
        avatarFailures.delete(video_id);
      } else {
        avatarFailures.set(video_id, Date.now());
      }
      return url;
    }).catch(function () {
      avatarFailures.set(video_id, Date.now());
      return null;
    }).then(function (url) {
      avatarPending.delete(video_id);
      return url;
    });
    avatarPending.set(video_id, pending);
    return pending;
  };

  exports.set_thumbnail_variant = function (video_id, index) {
    return call('set_thumbnail_variant', video_id, index).then(function (res) {
      if (res && res.ok) thumbCache.delete(video_id);
      return res;
    });
  };

  // Ремонт файла: отдельного метода в мосте нет — действие context_action.
  exports.probe_repair = function (video_id, kind) {
    return call('context_action', video_id, 'probe_repair');
  };

  init();
  window.Api = exports;
  return exports;
})();

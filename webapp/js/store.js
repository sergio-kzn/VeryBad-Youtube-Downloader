// Состояние задач: Map video_id -> snapshot; контракт моста
// window.App.onTasks(changed, meta) и window.App.onEngineEvent(event, payload).
// Логика фильтра — общий изоморфный модуль Filter (js/filter.js).
var Store = (function () {
  var tasks = new Map();      // video_id -> snapshot
  var meta = {};              // {global_paused, stats}
  var listeners = [];

  function mergeSnapshot(changed, newMeta) {
    // Приходят только изменённые задачи (дедуп на Python)
    changed.forEach(function (t) { tasks.set(t.video_id, t); });
    if (newMeta) meta = newMeta;
    notify();
  }

  function onEngineEvent(event, payload) {
    if (payload && ((event === 'task_completed' && payload.status === 'repair_done') ||
                    (event === 'mark_finished' && payload.deleted === true))) {
      tasks.delete(payload.video_id);
      notify();
      return;
    }
    // Ключ состояния — payload.task.video_id, не id события
    var task = payload && payload.task;
    if (task && task.video_id) {
      var existing = tasks.get(task.video_id) || {};
      tasks.set(task.video_id, Object.assign({}, existing, task));
      notify();
    }
  }

  function notify() { listeners.forEach(function (fn) { fn(); }); }
  function subscribe(fn) { listeners.push(fn); }

  return {
    mergeSnapshot: mergeSnapshot,
    onEngineEvent: onEngineEvent,
    tasks: function () { return Array.from(tasks.values()); },
    get: function (id) { return tasks.get(id) || null; },
    ids: function () { return Array.from(tasks.keys()); },
    remove: function (id) { tasks.delete(id); notify(); },
    meta: function () { return meta; },
    counts: function () { return Filter.counts(Array.from(tasks.values())); },
    bucket: function (t) { return Filter.bucket(t); },
    subscribe: subscribe,
  };
})();

// window.App — жёсткий контракт моста (webapp_bridge.py onEngineEvent/onTasks)
var App = (function () {
  var readyResolve;
  var ready = new Promise(function (res) { readyResolve = res; });
  var app = {
    ready: ready,
    _resolveReady: readyResolve,
    onTasks: function (changed, meta) { Store.mergeSnapshot(changed, meta); },
    onEngineEvent: function (event, payload) { Store.onEngineEvent(event, payload); },
    // Хуки, вызываемые Python'ом (webview_app.py)
    openPasteDialog: function (prefill) {
      var dlg = document.getElementById('pasteDialog');
      document.getElementById('pasteInput').value = prefill || '';
      dlg.classList.remove('hidden');
    },
    confirmMultiPaste: function (links, autoStart, audioOnly) {
      links.forEach(function (url) {
        Api.add_url(url, !!autoStart, !!audioOnly);
      });
    },
    confirmQuit: function () {
      // Диалог подтверждения появится в фазе 3; пока подтверждаем выход
      if (window.confirm(I18n.t('Есть незавершённые загрузки.\nВы действительно хотите выйти?'))) {
        Api.force_quit();
      }
    },
    setTheme: function (name) {
      if (['dark', 'light'].indexOf(name) < 0) return;
      document.documentElement.setAttribute('data-theme', name);
    },
  };
  window.App = app;
  return app;
})();

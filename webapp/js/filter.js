// Фильтр задач: чистые функции над снимком задачи.
// Экспортируется в браузер и CommonJS для регрессионных тестов.
var Filter = (function () {
  var FILTER_KEYS = ['all', 'active', 'completed', 'error'];

  // Ошибка может принадлежать загрузке или проверке готового файла.
  function isFileError(t) {
    if (!t) return false;
    var status = t.status || '';
    if (status === 'error' || status === 'cancelled') return true;
    if (status !== 'completed') return false;
    if ((t.probe_state || '') === 'error' || t.file_missing) return true;
    var markErr = t.mark_error || '';
    if (markErr && !t.mark_cancelled) return true;
    return false;
  }

  // Членства вкладок могут пересекаться.
  function memberships(t) {
    var status = (t && t.status) || '';
    var result = ['all'];
    var fileError = isFileError(t);
    if (fileError) result.push('error');
    if (status === 'completed' && !(t && t.file_missing)) result.push('completed');

    var markErrorOnly = status === 'completed' && !!(t && t.mark_error)
      && !t.mark_cancelled && !t.file_missing && (t.probe_state || '') !== 'error';
    var activeOperation = !!(t && (t.marking_youtube || t.deletion_queued
      || t.probe_state === 'checking'));
    if (activeOperation && !fileError) result.push('active');
    else if (['fetching', 'downloading', 'retrying'].indexOf(status) >= 0) result.push('active');
    else if (!fileError && status !== 'completed') result.push('active');
    if (markErrorOnly) result = result.filter(function (key) { return key !== 'active'; });
    return result;
  }

  // Совместимость: первичное ведро, не использовать для memberships/counts/matches.
  function bucket(t) {
    var m = memberships(t);
    if (m.indexOf('error') >= 0) return 'error';
    if (m.indexOf('active') >= 0) return 'active';
    return 'completed';
  }

  // Счётчики учитывают пересекающиеся членства.
  function counts(tasks) {
    var c = { all: 0, active: 0, completed: 0, error: 0 };
    (tasks || []).forEach(function (t) {
      c.all += 1;
      memberships(t).forEach(function (key) { if (key !== 'all') c[key] += 1; });
    });
    return c;
  }

  // Порт TaskFilterBar.matches: вкладка + поиск по title/author
  function matches(t, key, query) {
    if (key && key !== 'all' && memberships(t).indexOf(key) < 0) return false;
    var text = (query || '').trim().toLowerCase();
    if (text) {
      var title = (t.title || '').toLowerCase();
      var author = (t.author || '').toLowerCase();
      if (title.indexOf(text) < 0 && author.indexOf(text) < 0) return false;
    }
    return true;
  }

  var exports = {
    FILTER_KEYS: FILTER_KEYS,
    isFileError: isFileError,
    memberships: memberships,
    bucket: bucket,
    counts: counts,
    matches: matches,
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = exports;
  return exports;
})();

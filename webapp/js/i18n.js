// i18n: словари приходят через Api.get_locales; ключ = русская строка.
// t(key) = dict[key] ?? key — та же деградация, что tr() в i18n.py.
var I18n = (function () {
  var dicts = {};   // lang -> {ключ: перевод}
  var current = 'ru';

  function load(lang, dict) {
    dicts[lang] = dict || {};
    current = lang;
  }

  function format(str, args) {
    if (!args || !args.length || str.indexOf('{') < 0) return str;
    var i = 0;
    return str.replace(/\{\}/g, function () { return args[i++]; });
  }

  function t(key) {
    var dict = dicts[current] || {};
    var args = Array.prototype.slice.call(arguments, 1);
    return format(dict[key] !== undefined ? dict[key] : key, args);
  }

  return { load: load, t: t, current: function () { return current; } };
})();

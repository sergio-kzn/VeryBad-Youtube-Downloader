// Проверяем обработчики настоящего меню без WebView и без сетевых запросов.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const cases = JSON.parse(fs.readFileSync(0, 'utf8'));
const calls = [];
let menu, items;
function element(tag) {
  return {
    tag, children: [], style: {}, setAttribute() {}, remove() { menu = null; },
    addEventListener(key, fn) { this[key] = fn; },
    appendChild(child) { this.children.push(child); },
    add(option) { this.children.push(option); },
    getBoundingClientRect() { return { width: 200, height: 100 }; },
  };
}
const context = {
  document: { createElement: element, addEventListener() {}, body: { appendChild(el) { menu = el; } } },
  window: { innerWidth: 640, innerHeight: 480 },
  Option: function (label, value) { this.value = value; },
  I18n: { t: text => text }, Toolbar: { refresh() {} },
  Dialogs: { toast() {}, showSubtitles: (...args) => calls.push(['show', ...args]) },
  Api: {
    get_context_menu: async () => ({ items }),
    download_subtitles: async (...args) => { calls.push(['download', ...args]); return { ok: true }; },
  },
};
vm.runInNewContext(fs.readFileSync('webapp/js/contextmenu.js', 'utf8'), context);
(async () => {
  for (const [index, data] of cases.entries()) {
    items = data;
    for (const [i, action] of ['show', 'download'].entries()) {
      context.ContextMenu.open('fixture', 10, 10);
      await Promise.resolve();
      const control = menu.children[i];
      if (!index) {
        assert.equal(control.disabled, true);
        assert.equal(control.click, undefined);
        continue;
      }
      if (index === 1) {
        assert.equal(control.tag, 'button');
        control.click({ stopPropagation() {} });
      } else {
        assert.equal(control.tag, 'select');
        assert.equal(control.children[0].disabled, true);
        assert.deepEqual(control.children.slice(1).map(o => o.value).sort(), ['en', 'ru']);
        control.value = 'ru';
        control.change();
      }
      assert.equal(menu, null);
      assert.deepEqual(calls.shift(), [action, 'fixture', index === 1 ? 'en' : 'ru']);
    }
  }
  assert.equal(calls.length, 0);
})().catch(error => { console.error(error); process.exitCode = 1; });

// Настоящие обработчики галереи с тестовым мостом, без сети и WebView.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
function element(tag) {
  return {
    tag, dataset: {}, children: [], classList: { add() {}, remove() {} },
    appendChild(child) { this.children.push(child); },
    addEventListener(name, callback) { this[name] = callback; },
    querySelector(selector) { return this.children.find(el => el.tag === selector || el.tag === 'button'); },
  };
}
const task = { video_id: 'video', thumbnail_variants: [{ name: '1', url: 'original' }] };
const selected = [];
let body, reply;
const api = {
  async get_thumbnail_variant() { return reply; },
  async set_thumbnail_variant(...args) { selected.push(args); return { ok: true }; },
};
const context = {
  window: { pywebview: { api }, addEventListener() {} },
  document: { readyState: 'complete', createElement: element, getElementById: () => body },
  Store: { get: () => task }, Toolbar: { refresh() {} },
};
for (const name of ['api', 'dialogs']) {
  vm.runInNewContext(fs.readFileSync(`webapp/js/${name}.js`, 'utf8'), context);
}
(async () => {
  for (const larger of ['', 'large']) {
    body = element('div');
    reply = { ok: true, data_url: larger || 'original', larger_url: larger };
    context.Dialogs.showThumbnailGallery('video');
    const button = body.children[0];
    button.click();
    await new Promise(setImmediate);
    assert.equal(button.children[0].src, reply.data_url);
    assert.deepEqual(selected.shift(), ['video', 0, larger]);
  }
})().catch(error => { console.error(error); process.exitCode = 1; });

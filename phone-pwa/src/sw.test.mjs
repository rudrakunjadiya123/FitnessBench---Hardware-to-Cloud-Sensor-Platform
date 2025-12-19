import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

test('service worker intercepts only the app shell and static assets', () => {
  const listeners = new Map();
  const context = {
    self: {
      location: { origin: 'https://fitness.example' },
      addEventListener(name, listener) { listeners.set(name, listener); },
    },
    fetch: async () => ({ ok: false }),
    URL,
  };
  vm.runInNewContext(readFileSync(new URL('../public/sw.js', import.meta.url), 'utf8'), context);
  const fetchListener = listeners.get('fetch');
  assert.equal(typeof fetchListener, 'function');

  function intercepted(path, method = 'GET') {
    let handled = false;
    fetchListener({
      request: { method, url: `https://fitness.example${path}` },
      respondWith() { handled = true; },
    });
    return handled;
  }

  assert.equal(intercepted('/'), true);
  assert.equal(intercepted('/assets/index-123.js'), true);
  assert.equal(intercepted('/v1/sessions/abc/report'), false);
  assert.equal(intercepted('/private-data'), false);
  assert.equal(intercepted('/v1/sessions', 'POST'), false);
});

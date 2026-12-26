'use strict';

/*
 * Hub UI DOM/API smoke test.
 *
 * Loads hub/static/index.html + hub/static/app.js in linkedom, runs the UI
 * against a real hub server bound to an ephemeral loopback port with a
 * disposable data directory, and checks the browser contract end to end:
 *
 *   - sign-in rejects an empty and a wrong token, accepts the real token;
 *   - the token lives in sessionStorage and the Authorization header only,
 *     never in the DOM or a request URL;
 *   - the library defaults to uploaded packages, with a labelled filter;
 *   - the table and detail show parsed metadata and human-readable package status;
 *   - plans preserve dependency-first order and distinguish incomplete packages,
 *     missing dependencies and cycles;
 *   - search filters by name, slug, category and dependency;
 *   - the page exposes no upload/delete control and issues GET requests only;
 *   - sign-out clears the token, table, selection and plan;
 *   - a stored token resumes the session and a stale one is discarded.
 *
 * Run from the repository root:
 *   NODE_PATH=/path/to/node_modules node tests/gui-smoke-hub.cjs
 *
 * linkedom is required via NODE_PATH (or an installed node_modules); the
 * Python hub uses only the standard library. This is a DOM/API smoke test,
 * not a real browser render check.
 */

const { parseHTML } = require('linkedom');
const { spawn } = require('node:child_process');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');

const REPO_ROOT = path.resolve(__dirname, '..');
const HUB_HTML = path.join(REPO_ROOT, 'hub', 'static', 'index.html');
const HUB_JS = path.join(REPO_ROOT, 'hub', 'static', 'app.js');

const TOKEN = 'S6-HUB-UI-TOKEN-0123456789abcdef';
const WRONG_TOKEN = 'S6-HUB-UI-WRONG-TOKEN-0123456789abcdef';
const STORAGE_KEY = 'tscmod.hub.token';

const realFetch = globalThis.fetch;
let base = '';
let child = null;

function log(message) {
  process.stdout.write(`ok - ${message}\n`);
}

function wait(fn, label) {
  return (async () => {
    for (let i = 0; i < 800; i += 1) {
      if (fn()) return;
      await new Promise((resolve) => setTimeout(resolve, 10));
    }
    throw new Error(`Timed out waiting for ${label}`);
  })();
}

/* ---------------- hub server process ---------------- */

function startHub(dataDir) {
  return new Promise((resolve, reject) => {
    let out = '';
    let err = '';
    let settled = false;
    const proc = spawn(
      'python3',
      ['-u', '-m', 'hub.server', '--host', '127.0.0.1', '--port', '0', '--data-dir', dataDir],
      {
        cwd: REPO_ROOT,
        env: {
          ...process.env,
          TSCMM_HUB_TOKEN: TOKEN,
          TSCMM_HUB_HOST: '127.0.0.1',
          PYTHONDONTWRITEBYTECODE: '1',
        },
        stdio: ['ignore', 'pipe', 'pipe'],
      }
    );
    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      try { proc.kill('SIGTERM'); } catch (_err) { /* already gone */ }
      reject(new Error(`hub did not start within 15s\n${(err + out).slice(-800)}`));
    }, 15000);
    proc.stdout.on('data', (chunk) => {
      out += String(chunk);
      const match = out.match(/hub: listening on http:\/\/127\.0\.0\.1:(\d+)/);
      if (match && !settled) {
        settled = true;
        clearTimeout(timer);
        child = proc;
        resolve(`http://127.0.0.1:${match[1]}`);
      }
    });
    proc.stderr.on('data', (chunk) => {
      err += String(chunk);
      if (err.length > 12000) err = err.slice(-6000);
    });
    proc.on('error', (error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      reject(error);
    });
    proc.once('exit', (code, signal) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      reject(new Error(`hub exited (${code}/${signal}) before listening\n${(err + out).slice(-800)}`));
    });
  });
}

function stopHub() {
  return new Promise((resolve) => {
    if (!child || child.exitCode !== null || child.signalCode !== null) { resolve(); return; }
    const proc = child;
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      clearTimeout(grace);
      clearTimeout(final);
      resolve();
    };
    const grace = setTimeout(() => {
      try { proc.kill('SIGKILL'); } catch (_err) { finish(); }
    }, 1500);
    const final = setTimeout(finish, 6000);
    proc.once('exit', finish);
    try { proc.kill('SIGTERM'); } catch (_err) { finish(); }
  });
}

/* ---------------- hub seed helpers (direct, not UI traffic) ---------------- */

async function hubJson(method, pathname, body, token = TOKEN) {
  const headers = { Accept: 'application/json', Authorization: `Bearer ${token}` };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await realFetch(base + pathname, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await response.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch (_err) { data = null; }
  assert.equal(response.ok, true, `${method} ${pathname} -> HTTP ${response.status}: ${text.slice(0, 300)}`);
  return data;
}

function fakePackage(label, size) {
  const seed = crypto.createHash('sha256').update(label).digest();
  const out = Buffer.alloc(size);
  for (let i = 0; i < size; i += 1) out[i] = seed[i % seed.length];
  out[0] = 0x50; // "PK\x03\x04" so it looks like a zip header
  out[1] = 0x4b;
  out[2] = 0x03;
  out[3] = 0x04;
  return out;
}

async function seedMod(spec) {
  const data = fakePackage(spec.filename, spec.size);
  const sha256 = crypto.createHash('sha256').update(data).digest('hex');
  const payload = {
    filename: spec.filename,
    size: data.length,
    sha256,
    name: spec.localised ? undefined : spec.slug,
    version: '1.0',
    provider: spec.provider || 'Fixture',
    product: spec.product || '',
    category: spec.category || '',
    dependencies: spec.dependencies || [],
  };
  if (spec.localised) payload.localised = spec.localised;
  const created = await hubJson('POST', '/api/mods', payload);
  assert.equal(created.ok, true);
  assert.equal(created.slug, spec.slug, `slug for ${spec.filename}`);
  if (spec.upload) {
    const response = await realFetch(`${base}/api/mods/${created.id}/package`, {
      method: 'PUT',
      headers: {
        Authorization: `Bearer ${TOKEN}`,
        'Content-Type': 'application/octet-stream',
      },
      body: data,
    });
    const text = await response.text();
    assert.equal(response.status, 200, `upload ${spec.slug} -> HTTP ${response.status}: ${text.slice(0, 300)}`);
  }
  return { id: created.id, slug: created.slug, sha256 };
}

function seedFixtures() {
  return (async () => {
    const ids = {};
    // Ready, no dependencies: dependency target and plan-order predecessor.
    ids.asset = await seedMod({
      filename: 'AssetPack.zip', slug: 'asset-pack', size: 512, upload: true,
      localised: '[V1.2] -> Asset Pack', category: 'assets', product: 'Base',
    });
    // Ready, depends on Asset Pack: parsed name and version come from localised.
    ids.route = await seedMod({
      filename: 'Apeldoorn.zip', slug: 'apeldoorn-amersfoort', size: 2048, upload: true,
      localised: '[V2.0] -> Apeldoorn -> Amersfoort', category: 'routes', product: 'Routes 64',
      dependencies: ['asset-pack'],
    });
    // Reserved, depends on a slug that does not exist: missing-dependency chip/plan.
    ids.ghost = await seedMod({
      filename: 'GhostRoute.zip', slug: 'ghost-route', size: 100, upload: false,
      localised: '[V0.9] -> Ghost Route', category: 'routes', product: 'Routes',
      dependencies: ['ghost-dep'],
    });
    // Reserved pair that depend on each other: dependency cycle.
    ids.cycleA = await seedMod({
      filename: 'CycleA.zip', slug: 'cycle-a', size: 300, upload: false,
      localised: '[V1.0] -> Cycle A', category: 'testing', product: 'Loops',
      dependencies: ['cycle-b'],
    });
    ids.cycleB = await seedMod({
      filename: 'CycleB.zip', slug: 'cycle-b', size: 300, upload: false,
      localised: '[V1.0] -> Cycle B', category: 'testing', product: 'Loops',
      dependencies: ['cycle-a'],
    });
    // Ready, accented raw localised text and distinct provider for search.
    ids.cafe = await seedMod({
      filename: 'CafeUtrecht.zip', slug: 'cafe-utrecht', size: 1048576, upload: true,
      localised: '[V1.0] -> Café -> Utrecht', provider: 'Atelier', category: 'routes', product: 'Routes',
    });
    // Uploaded, but its existing dependency is not yet uploaded (not absent).
    ids.extension = await seedMod({
      filename: 'Extension.zip', slug: 'extension', size: 440, upload: true,
      localised: '[V1.0] -> Extension', category: 'add-ons', dependencies: ['ghost-route'],
    });
    return ids;
  })();
}

/* ---------------- DOM harness ---------------- */

function mountUi(initialToken) {
  const html = fs.readFileSync(HUB_HTML, 'utf8');
  const source = fs.readFileSync(HUB_JS, 'utf8');
  const { document, window: domWindow } = parseHTML(html);

  const items = new Map();
  if (initialToken) items.set(STORAGE_KEY, initialToken);
  const storage = {
    getItem(key) { return items.has(String(key)) ? items.get(String(key)) : null; },
    setItem(key, value) { items.set(String(key), String(value)); },
    removeItem(key) { items.delete(String(key)); },
    clear() { items.clear(); },
    key(index) { return [...items.keys()][index] ?? null; },
    get length() { return items.size; },
  };
  const requests = [];
  const later = (fn, ms) => {
    const timer = globalThis.setTimeout(fn, ms);
    if (timer && typeof timer.unref === 'function') timer.unref();
    return timer;
  };
  const uiFetch = async (resource, options = {}) => {
    const target = new URL(String(resource), base);
    const headers = { ...(options.headers || {}) };
    requests.push({
      method: String(options.method || 'GET').toUpperCase(),
      path: target.pathname + target.search,
      url: target.href,
      headers,
    });
    return realFetch(target.href, options);
  };

  // NOTE: linkedom's window proxies assignments onto globalThis, so assigning
  // window.fetch/window.setTimeout would replace Node's own globals. Hand the
  // app a plain window object instead; only these properties are used.
  const appWindow = {
    document,
    sessionStorage: storage,
    setTimeout: later,
    clearTimeout,
    fetch: uiFetch,
    Event: domWindow.Event,
  };

  vm.runInNewContext(source, {
    document,
    window: appWindow,
    fetch: uiFetch,
    setTimeout: later,
    clearTimeout,
    console,
  });

  const $ = (id) => document.getElementById(id);
  const fire = (element, type, init = {}) => {
    const event = new domWindow.Event(type, { bubbles: true });
    for (const [key, value] of Object.entries(init)) {
      Object.defineProperty(event, key, { value });
    }
    element.dispatchEvent(event);
  };
  const input = (id, value) => {
    const element = $(id);
    element.value = value;
    fire(element, 'input');
  };
  const check = (id, checked) => {
    const element = $(id);
    element.checked = checked;
    fire(element, 'change');
  };
  return {
    document,
    $,
    storage,
    requests,
    html: () => document.documentElement.outerHTML,
    visibleText: () => document.body.textContent || '',
    click: (element) => fire(element, 'click'),
    submit: (element) => fire(element, 'submit'),
    input,
    check,
    rows: () => [...document.querySelectorAll('#mods-body tr')],
    selectBySlug: (slug, clickDetail = 1) => {
      const row = document.querySelectorAll('#mods-body tr');
      const match = [...row].find((tr) => tr.querySelector('.mod-slug')?.textContent === slug);
      assert(match, `table row for slug ${slug}`);
      const button = match.querySelector('button[data-select]');
      assert(button, `select button for slug ${slug}`);
      fire(button, 'click', { detail: clickDetail });
      return button;
    },
  };
}

const rowBySlug = (ui, slug) => {
  const row = ui.rows().find((tr) => tr.querySelector('.mod-slug')?.textContent === slug);
  assert(row, `table row for slug ${slug}`);
  return row;
};
const cellsOf = (row) => [...row.querySelectorAll('td')];
const planItems = (ui) => [...ui.document.querySelectorAll('#plan-region .plan-list > li')];

/* ---------------- test flow ---------------- */

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'tsc-hub-ui-'));
  process.once('exit', () => {
    try { fs.rmSync(tmp, { recursive: true, force: true }); } catch (_err) { /* ignore */ }
  });

  try {
    base = await startHub(path.join(tmp, 'data'));
    log(`hub server up at ${base} with a temp data dir`);

    const ids = await seedFixtures();
    const seeded = await hubJson('GET', '/api/mods');
    const health = await hubJson('GET', '/api/health');
    assert.equal(seeded.mods.length, 7, 'seven fixture mods listed by the API');
    assert.equal(health.mods, 7);
    assert.equal(health.packages, 4);
    log('seeded 7 mods: 4 ready, 3 reserved (incl. missing-dep and cycle fixtures)');

    /* ---- sign-in: empty and wrong tokens ---- */
    const ui = mountUi();
    const $ = ui.$;

    assert.equal($('signin-view').hidden, false);
    assert.equal($('app-view').hidden, true);
    assert.equal($('signout-btn').hidden, true);
    assert.equal($('hub-pill').hidden, true);
    assert.equal(ui.requests.length, 0, 'no stored token: no API traffic before sign-in');
    assert.equal($('token-input').getAttribute('type'), 'password');
    assert.equal($('token-input').getAttribute('autocomplete'), 'off');
    assert.match($('signin-view').textContent, /To publish or install, use the Windows manager → Hub\./);

    // Empty token is refused locally, without a request.
    ui.submit($('signin-form'));
    assert.equal($('signin-error').textContent, 'Enter the hub token to sign in.');
    assert.equal($('signin-error').getAttribute('role'), 'alert');
    assert.equal($('token-input').getAttribute('aria-invalid'), 'true');
    assert.equal(ui.requests.length, 0);

    // Typing clears aria-invalid; a wrong token gets a 401 and is not stored.
    ui.input('token-input', WRONG_TOKEN);
    assert.equal($('token-input').hasAttribute('aria-invalid'), false);
    ui.submit($('signin-form'));
    await wait(() => $('signin-error').textContent.includes('Sign-in failed'), 'wrong-token rejection');
    assert.equal($('signin-error').textContent, 'Sign-in failed. Check the hub token and try again.');
    assert.equal($('token-input').getAttribute('aria-invalid'), 'true');
    assert.equal($('signin-note').textContent, '');
    assert.equal($('app-view').hidden, true);
    assert.equal(ui.storage.getItem(STORAGE_KEY), null);
    assert.equal(ui.storage.length, 0);
    assert.equal($('signin-btn').getAttribute('aria-busy'), null);
    assert.equal(ui.requests.length, 1);
    assert.equal(ui.requests[0].method, 'GET');
    assert.equal(ui.requests[0].path, '/api/health');
    assert.equal(ui.requests[0].headers.Authorization, `Bearer ${WRONG_TOKEN}`);
    assert.equal(ui.requests[0].url.includes(WRONG_TOKEN), false, 'token must not be in the URL');
    log('sign-in refuses an empty token locally and a wrong token with HTTP 401');

    /* ---- sign-in: correct token ---- */
    let libraryFocused = false;
    $('mods-heading').addEventListener('focus', () => { libraryFocused = true; }, { once: true });
    ui.input('token-input', TOKEN);
    assert.equal($('token-input').hasAttribute('aria-invalid'), false);
    ui.submit($('signin-form'));
    await wait(
      () => $('app-view').hidden === false && ui.rows().length === 4,
      'signed-in mod table'
    );
    await wait(() => $('sr-status').textContent === '4 mods shown · 3 hidden (no uploaded package).', 'load announcement');

    assert.equal($('signin-view').hidden, true);
    assert.equal($('signin-error').textContent, '');
    assert.equal($('signin-note').textContent, '');
    assert.equal($('signout-btn').hidden, false);
    assert.equal($('hub-pill').hidden, false);
    assert.equal($('hub-pill').textContent, `Hub v${String(health.version).replace(/^v/i, '')}`);
    assert.equal($('hub-pill').getAttribute('title'), '7 mods, 4 packages');
    assert.equal($('token-input').value, '', 'token input is cleared after sign-in');
    assert.equal($('mod-count').textContent, '4 mods shown · 3 hidden (no uploaded package)');
    assert.equal($('list-status').textContent, '');
    assert.equal($('mods-table-wrap').hidden, false);
    assert.equal($('mods-empty').hidden, true);
    assert.equal($('empty-detail-hint').hidden, false);
    assert.equal($('detail-card').hidden, true);
    assert.equal($('refresh-btn').getAttribute('aria-busy'), null);
    assert.equal($('refresh-btn').getAttribute('aria-disabled'), null);
    assert.equal($('app-view').getAttribute('aria-labelledby'), 'mods-heading');
    assert.equal($('mods-heading').textContent, 'Read-only library');
    assert.equal($('mods-heading').getAttribute('tabindex'), '-1');
    assert.equal(libraryFocused, true, 'sign-in moves programmatic focus to the library heading');
    assert.equal($('sr-status').getAttribute('role'), 'status');
    assert.equal($('sr-status').getAttribute('aria-live'), 'polite');
    assert.equal($('show-incomplete').getAttribute('type'), 'checkbox');
    assert.equal($('show-incomplete').checked, false);
    assert.equal(ui.document.querySelector('label[for="show-incomplete"]').textContent.trim(), 'Include mods not yet uploaded');
    assert.equal(ui.document.querySelector('label[for="mods-search"]').textContent, 'Search mods');
    assert.deepEqual(
      [...ui.document.querySelectorAll('.toolbar input, .toolbar button')].map((control) => control.id),
      ['mods-search', 'show-incomplete', 'refresh-btn']
    );
    assert.equal(ui.rows().every((row) => cellsOf(row)[4].textContent === 'Package uploaded'), true);

    // Token storage: sessionStorage only, never the DOM.
    assert.equal(ui.storage.getItem(STORAGE_KEY), TOKEN);
    assert.equal(ui.storage.length, 1);
    assert.equal(ui.html().includes(TOKEN), false, 'token must not appear in the DOM markup');
    assert.equal(ui.visibleText().includes(TOKEN), false, 'token must not appear in visible text');
    assert.equal(ui.visibleText().includes(WRONG_TOKEN), false);

    // Requests: health check then mod list, both GET with the bearer header.
    assert.deepEqual(ui.requests.map((r) => r.path), ['/api/health', '/api/health', '/api/mods']);
    for (const request of ui.requests) {
      assert.equal(request.method, 'GET');
      assert.equal(request.url.includes(TOKEN), false, 'token must not appear in a request URL');
      assert.equal(new URL(request.url).search, '', 'UI requests carry no query string');
    }
    assert.equal(ui.requests[1].headers.Authorization, `Bearer ${TOKEN}`);
    assert.equal(ui.requests[2].headers.Authorization, `Bearer ${TOKEN}`);
    assert.equal(ui.requests[2].headers.Accept, 'application/json');
    log('sign-in succeeds; token kept in sessionStorage and Bearer header only');

    /* ---- ready-only filter and search interaction ---- */
    ui.input('mods-search', 'GHOST-DEP');
    assert.equal(ui.rows().length, 0);
    assert.equal($('empty-detail-hint').hidden, true, 'do not ask the user to select a row when there are none');
    assert.match($('mods-empty').textContent, /No uploaded packages match your search.*Include mods not yet uploaded/);
    ui.check('show-incomplete', true);
    await wait(() => $('sr-status').textContent === '1 mod shown.', 'filter announcement');
    assert.equal(ui.rows().length, 1);
    assert.equal(ui.rows()[0].querySelector('.mod-slug').textContent, 'ghost-route');
    assert.equal($('mods-search').value, 'GHOST-DEP', 'filter preserves the current search');
    assert.equal(ui.requests.length, 3, 'searching and toggling the filter use the loaded library only');
    ui.input('mods-search', '');
    log('library defaults to uploaded packages and the labelled checkbox reveals incomplete entries');

    /* ---- mod table: parsed names/versions, states, dependency chips ---- */
    assert.equal(ui.rows().length, seeded.mods.length);

    const rowRoute = rowBySlug(ui, 'apeldoorn-amersfoort');
    const cellsRoute = cellsOf(rowRoute);
    assert.equal(cellsRoute.length, 6);
    const selectRoute = cellsRoute[0].querySelector('button.select-btn');
    assert(selectRoute);
    assert.equal(selectRoute.dataset.select, String(ids.route.id));
    assert.equal(selectRoute.querySelector('.sr-only').textContent, 'Select ');
    assert.equal(selectRoute.textContent, 'Select Apeldoorn -> Amersfoort');
    assert.equal(selectRoute.getAttribute('aria-current'), null);
    assert.equal(cellsRoute[0].querySelector('.mod-version').textContent, 'v2.0');
    assert.equal(cellsRoute[0].querySelector('.mod-slug').textContent, 'apeldoorn-amersfoort');
    assert.equal(cellsRoute[1].textContent, 'Fixture');
    assert.equal(cellsRoute[2].textContent, 'routes');
    assert.equal(cellsRoute[3].textContent, '2.0 KB');
    assert.equal(cellsRoute[4].textContent, 'Package uploaded');
    assert.equal(cellsRoute[4].querySelector('.pill').className, 'pill pill-ok');
    assert.equal(cellsRoute[5].querySelectorAll('.chip').length, 1);
    assert.equal(cellsRoute[5].querySelector('.chip').textContent, 'Asset Pack');
    assert.equal(cellsRoute[5].querySelector('.chip-missing'), null);
    assert.equal(rowRoute.textContent.includes('[V2.0]'), false, 'table shows the parsed name, not raw localised text');

    const rowAsset = rowBySlug(ui, 'asset-pack');
    const cellsAsset = cellsOf(rowAsset);
    assert.equal(cellsAsset[0].querySelector('.mod-version').textContent, 'v1.2');
    assert.equal(cellsAsset[0].querySelector('.mod-slug').textContent, 'asset-pack');
    assert.equal(cellsAsset[2].textContent, 'assets');
    assert.equal(cellsAsset[3].textContent, '512 B');
    assert.equal(cellsAsset[4].textContent, 'Package uploaded');
    assert.equal(cellsAsset[5].textContent, 'None');
    assert.equal(cellsAsset[5].querySelectorAll('.chip').length, 0);

    const rowGhost = rowBySlug(ui, 'ghost-route');
    const cellsGhost = cellsOf(rowGhost);
    assert.equal(cellsGhost[0].querySelector('button.select-btn').textContent, 'Select Ghost Route');
    assert.equal(cellsGhost[0].querySelector('.mod-version').textContent, 'v0.9');
    assert.equal(cellsGhost[3].textContent, '100 B');
    assert.equal(cellsGhost[4].textContent, 'Not yet uploaded');
    assert.equal(cellsGhost[4].querySelector('.pill').className, 'pill pill-muted');
    const ghostChip = cellsGhost[5].querySelector('.chip.chip-missing');
    assert(ghostChip, 'missing dependency chip in the table');
    assert.equal(ghostChip.getAttribute('title'), 'Dependency is not on this hub');
    assert.equal(ghostChip.querySelector('.chip-flag').textContent, 'missing');
    assert.match(ghostChip.textContent, /ghost-dep/);
    assert.equal(cellsGhost[5].querySelectorAll('.chip').length, 1);

    const rowCycleA = rowBySlug(ui, 'cycle-a');
    assert.equal(cellsOf(rowCycleA)[4].textContent, 'Not yet uploaded');
    assert.equal(cellsOf(rowCycleA)[5].querySelector('.chip').textContent, 'Cycle B');
    assert.equal(cellsOf(rowCycleA)[5].querySelector('.chip-missing'), null);
    const rowCycleB = rowBySlug(ui, 'cycle-b');
    assert.equal(cellsOf(rowCycleB)[5].querySelector('.chip').textContent, 'Cycle A');

    const rowCafe = rowBySlug(ui, 'cafe-utrecht');
    const cellsCafe = cellsOf(rowCafe);
    assert.equal(cellsCafe[0].querySelector('button.select-btn').textContent, 'Select Café -> Utrecht');
    assert.equal(cellsCafe[0].querySelector('.mod-version').textContent, 'v1.0');
    assert.equal(cellsCafe[0].querySelector('.mod-slug').textContent, 'cafe-utrecht');
    assert.equal(cellsCafe[1].textContent, 'Atelier');
    assert.equal(cellsCafe[3].textContent, '1.0 MB');
    assert.equal(cellsCafe[4].textContent, 'Package uploaded');
    assert.equal(cellsCafe[5].textContent, 'None');
    log('mod table shows parsed names/versions, states and missing-dependency chips');

    /* ---- search ---- */
    ui.input('mods-search', 'atelier');
    assert.equal(ui.rows().length, 1);
    assert.equal(ui.rows()[0].querySelector('.mod-slug').textContent, 'cafe-utrecht');
    assert.equal($('mod-count').textContent, '1 mod shown');
    assert.equal($('mods-table-wrap').hidden, false);

    ui.input('mods-search', 'routes');
    assert.equal(ui.rows().length, 3);
    assert.deepEqual(
      ui.rows().map((tr) => tr.querySelector('.mod-slug').textContent).sort(),
      ['apeldoorn-amersfoort', 'cafe-utrecht', 'ghost-route']
    );
    assert.equal($('mod-count').textContent, '3 mods shown');

    ui.input('mods-search', 'GHOST-DEP');
    assert.equal(ui.rows().length, 1);
    assert.equal(ui.rows()[0].querySelector('.mod-slug').textContent, 'ghost-route');
    assert.equal($('mod-count').textContent, '1 mod shown');

    ui.input('mods-search', 'no-such-mod-zzz');
    assert.equal(ui.rows().length, 0);
    assert.equal($('mods-table-wrap').hidden, true);
    assert.equal($('mods-empty').hidden, false);
    assert.equal($('mods-empty').textContent, 'No mods match your search.');
    assert.equal($('mod-count').textContent, '0 mods shown');

    ui.input('mods-search', '');
    assert.equal(ui.rows().length, 7);
    assert.equal($('mod-count').textContent, '7 mods shown');
    assert.equal($('mods-empty').hidden, true);
    assert.equal($('mods-table-wrap').hidden, false);
    log('search filters by provider, category, dependency and clears to the full list');

    /* ---- detail: raw localised text ---- */
    let detailFocused = false;
    $('detail-title').addEventListener('focus', () => { detailFocused = true; }, { once: true });
    ui.selectBySlug('cafe-utrecht', 0);
    await wait(() => $('detail-title').textContent === 'Café -> Utrecht', 'Café detail');
    assert.equal(detailFocused, true, 'keyboard-style activation moves programmatic focus to the detail heading');
    assert.equal($('detail-card').hidden, false);
    assert.equal($('empty-detail-hint').hidden, true);
    assert.equal($('detail-actions').hidden, false);
    assert.equal($('detail-error').textContent, '');
    assert.equal($('detail-state').querySelector('.pill.pill-ok').textContent, 'Package uploaded');
    assert.equal($('plan-region').children.length, 0);
    assert.equal($('plan-status').textContent, '');
    const selectedRows = ui.rows().filter((tr) => tr.classList.contains('selected'));
    assert.equal(selectedRows.length, 1);
    assert.equal(selectedRows[0].querySelector('.mod-slug').textContent, 'cafe-utrecht');
    assert.equal(selectedRows[0].querySelector('button[data-select]').getAttribute('aria-current'), 'true');
    assert.equal(rowBySlug(ui, 'apeldoorn-amersfoort').querySelector('button[data-select]').getAttribute('aria-current'), null);

    const detailBody = $('detail-body');
    const dl = detailBody.querySelector('dl.kv');
    assert(dl, 'detail key/value list');
    const kv = new Map();
    const dlChildren = [...dl.children];
    for (let i = 0; i + 1 < dlChildren.length; i += 2) {
      kv.set(dlChildren[i].textContent, dlChildren[i + 1].textContent);
    }
    assert.equal(kv.get('Slug'), 'cafe-utrecht');
    assert.equal(kv.get('Name'), 'Café -> Utrecht');
    assert.equal(kv.get('Version'), '1.0');
    assert.equal(kv.get('Parsed name'), 'Café -> Utrecht');
    assert.equal(kv.get('Parsed version'), '1.0');
    assert.equal(kv.get('Provider'), 'Atelier');
    assert.equal(kv.get('Product'), 'Routes');
    assert.equal(kv.get('Category'), 'routes');
    assert.equal(kv.get('Filename'), 'CafeUtrecht.zip');
    assert.equal(kv.get('Size'), '1.0 MB');
    assert.equal(kv.get('Package status'), 'Package uploaded');
    assert.equal(kv.get('SHA-256'), ids.cafe.sha256);
    assert.match(kv.get('Created'), /\d{4}-\d{2}-\d{2}T/);
    assert.match(kv.get('Updated'), /\d{4}-\d{2}-\d{2}T/);

    const raw = detailBody.querySelector('pre.raw');
    assert(raw, 'raw localised text block');
    assert.equal(raw.textContent, '[V1.0] -> Café -> Utrecht');
    assert.equal(raw.getAttribute('role'), 'group');
    assert.equal(raw.getAttribute('aria-label'), 'Raw localised text');
    assert.equal(raw.getAttribute('tabindex'), '0');
    assert.equal(detailBody.querySelector('#localised-heading').textContent, 'Raw localised text');
    assert.match(detailBody.textContent, /This mod declares no dependencies\./);
    log('mod detail shows parsed metadata and the raw localised text (accents intact)');

    /* ---- plan: selected mod only ---- */
    ui.click($('plan-btn'));
    await wait(
      () => planItems(ui).length === 1 && $('plan-btn').getAttribute('aria-busy') === null,
      'Café plan'
    );
    assert.equal($('plan-status').textContent, 'Dependency plan ready: 1 mod, the selected mod.');
    assert.match($('plan-status').className, /banner-ok/);
    assert.equal($('plan-btn').getAttribute('aria-disabled'), null);
    let items = planItems(ui);
    assert(items[0].classList.contains('plan-selected'));
    assert.equal(items[0].querySelector('.plan-name').textContent, 'Café -> Utrecht');
    assert.equal(items[0].querySelector('.pill').textContent, 'Selected');
    assert.equal(items[0].querySelector('.plan-size').textContent, '1.0 MB');
    assert.equal(ui.document.querySelector('#missing-heading'), null);
    assert.equal(ui.document.querySelector('#cycle-heading'), null);

    /* ---- plan: dependency-first order ---- */
    ui.selectBySlug('apeldoorn-amersfoort');
    await wait(
      () => $('detail-title').textContent === 'Apeldoorn -> Amersfoort' && $('detail-body').querySelector('dl.kv'),
      'route detail'
    );
    assert.equal($('plan-region').children.length, 0, 'plan is cleared on a new selection');
    assert.equal($('plan-status').textContent, '');
    assert.equal($('detail-card').hidden, false);
    assert.equal($('detail-state').querySelector('.pill.pill-ok').textContent, 'Package uploaded');
    assert.equal($('detail-body').querySelector('pre.raw').textContent, '[V2.0] -> Apeldoorn -> Amersfoort');
    const routeDeps = [...$('detail-body').querySelectorAll('.dep-list li')];
    assert.equal(routeDeps.length, 1);
    assert.equal(routeDeps[0].querySelector('.dep-name').textContent, 'Asset Pack');
    assert.equal(routeDeps[0].querySelector('.dep-slug').textContent, 'asset-pack');
    assert.equal(routeDeps[0].querySelector('.pill-bad'), null);
    assert.equal($('detail-body').querySelector('pre.raw').textContent.includes('V2.0'), true);

    ui.click($('plan-btn'));
    await wait(
      () => planItems(ui).length === 2 && $('plan-btn').getAttribute('aria-busy') === null,
      'route plan'
    );
    assert.equal(
      $('plan-status').textContent,
      'Dependency plan ready: 2 mods, dependencies first and the selected mod last.'
    );
    assert.match($('plan-status').className, /banner-ok/);
    items = planItems(ui);
    assert.deepEqual(
      items.map((li) => li.querySelector('.plan-name').textContent),
      ['Asset Pack', 'Apeldoorn -> Amersfoort']
    );
    assert.deepEqual(
      items.map((li) => li.querySelector('.pill').textContent),
      ['Dependency', 'Selected']
    );
    assert.deepEqual(
      items.map((li) => li.querySelector('.plan-main .small').textContent),
      ['v1.2', 'v2.0']
    );
    assert.deepEqual(
      items.map((li) => li.querySelector('.plan-size').textContent),
      ['512 B', '2.0 KB']
    );
    assert.deepEqual(
      items.map((li) => li.querySelector('.plan-main .mono.muted').textContent),
      ['asset-pack', 'apeldoorn-amersfoort']
    );
    assert.equal(items[0].classList.contains('plan-selected'), false);
    assert.equal(items[1].classList.contains('plan-selected'), true);
    log('plan orders dependencies first with the selected mod last');

    /* ---- plan: missing dependency ---- */
    ui.selectBySlug('ghost-route');
    await wait(
      () => $('detail-title').textContent === 'Ghost Route' && $('detail-body').querySelector('dl.kv'),
      'Ghost detail'
    );
    assert.equal($('detail-state').querySelector('.pill.pill-muted').textContent, 'Not yet uploaded');
    assert.match($('detail-body').textContent, /This mod is listed, but its package has not been uploaded yet/);
    assert.equal($('detail-body').querySelector('pre.raw').textContent, '[V0.9] -> Ghost Route');
    const ghostDeps = [...$('detail-body').querySelectorAll('.dep-list li')];
    assert.equal(ghostDeps.length, 1);
    assert.equal(ghostDeps[0].querySelector('.dep-name').textContent, 'ghost-dep');
    assert.equal(ghostDeps[0].querySelector('.pill.pill-bad').textContent, 'missing');
    assert.equal($('detail-body').querySelector('dl.kv').textContent.includes('ghost-route'), true);

    ui.click($('plan-btn'));
    await wait(
      () => /Not installable/.test($('plan-status').textContent) && $('plan-btn').getAttribute('aria-busy') === null,
      'Ghost plan'
    );
    assert.equal($('plan-status').textContent, 'Not installable — 1 missing dependency: ghost-dep; not yet uploaded: Ghost Route.');
    assert.match($('plan-status').className, /banner-bad/);
    items = planItems(ui);
    assert.equal(items.length, 1);
    assert.equal(items[0].querySelector('.plan-name').textContent, 'Ghost Route');
    assert(items[0].classList.contains('plan-selected'));
    assert.equal(items[0].querySelector('.pill').textContent, 'Selected');
    assert.equal(items[0].querySelector('.pill-muted').textContent, 'Not yet uploaded');
    const missingHeading = ui.document.querySelector('#missing-heading');
    assert(missingHeading, 'missing dependencies section');
    assert.equal(missingHeading.textContent, 'Missing dependencies');
    const missingChips = [...missingHeading.closest('section').querySelectorAll('.chip')];
    assert.equal(missingChips.length, 1);
    assert(missingChips[0].classList.contains('chip-missing'));
    assert.match(missingChips[0].textContent, /ghost-dep/);
    assert.equal(missingChips[0].querySelector('.chip-flag').textContent, 'missing');
    assert.equal(ui.document.querySelector('#cycle-heading'), null);
    log('plan reports a missing dependency with a blocker banner and chip');

    /* ---- plan: dependency cycle ---- */
    ui.selectBySlug('cycle-a');
    await wait(
      () => $('detail-title').textContent === 'Cycle A' && $('detail-body').querySelector('dl.kv'),
      'Cycle A detail'
    );
    ui.click($('plan-btn'));
    await wait(
      () => /dependency cycle/.test($('plan-status').textContent) && $('plan-btn').getAttribute('aria-busy') === null,
      'Cycle plan'
    );
    assert.equal($('plan-status').textContent, 'Not installable — dependency cycle: cycle-a, cycle-b; not yet uploaded: Cycle B, Cycle A.');
    assert.match($('plan-status').className, /banner-bad/);
    items = planItems(ui);
    assert.deepEqual(
      items.map((li) => li.querySelector('.plan-name').textContent),
      ['Cycle B', 'Cycle A']
    );
    assert.equal(items[0].classList.contains('plan-selected'), false);
    assert.equal(items[1].classList.contains('plan-selected'), true);
    const cycleHeading = ui.document.querySelector('#cycle-heading');
    assert(cycleHeading, 'dependency cycle section');
    assert.equal(cycleHeading.textContent, 'Dependency cycle');
    const cycleChips = [...cycleHeading.closest('section').querySelectorAll('.chip')].map((chip) => chip.textContent);
    assert.deepEqual(cycleChips, ['cycle-a', 'cycle-b']);
    assert.equal(ui.document.querySelector('#missing-heading'), null);
    log('plan reports a dependency cycle across the involved mods');

    /* ---- a hidden incomplete dependency still appears in a plan ---- */
    ui.check('show-incomplete', false);
    assert.equal(ui.rows().length, 4);
    assert.equal($('detail-title').textContent, 'Cycle A', 'filter does not close an open detail');
    assert.equal(planItems(ui).length, 2, 'filter does not discard an open plan');
    const extension = rowBySlug(ui, 'extension');
    assert.equal(cellsOf(extension)[4].textContent, 'Package uploaded');
    assert.equal(cellsOf(extension)[5].querySelector('.chip-missing'), null, 'an existing dependency is not missing');
    ui.selectBySlug('extension');
    await wait(() => $('detail-title').textContent === 'Extension' && !$('detail-actions').hidden, 'extension detail');
    ui.click($('plan-btn'));
    await wait(() => planItems(ui).length === 2 && !$('plan-btn').hasAttribute('aria-busy'), 'extension plan');
    assert.match($('plan-status').textContent, /not yet uploaded: Ghost Route/);
    assert.equal(planItems(ui)[0].querySelector('.pill-muted').textContent, 'Not yet uploaded');
    assert.match(ui.document.querySelector('#missing-heading').closest('section').textContent, /ghost-dep/);
    assert.doesNotMatch(ui.document.querySelector('#missing-heading').closest('section').textContent, /Ghost Route/);
    log('a hidden, incomplete dependency is named in the plan and is distinct from an absent entry');

    /* ---- read-only UI and request log ---- */
    for (const button of ui.document.querySelectorAll('button')) {
      assert.doesNotMatch(
        button.textContent.trim(),
        /\b(upload|delete|remove|install)\b/i,
        `read-only UI must not expose '${button.textContent.trim()}'`
      );
    }
    assert.equal(ui.document.querySelectorAll('input[type=file]').length, 0);
    assert.equal(ui.document.querySelectorAll('form').length, 1);
    assert.equal(ui.document.querySelector('form').id, 'signin-form');
    assert.equal(ui.document.querySelectorAll('a[href]').length, 1);
    assert.equal(ui.document.querySelector('a[href]').getAttribute('href'), '#main');
    assert.equal(ui.document.querySelectorAll('[contenteditable]').length, 0);
    assert.match($('library-help').textContent, /To publish or install, use the Windows manager → Hub\./);

    const expectedPaths = [
      '/api/health', '/api/health', '/api/mods',
      `/api/mods/${ids.cafe.id}`, `/api/mods/${ids.cafe.id}/plan`,
      `/api/mods/${ids.route.id}`, `/api/mods/${ids.route.id}/plan`,
      `/api/mods/${ids.ghost.id}`, `/api/mods/${ids.ghost.id}/plan`,
      `/api/mods/${ids.cycleA.id}`, `/api/mods/${ids.cycleA.id}/plan`,
      `/api/mods/${ids.extension.id}`, `/api/mods/${ids.extension.id}/plan`,
    ];
    assert.deepEqual(ui.requests.map((r) => r.path), expectedPaths);
    for (const [index, request] of ui.requests.entries()) {
      assert.equal(request.method, 'GET', `UI request ${index} must be GET: ${request.method} ${request.path}`);
      assert.equal(request.url.includes(TOKEN), false, 'token must not appear in a request URL');
      assert.equal(request.url.includes(WRONG_TOKEN), false);
      assert.equal(new URL(request.url).search, '', 'UI requests carry no query string');
      assert.equal(String(request.headers.Authorization || '').startsWith('Bearer '), true);
      assert.equal(request.path.endsWith('/package'), false, 'UI never touches package upload/download');
    }
    assert.equal(ui.requests[0].headers.Authorization, `Bearer ${WRONG_TOKEN}`);
    for (const request of ui.requests.slice(1)) {
      assert.equal(request.headers.Authorization, `Bearer ${TOKEN}`);
    }
    assert.equal(ui.html().includes(TOKEN), false, 'token must not appear in the DOM after all views');
    log('UI is read-only: no upload/delete controls, GET-only requests, no token in URL/DOM');

    /* ---- sign-out ---- */
    ui.check('show-incomplete', true);
    const requestsBeforeSignOut = ui.requests.length;
    ui.click($('signout-btn'));
    assert.equal($('signin-view').hidden, false);
    assert.equal($('app-view').hidden, true);
    assert.equal($('signout-btn').hidden, true);
    assert.equal($('hub-pill').hidden, true);
    assert.equal($('signin-note').textContent, 'Signed out. The hub token was removed from this tab.');
    assert.equal($('signin-error').textContent, '');
    assert.equal($('token-input').value, '');
    assert.equal(ui.storage.getItem(STORAGE_KEY), null);
    assert.equal(ui.storage.length, 0);
    assert.equal(ui.rows().length, 0);
    assert.equal($('show-incomplete').checked, false);
    assert.equal($('mod-count').textContent, '');
    assert.equal($('sr-status').textContent, '', 'sign-out clears library announcements');
    assert.equal($('mods-table-wrap').hidden, true);
    assert.equal($('mods-empty').hidden, true);
    assert.equal($('detail-card').hidden, true);
    assert.equal($('detail-title').textContent, 'Mod detail');
    assert.equal($('detail-body').children.length, 0);
    assert.equal($('plan-region').children.length, 0);
    assert.equal($('empty-detail-hint').hidden, true);
    assert.equal(ui.requests.length, requestsBeforeSignOut, 'sign-out needs no network call');
    assert.equal(ui.html().includes(TOKEN), false);
    log('sign-out clears token, table, selection and plan without a network call');

    /* ---- stored session: resume and stale token ---- */
    const uiResume = mountUi(TOKEN);
    await wait(
      () => uiResume.$('app-view').hidden === false && uiResume.rows().length === 4,
      'stored sign-in resume'
    );
    assert.equal(uiResume.storage.getItem(STORAGE_KEY), TOKEN);
    assert.equal(uiResume.html().includes(TOKEN), false);
    assert.equal(uiResume.$('signin-view').hidden, true);
    assert.equal(uiResume.$('signin-note').textContent, '');
    assert.equal(uiResume.$('signin-error').textContent, '');
    assert.equal(uiResume.$('mod-count').textContent, '4 mods shown · 3 hidden (no uploaded package)');
    assert.deepEqual(uiResume.requests.slice(0, 2).map((r) => r.path), ['/api/health', '/api/mods']);
    assert.equal(uiResume.requests[0].headers.Authorization, `Bearer ${TOKEN}`);
    assert.equal(uiResume.requests[1].headers.Authorization, `Bearer ${TOKEN}`);
    assert(uiResume.requests.every((r) => r.method === 'GET'));
    uiResume.click(uiResume.$('signout-btn'));
    assert.equal(uiResume.storage.length, 0);
    assert.equal(uiResume.$('app-view').hidden, true);
    log('a token saved in sessionStorage resumes the session without DOM exposure');

    const uiStale = mountUi(WRONG_TOKEN);
    await wait(
      () => uiStale.$('signin-error').textContent.includes('session is not signed in'),
      'stale stored token rejection'
    );
    assert.equal(uiStale.$('signin-error').textContent, 'Your session is not signed in. Enter the hub token again.');
    assert.equal(uiStale.$('signin-error').getAttribute('role'), 'alert');
    assert.equal(uiStale.storage.getItem(STORAGE_KEY), null);
    assert.equal(uiStale.storage.length, 0);
    assert.equal(uiStale.$('signin-view').hidden, false);
    assert.equal(uiStale.$('app-view').hidden, true);
    assert.equal(uiStale.$('token-input').value, '');
    assert.equal(uiStale.requests.length, 1);
    assert.equal(uiStale.requests[0].path, '/api/health');
    assert.equal(uiStale.requests[0].headers.Authorization, `Bearer ${WRONG_TOKEN}`);
    assert.equal(uiStale.html().includes(WRONG_TOKEN), false);
    log('a stale stored token is discarded and the sign-in form explains why');

    const totalRequests = ui.requests.length + uiResume.requests.length + uiStale.requests.length;
    log(`hub UI smoke passed (${totalRequests} UI requests, 7 seeded mods)`);
  } finally {
    await stopHub();
    try { fs.rmSync(tmp, { recursive: true, force: true }); } catch (_err) { /* ignore */ }
  }
}

main()
  .then(() => process.exit(0))
  .catch((error) => {
    process.stderr.write(`FAIL - ${error && error.stack ? error.stack : error}\n`);
    stopHub().finally(() => process.exit(1));
  });

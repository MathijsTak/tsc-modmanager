'use strict';

/* TSC Mod Hub — read-only browser UI.
   The bearer token lives in memory and, for this tab only, sessionStorage.
   It is never written to the URL, DOM text, or console. */

(function () {
  const STORAGE_KEY = 'tscmod.hub.token';
  const $ = (id) => document.getElementById(id);
  const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => ESCAPES[ch]);

  let sessionToken = '';
  let announceTimer = 0;

  const state = {
    signedIn: false,
    signingIn: false,
    loading: false,
    sessionSeq: 0,
    mods: null,
    selectedId: null,
    selectedDetail: null,
    detailSeq: 0,
    plan: null,
    planLoading: false,
    planSeq: 0,
    health: null,
  };

  /* ---------------- text helpers ---------------- */

  function textOf(value) {
    if (value === null || value === undefined) return '';
    if (typeof value === 'string') return value.trim();
    if (typeof value === 'number' && Number.isFinite(value)) return String(value);
    return '';
  }

  function displayName(mod) {
    if (!mod || typeof mod !== 'object') {
      return mod === null || mod === undefined || mod === '' ? 'Unknown mod' : String(mod);
    }
    const name = textOf(mod.parsed_name) || textOf(mod.name) || textOf(mod.display_name) || textOf(mod.slug);
    if (name) return name;
    return mod.id !== null && mod.id !== undefined ? `Mod ${mod.id}` : 'Unknown mod';
  }

  function displayVersion(mod) {
    if (!mod || typeof mod !== 'object') return '';
    return textOf(mod.parsed_version) || textOf(mod.version) || textOf(mod.display_version);
  }

  function modSize(mod) {
    if (!mod || typeof mod !== 'object') return null;
    const raw = mod.size_bytes ?? mod.size ?? mod.bytes;
    const n = Number(raw);
    return raw !== null && raw !== undefined && raw !== '' && Number.isFinite(n) && n >= 0 ? n : null;
  }

  function fmtBytes(value) {
    const n = Number(value);
    if (value === null || value === undefined || value === '' || !Number.isFinite(n) || n < 0) return '—';
    if (n < 1024) return `${n} B`;
    if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
    if (n < 1073741824) return `${(n / 1048576).toFixed(1)} MB`;
    return `${(n / 1073741824).toFixed(2)} GB`;
  }

  function depList(mod) {
    if (!mod || typeof mod !== 'object') return [];
    return Array.isArray(mod.dependencies) ? mod.dependencies : [];
  }

  function depIsMissing(dep) {
    return Boolean(dep && typeof dep === 'object' && dep.missing);
  }

  function depName(dep) {
    if (typeof dep === 'string') return dep;
    if (dep && typeof dep === 'object') return textOf(dep.name) || textOf(dep.slug) || 'Unknown dependency';
    return 'Unknown dependency';
  }

  function missingName(item) {
    if (typeof item === 'string') return item;
    if (item && typeof item === 'object') return textOf(item.name) || textOf(item.slug) || 'Unknown dependency';
    return 'Unknown dependency';
  }

  function cycleName(item) {
    if (typeof item === 'string') return item;
    if (item && typeof item === 'object') return textOf(item.slug) || textOf(item.name) || 'Unknown';
    return String(item ?? 'Unknown');
  }

  function rawText(value) {
    if (value === null || value === undefined) return '';
    if (typeof value === 'string') return value;
    try { return JSON.stringify(value, null, 2); } catch (_err) { return ''; }
  }

  function redact(message, extraSecret) {
    let text = String(message ?? '');
    const secrets = [extraSecret, sessionToken].filter((s) => typeof s === 'string' && s.length > 0);
    for (const secret of secrets) text = text.split(secret).join('••••');
    return text;
  }

  /* ---------------- small renderers ---------------- */

  function setBanner(element, message, tone) {
    if (!element) return;
    element.textContent = message || '';
    element.className = 'banner' + (tone ? ` banner-${tone}` : '');
  }

  function packageStatus(value) {
    switch (textOf(value)) {
      case 'ready': return 'Package uploaded';
      case 'reserved': return 'Not yet uploaded';
      default: return 'Package status unknown';
    }
  }

  function statePill(value) {
    const tone = textOf(value) === 'ready' ? 'ok' : 'muted';
    return `<span class="pill pill-${tone}">${packageStatus(value)}</span>`;
  }

  function depChips(deps) {
    const list = Array.isArray(deps) ? deps : [];
    if (!list.length) return '<span class="muted">None</span>';
    return `<span class="chips">${list.map((dep) => {
      const missing = depIsMissing(dep);
      const name = depName(dep);
      const extra = missing ? ' title="Dependency is not on this hub"' : '';
      return `<span class="chip${missing ? ' chip-missing' : ''}"${extra}>${esc(name)}${missing ? ' <span class="chip-flag">missing</span>' : ''}</span>`;
    }).join('')}</span>`;
  }

  function announce(message) {
    const region = $('sr-status');
    if (!region) return;
    region.textContent = '';
    window.clearTimeout(announceTimer);
    announceTimer = window.setTimeout(() => { region.textContent = message; }, 60);
  }

  /* ---------------- token storage ---------------- */

  function readToken() {
    try { return window.sessionStorage.getItem(STORAGE_KEY) || ''; } catch (_err) { return ''; }
  }

  function storeToken(value) {
    try { window.sessionStorage.setItem(STORAGE_KEY, value); } catch (_err) { /* tab memory only */ }
  }

  function forgetToken() {
    sessionToken = '';
    try { window.sessionStorage.removeItem(STORAGE_KEY); } catch (_err) { /* ignore */ }
  }

  /* ---------------- API ---------------- */

  async function api(path, options = {}) {
    const token = options.token !== undefined ? options.token : sessionToken;
    const headers = { 'Accept': 'application/json' };
    if (token) headers['Authorization'] = 'Bearer ' + token;
    let response;
    try {
      response = await fetch(path, {
        method: 'GET',
        headers,
        cache: 'no-store',
        credentials: 'omit',
        redirect: 'error',
      });
    } catch (_err) {
      throw new Error('Could not reach the hub. Check that it is running and reachable from this browser.');
    }
    let data = null;
    try { data = await response.json(); } catch (_err) { data = null; }
    if (response.status === 401) {
      const authErr = new Error('Sign-in failed. Check the hub token and try again.');
      authErr.auth = true;
      throw authErr;
    }
    if (!response.ok) {
      const plain = data && typeof data.error === 'string' && data.error.trim();
      const err = new Error(plain ? redact(data.error, token) : `The hub returned HTTP ${response.status}.`);
      err.status = response.status;
      throw err;
    }
    if (data === null || typeof data !== 'object') {
      throw new Error('The hub returned a response that could not be read.');
    }
    if (data.ok === false && typeof data.error === 'string' && data.error.trim()) {
      throw new Error(redact(data.error, token));
    }
    return data;
  }

  /* ---------------- views ---------------- */

  function renderHealth() {
    const health = state.health || {};
    const pill = $('hub-pill');
    const version = textOf(health.version);
    pill.textContent = version ? `Hub v${version.replace(/^v/i, '')}` : 'Hub connected';
    pill.className = 'pill pill-ok';
    const parts = [];
    if (typeof health.mods === 'number') parts.push(`${health.mods} mod${health.mods === 1 ? '' : 's'}`);
    if (typeof health.packages === 'number') parts.push(`${health.packages} package${health.packages === 1 ? '' : 's'}`);
    if (parts.length) pill.setAttribute('title', parts.join(', '));
    else pill.removeAttribute('title');
  }

  function updateRefreshButton() {
    const button = $('refresh-btn');
    if (!button) return;
    if (state.loading) {
      button.setAttribute('aria-busy', 'true');
      button.setAttribute('aria-disabled', 'true');
    } else {
      button.removeAttribute('aria-busy');
      button.removeAttribute('aria-disabled');
    }
  }

  function clearPlan() {
    state.plan = null;
    state.planLoading = false;
    state.planSeq += 1;
    $('plan-region').replaceChildren();
    setBanner($('plan-status'), '');
    const button = $('plan-btn');
    button.removeAttribute('aria-busy');
    button.removeAttribute('aria-disabled');
  }

  function clearSelection() {
    state.selectedId = null;
    state.selectedDetail = null;
    state.detailSeq += 1;
    clearPlan();
    $('detail-card').hidden = true;
    $('detail-body').replaceChildren();
    $('detail-title').textContent = 'Mod detail';
    $('detail-state').replaceChildren();
    setBanner($('detail-error'), '');
    $('detail-actions').hidden = true;
    $('empty-detail-hint').hidden = $('mods-table-wrap').hidden;
  }

  function clearHubData() {
    window.clearTimeout(announceTimer);
    $('sr-status').textContent = '';
    state.mods = null;
    state.loading = false;
    state.health = null;
    $('mods-search').value = '';
    $('show-incomplete').checked = false;
    $('mods-body').replaceChildren();
    $('mods-table-wrap').hidden = true;
    $('mods-empty').hidden = true;
    $('mod-count').textContent = '';
    setBanner($('list-status'), '');
    clearSelection();
    clearPlan();
    updateRefreshButton();
  }

  function showSignIn(message) {
    state.sessionSeq += 1;
    state.signedIn = false;
    state.signingIn = false;
    state.loading = false;
    $('app-view').hidden = true;
    $('signout-btn').hidden = true;
    $('hub-pill').hidden = true;
    $('signin-view').hidden = false;
    clearHubData();
    $('token-input').value = '';
    $('token-input').removeAttribute('aria-invalid');
    setBanner($('signin-note'), '');
    setBanner($('signin-error'), message ? redact(message) : '', 'bad');
    if (message) $('token-input').focus();
  }

  function showApp(focusMain) {
    state.sessionSeq += 1;
    state.signedIn = true;
    $('signin-view').hidden = true;
    $('signin-error').textContent = '';
    $('signin-note').textContent = '';
    $('token-input').value = '';
    $('token-input').removeAttribute('aria-invalid');
    $('app-view').hidden = false;
    $('signout-btn').hidden = false;
    $('hub-pill').hidden = false;
    if (focusMain) $('mods-heading').focus();
  }

  function onAuthFailure() {
    forgetToken();
    if (!state.signedIn) return;
    showSignIn('Your session is not signed in. Enter the hub token again.');
  }

  /* ---------------- mods table ---------------- */

  function matchMod(mod, query) {
    if (!query) return true;
    const hay = [
      displayName(mod),
      textOf(mod.name),
      textOf(mod.slug),
      displayVersion(mod),
      textOf(mod.provider),
      textOf(mod.product),
      textOf(mod.category),
      textOf(mod.state),
      packageStatus(mod.state),
      ...depList(mod).map(depName),
    ].join(' ').toLowerCase();
    return hay.includes(query);
  }

  function modRow(mod) {
    if (!mod || typeof mod !== 'object' || mod.id === null || mod.id === undefined) return '';
    const id = String(mod.id);
    const selected = state.selectedId !== null && String(state.selectedId) === id;
    const name = displayName(mod);
    const version = displayVersion(mod);
    const slug = textOf(mod.slug);
    return `<tr${selected ? ' class="selected"' : ''}>
      <td>
        <div class="mod-cell">
          <button type="button" class="select-btn" data-select="${esc(id)}"${selected ? ' aria-current="true"' : ''}><span class="sr-only">Select </span>${esc(name)}</button>
          <span class="mod-sub">${version ? `<span class="mod-version">v${esc(version)}</span>` : ''}${slug ? `<span class="mono mod-slug">${esc(slug)}</span>` : ''}</span>
        </div>
      </td>
      <td>${esc(textOf(mod.provider) || '—')}</td>
      <td>${esc(textOf(mod.category) || '—')}</td>
      <td class="num">${esc(fmtBytes(modSize(mod)))}</td>
      <td>${statePill(mod.state)}</td>
      <td>${depChips(mod.dependencies)}</td>
    </tr>`;
  }

  function markSelectedRow() {
    const buttons = document.querySelectorAll('#mods-body button[data-select]');
    buttons.forEach((button) => {
      const on = state.selectedId !== null && String(button.dataset.select) === String(state.selectedId);
      if (on) button.setAttribute('aria-current', 'true');
      else button.removeAttribute('aria-current');
      const row = button.closest('tr');
      if (row) row.classList.toggle('selected', on);
    });
  }

  function renderMods() {
    const all = state.mods;
    if (!all) return '';
    const query = String($('mods-search').value || '').trim().toLowerCase();
    const includeIncomplete = $('show-incomplete').checked;
    const eligible = includeIncomplete ? all : all.filter((mod) => textOf(mod?.state) === 'ready');
    const filtered = query ? eligible.filter((mod) => matchMod(mod, query)) : eligible;
    const hiddenCount = all.length - eligible.length;
    const count = `${filtered.length} mod${filtered.length === 1 ? '' : 's'} shown`
      + (hiddenCount ? ` · ${hiddenCount} hidden (no uploaded package)` : '');
    $('mod-count').textContent = count;

    const body = $('mods-body');
    const empty = $('mods-empty');
    let emptyMessage = '';
    const filterHint = 'Turn on “Include mods not yet uploaded” to see those entries.';
    if (!all.length) emptyMessage = 'No mods have been added to this Hub yet.';
    else if (!eligible.length) emptyMessage = `No packages have been uploaded yet. ${filterHint}`;
    else if (!filtered.length) {
      emptyMessage = hiddenCount ? `No uploaded packages match your search. ${filterHint}` : 'No mods match your search.';
    }
    empty.hidden = !emptyMessage;
    empty.textContent = emptyMessage;
    $('mods-table-wrap').hidden = !filtered.length;
    if (state.selectedId === null) $('empty-detail-hint').hidden = !filtered.length;
    body.innerHTML = filtered.map(modRow).join('');
    return `${count}.${emptyMessage ? ` ${emptyMessage}` : ''}`;
  }

  function updateLibraryFilter() {
    const result = renderMods();
    if (result) announce(result);
  }

  async function loadMods(options = {}) {
    if (!state.signedIn || state.loading) return;
    const session = state.sessionSeq;
    state.loading = true;
    updateRefreshButton();
    setBanner($('list-status'), 'Loading the library…', 'info');
    try {
      const data = await api('/api/mods');
      if (session !== state.sessionSeq || !state.signedIn) return;
      let mods = null;
      if (Array.isArray(data)) mods = data;
      else if (Array.isArray(data.mods)) mods = data.mods;
      if (!mods) throw new Error('The hub returned an unexpected mod list.');
      state.mods = mods;
      setBanner($('list-status'), '');
      const result = renderMods();
      if (options.announce !== false) announce(result);

      if (state.selectedId !== null) {
        const selectedId = String(state.selectedId);
        if (mods.some((mod) => mod && String(mod.id) === selectedId)) {
          await loadDetail(selectedId, { focus: false });
          if (session !== state.sessionSeq || !state.signedIn) return;
        } else {
          clearSelection();
        }
      }
    } catch (err) {
      if (err.auth) { onAuthFailure(); return; }
      const message = redact(err.message);
      setBanner($('list-status'), message, 'bad');
      if (!state.mods) {
        $('mods-body').replaceChildren();
        $('mods-table-wrap').hidden = true;
        $('mods-empty').hidden = true;
      }
    } finally {
      if (session === state.sessionSeq) {
        state.loading = false;
        updateRefreshButton();
      }
    }
  }

  /* ---------------- mod detail ---------------- */

  function renderDetail(mod) {
    $('detail-title').textContent = displayName(mod);
    $('detail-state').innerHTML = statePill(mod.state);

    const rows = [
      ['Slug', `<span class="mono">${esc(textOf(mod.slug) || '—')}</span>`],
      ['Name', esc(textOf(mod.name) || '—')],
      ['Version', esc(textOf(mod.version) || '—')],
      ['Parsed name', esc(textOf(mod.parsed_name) || '—')],
      ['Parsed version', esc(textOf(mod.parsed_version) || '—')],
      ['Provider', esc(textOf(mod.provider) || '—')],
      ['Product', esc(textOf(mod.product) || '—')],
      ['Category', esc(textOf(mod.category) || '—')],
      ['Filename', `<span class="mono">${esc(textOf(mod.filename) || '—')}</span>`],
      ['Size', esc(fmtBytes(modSize(mod)))],
      ['Package status', packageStatus(mod.state)],
      ['SHA-256', `<span class="mono hash">${esc(textOf(mod.sha256) || '—')}</span>`],
      ['Created', `<span class="mono">${esc(textOf(mod.created_at) || '—')}</span>`],
      ['Updated', `<span class="mono">${esc(textOf(mod.updated_at) || '—')}</span>`],
    ];
    const kv = rows.map(([key, value]) => `<dt>${esc(key)}</dt><dd>${value}</dd>`).join('');

    const raw = rawText(mod.localised_raw);
    const rawBlock = raw
      ? `<pre class="raw" tabindex="0" role="group" aria-label="Raw localised text">${esc(raw)}</pre>`
      : '<p class="muted">No raw localised text was provided for this mod.</p>';

    const deps = depList(mod);
    const depBlock = deps.length
      ? `<ul class="dep-list">${deps.map((dep) => {
          const missing = depIsMissing(dep);
          const name = depName(dep);
          const slug = dep && typeof dep === 'object' ? textOf(dep.slug) : '';
          return `<li><span class="dep-name">${esc(name)}</span>${slug && slug !== name ? `<span class="mono dep-slug">${esc(slug)}</span>` : ''}${missing ? '<span class="pill pill-bad">missing</span>' : ''}</li>`;
        }).join('')}</ul>`
      : '<p class="muted">This mod declares no dependencies.</p>';

    const reservedNote = textOf(mod.state) === 'reserved'
      ? '<div class="banner banner-info">This mod is listed, but its package has not been uploaded yet. You can still preview its dependency plan.</div>'
      : '';

    $('detail-body').innerHTML = `${reservedNote}
      <dl class="kv">${kv}</dl>
      <section class="detail-section" aria-labelledby="localised-heading">
        <h3 id="localised-heading">Raw localised text</h3>
        ${rawBlock}
      </section>
      <section class="detail-section" aria-labelledby="deps-heading">
        <h3 id="deps-heading">Dependencies</h3>
        ${depBlock}
      </section>`;
  }

  async function loadDetail(id, options = {}) {
    if (!state.signedIn) return;
    const session = state.sessionSeq;
    const focus = options.focus !== false;
    const sid = String(id);
    state.selectedId = sid;
    state.selectedDetail = null;
    markSelectedRow();
    clearPlan();
    const seq = state.detailSeq + 1;
    state.detailSeq = seq;

    $('empty-detail-hint').hidden = true;
    $('detail-card').hidden = false;
    $('detail-actions').hidden = true;
    $('detail-title').textContent = 'Loading mod…';
    $('detail-state').replaceChildren();
    setBanner($('detail-error'), '');
    $('detail-body').innerHTML = '<p class="muted">Loading mod details…</p>';

    try {
      const data = await api(`/api/mods/${encodeURIComponent(sid)}`);
      if (seq !== state.detailSeq || session !== state.sessionSeq || !state.signedIn) return;
      const mod = data && typeof data === 'object' && data.mod && typeof data.mod === 'object' ? data.mod : data;
      if (!mod || typeof mod !== 'object' || mod.id === null || mod.id === undefined) {
        throw new Error('The hub returned an unexpected mod record.');
      }
      state.selectedDetail = mod;
      renderDetail(mod);
      $('detail-actions').hidden = false;
      if (focus) $('detail-title').focus();
    } catch (err) {
      if (seq !== state.detailSeq || session !== state.sessionSeq) return;
      if (err.auth) { onAuthFailure(); return; }
      $('detail-title').textContent = 'Mod detail';
      $('detail-state').replaceChildren();
      $('detail-body').replaceChildren();
      $('detail-actions').hidden = true;
      const message = redact(err.message);
      setBanner($('detail-error'), message, 'bad');
      if (focus) $('detail-error').focus();
    }
  }

  /* ---------------- dependency plan ---------------- */

  function isSelectedItem(item, selectedMod) {
    if (!item || typeof item !== 'object') return false;
    if (item.selected === true) return true;
    if (textOf(item.role).toLowerCase() === 'selected') return true;
    if (selectedMod && typeof selectedMod === 'object') {
      if (item.id !== null && item.id !== undefined && selectedMod.id !== null && selectedMod.id !== undefined &&
          String(item.id) === String(selectedMod.id)) return true;
      if (textOf(item.slug) && textOf(item.slug) === textOf(selectedMod.slug)) return true;
    }
    return false;
  }

  function missingChip(item) {
    const name = missingName(item);
    const slug = item && typeof item === 'object' ? textOf(item.slug) : '';
    return `<li><span class="chip chip-missing">${esc(name)}${slug && slug !== name ? ` <span class="mono">${esc(slug)}</span>` : ''} <span class="chip-flag">missing</span></span></li>`;
  }

  function cycleChip(item) {
    return `<li><span class="chip">${esc(cycleName(item))}</span></li>`;
  }

  function renderPlan(plan, selectedMod) {
    const items = Array.isArray(plan.mods) ? plan.mods : [];
    const missing = Array.isArray(plan.missing) ? plan.missing : [];
    const cycle = Array.isArray(plan.cycle) ? plan.cycle : [];
    const notUploaded = items.filter((item) => item && textOf(item.state) === 'reserved');
    const blockers = missing.length > 0 || cycle.length > 0 || notUploaded.length > 0;
    const reported = plan.installable === true || (plan.installable === undefined && plan.ok !== false);
    const installable = blockers ? false : reported;

    const marked = items.map((item) => isSelectedItem(item, selectedMod));
    const anyMarked = marked.some(Boolean);
    const roles = items.map((item, index) => (
      marked[index] || (!anyMarked && items.length > 0 && index === items.length - 1) ? 'selected' : 'dependency'
    ));

    const blockerText = [];
    if (cycle.length) blockerText.push(`dependency cycle: ${cycle.map(cycleName).join(', ')}`);
    if (missing.length) blockerText.push(`${missing.length} missing dependenc${missing.length === 1 ? 'y' : 'ies'}: ${missing.map(missingName).join(', ')}`);
    if (notUploaded.length) blockerText.push(`not yet uploaded: ${notUploaded.map(displayName).join(', ')}`);

    let summary;
    if (installable) {
      if (!items.length) summary = 'Dependency plan ready, but the hub returned no mods.';
      else if (items.length === 1) summary = 'Dependency plan ready: 1 mod, the selected mod.';
      else summary = `Dependency plan ready: ${items.length} mods, dependencies first and the selected mod last.`;
    } else if (blockerText.length) {
      summary = `Not installable — ${blockerText.join('; ')}.`;
    } else {
      summary = 'The hub reports this dependency plan is not installable.';
    }
    setBanner($('plan-status'), summary, installable ? 'ok' : 'bad');

    const itemsHtml = items.length
      ? `<ol class="plan-list" aria-labelledby="plan-heading">${items.map((item, index) => {
          const mod = item && typeof item === 'object' ? item : { slug: String(item ?? '') };
          const role = roles[index];
          const name = displayName(mod);
          const version = displayVersion(mod);
          const slug = textOf(mod.slug);
          const roleLabel = role === 'selected' ? 'Selected' : 'Dependency';
          return `<li class="${role === 'selected' ? 'plan-selected' : ''}">
            <div class="plan-item">
              <span class="plan-main">
                <span class="plan-name">${esc(name)}</span>
                <span class="pill pill-${role === 'selected' ? 'accent' : 'purple'}">${roleLabel}</span>
                ${textOf(mod.state) === 'reserved' ? statePill(mod.state) : ''}
                ${version ? `<span class="muted small">v${esc(version)}</span>` : ''}
                ${slug ? `<span class="mono muted">${esc(slug)}</span>` : ''}
              </span>
              <span class="plan-size muted small">${esc(fmtBytes(modSize(mod)))}</span>
            </div>
          </li>`;
        }).join('')}</ol>`
      : '<p class="muted">The hub returned no mods in this plan.</p>';

    const missingHtml = missing.length
      ? `<section class="plan-section" aria-labelledby="missing-heading">
          <h4 class="plan-subhead" id="missing-heading">Missing dependencies</h4>
          <ul class="chip-list">${missing.map(missingChip).join('')}</ul>
        </section>`
      : '';

    const cycleHtml = cycle.length
      ? `<section class="plan-section" aria-labelledby="cycle-heading">
          <h4 class="plan-subhead" id="cycle-heading">Dependency cycle</h4>
          <ul class="chip-list">${cycle.map(cycleChip).join('')}</ul>
        </section>`
      : '';

    $('plan-region').innerHTML = `<h3 id="plan-heading">Dependency plan</h3>${itemsHtml}${missingHtml}${cycleHtml}`;
  }

  async function previewPlan() {
    if (state.planLoading || !state.signedIn) return;
    const session = state.sessionSeq;
    const mod = state.selectedDetail;
    if (!mod || mod.id === null || mod.id === undefined) return;
    const sid = String(mod.id);
    state.planLoading = true;
    state.planSeq += 1;
    const seq = state.planSeq;
    const button = $('plan-btn');
    button.setAttribute('aria-busy', 'true');
    button.setAttribute('aria-disabled', 'true');
    $('plan-region').replaceChildren();
    setBanner($('plan-status'), 'Building the dependency plan…', 'info');

    try {
      const data = await api(`/api/mods/${encodeURIComponent(sid)}/plan`);
      if (seq !== state.planSeq || session !== state.sessionSeq || String(state.selectedId) !== sid) return;
      const plan = data.plan && typeof data.plan === 'object' ? data.plan : data;
      if (!plan || typeof plan !== 'object') throw new Error('The hub returned an unexpected dependency plan.');
      state.plan = plan;
      renderPlan(plan, mod);
    } catch (err) {
      if (seq !== state.planSeq || session !== state.sessionSeq || String(state.selectedId) !== sid) return;
      if (err.auth) { onAuthFailure(); return; }
      const message = redact(err.message);
      setBanner($('plan-status'), message, 'bad');
    } finally {
      if (seq === state.planSeq && session === state.sessionSeq) {
        state.planLoading = false;
        button.removeAttribute('aria-busy');
        button.removeAttribute('aria-disabled');
      }
    }
  }

  /* ---------------- sign in / out ---------------- */

  async function handleSignIn(event) {
    event.preventDefault();
    if (state.signingIn) return;
    const input = $('token-input');
    const button = $('signin-btn');
    const candidate = String(input.value || '').trim();
    if (!candidate) {
      input.setAttribute('aria-invalid', 'true');
      setBanner($('signin-note'), '');
      setBanner($('signin-error'), 'Enter the hub token to sign in.', 'bad');
      input.focus();
      return;
    }
    state.signingIn = true;
    button.setAttribute('aria-busy', 'true');
    button.setAttribute('aria-disabled', 'true');
    setBanner($('signin-error'), '');
    setBanner($('signin-note'), 'Signing in…', 'info');
    try {
      const health = await api('/api/health', { token: candidate });
      if (!health || health.ok !== true) throw new Error('The hub did not confirm its health.');
      sessionToken = candidate;
      storeToken(candidate);
      state.health = health;
      showApp(true);
      renderHealth();
      await loadMods();
    } catch (err) {
      if (err.auth) {
        forgetToken();
        input.setAttribute('aria-invalid', 'true');
        setBanner($('signin-note'), '');
        setBanner($('signin-error'), 'Sign-in failed. Check the hub token and try again.', 'bad');
      } else if (!state.signedIn) {
        setBanner($('signin-note'), '');
        const message = redact(err.message, candidate);
        setBanner($('signin-error'), message, 'bad');
      }
      if (!state.signedIn) input.focus();
    } finally {
      state.signingIn = false;
      button.removeAttribute('aria-busy');
      button.removeAttribute('aria-disabled');
    }
  }

  function handleSignOut() {
    forgetToken();
    showSignIn('');
    setBanner($('signin-note'), 'Signed out. The hub token was removed from this tab.', 'info');
    $('token-input').focus();
  }

  async function resumeStoredSession() {
    const stored = readToken();
    if (!stored) { showSignIn(''); return; }
    sessionToken = stored;
    setBanner($('signin-note'), 'Checking your saved sign-in…', 'info');
    try {
      const health = await api('/api/health');
      if (!health || health.ok !== true) throw new Error('The hub did not confirm its health.');
      state.health = health;
      showApp();
      renderHealth();
      await loadMods();
    } catch (err) {
      forgetToken();
      if (err.auth) showSignIn('Your session is not signed in. Enter the hub token again.');
      else showSignIn(err.message);
    }
  }

  /* ---------------- bootstrap ---------------- */

  function init() {
    $('signin-form').addEventListener('submit', handleSignIn);
    $('signout-btn').addEventListener('click', handleSignOut);
    $('token-input').addEventListener('input', () => { $('token-input').removeAttribute('aria-invalid'); });
    $('refresh-btn').addEventListener('click', () => { void loadMods(); });
    $('mods-search').addEventListener('input', updateLibraryFilter);
    $('show-incomplete').addEventListener('change', updateLibraryFilter);
    $('plan-btn').addEventListener('click', () => { void previewPlan(); });
    $('mods-body').addEventListener('click', (event) => {
      const button = event.target.closest('button[data-select]');
      if (!button || !$('mods-body').contains(button)) return;
      void loadDetail(button.dataset.select, { focus: event.detail === 0 });
    });
    void resumeStoredSession();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();

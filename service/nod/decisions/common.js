'use strict';
const Nod = (() => {
  const ui = {theme: 'auto'};
  function node(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  async function request(url, method = 'GET', body) {
    const headers = {'Content-Type': 'application/json', Accept: 'application/json'};
    if (ui.owner) headers['X-Nod-Owner'] = ui.owner;
    const res = await fetch(url, {method, credentials: 'same-origin', headers,
      body: body === undefined ? undefined : JSON.stringify(body)});
    const data = await res.json().catch(() => null);
    if (res.status === 401) location.reload();
    if (!res.ok || !data) throw new Error(data?.error || 'Connection failed');
    return data;
  }
  const scheme = matchMedia('(prefers-color-scheme: dark)');
  function syncTheme() {
    const dark = ui.theme === 'auto' ? scheme.matches : ui.theme === 'dark';
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content',dark ? '#171722' : '#f6f6fc');
  }
  scheme.addEventListener('change', syncTheme);
  syncTheme();
  function apply(settings) {
    Object.assign(ui, settings);
    syncTheme();
  }
  const ready = window.nodSample ? Promise.resolve(apply({})) : request('/api/preferences').then(apply).catch(() => apply(ui));
  function brand() {
    const link = node('a', 'brand');
    link.href = window.nodSample ? location.pathname : '/';
    link.setAttribute('aria-label', 'Nod inbox');
    const img = node('img'); img.src = window.nodSample?.icon || '/decisions/icon.svg'; img.alt = '';
    link.append(img, 'nod');
    return link;
  }
  return {ui, node, request, ready, apply, brand};
})();
// Only pending edits are retained, scoped to one browser tab, account, page and version.
Nod.draftKey = (meta, id) => JSON.stringify(['nod-pending', meta.owner, meta.id, id, meta.version]);
Nod.draft = (meta,id,value) => {
  if (window.nodSample) return;
  try {
    const key = Nod.draftKey(meta,id);
    if (value) sessionStorage.setItem(key,JSON.stringify(value));
    else sessionStorage.removeItem(key);
  } catch { /* Private browsing may disable storage. In-memory retry still works. */ }
};
Nod.restore = meta => {
  const found = [];
  if (window.nodSample) return found;
  try {
    for (const key of Object.keys(sessionStorage)) {
      if (!key.startsWith('["nod-pending",')) continue;
      const [,owner,pid,id,version] = JSON.parse(key);
      if (owner !== meta.owner) {sessionStorage.removeItem(key); continue;}
      if (pid === meta.id) found.push({id,version,answer:JSON.parse(sessionStorage.getItem(key))});
    }
  } catch { /* Storage unavailable. */ }
  return found;
};
Nod.clearDrafts = () => {
  try {
    for (const key of Object.keys(sessionStorage)) {
      if (key.startsWith('["nod-pending",')) sessionStorage.removeItem(key);
    }
  } catch { /* Storage unavailable. */ }
};

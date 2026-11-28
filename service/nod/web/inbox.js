// Inbox: lists decision pages in three groups. Data comes from GET /api/pages.
(() => {
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  // "today, 14:20" / "yesterday" / "25 Nov"
  function fmtDate(iso) {
    const d = new Date(iso);
    if (isNaN(d)) return '';
    const day = x => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
    const diff = Math.round((day(new Date()) - day(d)) / 86400000);
    const hm = String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
    if (diff === 0) return 'today, ' + hm;
    if (diff === 1) return 'yesterday';
    return MONTHS[d.getMonth()] + ' ' + d.getDate();
  }
  function plural(n, one, few, many) {
    return n === 1 ? one : many;
  }

  function claudeUrl(u) {
    if (typeof u !== 'string') return null;
    try { const x = new URL(u); return x.protocol === 'https:' && x.hostname === 'claude.ai' ? x.href : null; } catch (e) { return null; }
  }

  function rowCard(p, kind) {
    const a = el('a', 'row-card' + (kind === 'wait' ? ' wait' : ''));
    a.href = '/p/' + encodeURIComponent(p.id);
    const top = el('div', 'top');
    top.append(el('span', 'proj', p.project || ''), el('span', null, fmtDate(p.updated)));
    const sub = el('div', 'sub');
    if (kind === 'archive') sub.append(el('span', null, 'read-only'));
    else if (kind === 'done') sub.append(el('span', null, (p.answered || 0) + ' of ' + (p.total || 0) + ' · Claude is working'));
    else sub.append(el('span', null, 'answered ' + (p.answered || 0) + ' of ' + (p.total || 0)));
    const nq = p.new_questions || 0;
    if (nq > 0 && kind !== 'archive') sub.append(el('span', 'chip', nq + ' ' + plural(nq, 'new question', 'new question', 'new questions')));
    a.append(top, el('div', 'ttl', p.title || p.id), sub);
    const u = claudeUrl(p.thread_url);
    if (!u) return a;
    // A link inside a link is invalid HTML, so the thread link sits under the card, not in it.
    const wrap = el('div', 'row-wrap');
    const t = el('a', 'row-thread', 'thread');
    t.href = u; t.target = '_blank'; t.rel = 'noopener noreferrer';
    t.setAttribute('aria-label', 'Open thread: ' + (p.title || p.id));
    wrap.append(a, t);
    return wrap;
  }

  function group(title, rows, kind, badge) {
    const box = el('section');
    const h = el('div', 'grp'); h.append(el('h2', null, title));
    if (badge) h.append(el('span', 'chip', String(rows.length)));
    box.append(h);
    const list = el('div', 'rows');
    for (const p of rows) list.append(rowCard(p, kind));
    box.append(list);
    return box;
  }

  function render(pages) {
    const root = document.getElementById('list');
    root.replaceChildren();
    root.style.cssText = 'display:flex;flex-direction:column;gap:18px';
    const byDate = (a, b) => String(b.updated).localeCompare(String(a.updated));
    const open = pages.filter(p => p.status !== 'archived').sort(byDate);
    const wait = open.filter(p => !p.done_at || (p.new_questions || 0) > 0);
    const done = open.filter(p => !wait.includes(p));
    const arch = pages.filter(p => p.status === 'archived').sort(byDate);
    if (wait.length) root.append(group('Waiting for your answer', wait, 'wait', true));
    if (done.length) root.append(group('Answered, work in progress', done, 'done'));
    if (arch.length) root.append(group('Archive', arch, 'archive'));
    if (!pages.length) root.append(el('p', 'note', 'No pages yet. When Claude asks a question, it will appear here.'));
    else if (!wait.length) root.prepend(el('p', 'note', 'Nothing is waiting for your answer.'));
  }

  async function load() {
    const err = document.getElementById('err');
    try {
      const r = await fetch('/api/pages', {headers: {Accept: 'application/json'}});
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || 'error ' + r.status);
      render(j.pages || []);
      err.textContent = '';
    } catch (e) {
      err.textContent = 'Could not load the list: ' + (e.message || e);
    }
  }
  load();
  setInterval(() => { if (!document.hidden) load(); }, 30000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
})();

// Decision editor. A draft belongs to this tab until the service confirms a save.
(() => {
  'use strict';
  let mode = 'step', step = 0, submitting = false, changeNumber = 0, polling = false;
  const conflicts = new Set(), olderDrafts = [];
  let signingIn = false;
  const PAGE_ID = decodeURIComponent(location.pathname.split('/')[2] || '');
  const VERSION = window.nodSample ? null : new URLSearchParams(location.search).get('v');
  const MAX_IMAGES = 5, MAX_SIDE = 2000;
  const LABELS = {remove: 'remove', unclear: 'unclear', good: 'good'};
  const BRIEF = [['goal', 'Goal'], ['in', 'In scope'], ['out', 'Out of scope'], ['done', 'Done when'], ['files', 'Files'], ['model', 'Model'], ['assumptions', 'Assumptions']];
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  // ---------- state ----------
  const S = {meta: {}, data: {questions: []}, prev: null, answers: {}, notes: [], done: [], ro: false, roWhy: '',
    dirty: {}, timers: {}, inflight: {}, toDelete: {}, pending: {}, pinMode: {}, pendingPin: null, pop: null,
    rev: 0, listening: false, collapsed: {}, sheet: null, poll: false, open: {}, drafts: {}, chat: []};
  // Per-render registry of DOM parts: text block, notes list, pin layers, picture grid, answer card parts.
  let reg = {};

  // ---------- small helpers ----------
  const $ = id => document.getElementById(id);
  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function btn(text, cls, onclick) {
    const b = el('button', cls, text);
    b.type = 'button';
    if (onclick) b.onclick = onclick;
    return b;
  }
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const answered = a => !!(a && (a.choice?.trim() || a.note?.trim() || a.images?.length));
  const impactLabels = () => ({
    security:'Security', privacy:'Personal data',
    loss:'Data loss', cost:'Extra costs',
    tokens:'Token usage', architecture:'Architecture',
    reliability:'Reliability', lock_in:'Switching later',
    risk:'Risk'
  });
  const needsReview = q => (q.risk && q.risk !== 'routine') || (q.options || []).some(o =>
    o.impact && Object.keys(impactLabels()).some(k=>o.impact[k]));
  const complete = q => {
    const a = S.answers[q.id];
    if (!answered(a)) return false;
    if (a.custom) return !!a.note?.trim();
    if (q.type === 'triage' && a.items && !q.items.every(i=>a.items[i.id]?.verdict)) return false;
    if (q.type === 'multi' && a.choices?.length && a.choices.length < (q.min || 0)) return false;
    if (needsReview(q) && !(a.choice || a.note?.trim())) return false;
    return !(q.options || []).some(o => 'input' in o && isPicked(q, o.label) && !a.inputs?.[o.label]?.trim());
  };
  // An old version asks for its own pictures (?v=n); the current one needs no query.
  const assetUrl = name => window.nodSample ? 'data:image/svg+xml;base64,' + window.nodSample.images[name] : '/p/' + encodeURIComponent(PAGE_ID) + '/asset/' + String(name).split('/').map(encodeURIComponent).join('/') +
    (VERSION ? '?v=' + encodeURIComponent(VERSION) : '');
  const uploadUrl = id => window.nodSample ? window.nodSample.uploads.get(id) : '/api/pages/' + encodeURIComponent(PAGE_ID) + '/uploads/' + encodeURIComponent(id);
  const clamp01 = x => Math.max(0, Math.min(1, x));

  function fmtWhen(iso) {
    const d = new Date(iso);
    if (isNaN(d)) return '';
    const day = x => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
    const diff = Math.round((day(new Date()) - day(d)) / 86400000);
    const hm = String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
    if (diff === 0) return 'today at ' + hm;
    if (diff === 1) return 'yesterday at ' + hm;
    return MONTHS[d.getMonth()] + ' ' + d.getDate() + ' at ' + hm;
  }
  function plural(n, one, many) {
    return n === 1 ? one : many;
  }
  function toast(msg) {
    const t = $('toast');
    t.textContent = msg; t.hidden = false;
    clearTimeout(toast.t);
    toast.t = setTimeout(() => { t.hidden = true; }, 6000);
  }

  // JSON request to /api/pages/<id>/...; throws Error with the server's error text.
  async function api(method, path, body, headers) {
    if (window.nodSample) return window.nodSample.api(method,path,body);
    const opt = {method, headers: Object.assign({Accept: 'application/json'}, headers), credentials: 'same-origin'};
    if (S.meta.owner) opt.headers['X-Nod-Owner'] = S.meta.owner;
    if (body instanceof Blob) opt.body = body;
    else if (body !== undefined) { opt.body = JSON.stringify(body); opt.headers['Content-Type'] = 'application/json'; }
    let r;
    try { r = await fetch('/api/pages/' + encodeURIComponent(PAGE_ID) + path, opt); }
    catch (e) { throw new Error('no connection to the service'); }
    const j = await r.json().catch(() => ({}));
    if (r.status === 401 || r.status === 412) {
      signingIn = true;
      location.reload();
    }
    if (!r.ok) throw Object.assign(new Error(j.error || 'error ' + r.status), {status:r.status});
    return j;
  }

  // ---------- anchoring of text notes ----------
  // Text nodes of a block.
  function textNodes(root) {
    const out = [], w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) out.push(n);
    return out;
  }
  const blockText = root => textNodes(root).map(n => n.data).join('');
  const commonSuffix = (a, b) => { let k = 0; while (k < a.length && k < b.length && a[a.length - 1 - k] === b[b.length - 1 - k]) k++; return k; };
  const commonPrefix = (a, b) => { let k = 0; while (k < a.length && k < b.length && a[k] === b[k]) k++; return k; };
  // Find the quote; if it occurs several times, the best matching prefix/suffix wins. -1 when gone.
  function findQuote(text, t) {
    if (!t.quote) return -1;
    let best = -1, bestScore = -1, from = 0;
    for (;;) {
      const i = text.indexOf(t.quote, from);
      if (i < 0) break;
      const score = commonSuffix(text.slice(Math.max(0, i - 60), i), t.prefix || '') + commonPrefix(text.slice(i + t.quote.length, i + t.quote.length + 60), t.suffix || '');
      if (score > bestScore) { best = i; bestScore = score; }
      from = i + 1;
    }
    return best;
  }
  function locate(root, t) {
    const i = findQuote(blockText(root), t);
    return i < 0 ? null : [i, i + t.quote.length];
  }
  // Wrap characters [s, e) of the block text in <mark class="hl">.
  function wrapRange(root, s, e, noteId) {
    let acc = 0;
    const parts = [];
    for (const n of textNodes(root)) {
      const len = n.data.length;
      if (acc + len > s && acc < e) parts.push([n, Math.max(s - acc, 0), Math.min(e - acc, len)]);
      acc += len;
    }
    for (const [n, a, b] of parts) {
      let node = n;
      if (b < node.data.length) node.splitText(b);
      if (a > 0) node = node.splitText(a);
      const mark = el('mark', 'hl');
      mark.dataset.note = noteId;
      node.replaceWith(mark);
      mark.append(node);
    }
  }
  function rehighlight(key) {
    const root = reg.blocks[key];
    if (!root) return;
    root.querySelectorAll('mark.hl').forEach(m => m.replaceWith(...m.childNodes));
    root.normalize();
    for (const n of S.notes) {
      if (n.target.kind !== 'text' || n.target.block !== key) continue;
      const pos = locate(root, n.target);
      if (pos) wrapRange(root, pos[0], pos[1], n.id);
    }
  }
  // Character offsets of a selection range inside a block, in blockText terms.
  function rangeOffsets(root, range) {
    let acc = 0, s = null, e = null;
    for (const n of textNodes(root)) {
      const len = n.data.length;
      if (s === null) {
        if (n === range.startContainer) s = acc + range.startOffset;
        else if (range.comparePoint(n, 0) >= 0) s = acc;
      }
      if (e === null) {
        if (n === range.endContainer) e = acc + range.endOffset;
        else if (range.comparePoint(n, 0) === 1) e = acc;
      }
      acc += len;
    }
    if (s === null) return null;
    if (e === null) e = acc;
    return e > s ? [s, e] : null;
  }

  // ---------- notes: list, pins, popover ----------
  function quoteEl(n, tag) {
    const root = reg.blocks[n.target.block];
    const lost = !root || !locate(root, n.target);
    const q = el(tag, 'qt' + (lost ? ' lost' : ''), '“' + (n.target.quote.length > 140 ? n.target.quote.slice(0, 140) + '…' : n.target.quote) + '”');
    if (lost) q.append(document.createTextNode(' '), el('span', 'chip', 'Earlier version'));
    return q;
  }
  // Phone: a note with a thread is one line in the list; the messages and "Delete" live in the sheet.
  function threadRow(n, num) {
    const row = btn('', 'nt row', () => openThread(n));
    row.dataset.nid = n.id;
    if (n.target.kind === 'text') row.append(quoteEl(n, 'span'));
    else { const h = el('span'); h.append(el('span', 'n', String(num)), document.createTextNode((' · ' + (n.target.context || 'Picture')))); row.append(h); }
    if (n.label) row.append(el('span', 'lab ' + n.label, LABELS[n.label] || n.label));
    const msgs = (n.thread || []).filter(m => !m.first);
    const answers = msgs.filter(m => m.who === 'claude').length;
    let text = 'Discussion';
    if (S.collapsed[n.id]) text = 'Resolved ✓ · ' + msgs.length + ' ' + plural(msgs.length, 'message', 'messages');
    else if (answers) text += ' · ' + answers + ' ' + plural(answers, 'answer', 'answers');
    row.append(el('span', 'go', text + ' ›'));
    if (pendingAsk(n)) { const [k, t] = askStatus(n); row.append(el('span', 'ask-status ' + k, t)); }
    return row;
  }
  function noteItem(n, num) {
    if (isSheet() && hasThread(n)) return threadRow(n, num);
    const d = el('div', 'nt'), body = el('div', 'body');
    d.dataset.nid = n.id;
    const head = el('div');
    if (n.target.kind === 'image') head.append(el('span', 'n', String(num)), document.createTextNode(' · '));
    if (n.label) head.append(el('span', 'lab ' + n.label, LABELS[n.label] || n.label), document.createTextNode(' '));
    if (n.text) head.append(document.createTextNode(n.text));
    if (n.target.kind === 'text') body.append(quoteEl(n, 'div'));
    body.append(head);
    notePicture(body, n.target);
    if (hasThread(n)) body.append(threadBox(n));
    else if (!S.ro && !S.meta.demo) body.append(btn('Ask your agent', 'linkbtn askmore', () => {
      // The note keeps its own drawing; the chat message only points at the place.
      const {drawing, ...target} = n.target;
      chatAsk(target, n.text);
    }));
    d.append(body);
    if (!S.ro) {
      const x = btn('×', 'x', () => removeNote(n));
      x.setAttribute('aria-label', 'Delete the note');
      d.append(x);
    }
    return d;
  }
  async function removeNote(n) {
    try {
      await api('DELETE', '/notes/' + encodeURIComponent(n.id));
      S.notes = S.notes.filter(x => x.id !== n.id);
      renderNotes(n.target.block);
    } catch (e) { toast('Could not delete the note: ' + e.message); }
  }
  function renderNotes(key) {
    const box = reg.notes[key];
    if (!box) return;
    box.replaceChildren();
    let num = 0;
    for (const n of S.notes) {
      if (n.target.block !== key) continue;
      box.append(noteItem(n, n.target.kind === 'image' ? ++num : 0));
    }
    rehighlight(key);
    // Highlighting changes nothing in the list, but "lost" status depends on it being computed first.
    drawPins(key);
    layoutColumn();
    ensurePolling();
  }
  function drawPins(key) {
    let num = 0;
    const pins = S.notes.filter(n => n.target.block === key && n.target.kind === 'image').map(n => ({...n.target, n: ++num}));
    for (const {layer, src} of reg.layers[key] || []) {
      layer.replaceChildren();
      for (const p of pins) if (p.src === src && !p.context && !p.drawing) layer.append(pin(p.x, p.y, String(p.n), false));
      const pp = S.pendingPin;
      if (pp && pp.key === key && pp.src === src) layer.append(pin(pp.x, pp.y, '+', true));
    }
  }
  function pin(x, y, label, pending) {
    const p = el('div', 'pin' + (pending ? ' pending' : ''));
    p.style.left = (x * 100) + '%'; p.style.top = (y * 100) + '%';
    p.append(el('span', null, label));
    return p;
  }
  const COARSE = !!(window.matchMedia && matchMedia('(pointer: coarse)').matches);
  // Keep the source and option separate. The same file can occur in several answers.
  function picture(key, name, caption, context = '') {
    return {key, name, caption, context, src: assetUrl(name)};
  }
  function pictureTarget(im, x, y) {
    const target = {kind:'image', block:im.key, src:im.name, x, y};
    if (im.context) target.context = im.context;
    return target;
  }
  function drawingPreview(src, caption) {
    const b = btn('', 'drawingPreview', () => openLightbox([{src, caption}], 0));
    const img = el('img');
    img.onload = layoutColumn;
    img.src = src;
    img.alt = caption || 'View drawing';
    b.append(img);
    return b;
  }
  function notePicture(body, target) {
    if (target.context) body.append(el('div','hint',target.context));
    if (target.drawing) body.append(drawingPreview(uploadUrl(target.drawing), target.context));
  }
  function paintViewerPins() {
    lb.pins.replaceChildren();
    const im = lb.list[lb.i];
    if (!im?.key) return;
    let number = 0;
    for (const n of S.notes) {
      const t = n.target;
      if (t.kind !== 'image' || t.block !== im.key) continue;
      number++;
      if (t.src === im.name && (t.context || '') === im.context && !t.drawing)
        lb.pins.append(pin(t.x, t.y, String(number), false));
    }
  }
  function feedbackTools() {
    const bar = el('div','feedbackTools');
    lb.pins = el('div','pinlayer viewerPins');
    lb.view.append(lb.pins);
    lb.mark = btn('Mark a spot', '', () => {
      lb.mark.setAttribute('aria-pressed', String(lb.mark.getAttribute('aria-pressed') !== 'true'));
    });
    lb.draw = btn('Draw', '', async () => {
      const im = lb.list[lb.i];
      if (!im.key || !lb.img.naturalWidth) return;
      lbStop();
      const drawing = await editImage(lb.img, true);
      if (!drawing) return;
      const first = ed.shapes[0].pts[0];
      const target = pictureTarget(im, clamp01(first.x / ed.canvas.width), clamp01(first.y / ed.canvas.height));
      closeLightbox();
      openPop(im.key, target, drawing);
    });
    bar.append(lb.mark,lb.draw);
    lb.box.append(bar);
    lb.tools = bar;
  }
  function closePop() {
    if (S.pop?.drawingUrl) URL.revokeObjectURL(S.pop.drawingUrl);
    if (S.pop) S.pop.remove();
    S.pop = null; S.pendingPin = null;
    for (const k of Object.keys(reg.layers || {})) drawPins(k);
    layoutColumn();
  }
  // Popover with labels and a text field; saves one note for the given target.
  function openPop(key, target, drawing = null) {
    closePop();
    const box = reg.notes[key];
    if (!box) return;
    let label = null;
    const pop = el('div', 'pop');
    pop.append(el('h3', null, target.kind === 'text' ? 'Note on the selection' : 'Note on a spot in the picture'));
    if (target.kind === 'text') pop.append(el('div', 'qq', '“' + (target.quote.length > 140 ? target.quote.slice(0, 140) + '…' : target.quote) + '”'));
    if (target.context) pop.append(el('div','hint',target.context));
    if (drawing) {
      pop.drawingUrl = URL.createObjectURL(drawing);
      pop.append(drawingPreview(pop.drawingUrl, target.context));
    }
    const labs = el('div', 'labs');
    for (const k of Object.keys(LABELS)) {
      const b = btn(LABELS[k], null, () => {
        label = label === k ? null : k;
        labs.querySelectorAll('button').forEach(x => x.setAttribute('aria-pressed', String(x === b && label === k)));
      });
      b.setAttribute('aria-pressed', 'false');
      labs.append(b);
    }
    const ta = el('textarea'); ta.rows = 2; ta.placeholder = 'What is wrong here, or what is good';
    ta.setAttribute('aria-label', 'Note text');
    const err = el('p', 'errline'), acts = el('div', 'acts');
    const send = async ask => {
      if (ask ? !ta.value.trim() : !ta.value.trim() && !label && !drawing) {
        err.textContent = ask ? 'Write a question.' : 'Write a note or pick a label.'; return;
      }
      save.disabled = askBtn.disabled = true; err.textContent = '';
      try {
        if (drawing && !target.drawing) target.drawing = (await uploadImage(drawing, 'drawing.png')).id;
        if (ask) {
          await sendChat({text: ta.value.trim(), target, label});
          if (S.pop === pop) closePop();
          openChat();
        } else {
          const note = await api('POST', '/notes', {target, label, text: ta.value.trim()});
          if (!S.notes.some(n => n.id === note.id)) S.notes.push(note);
          if (S.pop === pop) closePop();
          renderNotes(key);
        }
      } catch (e) { err.textContent = 'Not saved: ' + e.message + '. The text is kept; you can press again.'; }
      save.disabled = askBtn.disabled = false;
    };
    const save = btn('Save', 'btn small', () => send(false));
    const askBtn = btn('Ask', 'btn small solid', () => send(true));
    askBtn.title = 'The question goes to the chat with this quote';
    askBtn.hidden = !!S.meta.demo;
    const right = el('div', 'acts-r'); right.append(save, askBtn);
    acts.append(btn('cancel', 'linkbtn', closePop), right);
    pop.append(labs, ta, el('p','hint','Saved notes and questions are immediately visible to your agent.'), err, acts);
    box.before(pop);
    pop._anchorKey = key;
    S.pop = pop;
    layoutColumn();
    // The popover opens only after an explicit tap, so focusing here cannot break a selection in progress.
    ta.focus({preventScroll: true});
    pop.scrollIntoView({block: 'center', behavior: 'smooth'});
  }
  // ---------- mini-threads: discussions inside notes, from before the page chat. New questions go to the chat. ----------
  const hasThread = n => (n.thread || []).some(m => !m.first) || pendingAsk(n) || !!S.open[n.id];
  const pendingAsk = n => { const t = n.thread || []; const m = t[t.length - 1]; return !!(m && m.who === 'user' && m.ask); };
  const ASK_WAIT_MS = 90000;
  // "sent" -> "Claude is reading" -> reply; no listening session for 90 s -> the question waits for "Done".
  function askStatus(n) {
    const m = n.thread[n.thread.length - 1];
    if (m.claimed_at) return ['reading', 'Agent received the question'];
    const age = Date.now() - new Date(m.at).getTime();
    if (age >= ASK_WAIT_MS && !S.listening) return ['idle', 'The thread is not answering right now. Your question is saved.'];
    return ['sent', 'Waiting for the agent…'];
  }
  function threadBox(n) {
    const box = el('div', 'thread');
    const msgs = (n.thread || []).filter(m => !m.first);
    if (S.collapsed[n.id]) {
      const head = el('div', 'thr-head');
      head.append(el('span', 'hint', 'Thread resolved · ' + msgs.length + ' ' + plural(msgs.length, 'message', 'messages')),
        btn('Expand', 'linkbtn', () => { delete S.collapsed[n.id]; renderNotes(n.target.block); }));
      box.append(head);
      return box;
    }
    fillThread(box, n);
    return box;
  }
  // Messages, status, the answer field. Used inline and in the phone sheet.
  function fillThread(box, n) {
    for (const m of n.thread || []) {
      if (m.first) continue;
      const row = el('div', 'msg ' + (m.who === 'claude' ? 'claude' : 'user'));
      row.append(el('b', null, m.who === 'claude' ? 'Agent' : 'You'), el('span', null, m.text));
      box.append(row);
    }
    if (pendingAsk(n)) { const [k, t] = askStatus(n); box.append(el('div', 'ask-status ' + k, t)); }
    if (S.ro) return;
    const ta = el('textarea'); ta.rows = 1; ta.placeholder = 'Ask more…';
    ta.setAttribute('aria-label', 'Message to the agent');
    ta.value = S.drafts[n.id] || '';
    ta.addEventListener('input', () => { S.drafts[n.id] = ta.value; });
    const err = el('p', 'errline'), acts = el('div', 'thr-acts');
    const go = btn('Ask', 'btn small solid', async () => {
      const text = ta.value.trim();
      if (!text) { err.textContent = 'Write a question.'; return; }
      go.disabled = true; err.textContent = '';
      try {
        const msg = await api('POST', '/notes/' + encodeURIComponent(n.id) + '/messages', {text, ask: true});
        n.thread = (n.thread || []).concat(msg);
        ta.value = ''; delete S.drafts[n.id]; delete S.collapsed[n.id];
        renderNotes(n.target.block);
        if (S.sheet && S.sheet.id === n.id) renderSheet();
      } catch (e) { err.textContent = 'Not sent: ' + e.message; go.disabled = false; }
    });
    acts.append(go);
    if ((n.thread || []).length > 1) {
      acts.append(btn('Resolved ✓', 'btn small plain', () => {
        S.collapsed[n.id] = true; closeSheet(); renderNotes(n.target.block);
      }));
    }
    box.append(ta, err, acts);
  }
  // Phone: the thread opens as a sheet from the bottom; the text stays visible above it.
  const SHEET_Q = window.matchMedia ? matchMedia('(max-width:700px)') : {matches: false};
  const COLUMN_Q = window.matchMedia ? matchMedia('(min-width:1100px)') : {matches: false};
  const isSheet = () => SHEET_Q.matches;
  // Rotating the phone crosses the breakpoint: rows and inline cards must be redrawn.
  if (SHEET_Q.addEventListener) SHEET_Q.addEventListener('change', () => {
    if (!isSheet()) closeSheet();
    Object.keys(reg.notes || {}).forEach(renderNotes);
  });
  function openThread(n) {
    if (!isSheet()) {
      S.open[n.id] = true;
      renderNotes(n.target.block);
      const box = reg.notes[n.target.block];
      const item = box && [...box.children].find(c => c.dataset.nid === n.id);
      const ta = item && item.querySelector('textarea');
      if (ta) ta.focus({preventScroll: false});
      return;
    }
    S.sheet = {id: n.id, key: n.target.block};
    renderSheet();
  }
  function closeSheet() {
    if (S.sheet) { const el0 = $('sheet'); if (el0) el0.remove(); }
    S.sheet = null;
  }
  function renderSheet() {
    let sh = $('sheet');
    const n = S.sheet && S.notes.find(x => x.id === S.sheet.id);
    if (!n) { closeSheet(); return; }
    if (!sh) { sh = el('div', 'sheet'); sh.id = 'sheet'; sh.setAttribute('role', 'dialog'); sh.setAttribute('aria-label', 'Discussion'); document.body.append(sh); }
    sh.replaceChildren();
    const bar = el('div', 'sheet-bar');
    bar.append(el('b', null, 'Discussion'), btn('×', 'x', closeSheet));
    bar.lastChild.setAttribute('aria-label', 'Close');
    const body = el('div', 'sheet-body');
    if (n.target.kind === 'text') body.append(el('div', 'qt', '“' + (n.target.quote.length > 140 ? n.target.quote.slice(0, 140) + '…' : n.target.quote) + '”'));
    body.append(el('div', 'msg user', ''));
    body.lastChild.append(el('b', null, 'You'), el('span', null, n.text || ''));
    notePicture(body, n.target);
    fillThread(body, n);
    if (!S.ro) body.append(btn('Delete the note', 'linkbtn del', async e => {
      const b = e.currentTarget;
      b.disabled = true;
      await removeNote(n);
      if (!S.notes.some(x => x.id === n.id)) closeSheet(); else b.disabled = false;
    }));
    sh.append(bar, body);
    body.scrollTop = body.scrollHeight;
  }
  // Live updates: while a question waits, a long poll brings Claude's answer (no reload).
  const anyPending = () => !S.ro && (S.notes.some(pendingAsk) || !!chatPending());
  const live = () => anyPending() || (hasChat() && !S.ro && !document.hidden);
  function ensurePolling() {
    if (S.poll || !live()) return;
    S.poll = true;
    (async () => {
      while (live()) {
        try {
          const r = await api('GET', '/events?since=' + S.rev + '&timeout=25');
          S.listening = !!r.listening;
          if (r.notes && r.rev !== S.rev) {
            const newNotes = !same(r.notes, S.notes);
            S.rev = r.rev; S.notes = r.notes; S.chat = r.chat || [];
            if (newNotes && !typing()) {
              Object.keys(reg.notes).forEach(renderNotes);
              if (S.sheet) renderSheet();
            }
          } else if (r.rev !== S.rev) S.rev = r.rev;
          renderChat();
          if (r.version && r.version !== S.meta.version) refreshRemote();
        } catch (e) { await new Promise(res => setTimeout(res, 4000)); }
      }
      S.poll = false;
    })();
  }
  // The statuses depend on time ("not answering" after 90 s): refresh the open questions every 5 s.
  const typing = () => { const a = document.activeElement; return !!(a && a.tagName === 'TEXTAREA' && a.closest('.thread, .sheet')); };
  setInterval(() => {
    renderChat();
    if (!S.notes.some(pendingAsk) || S.pop || typing()) return;
    Object.keys(reg.notes).forEach(renderNotes);
    if (S.sheet) renderSheet();
  }, 5000);
  // Wide screens: the notes of a block stand in a column to the right of the text, at the height of the block.
  function layoutColumn() {
    if (!reg.notes) return;
    const items = [];
    for (const key of Object.keys(reg.notes)) {
      const box = reg.notes[key], anchor = (reg.blocks[key] && reg.blocks[key].querySelector && reg.blocks[key].querySelector('mark.hl')) ||
        reg.blocks[key] || (reg.shots[key]);
      const pop = box.previousElementSibling && box.previousElementSibling === S.pop ? S.pop : null;
      for (const e of [pop, box]) if (e) { e.style.top = ''; items.push({e, anchor, card: box.closest('.card')}); }
    }
    document.body.classList.toggle('wide', COLUMN_Q.matches);
    if (!COLUMN_Q.matches) return;
    // One column for the whole page: a long list at one card pushes the notes of the next card down instead of covering them.
    const rows = items.filter(it => it.card && it.e.offsetHeight).map(it => {
      const base = it.card.getBoundingClientRect().top;
      return {it, base, y: it.anchor && it.anchor !== it.e ? it.anchor.getBoundingClientRect().top : base};
    });
    rows.sort((a, b) => a.y - b.y);
    let cursor = -Infinity;
    for (const r of rows) {
      const y = Math.max(r.y, cursor);
      r.it.e.style.top = (y - r.base) + 'px';
      cursor = y + r.it.e.offsetHeight + 8;
    }
  }
  addEventListener('resize', () => { layoutColumn(); });
  if (window.ResizeObserver) {
    let raf = 0;
    new ResizeObserver(() => { cancelAnimationFrame(raf); raf = requestAnimationFrame(layoutColumn); }).observe(document.body);
  }

  // The note target for the current text selection, or null (no selection, outside a block, inside the popover).
  function selectionTarget() {
    if (S.ro || !reg.blocks) return null;
    const sel = getSelection();
    if (!sel || sel.isCollapsed || !sel.rangeCount) return null;
    if (S.pop && S.pop.contains(sel.anchorNode)) return null;
    const range = sel.getRangeAt(0);
    const node = range.commonAncestorContainer;
    const root = (node.nodeType === 1 ? node : node.parentElement).closest('[data-block]');
    if (!root) return null;
    const off = rangeOffsets(root, range);
    if (!off) return null;
    const text = blockText(root);
    let [s, e] = off;
    while (s < e && /\s/.test(text[s])) s++;
    while (e > s && /\s/.test(text[e - 1])) e--;
    if (e <= s) return null;
    e = Math.min(e, s + 500);
    return {kind: 'text', block: root.dataset.block, quote: text.slice(s, e), prefix: text.slice(Math.max(0, s - 40), s), suffix: text.slice(e, e + 40)};
  }
  // While text is selected a small "Note" button is shown; it never takes focus and never scrolls,
  // so the selection can still be adjusted (phones: the handles stay). The popover opens when it is tapped.
  let selChip = null;
  function hideSelChip() { if (selChip) selChip.hidden = true; }
  function onSelection() {
    const target = selectionTarget();
    if (!target) { hideSelChip(); return; }
    if (!selChip) {
      selChip = btn('Note on the selection', 'selchip', () => {
        const t = selectionTarget();
        hideSelChip();
        if (!t) return;
        getSelection().removeAllRanges();
        openPop(t.block, t);
      });
      // Keep the selection when the button is pressed.
      selChip.addEventListener('pointerdown', e => e.preventDefault());
      selChip.addEventListener('mousedown', e => e.preventDefault());
      document.body.append(selChip);
    }
    selChip.hidden = false;
    selChip.style.top = ''; selChip.style.left = '';
    selChip.classList.toggle('near', !COARSE);
    if (!COARSE) {
      // Mouse: place it right under the selection. Touch: fixed at the bottom, away from the system text menu.
      const r = getSelection().getRangeAt(0).getBoundingClientRect();
      const w = selChip.offsetWidth, h = selChip.offsetHeight;
      const top = r.bottom + 8 + h > innerHeight ? Math.max(8, r.top - h - 8) : r.bottom + 8;
      selChip.style.top = top + 'px';
      selChip.style.left = Math.max(8, Math.min(innerWidth - w - 8, r.left + r.width / 2 - w / 2)) + 'px';
    }
  }

  // ---------- pictures with pins and lightbox ----------
  // A grid of pictures; in pin mode a click places a pin, otherwise it opens the lightbox.
  function shotsEl(images, key) {
    const list = images.map(im => picture(key, im.src, im.caption || ''));
    const grid = el('div', 'shots' + (images.length === 1 || images.every(i => i.wide) ? ' wide' : ''));
    reg.shots[key] = grid;
    images.forEach((im, k) => {
      const fig = el('figure'), box = el('div', 'pinbox'), img = el('img'), layer = el('div', 'pinlayer');
      img.src = list[k].src; img.alt = im.caption || ''; img.loading = 'lazy';
      const zoom = btn('⤢', 'zoombtn', () => openLightbox(list, k));
      zoom.setAttribute('aria-label', 'Enlarge');
      img.onclick = e => {
        if (!S.pinMode[key]) { openLightbox(list, k); return; }
        const r = img.getBoundingClientRect();
        const x = Math.round(clamp01((e.clientX - r.left) / r.width) * 10000) / 10000;
        const y = Math.round(clamp01((e.clientY - r.top) / r.height) * 10000) / 10000;
        S.pendingPin = {key, src: im.src, x, y};
        openPop(key, {kind: 'image', block: key, src: im.src, x, y});
        S.pendingPin = {key, src: im.src, x, y};
        drawPins(key);
      };
      box.append(img, layer, zoom);
      fig.append(box);
      if (im.caption) fig.append(el('figcaption', null, im.caption));
      (reg.layers[key] ||= []).push({layer, src: im.src});
      grid.append(fig);
    });
    return grid;
  }
  function pinBar(key) {
    const bar = el('div', 'pinbar'), hint = el('span', 'hint');
    const b = btn('Mark a spot', 'btn small plain', () => {
      S.pinMode[key] = !S.pinMode[key];
      b.setAttribute('aria-pressed', String(!!S.pinMode[key]));
      reg.shots[key].classList.toggle('pinmode', !!S.pinMode[key]);
      hint.textContent = S.pinMode[key] ? 'Click the spot in the picture.' : '';
    });
    b.setAttribute('aria-pressed', 'false');
    bar.append(b, btn('Draw', 'btn small plain', () => {
      const first = reg.shots[key].querySelector('.zoombtn');
      first.click();
      if (lb.list.length === 1) lb.img.decode().then(() => {
        if (!lb.box.hidden && lb.img.complete) lb.draw.click();
      }).catch(() => {});
    }), hint);
    return bar;
  }

  // ---------- "back" closes the window on top, not the page ----------
  // Each open window (viewer, drawing editor) has one history entry. Its handler runs on "back"; returning false keeps it open.
  const layers = [];
  let depth = 0, going = false;
  function syncHistory() {
    if (going) return;
    if (depth < layers.length) { depth++; history.pushState({nodLayer: depth}, ''); syncHistory(); }
    else if (depth > layers.length) { going = true; history.back(); }
  }
  function layerOpen(onBack) { if (!layers.includes(onBack)) layers.push(onBack); syncHistory(); }
  // Deferred: a window that opens right after this one closes (next screenshot) reuses the entry.
  function layerClose(onBack) { const i = layers.lastIndexOf(onBack); if (i >= 0) { layers.splice(i, 1); setTimeout(syncHistory, 0); } }
  // The entry's number says how many windows should stay open: "back" may jump over several entries at once.
  addEventListener('popstate', e => {
    const at = (e.state && e.state.nodLayer) || 0;
    if (going || at >= depth) { going = false; depth = at; syncHistory(); return; }
    while (depth > at) {
      depth--;
      const top = layers.length > depth ? layers[layers.length - 1] : null;
      // Going forward again keeps the entry that was made on a tap; Chrome may skip entries pushed without one.
      if (top && top() === false) { depth++; going = true; history.go(depth - at); return; }
    }
    syncHistory();
  });
  // Reloaded with a window open: step off its leftover entries, or "back" would seem to do nothing.
  if (history.state && history.state.nodLayer) history.go(-history.state.nodLayer);

  // ---------- full-screen viewer ----------
  const lb = {box: $('lb'), view: $('lbView'), img: $('lbImg'), list: [], i: 0, scale: 1, fit: 1, x: 0, y: 0, anim: 0, back: null};
  const lbZoomed = () => lb.scale > lb.fit + 0.001;
  const lbMax = () => Math.max(4, lb.fit * 5);
  const lbSize = () => [lb.img.naturalWidth || 1, lb.img.naturalHeight || 1];
  // The whole picture on screen. Vector pictures also grow to fill it; photos are not stretched past their own size.
  function lbFitScale() {
    const [w, h] = lbSize(), k = Math.min((lb.view.clientWidth - 16) / w, (lb.view.clientHeight - 16) / h);
    return /\.svg$/i.test((lb.list[lb.i] || {}).src || '') ? k : Math.min(1, k);
  }
  // A side smaller than the view is centred, a bigger one can't leave a gap at its edge.
  const lbBound = (pos, size, view) => size <= view ? (view - size) / 2 : Math.min(0, Math.max(view - size, pos));
  function lbPaint(dx = 0, dy = 0) {
    const [w, h] = lbSize();
    lb.img.style.width = (w * lb.scale) + 'px'; lb.img.style.height = (h * lb.scale) + 'px';
    lb.img.style.transform = 'translate(' + (lb.x + dx) + 'px,' + (lb.y + dy) + 'px)';
Object.assign(lb.pins.style,{width:lb.img.style.width,height:lb.img.style.height,transform:lb.img.style.transform});
    lb.view.classList.toggle('zoomed', lbZoomed());
  }
  function lbPlace(x, y) {
    const [w, h] = lbSize();
    lb.x = lbBound(x, w * lb.scale, lb.view.clientWidth); lb.y = lbBound(y, h * lb.scale, lb.view.clientHeight);
    lbPaint();
  }
  // Zoom keeping the point (cx, cy) of the view fixed.
  function lbZoom(scale, cx, cy) {
    const px = cx ?? lb.view.clientWidth / 2, py = cy ?? lb.view.clientHeight / 2;
    const ix = (px - lb.x) / lb.scale, iy = (py - lb.y) / lb.scale;
    lb.scale = Math.max(lb.fit, Math.min(lbMax(), scale));
    lbPlace(px - ix * lb.scale, py - iy * lb.scale);
  }
  const lbStop = () => { cancelAnimationFrame(lb.anim); lb.anim = 0; };
  // The picture keeps sliding for a moment after a flick (speed in px per ms).
  function lbFling(vx, vy) {
    lbStop();
    let last = performance.now();
    const step = now => {
      const dt = Math.max(0, Math.min(40, now - last)); last = now;
      const x = lb.x, y = lb.y, k = Math.pow(0.995, dt);
      lbPlace(x + vx * dt, y + vy * dt);
      vx = lb.x === x ? 0 : vx * k; vy = lb.y === y ? 0 : vy * k;
      lb.anim = Math.hypot(vx, vy) > 0.02 || !dt ? requestAnimationFrame(step) : 0;
    };
    lb.anim = requestAnimationFrame(step);
  }
  function lbShow(i) {
    lbStop();
    lb.i = (i + lb.list.length) % lb.list.length;
    const im = lb.list[lb.i];
    lb.tools.hidden = !im.key || S.ro;
    lb.mark.setAttribute('aria-pressed','false');
    lb.draw.disabled = lb.mark.disabled = true;
    paintViewerPins();
    $('lbCap').textContent = (im.caption || '') + (lb.list.length > 1 ? ' · ' + (lb.i + 1) + ' of ' + lb.list.length : '');
    lb.img.alt = im.caption || '';
    lb.img.style.visibility = 'hidden';
    lb.img.onload = () => {
      lb.draw.disabled = lb.mark.disabled = false;
      lb.img.style.width = lb.img.style.height = '';
      lb.fit = lbFitScale(); lb.scale = lb.fit; lbPlace(0, 0); lb.img.style.visibility = '';
    };
    lb.img.onerror = () => { lb.img.style.visibility = ''; };  // show the caption text instead of an empty screen
    lb.img.src = im.src;
    $('lbNav').hidden = lb.list.length < 2;
  }
  function openLightbox(list, i) {
    lb.back = document.activeElement; lb.list = list; lb.box.hidden = false; lb.box.style.background = ''; lbShow(i);
    $('lbClose').focus();
    layerOpen(closeLightbox);
  }
  function closeLightbox() {
    if (lb.box.hidden) return;
    lb.pins.replaceChildren();
    lbStop(); lb.box.hidden = true; lb.img.removeAttribute('src');
    layerClose(closeLightbox);
    if (lb.back && lb.back.focus) lb.back.focus({preventScroll: true});
  }
  function initLightbox() {
    feedbackTools();
    $('lbClose').onclick = closeLightbox;
    $('lbIn').onclick = () => { lbStop(); lbZoom(lb.scale * 1.5); };
    $('lbOut').onclick = () => { lbStop(); lbZoom(lb.scale / 1.5); };
    $('lbFit').onclick = () => { lbStop(); lbZoom(lb.fit); };
    $('lbPrev').onclick = () => lbShow(lb.i - 1);
    $('lbNext').onclick = () => lbShow(lb.i + 1);
    const local = e => { const r = lb.view.getBoundingClientRect(); return {x: e.clientX - r.left, y: e.clientY - r.top}; };
    // Ctrl + wheel zooms, a plain wheel moves the zoomed picture.
    lb.view.addEventListener('wheel', e => {
      e.preventDefault(); lbStop();
      const p = local(e);
      if (e.ctrlKey || e.metaKey) { lbZoom(lb.scale * (e.deltaY < 0 ? 1.15 : 1 / 1.15), p.x, p.y); return; }
      const k = e.deltaMode === 1 ? 16 : 1, side = e.shiftKey && !e.deltaX;
      lbPlace(lb.x - (side ? e.deltaY : e.deltaX) * k, lb.y - (side ? 0 : e.deltaY) * k);
    }, {passive: false});
    // Gestures: two fingers pinch; one finger moves a zoomed picture, otherwise swipes to the next one or down to close.
    const pts = new Map();
    let pinch = null, one = null;
    const two = () => {
      const [a, b] = [...pts.values()];
      return {d: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2};
    };
    const startOne = (p, mode) => { one = {x: p.x, y: p.y, ox: lb.x, oy: lb.y, mode, dx: 0, dy: 0, trail: [{x: p.x, y: p.y, t: performance.now()}]}; };
    const settle = () => { lb.box.style.background = ''; lbPaint(); };
    lb.view.addEventListener('pointerdown', e => {
      if (e.pointerType === 'mouse' && e.button !== 0) return;
      if (e.isPrimary) { pts.clear(); pinch = one = null; }
      lbStop();
      pts.set(e.pointerId, local(e));
      if (pts.size === 2) {
        settle(); one = null;
        const t = two();
        pinch = {d: t.d, s: lb.scale, ix: (t.x - lb.x) / lb.scale, iy: (t.y - lb.y) / lb.scale};
      } else if (pts.size === 1 && (e.pointerType !== 'mouse' || lbZoomed())) {
        startOne(local(e), null);
        if (e.pointerType === 'mouse') lb.view.setPointerCapture(e.pointerId);
      }
    });
    lb.view.addEventListener('pointermove', e => {
      if (!pts.has(e.pointerId)) return;
      const p = local(e);
      pts.set(e.pointerId, p);
      if (pinch && pts.size >= 2) {
        const t = two();
        lb.scale = Math.max(lb.fit * 0.7, Math.min(lbMax(), pinch.s * t.d / pinch.d));
        lbPlace(t.x - pinch.ix * lb.scale, t.y - pinch.iy * lb.scale);
      } else if (one) {
        one.dx = p.x - one.x; one.dy = p.y - one.y;
        one.trail.push({x: p.x, y: p.y, t: performance.now()});
        if (one.trail.length > 6) one.trail.shift();
        if (!one.mode) {
          if (Math.hypot(one.dx, one.dy) < 8) return;
          one.mode = lbZoomed() ? 'pan' : Math.abs(one.dx) > Math.abs(one.dy) ? (lb.list.length > 1 ? 'swipe' : 'none') : one.dy > 0 ? 'close' : 'none';
        }
        if (one.mode === 'pan') lbPlace(one.ox + one.dx, one.oy + one.dy);
        else if (one.mode === 'swipe') lbPaint(one.dx, 0);
        else if (one.mode === 'close') {
          lbPaint(0, Math.max(0, one.dy));
          lb.box.style.background = 'rgba(8,9,8,' + Math.max(0.3, 0.98 - Math.max(0, one.dy) / lb.view.clientHeight) + ')';
        }
      }
    });
    const up = e => {
      if (!pts.delete(e.pointerId)) return;
      const cancelled = e.type === 'pointercancel';
      if (pinch) {
        if (pts.size >= 2) { const t = two(); pinch = {d: t.d, s: lb.scale, ix: (t.x - lb.x) / lb.scale, iy: (t.y - lb.y) / lb.scale}; return; }
        pinch = null;
        if (lb.scale < lb.fit) lbZoom(lb.fit);
        // The finger that stays can go on moving the picture, but not swipe or close it.
        if (pts.size === 1) startOne([...pts.values()][0], lbZoomed() ? 'pan' : 'none');
        return;
      }
      const g = one; one = null;
      if (!g || !g.mode) return;
      const a = g.trail[0], z = g.trail[g.trail.length - 1];
      const dt = Math.max(1, z.t - a.t), fresh = performance.now() - z.t < 80;
      const vx = fresh ? (z.x - a.x) / dt : 0, vy = fresh ? (z.y - a.y) / dt : 0;
      settle();
      if (cancelled) return;
      if (g.mode === 'pan') { if (e.pointerType !== 'mouse') lbFling(vx, vy); }
      else if (g.mode === 'swipe') {
        if (Math.abs(g.dx) > lb.view.clientWidth * 0.2 || (Math.abs(g.dx) > 30 && vx * g.dx > 0 && Math.abs(vx) > 0.4)) lbShow(lb.i + (g.dx < 0 ? 1 : -1));
      } else if (g.mode === 'close' && (g.dy > lb.view.clientHeight * 0.18 || (g.dy > 40 && vy > 0.5))) closeLightbox();
    };
    lb.view.addEventListener('pointerup', up); lb.view.addEventListener('pointercancel', up);
    // Taps. Mouse: a click on the picture zooms. Finger: a double tap zooms. A tap on the backdrop closes.
    let moved = false, press = null, lastTap = null;
    lb.box.addEventListener('pointerdown', e => {
      if (!e.isPrimary) { moved = true; lastTap = null; return; }
      moved = false; press = {x: e.clientX, y: e.clientY, t: e.target, type: e.pointerType, flying: !!lb.anim};
    }, true);
    lb.box.addEventListener('pointermove', e => { if (press && e.isPrimary && Math.hypot(e.clientX - press.x, e.clientY - press.y) > 8) { moved = true; lastTap = null; } }, true);
    lb.box.addEventListener('pointercancel', () => { press = null; }, true);
    lb.box.addEventListener('click', e => {
      const p = press; press = null;
      if (!p || moved || p.flying || e.detail === 0) return;  // a tap that stops a slide does only that
      if (p.t === lb.img) {
        if (!lb.tools.hidden && lb.mark.getAttribute('aria-pressed') === 'true') {
          const im = lb.list[lb.i], r = lb.img.getBoundingClientRect();
          const target = pictureTarget(im, clamp01((p.x-r.left)/r.width), clamp01((p.y-r.top)/r.height));
          closeLightbox();
          openPop(im.key,target);
          return;
        }
        if (p.type !== 'mouse') {
          const t = lastTap; lastTap = {x: p.x, y: p.y, at: e.timeStamp};
          if (!t || e.timeStamp - t.at > 350 || Math.hypot(p.x - t.x, p.y - t.y) > 40) return;
          lastTap = null;
        }
        const c = local(e);
        lbZoom(lbZoomed() ? lb.fit : Math.max(1, lb.fit * 2.5), c.x, c.y);
      } else if (p.t === lb.view || p.t === lb.box || (p.t.classList && (p.t.classList.contains('lb-nav') || p.t.classList.contains('lb-bar')))) closeLightbox();
    });
    addEventListener('resize', () => {
      if (lb.box.hidden || !lb.img.naturalWidth) return;
      const was = lbZoomed();
      lb.fit = lbFitScale(); lb.scale = was ? Math.max(lb.scale, lb.fit) : lb.fit; lbPlace(lb.x, lb.y);
    });
    addEventListener('keydown', e => {
      if (lb.box.hidden || !ed.box.hidden) return;
      if (e.key === 'Escape') closeLightbox();
      else if (e.key === 'ArrowLeft') lbShow(lb.i - 1);
      else if (e.key === 'ArrowRight') lbShow(lb.i + 1);
      else if (e.key === '+' || e.key === '=') lbZoom(lb.scale * 1.5);
      else if (e.key === '-') lbZoom(lb.scale / 1.5);
    });
  }

  // ---------- drawing editor for screenshots ----------
  const ed = {box: $('ed'), canvas: $('edCanvas'), base: null, shapes: [], cur: null, tool: 'arrow', done: null};
  function drawShape(g, s, lw) {
    g.strokeStyle = '#ff3b30'; g.fillStyle = '#ff3b30'; g.lineWidth = lw; g.lineCap = 'round'; g.lineJoin = 'round';
    const p = s.pts, a = p[0], b = p[p.length - 1];
    g.beginPath();
    if (s.tool === 'pen') { g.moveTo(a.x, a.y); for (const q of p) g.lineTo(q.x, q.y); g.stroke(); }
    else if (s.tool === 'circle') { g.ellipse((a.x + b.x) / 2, (a.y + b.y) / 2, Math.max(1, Math.abs(b.x - a.x) / 2), Math.max(1, Math.abs(b.y - a.y) / 2), 0, 0, Math.PI * 2); g.stroke(); }
    else {
      const ang = Math.atan2(b.y - a.y, b.x - a.x), head = lw * 4.5;
      g.moveTo(a.x, a.y); g.lineTo(b.x, b.y); g.stroke();
      g.beginPath(); g.moveTo(b.x, b.y);
      g.lineTo(b.x - head * Math.cos(ang - 0.45), b.y - head * Math.sin(ang - 0.45));
      g.lineTo(b.x - head * Math.cos(ang + 0.45), b.y - head * Math.sin(ang + 0.45));
      g.closePath(); g.fill();
    }
  }
  function edRedraw(withShapes = true, canvas = ed.canvas) {
    const g = canvas.getContext('2d'), lw = Math.max(4, Math.round(canvas.width / 180));
    g.clearRect(0,0,canvas.width,canvas.height);
    g.drawImage(ed.base, 0, 0, canvas.width, canvas.height);
    if (canvas === ed.canvas) {
      $('edDone').disabled = !!ed.feedback && !ed.shapes.length;
      $('edUndo').disabled = !ed.shapes.length;
    }
    if (!withShapes) return;
    for (const s of ed.shapes.concat(ed.cur ? [ed.cur] : [])) drawShape(g, s, lw);
  }
  function edPoint(e) {
    const r = ed.canvas.getBoundingClientRect();
    return {x: (e.clientX - r.left) * ed.canvas.width / r.width, y: (e.clientY - r.top) * ed.canvas.height / r.height};
  }
  function edFinish(plain) {
    if (ed.saving) return;
    ed.saving = true;
    const finish = ed.done;
    const c = document.createElement('canvas');
    c.width = ed.canvas.width; c.height = ed.canvas.height;
    edRedraw(!plain, c);
    fitBlob(c).then(blob => {
      ed.saving = false;
      if (!blob || ed.done !== finish) return;
      edHide(); const done = ed.done; ed.done = null; if (done) done(blob);
    });
  }
  // PNG when it fits the 5 MB upload budget, else JPEG 0.9, else JPEG 0.8 at a smaller size; null + error line if still too big.
  const MAX_UPLOAD = 5 * 1024 * 1024;
  function canvasBlob(canvas, type, q) { return new Promise(res => canvas.toBlob(b => res(b), type, q)); }
  async function fitBlob(src) {
    const flat = (maxSide) => {
      const k = Math.min(1, maxSide / Math.max(src.width, src.height));
      const c = document.createElement('canvas');
      c.width = Math.max(1, Math.round(src.width * k)); c.height = Math.max(1, Math.round(src.height * k));
      const g = c.getContext('2d'); g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height); g.drawImage(src, 0, 0, c.width, c.height);
      return c;
    };
    let b = await canvasBlob(src, 'image/png');
    if (!b) { $('edErr').textContent = 'Could not build the picture.'; return null; }
    if (b.size <= MAX_UPLOAD) return b;
    b = await canvasBlob(flat(Infinity), 'image/jpeg', 0.9);
    if (b && b.size <= MAX_UPLOAD) return b;
    b = await canvasBlob(flat(1600), 'image/jpeg', 0.8);
    if (b && b.size <= MAX_UPLOAD) return b;
    $('edErr').textContent = 'The screenshot is too large even after compression (over 5 MB). Crop it or make it smaller.';
    return null;
  }
  function edHide() { ed.box.hidden = true; $('edAsk').hidden = true; layerClose(edBack); }
  function edDrop() { edHide(); const d = ed.done; ed.done = null; if (d) d(null); }
  // "Back" in the editor: with drawings it asks first, and a second "back" closes the question.
  function edBack() {
    const ask = $('edAsk');
    if (!ask.hidden) { ask.hidden = true; return false; }
    if (ed.shapes.length) { ask.hidden = false; return false; }
    edDrop();
    return true;
  }
  function initEditor() {
    const cv = ed.canvas;
    cv.addEventListener('pointerdown', e => {
      if (!e.isPrimary || ed.cur || e.button !== 0) return;
      ed.pointer = e.pointerId;
      try { cv.setPointerCapture(e.pointerId); } catch (err) { /* synthetic pointers in tests */ }
      const p = edPoint(e);
      ed.cur = {tool: ed.tool, pts: [p, p]};
      edRedraw();
    });
    cv.addEventListener('pointermove', e => {
      if (!ed.cur || e.pointerId !== ed.pointer) return;
      const p = edPoint(e);
      if (ed.cur.tool === 'pen') ed.cur.pts.push(p); else ed.cur.pts[1] = p;
      edRedraw();
    });
    const end = e => {
      if (!ed.cur || e.pointerId !== ed.pointer) return;
      if (e.type === 'pointerup') {
        if (ed.cur.tool === 'pen') ed.cur.pts.push(edPoint(e));
        else ed.cur.pts[1] = edPoint(e);
        ed.shapes.push(ed.cur);
      }
      ed.cur = null; edRedraw();
    };
    cv.addEventListener('pointerup', end); cv.addEventListener('pointercancel', end);
    ed.box.querySelectorAll('[data-tool]').forEach(b => b.onclick = () => {
      ed.tool = b.dataset.tool;
      ed.box.querySelectorAll('[data-tool]').forEach(x => x.setAttribute('aria-pressed', String(x === b)));
    });
    $('edUndo').onclick = () => { ed.shapes.pop(); edRedraw(); };
    $('edCancel').onclick = edBack;
    $('edLeave').onclick = edDrop;
    $('edStay').onclick = () => { $('edAsk').hidden = true; };
    $('edPlain').onclick = () => edFinish(true);
    $('edDone').onclick = () => edFinish(false);
    addEventListener('keydown', e => { if (!ed.box.hidden && e.key === 'Escape') $('edCancel').click(); });
  }
  // Open the editor for an image file; resolves with a PNG blob or null when cancelled.
  function editImage(img, feedback) {
    return new Promise(resolve => {
      ed.saving = false;
      ed.feedback = feedback;
      $('edPlain').hidden = feedback;
      ed.box.querySelector(feedback ? '[data-tool=pen]' : '[data-tool=arrow]').click();
      const k = Math.min(1, MAX_SIDE / Math.max(img.naturalWidth || 1, img.naturalHeight || 1));
      ed.canvas.width = Math.max(1, Math.round(img.naturalWidth * k));
      ed.canvas.height = Math.max(1, Math.round(img.naturalHeight * k));
      ed.base = img; ed.shapes = []; ed.cur = null; ed.done = resolve;
      $('edErr').textContent = '';
      ed.box.hidden = false;
      layerOpen(edBack);
      edRedraw();
    });
  }
  function openEditor(file) {
    return new Promise(resolve => {
      const url = URL.createObjectURL(file), img = new Image();
      img.onerror = () => { URL.revokeObjectURL(url); toast('Could not open the picture.'); resolve(null); };
      img.onload = () => {
        URL.revokeObjectURL(url);
        resolve(editImage(img, false));
      };
      img.src = url;
    });
  }

  // ---------- answers ----------
  function updateProgress() {
    const qs = S.data.questions || [];
    const n = qs.filter(complete).length;
    if (reg.count) {
      reg.count.textContent = (mode === 'step' ? step+1 : n) + ' of ' + qs.length;
      reg.bar.style.width = (qs.length ? 100 * (mode === "step" ? step+1 : n) / qs.length : 0) + '%';
    }
    for (const q of qs) reg.cards[q.id]?.card.classList.toggle('done', answered(S.answers[q.id]));
    if (reg.accept) {
      const k = acceptable().length;
      reg.accept.hidden = k === 0 || S.ro;
      reg.accept.textContent = 'Use suggestions' + ' (' + k + ')';
      if (reg.next) {
        reg.next.textContent = mode === 'step' && step < qs.length-1 ? 'Next →' : 'Review →';
        reg.next.disabled = mode === 'step' && !complete(qs[step]);
      }
    }
  }
  function setState(qid, text, isErr) {
    const p = reg.cards[qid];
    if (!p) return;
    p.state.textContent = text; p.state.classList.toggle('err', !!isErr);
  }
  // Mark a block as changed; the answer is sent 600 ms after the last change.
  function touch(qid) {
    changeNumber++;
    S.dirty[qid] = true;
    Nod.draft(S.meta, qid, S.answers[qid]);
    setState(qid, 'Saving…');
    clearTimeout(S.timers[qid]);
    S.timers[qid] = setTimeout(() => sendAnswer(qid), 600);
    updateProgress();
  }
  async function sendAnswer(qid) {
    clearTimeout(S.timers[qid]);
    if (conflicts.has(qid)) return false;
    if (S.inflight[qid]) return S.inflight[qid];
    if (!S.dirty[qid]) return true;
    S.dirty[qid] = false;
    const a = S.answers[qid] || {};
    const body = {version:S.meta.version, revision:a.revision || 0, choice: a.choice || '', note: a.note || '', images: a.images || []};
    if (a.custom && !a.choice && a.note?.trim()) body.custom = true;
    if (a.via) body.via = a.via;
    for (const k of ['choices', 'value', 'inputs', 'items', 'ratings', 'text', 'positions']) if (a[k] !== undefined) body[k] = a[k];
    setState(qid, 'Saving…');
    S.inflight[qid] = (async () => {
      try {
        const put = () => api('PUT', '/answers/' + encodeURIComponent(qid), body);
        const saved = await put().catch(async e => {
          const version = e.status === 409 && await sameQuestionVersion(qid, body.revision);
          if (!version) throw e;
          body.version = version;
          return put();
        });
        S.answers[qid].revision = saved.revision;
        Nod.draft(S.meta, qid, S.dirty[qid] ? S.answers[qid] : null);
        setState(qid, S.dirty[qid] ? 'Saving…' : window.nodSample ? 'Demo · this tab only' : 'Saved');
        for (const id of (S.toDelete[qid] || []).splice(0)) {
          if (!(S.answers[qid].images || []).includes(id)) api('DELETE', '/uploads/' + encodeURIComponent(id)).catch(() => {});
        }
        return true;
      } catch (e) {
        S.dirty[qid] = true;
        if (e.status === 409) {
          conflicts.add(qid);
          await resolveConflict(qid);
          return false;
        }
        setState(qid, 'Not saved. Retrying… ' + e.message, true);
        S.timers[qid] = setTimeout(() => sendAnswer(qid), 10000);
        return false;
      } finally { S.inflight[qid] = null; }
    })();
    const ok = await S.inflight[qid];
    if (S.dirty[qid] && ok) return sendAnswer(qid);
    return ok;
  }
  // The agent published a new version while an answer was on its way. If this question and its saved answer are
  // the same there, the answer is valid for the new version: returns its number. Otherwise null (a real conflict).
  async function sameQuestionVersion(qid, revision) {
    try {
      const st = await api('GET', '/state'), find = d => d.questions.find(q => q.id === qid);
      if (st.readonly || st.meta.version === S.meta.version || (st.answers[qid]?.revision || 0) !== revision) return null;
      if (qid !== '_general' && !same(find(st.data), find(S.data))) return null;
      // Same text but a replaced picture: the server lists the question as changed.
      if ((st.chat || []).some(m => m.change?.version > S.meta.version && m.change.questions.includes(qid))) return null;
      return st.meta.version;
    } catch { return null; }
  }
  async function flushAll() {
    if (Object.values(S.pending).some(Boolean)) return false;
    do {
      const ids = Object.keys(S.dirty).filter(k => S.dirty[k] || S.inflight[k]);
      if (!(await Promise.all(ids.map(sendAnswer))).every(Boolean)) return false;
    } while (Object.values(S.dirty).some(Boolean));
    return conflicts.size === 0;
  }
  const setAnswer = (qid, patch) => {
    if (patch.choice) patch.custom = false;
    S.answers[qid] = Object.assign({}, S.answers[qid], patch);
  };

  // Uploads: raw image body, name in X-Name.
  async function uploadImage(blob, name) {
    return api('POST', '/uploads', blob, {'Content-Type': blob.type || 'image/png', 'X-Name': encodeURIComponent(name || 'screenshot.png')});
  }
  function drawAtt(qid) {
    const p = reg.cards[qid];
    if (!p) return;
    p.att.replaceChildren();
    const ids = (S.answers[qid] && S.answers[qid].images) || [];
    const list = ids.map((id, k) => ({src: uploadUrl(id), caption: 'Screenshot ' + (k + 1)}));
    ids.forEach((id, k) => {
      const f = el('figure'), a = el('a'), img = el('img');
      a.href = list[k].src; a.title = 'Enlarge';
      a.onclick = e => { e.preventDefault(); openLightbox(list, k); };
      img.src = list[k].src; img.alt = list[k].caption; img.loading = 'lazy';
      a.append(img); f.append(a);
      if (!S.ro) {
        const rm = btn('', 'rm', () => {
          setAnswer(qid, {images: ids.filter(x => x !== id)});
          (S.toDelete[qid] ||= []).push(id);
          drawAtt(qid); touch(qid);
        });
        rm.setAttribute('aria-label', 'Remove screenshot ' + (k + 1));
        rm.append(el('i', null, '×'));
        f.append(rm);
      }
      p.att.append(f);
    });
    for (let k = 0; k < (S.pending[qid] || 0); k++) p.att.append(el('div', 'up', 'Uploading…'));
  }
  // Each picture goes through the drawing editor, then is uploaded.
  async function addFiles(qid, files) {
    for (const file of [...files].filter(f => f.type.startsWith('image/'))) {
      if (((S.answers[qid] && S.answers[qid].images) || []).length + (S.pending[qid] || 0) >= MAX_IMAGES) { setState(qid, 'No more than ' + MAX_IMAGES + ' screenshots per answer', true); break; }
      const blob = await openEditor(file);
      if (!blob) continue;
      S.pending[qid] = (S.pending[qid] || 0) + 1; drawAtt(qid);
      try {
        const r = await uploadImage(blob, (file.name || 'screenshot').replace(/\.\w+$/, '') + (blob.type === 'image/jpeg' ? '.jpg' : '.png'));
        setAnswer(qid, {images: [...((S.answers[qid] && S.answers[qid].images) || []), r.id]});
        touch(qid);
      } catch (e) { setState(qid, 'The screenshot did not upload: ' + e.message, true); }
      S.pending[qid]--; drawAtt(qid);
    }
  }
  // Comment field + screenshot attachments shared by questions and the general comment.
  function commentUI(card, qid, label, rows) {
    const att = el('div', 'att'), state = el('p', 'state');
    reg.cards[qid] = {card, att, state};
    const a = S.answers[qid] || {};
    if (S.ro) {
      if (a.note) card.append(el('div', 'rotext', a.note));
      card.append(att);
      drawAtt(qid);
      return;
    }
    const lab = el('label', 'c', label), ta = el('textarea');
    ta.rows = rows; ta.value = a.note || '';
    ta.oninput = () => { setAnswer(qid, {note: ta.value}); touch(qid); };
    ta.addEventListener('paste', e => {
      const cd = e.clipboardData;
      if (!cd || !cd.files.length || cd.getData('text/plain')) return;
      if ([...cd.files].some(f => f.type.startsWith('image/'))) { e.preventDefault(); addFiles(qid, cd.files); }
    });
    lab.append(ta);
    const pick = el('label', 'pick', 'Add a screenshot'), input = el('input');
    input.type = 'file'; input.accept = 'image/*'; input.multiple = true;
    input.onchange = () => { const files = [...input.files]; input.value = ''; addFiles(qid, files); };
    pick.append(input);
    card.addEventListener('dragover', e => { if ([...(e.dataTransfer?.items || [])].some(i => i.kind === 'file')) { e.preventDefault(); card.classList.add('drop'); } });
    card.addEventListener('dragleave', e => { if (!card.contains(e.relatedTarget)) card.classList.remove('drop'); });
    card.addEventListener('drop', e => { card.classList.remove('drop'); if (e.dataTransfer?.files?.length) { e.preventDefault(); addFiles(qid, e.dataTransfer.files); } });
    const details = el('details','commentBox');
    const custom = qid !== '_general' && rows === 1;
    const labelText = qid === '_general' ? 'General comment' :
      custom ? 'Your own answer or comment' : 'Your answer';
    details.append(el('summary', '', labelText), lab, att, pick);
    details.open = !!a.note || !!a.images?.length || (!custom && qid !== '_general');
    if (custom) {
      const own = btn('Use my answer instead', 'quiet', () => {
        if (!ta.value.trim()) { ta.focus(); return; }
        const previous = S.answers[qid] || {};
        S.answers[qid] = {custom:true,revision:previous.revision,note:ta.value,choice:'',images:previous.images||[],choices:[],inputs:{}};
        touch(qid); renderAll();
      });
      details.append(own);
    }
    card.append(details, state);
    drawAtt(qid);
  }

  // ---------- accept all ----------
  // The answer "Accept all" gives a question, or null when it has no "recommended".
  function recommendedAnswer(q) {
    const t = q.type || 'choice';
    if (t === 'multi') {
      const labels = (q.options || []).filter(o => o.recommended).map(o => o.label);
      return labels.length ? {choices: labels, choice: labels.join('; ')} : null;
    }
    if (t === 'number') {
      const p = ((q.number || {}).presets || []).find(x => x.recommended);
      return p ? {value: p.value, choice: numText(q, p.value)} : null;
    }
    if (t === 'triage') {
      const its = q.items || [];
      if (!its.some(it => it.recommended)) return null;
      const cur = (S.answers[q.id] || {}).items || {};
      const items = {};
      for (const it of its) items[it.id] = {verdict: (cur[it.id] && cur[it.id].verdict) || it.recommended || null, note: (cur[it.id] && cur[it.id].note) || ''};
      return {items, choice: triageSummary(q, items)};
    }
    if (t === 'text') return {text: q.draft, choice: 'no edits'};
    if (t === 'layout') return {positions: layoutStart(q), choice: 'as in the mockup'};
    const o = (q.options || []).find(o => o.recommended);
    return o ? {choice: o.label} : null;
  }
  const acceptable = () => (S.data.questions || []).filter(q =>
    !needsReview(q) && !(q.options || []).some(o=>o.recommended && (o.reversible === false || 'input' in o))
    && !answered(S.answers[q.id]) && recommendedAnswer(q));
  function acceptAll() {
    for (const q of acceptable()) {
      setAnswer(q.id, Object.assign(recommendedAnswer(q), {via: 'accept-all'}));
      const p = reg.cards[q.id];
      if (p.sync) p.sync();
      showVia(q.id);
      touch(q.id);
    }
    const first = S.data.questions.findIndex(q=>!complete(q));
    navigate(first < 0 ? 'review' : 'step', Math.max(0, first));
  }
  function showVia(qid) {
    const p = reg.cards[qid];
    if (!p || !p.via) return;
    const a = S.answers[qid] || {};
    p.via.textContent = a.via === 'accept-all' && !S.ro ? 'Suggested answer · you can still change it' : '';
  }

  // ---------- page blocks ----------
  // A text block (paragraphs) that can take selection notes.
  function textBlock(key, paras) {
    const box = el('div', 'tb');
    box.dataset.block = key;
    reg.blocks[key] = box;
    paras.forEach(t => {
      box.append(el('p', 'ctx', t));
    });
    return box;
  }
  const notesBox = key => { const b = el('div', 'notes'); reg.notes[key] = b; return b; };
  const asParas = v => (v == null ? [] : [].concat(v)).map(String);

  function briefCard(brief) {
    const card = el('section', 'card brief');
    card.dataset.block = 'brief';
    reg.blocks.brief = card;
    const head = el('div', 'head-row');
    head.append(el('h2', null, 'Task brief'));
    card.append(head);
    for (const [k, title] of BRIEF) {
      if (brief[k] == null || brief[k] === '' || (Array.isArray(brief[k]) && !brief[k].length)) continue;
      const dt = el('dt', k === 'assumptions' ? 'warn' : null, title), dd = el('dd');
      const val = brief[k];
      if (Array.isArray(val)) {
        const ul = el('ul');
        val.forEach(item => ul.append(el('li', null, String(item))));
        dd.append(ul);
      } else dd.textContent = String(val);
      card.append(dt, dd);
    }
    card.append(notesBox('brief'));
    return card;
  }

  function sectionCard(sec, idx) {
    const key = 'sec:' + (sec.id ?? idx);
    const card = el('section', 'card'), head = el('div', 'head-row');
    if (sec.title) head.append(el('h2', null, sec.title));
    card.append(head);
    const paras = asParas(sec.text);
    if (paras.length) card.append(textBlock(key, paras));
    appendPictures(card, key, sec.images);
    card.append(notesBox(key));
    return card;
  }
  function appendPictures(card, key, images) {
    if (!images || !images.length) return;
    card.append(shotsEl(images, key));
    if (!S.ro) card.append(pinBar(key));
  }

  const isPicked = (q, label) => {
    const a = S.answers[q.id] || {};
    return q.type === 'multi' ? (a.choices || []).includes(label) : a.choice === label;
  };
  // Pick or toggle an option; returns false when a multi question is already at its max.
  function pickOption(q, label) {
    if (q.type === 'multi') {
      const cur = ((S.answers[q.id] || {}).choices || []).slice();
      const i = cur.indexOf(label);
      if (i >= 0) cur.splice(i, 1);
      else {
        if (q.max && cur.length >= q.max) { setState(q.id, 'You can pick at most ' + q.max, true); return false; }
        cur.push(label);
      }
      const order = (q.options || []).map(o => o.label), choices = order.filter(l => cur.includes(l));
      setAnswer(q.id, {choices, choice: choices.join('; '), via: undefined});
    } else setAnswer(q.id, {choice: label, via: undefined});
    return true;
  }
  function impactPanel(q,o) {
    const times = q.options.map(option => option.impact?.agent_time?.trim());
    const compare = q.compare_agent_time === true && times.every(Boolean) && new Set(times).size > 1;
    const box = el('aside','impact'), grid = el('dl');
    const add = (label,value) => grid.append(el('dt','',label),el('dd','',value));
    for (const [k,label] of Object.entries(impactLabels())) {
      if (o.impact[k]) add(label,o.impact[k]);
    }
    if (compare) add('Agent runtime',o.impact.agent_time);
    // Keep distinct details in older pages, without repeating identical rows.
    for (const [k,label] of [['users','For users'],['maintenance','Upkeep']]) {
      if (o.impact[k] && q.options.some(other=>other.impact?.[k] !== o.impact[k])) add(label,o.impact[k]);
    }
    if (!grid.childElementCount) return document.createDocumentFragment();
    box.append(el('b','','What matters'),grid);
    return box;
  }

  // Freeze the current screen in a static, local image. No user-authored HTML is executed.
  function prototypeImage(stage) {
    const canvas = el('canvas'), bounds = stage.getBoundingClientRect();
    const scale = Math.min(2, MAX_SIDE / Math.max(bounds.width,bounds.height));
    canvas.width = Math.ceil(bounds.width * scale);
    canvas.height = Math.ceil(bounds.height * scale);
    const g = canvas.getContext('2d');
    g.scale(scale,scale);
    g.fillStyle = getComputedStyle(stage).backgroundColor;
    g.fillRect(0,0,bounds.width,bounds.height);
    for (const node of stage.querySelectorAll('small,b,span,button')) {
      const rect = node.getBoundingClientRect(), style = getComputedStyle(node);
      const x = rect.left - bounds.left, y = rect.top - bounds.top;
      g.fillStyle = style.backgroundColor;
      g.beginPath();
      g.roundRect(x,y,rect.width,rect.height,parseFloat(style.borderRadius) || 0);
      g.fill();
      g.fillStyle = style.color;
      g.font = style.fontWeight + ' ' + style.fontSize + ' ' + style.fontFamily;
      g.textBaseline = 'middle';
      const range = document.createRange(), text = node.firstChild;
      if (!text || text.nodeType !== Node.TEXT_NODE) continue;
      // Use the browser's line breaks, including long labels on narrow screens.
      let line = '', last;
      const flush = () => {
        if (line) g.fillText(line, last.left - bounds.left, last.top - bounds.top + last.height/2);
        line = '';
      };
      for (let i=0; i<text.length; i++) {
        range.setStart(text,i); range.setEnd(text,i+1);
        const box = range.getBoundingClientRect();
        if (last && last.top !== box.top) flush();
        if (!line) last = box;
        line += text.data[i];
      }
      flush();
    }
    return canvas.toDataURL();
  }
  function previewPanel(q,o) {
    const box = el('details','preview'), stage = el('section','tryStage');
    const summary = el('summary','','Try it');
    summary.setAttribute('aria-label',summary.textContent+' · '+o.label);
    stage.setAttribute('aria-live','polite');
    box.append(summary,stage);
    const feedback = btn('Annotate this screen','linkbtn feedbackLink',null);
    if (!S.ro) box.append(feedback);
    function show(n, focus=false) {
      const screen = o.prototype[n], actions = el('div','tryActions');
      const heading = el('b','',screen.title); heading.tabIndex = -1;
      stage.replaceChildren(el('small','subtle','Preview only'),heading);
      if (screen.body) stage.append(el('span','',screen.body));
      for (const a of screen.actions || []) actions.append(btn(a.label,'tryButton',()=>show(a.to,true)));
      stage.append(actions);
      if (n) stage.append(btn('Start over','quiet',()=>show(0,true)));
      feedback.onclick = () => {
        const context = o.label+' · '+(n+1)+' · '+screen.title;
        openLightbox([{key:'q:'+q.id, name:'prototype-'+(n+1), src:prototypeImage(stage), caption:context, context}],0);
      };
      if (focus) heading.focus({preventScroll:true});
    }
    show(0);
    return box;
  }

  function explanationPanel(versions) {
    const box = el('div','explanations'), bar = el('div','memoryActions'), copy = el('p');
    const labels = {beginner:'Simple',builder:'Practical',expert:'Technical'};
    function select(level) {
      copy.textContent = versions[level];
      for (const b of bar.children) b.setAttribute('aria-pressed',String(b.dataset.level===level));
    }
    for (const level of Object.keys(labels)) {
      if (!versions[level]) continue;
      const b = btn(labels[level],'quiet',()=>select(level)); b.dataset.level = level; bar.append(b);
    }
    select(versions[S.level] ? S.level : bar.firstChild.dataset.level);
    box.append(bar,copy);
    return box;
  }

  function optionEl(q, o) {
    const wrap = el('div', 'optwrap'), b = el('button', 'opt');
    b.type = 'button'; b.disabled = S.ro; b.dataset.label = o.label;
    b.setAttribute('aria-pressed', String(isPicked(q, o.label)));
    if (o.image) { const img = el('img'); img.src = assetUrl(o.image); img.alt = o.label; img.loading = 'lazy'; b.append(img); }
    const text = el('span'), line = el('span', 'line');
    text.append(el('b', null, o.label));
    if (o.recommended) text.append(el('span', 'rec', 'recommended'));
    if (o.desc) text.append(el('small', null, o.desc));
    if (o.why) text.append(el('small', 'why', o.why));
    if (o.tradeoff) text.append(el('small', 'tradeoff', o.tradeoff));
    if (o.reversible === false) text.append(el('small', 'warnline', 'Hard to undo'));
    line.append(el('span', 'dot'), text);
    b.append(line);
    b.onclick = () => {
      if (!pickOption(q, o.label)) return;
      reg.cards[q.id].sync();
      showVia(q.id);
      touch(q.id);
    };
    wrap.append(b);
    if (o.impact) wrap.append(impactPanel(q,o));
    if (o.prototype) wrap.append(previewPanel(q,o));
    if (typeof o.input === 'string') {
      const inp = el('input', 'optin');
      inp.type = 'text'; inp.placeholder = o.input || 'Your own option'; inp.disabled = S.ro; inp.maxLength = 2000;
      inp.value = ((S.answers[q.id] || {}).inputs || {})[o.label] || '';
      inp.setAttribute('aria-label', o.label + ': ' + (o.input || 'your own option'));
      inp.oninput = () => {
        const inputs = Object.assign({}, (S.answers[q.id] || {}).inputs);
        if (inp.value) inputs[o.label] = inp.value; else delete inputs[o.label];
        setAnswer(q.id, {inputs, via: undefined});
        if (inp.value && !isPicked(q, o.label)) pickOption(q, o.label);
        reg.cards[q.id].sync();
        showVia(q.id);
        touch(q.id);
      };
      wrap.append(inp);
    }
    if (o.audio || o.video) wrap.append(mediaEl(o.video ? 'video' : 'audio', o.video || o.audio, o.label));
    if (q.rate) wrap.append(rateEl(q, o.label));
    if (o.image) {
      const z = btn('Enlarge', 'quiet optzoom', () => openLightbox([picture('q:'+q.id, o.image, o.label, o.label)], 0));
      z.setAttribute('aria-label', 'Enlarge ' + o.label);
      if (!S.ro) {
        z.textContent = 'Enlarge & annotate';
        z.setAttribute('aria-label', z.textContent+' · '+o.label);
        z.classList.add('feedbackLink');
      }
      wrap.append(z);
    }
    return wrap;
  }

  function questionCard(q, i) {
    const key = 'q:' + q.id;
    const card = el('section', 'card'), head = el('div', 'head-row'), h = el('h2');
    card.id = 'q-' + q.id;
    h.append(el('span', 'num', (i + 1) + '.'), document.createTextNode(' ' + q.title));
    head.append(h);
    card.append(head);
    if (needsReview(q)) {
      const label = {cost:'Cost', destructive:'Deletion', access:'Access', privacy:'Privacy'};
      card.append(el('p','caution',(label[q.risk] || 'Important')+' · choose personally'));
    }
    if (!S.ro && S.meta.recheck?.includes(q.id) && !answered(S.answers[q.id])) card.append(el('p','caution','Updated. Please choose again.'));
    if (q.context) card.append(textBlock(key, [q.context]));
    else { const marker = el('div'); marker.dataset.block = key; marker.hidden = true; reg.blocks[key] = marker; card.append(marker); }
    if (q.explanations) card.append(explanationPanel(q.explanations));
    appendPictures(card, key, q.images);
    card.append(notesBox(key));
    if (q.media && q.media.length) {
      const box = el('div', 'medias');
      for (const m of q.media) {
        const f = el('figure', 'media');
        f.append(mediaEl(/^video\//.test(mediaType(m.src)) ? 'video' : 'audio', m.src, m.caption || ''));
        if (m.caption) f.append(el('figcaption', null, m.caption));
        box.append(f);
      }
      card.append(box);
    }
    let sync = () => {};
    const t = q.type || 'choice';
    if (t === 'number') sync = numberUI(card, q);
    else if (t === 'text') sync = textUI(card, q);
    else if (t === 'layout') sync = layoutUI(card, q);
    else if (t === 'triage') sync = triageUI(card, q);
    else if (q.options && q.options.length) {
      const opts = el('div', 'opts' + (t === 'multi' ? ' multi' : ''));
      opts.setAttribute('role', 'group'); opts.setAttribute('aria-label', q.title);
      for (const o of q.options) opts.append(optionEl(q, o));
      card.append(opts);
      let count = null;
      if (t === 'multi') {
        count = el('p', 'count');
        card.append(count);
      }
      if (q.again) card.append(againEl(q));
      sync = () => {
        opts.querySelectorAll('.opt').forEach(x => x.setAttribute('aria-pressed', String(isPicked(q, x.dataset.label))));
        const r = (S.answers[q.id] || {}).ratings || {};
        opts.querySelectorAll('.rate button').forEach(b => b.setAttribute('aria-pressed', String(r[b.dataset.label] === b.dataset.v)));
        if (count) {
          const n = ((S.answers[q.id] || {}).choices || []).length;
          const lim = q.min && q.max ? (q.min === q.max ? ', pick ' + q.max : ', pick ' + q.min + ' to ' + q.max)
            : q.max ? ', up to ' + q.max : q.min ? ', at least ' + q.min : '';
          count.textContent = ('You can pick several. Picked ' + n + ' of ' + q.options.length + lim);
        }
      };
      sync();
    }
    const via = el('p', 'via');
    reg.cards[q.id] = {via};
    card.append(via);
    if (!S.ro && !S.meta.demo) {
      const explain = btn('Explain more simply', 'quiet explain', async () => {
        explain.disabled = true;
        try {
          await sendChat({
            target:{kind:'text',block:key,quote:(q.context || q.title).slice(0,200)},
            text:'Explain this in plain language. Give a concrete example and compare the tradeoffs.',
            label:'unclear'
          });
          openChat();
        } catch (e) { toast(e.message); }
        finally { explain.disabled = false; }
      });
      card.append(explain);
    }
    const hasAnswerUI = t !== 'choice' && t !== 'multi' || (q.options && q.options.length);
    commentUI(card, q.id, hasAnswerUI ? 'Comment (if needed)' : 'Answer', hasAnswerUI ? 1 : 2);
    Object.assign(reg.cards[q.id], {via, sync});
    showVia(q.id);
    return card;
  }

  // ---------- number ----------
  const fmtNum = v => String(Math.round(v * 1000) / 1000);
  // unit: one word, or [singular, plural] forms ("line", "lines").
  const unitFor = (q, v) => {
    const u = (q.number || {}).unit;
    if (!Array.isArray(u)) return u || '';
    return Number.isInteger(v) ? plural(Math.abs(v), u[0], u[1]) : u[1];
  };
  const numText = (q, v) => fmtNum(v) + (unitFor(q, v) ? ' ' + unitFor(q, v) : '');
  function numberUI(card, q) {
    const spec = q.number || {}, step = spec.step || 1;
    const box = el('div', 'numq'), row = el('div', 'num-row');
    const range = el('input', 'range'), field = el('input', 'numfield'), unit = el('span', 'unit', '');
    range.type = 'range'; field.type = 'number'; field.inputMode = 'decimal';
    for (const x of [range, field]) { x.min = spec.min; x.max = spec.max; x.step = step; x.disabled = S.ro; }
    range.setAttribute('aria-label', q.title); field.setAttribute('aria-label', q.title);
    const fieldWrap = el('label', 'numbox');
    fieldWrap.append(field, unit);
    row.append(range, fieldWrap);
    box.append(row);
    const presets = el('div', 'presets');
    for (const p of spec.presets || []) {
      const b = btn(p.label || numText(q, p.value), 'pre', () => set(p.value));
      b.dataset.value = p.value; b.disabled = S.ro;
      if (p.recommended) b.append(el('span', 'rec', 'recommended'));
      presets.append(b);
    }
    presets.append(el('span', 'hint', 'from ' + fmtNum(spec.min) + ' to ' + numText(q, spec.max)));
    box.append(presets);
    const previews = (spec.previews || []).slice().sort((a, b) => a.value - b.value);
    let pv = null;
    if (previews.length) {
      pv = el('figure', 'numprev');
      const img = el('img'), cap = el('figcaption');
      img.alt = ''; pv.append(el('div', 'lbl', 'How it will look'), img, cap);
      img.onclick = () => openLightbox([picture('q:'+q.id,img.dataset.name,cap.textContent,cap.textContent)], 0);
      box.append(pv);
    }
    card.append(box);
    function set(v) {
      if (!isFinite(v)) return;
      v = Math.min(spec.max, Math.max(spec.min, v));
      setAnswer(q.id, {value: v, choice: numText(q, v), via: undefined});
      sync(); showVia(q.id); touch(q.id);
    }
    range.oninput = () => set(Number(range.value));
    field.onchange = () => { if (field.value !== '') set(Number(field.value)); };
    function sync() {
      const v = (S.answers[q.id] || {}).value;
      const has = typeof v === 'number';
      range.value = has ? v : (((spec.presets || []).find(p => p.recommended) || {}).value ?? spec.min);
      range.classList.toggle('unset', !has);
      unit.textContent = unitFor(q, has ? v : 5);
      if (document.activeElement !== field) field.value = has ? v : '';
      presets.querySelectorAll('.pre').forEach(b => b.setAttribute('aria-pressed', String(has && Number(b.dataset.value) === v)));
      if (pv) {
        const at = has ? v : Number(range.value);
        const best = previews.reduce((a, b) => Math.abs(b.value - at) < Math.abs(a.value - at) ? b : a);
        const img = pv.querySelector('img');
        img.dataset.name = best.image; img.src = assetUrl(best.image); img.alt = 'Preview: ' + numText(q, best.value);
        pv.querySelector('figcaption').textContent = (best.label || numText(q, best.value)) + (best.value !== at ? ' (nearest preview)' : '');
      }
    }
    sync();
    return sync;
  }

  // ---------- audio and video ----------
  const MEDIA_EXT = {mp3: 'audio/mpeg', ogg: 'audio/ogg', m4a: 'audio/mp4', wav: 'audio/wav', mp4: 'video/mp4', webm: 'video/webm'};
  const mediaType = src => MEDIA_EXT[String(src).split('.').pop().toLowerCase()] || '';
  // Native controls: they work everywhere, with seeking. Starting one player pauses the others.
  function mediaEl(kind, src, label) {
    const m = el(kind, 'player ' + kind);
    m.controls = true; m.preload = 'metadata'; m.src = assetUrl(src);
    if (kind === 'video') m.playsInline = true;
    m.setAttribute('aria-label', (kind === 'video' ? 'Video: ' : 'Audio: ') + label);
    m.addEventListener('play', () => document.querySelectorAll('audio.player,video.player').forEach(x => { if (x !== m) x.pause(); }));
    return m;
  }

  // ---------- rating and "show more" ----------
  function rateEl(q, label) {
    const box = el('div', 'rate');
    for (const [v, sym, name] of [['up', '👍', 'keep'], ['down', '👎', 'drop']]) {
      const b = btn(sym, 'r-' + v, () => {
        const ratings = Object.assign({}, (S.answers[q.id] || {}).ratings);
        if (ratings[label] === v) delete ratings[label]; else ratings[label] = v;
        setAnswer(q.id, {ratings});
        reg.cards[q.id].sync(); touch(q.id);
      });
      b.dataset.label = label; b.dataset.v = v; b.disabled = S.ro;
      b.setAttribute('aria-label', name + ': ' + label);
      b.setAttribute('aria-pressed', String(((S.answers[q.id] || {}).ratings || {})[label] === v));
      box.append(b);
    }
    return box;
  }
  function againEl(q) {
    const box = el('div', 'again'), ta = el('textarea'), msg = el('p', 'note');
    ta.rows = 2; ta.maxLength = 5000; ta.disabled = S.ro;
    ta.placeholder = 'What to change in the new round (if needed)';
    ta.setAttribute('aria-label', 'What to change in the new round');
    const b = btn('↻ None of these fit: show more', 'btn small again-btn', async () => {
      b.disabled = true; msg.textContent = 'Sending…'; msg.className = 'note';
      try {
        if (!(await flushAll())) throw new Error('not all answers were saved');
        const r = await api('POST', '/done', {version:S.meta.version, again: q.id, text: ta.value});
        S.done = r.done || S.done;
        msg.textContent = 'Sent. Waiting for new options.';
        msg.className = 'note okline';
      } catch (e) {
        msg.textContent = 'Not sent: ' + e.message; msg.className = 'errline';
      }
      b.disabled = S.ro;
    });
    b.disabled = S.ro;
    box.append(el('p', 'hint', 'Ratings guide the next round. Other decisions stay open.'), ta, b, msg);
    return box;
  }

  // ---------- text editing ----------
  // Word diff (LCS over words and spaces); long texts fall back to whole lines.
  function diffParts(a, b) {
    let x = a.split(/(\s+)/).filter(Boolean), y = b.split(/(\s+)/).filter(Boolean);
    if (x.length * y.length > 4e6) { x = a.split(/(\n)/); y = b.split(/(\n)/); }
    if (x.length * y.length > 4e6) return [['-',a],['+',b]];
    const n = x.length, m = y.length, L = Array.from({length: n + 1}, () => new Int32Array(m + 1));
    for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) L[i][j] = x[i] === y[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
    const out = [], push = (k, t) => { const last = out[out.length - 1]; if (last && last[0] === k) last[1] += t; else out.push([k, t]); };
    let i = 0, j = 0;
    while (i < n && j < m) {
      if (x[i] === y[j]) { push('=', x[i]); i++; j++; }
      else if (L[i + 1][j] >= L[i][j + 1]) push('-', x[i++]);
      else push('+', y[j++]);
    }
    while (i < n) push('-', x[i++]);
    while (j < m) push('+', y[j++]);
    return out;
  }
  function textUI(card, q) {
    const tabs = el('div', 'tabs'), ta = el('textarea', 'draft'), view = el('div', 'diffview'), foot = el('div', 'tfoot');
    const tEdit = btn('Edit', 'tab'), tDiff = btn('What changed', 'tab');
    tabs.setAttribute('role', 'tablist'); tabs.append(tEdit, tDiff);
    ta.rows = Math.min(14, Math.max(4, Math.ceil(q.draft.length / 60))); ta.disabled = S.ro; ta.maxLength = 40000;
    ta.setAttribute('aria-label', q.title);
    const info = el('span', 'hint'), reset = btn('Restore the draft', 'linkbtn', () => { ta.value = q.draft; save(); });
    const keep = btn('Keep as is', 'btn small plain', () => { ta.value = q.draft; save(); });
    reset.disabled = keep.disabled = S.ro;
    foot.append(info, keep, reset);
    card.append(tabs, ta, view, foot);
    let mode = 'edit';
    const show = m => { mode = m; sync(); };
    tEdit.onclick = () => show('edit'); tDiff.onclick = () => show('diff');
    function save() {
      setAnswer(q.id, {text: ta.value, choice: ta.value === q.draft ? 'no edits' : 'edited', via: undefined});
      sync(); showVia(q.id); touch(q.id);
    }
    ta.oninput = save;
    function sync() {
      const a = S.answers[q.id] || {};
      const cur = typeof a.text === 'string' ? a.text : q.draft;
      if (document.activeElement !== ta) ta.value = cur;
      info.textContent = typeof a.text !== 'string' ? 'Original draft' : cur !== q.draft ? 'Edited · see changes' : 'No edits';
      ta.hidden = mode !== 'edit'; view.hidden = mode !== 'diff';
      tEdit.setAttribute('aria-pressed', String(mode === 'edit')); tDiff.setAttribute('aria-pressed', String(mode === 'diff'));
      if (mode === 'diff') view.replaceChildren(...diffParts(q.draft, cur).map(([k, t]) => k === '=' ? document.createTextNode(t) : el(k === '+' ? 'ins' : 'del', null, t)));
      keep.hidden = typeof a.text === 'string';
    }
    sync();
    return sync;
  }

  // ---------- layout: drag elements over a picture ----------
  const layoutStart = q => Object.fromEntries((((q.layout || {}).items) || []).map(it => [it.id, {x: it.x, y: it.y}]));
  const pct = v => Math.round(v * 1000) / 10 + '%';
  function layoutUI(card, q) {
    const lay = q.layout, stage = el('div', 'stage'), img = el('img'), chips = {}, ghosts = {};
    img.src = assetUrl(lay.image); img.alt = ''; img.draggable = false;
    stage.append(img);
    const start = layoutStart(q);
    for (const it of lay.items) {
      const g = el('span', 'ghost', it.label);
      g.style.left = pct(it.x); g.style.top = pct(it.y);
      const c = el('button', 'chip-d', it.label);
      c.type = 'button'; c.disabled = S.ro;
      c.setAttribute('aria-label', it.label + ': drag it or move it with the arrow keys');
      stage.append(g, c);
      chips[it.id] = c; ghosts[it.id] = g;
      let drag = null;
      c.addEventListener('pointerdown', e => {
        if (S.ro) return;
        e.preventDefault(); c.setPointerCapture(e.pointerId); c.classList.add('drag');
        const r = stage.getBoundingClientRect(), p = pos()[it.id];
        drag = {dx: e.clientX - (r.left + p.x * r.width), dy: e.clientY - (r.top + p.y * r.height)};
      });
      c.addEventListener('pointermove', e => {
        if (!drag) return;
        const r = stage.getBoundingClientRect();
        move(it.id, (e.clientX - drag.dx - r.left) / r.width, (e.clientY - drag.dy - r.top) / r.height, false);
      });
      const end = () => { if (!drag) return; drag = null; c.classList.remove('drag'); commit(); };
      c.addEventListener('pointerup', end); c.addEventListener('pointercancel', end);
      c.addEventListener('keydown', e => {
        const d = {ArrowLeft: [-.01, 0], ArrowRight: [.01, 0], ArrowUp: [0, -.01], ArrowDown: [0, .01]}[e.key];
        if (!d || S.ro) return;
        e.preventDefault();
        const p = pos()[it.id];
        move(it.id, p.x + d[0] * (e.shiftKey ? 5 : 1), p.y + d[1] * (e.shiftKey ? 5 : 1), true);
      });
    }
    const foot = el('div', 'tfoot'), info = el('span', 'hint');
    const reset = btn('Reset', 'linkbtn', () => { setAnswer(q.id, {positions: start, choice: 'as in the mockup', via: undefined}); sync(); showVia(q.id); touch(q.id); });
    reset.disabled = S.ro;
    foot.append(info, reset);
    card.append(stage, foot);
    if (!S.ro) card.append(btn('Annotate background', 'linkbtn feedbackLink', () =>
      openLightbox([picture('q:'+q.id,lay.image,q.title,q.title)],0)));
    const pos = () => Object.assign({}, start, (S.answers[q.id] || {}).positions);
    let live = null;
    function move(id, x, y, save) {
      live = Object.assign(pos(), live || {});
      live[id] = {x: Math.round(clamp01(x) * 1000) / 1000, y: Math.round(clamp01(y) * 1000) / 1000};
      place(live);
      if (save) commit();
    }
    function commit() {
      if (!live) return;
      const moved = lay.items.filter(it => live[it.id].x !== it.x || live[it.id].y !== it.y).length;
      setAnswer(q.id, {positions: live, choice: moved ? 'moved: ' + moved + ' of ' + lay.items.length : 'as in the mockup', via: undefined});
      live = null; sync(); showVia(q.id); touch(q.id);
    }
    function place(p) {
      for (const it of lay.items) {
        const c = chips[it.id], moved = p[it.id].x !== it.x || p[it.id].y !== it.y;
        c.style.left = pct(p[it.id].x); c.style.top = pct(p[it.id].y);
        c.classList.toggle('moved', moved); ghosts[it.id].hidden = !moved;
      }
    }
    function sync() {
      place(pos());
      const a = S.answers[q.id] || {};
      const moved = a.positions ? lay.items.filter(it => a.positions[it.id] && (a.positions[it.id].x !== it.x || a.positions[it.id].y !== it.y)).length : 0;
      info.textContent = moved ? 'Moved: ' + moved + ' of ' + lay.items.length + '. The dashed outline shows where it was.' : 'Drag items or move them with arrow keys.';
    }
    sync();
    return sync;
  }

  // ---------- triage ----------
  const VERDICT = {get take(){return 'Take';}, get later(){return 'Later';}, get no(){return 'No';}};
  function triageSummary(q, items) {
    const its = q.items || [];
    if (!its.length || its.some(it => !(items[it.id] && items[it.id].verdict))) return '';
    const n = k => its.filter(it => items[it.id].verdict === k).length;
    return 'take ' + n('take') + ' · later ' + n('later') + ' · no ' + n('no');
  }
  function triageUI(card, q) {
    const list = el('div', 'tri'), sum = el('p', 'sum');
    const rows = {};
    const cur = () => Object.assign({}, (S.answers[q.id] || {}).items);
    function setItem(id, patch) {
      const items = cur();
      items[id] = Object.assign({verdict: null, note: ''}, items[id], patch);
      setAnswer(q.id, {items, choice: triageSummary(q, items), via: undefined});
      sync(); showVia(q.id); touch(q.id);
    }
    for (const it of q.items || []) {
      const row = el('div', 'row'), t = el('div', 't');
      t.append(el('b', null, it.label));
      if (it.desc) t.append(el('small', null, it.desc));
      const seg = el('div', 'seg');
      seg.setAttribute('role', 'group'); seg.setAttribute('aria-label', it.label);
      for (const k of Object.keys(VERDICT)) {
        const b = btn(VERDICT[k], 'v-' + k, () => setItem(it.id, {verdict: (cur()[it.id] || {}).verdict === k ? null : k}));
        b.dataset.v = k; b.disabled = S.ro;
        if (it.recommended === k) { b.classList.add('r'); b.append(el('span', 'rmark', 'recommended')); }
        seg.append(b);
      }
      const note = el('input', 'rownote');
      note.type = 'text'; note.placeholder = 'Note (if needed)'; note.disabled = S.ro; note.maxLength = 2000;
      note.setAttribute('aria-label', 'Note: ' + it.label);
      note.oninput = () => setItem(it.id, {note: note.value});
      row.append(t, seg, note);
      list.append(row);
      rows[it.id] = {seg, note};
    }
    card.append(list, sum);
    function sync() {
      const items = (S.answers[q.id] || {}).items || {};
      const n = {take: 0, later: 0, no: 0};
      for (const it of q.items || []) {
        const v = (items[it.id] || {}).verdict;
        if (v) n[v]++;
        rows[it.id].seg.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.v === v)));
        const nv = (items[it.id] || {}).note || '';
        if (document.activeElement !== rows[it.id].note) rows[it.id].note.value = nv;
        rows[it.id].note.hidden = S.ro && !nv;
      }
      const left = (q.items || []).length - n.take - n.later - n.no;
      sum.replaceChildren('Take ', el('b', 'y', String(n.take)), ' · later ', el('b', 'l', String(n.later)), ' · no ', el('b', 'n', String(n.no)),
        left ? ' · undecided ' + left : '');
    }
    sync();
    return sync;
  }

  function changeBanner() {
    const d = S.data, p = S.prev, parts = [];
    const prevIds = new Set((p.questions || []).map(q => q.id));
    const nq = (d.questions || []).filter(q => !prevIds.has(q.id)).length;
    if (nq) parts.push(nq + ' ' + plural(nq, 'new question', 'new questions'));
    const secKey = (s, i) => String(s.id ?? i), ps = new Map((p.sections || []).map((s, i) => [secKey(s, i), s]));
    const ns = (d.sections || []).filter((s, i) => !ps.has(secKey(s, i))).length;
    if (ns) parts.push(ns + ' ' + plural(ns, 'new section', 'new sections'));
    const ch = [];
    if (d.brief && !same(d.brief, p.brief)) ch.push('task brief');
    if ((d.intro || '') !== (p.intro || '')) ch.push('intro');
    const pq = new Map((p.questions || []).map(q => [q.id, q]));
    const cq = (d.questions || []).filter(q => pq.has(q.id) && !same(pq.get(q.id), q)).length;
    if (cq) ch.push(cq + ' ' + plural(cq, 'question', 'questions'));
    const cs = (d.sections || []).filter((s, i) => { const o = ps.get(secKey(s, i)); return o && (!same(s.text, o.text) || s.title !== o.title); }).length;
    if (cs) ch.push(cs + ' ' + plural(cs, 'section', 'sections'));
    if (ch.length) parts.push('changed: ' + ch.join(', '));
    const box = el('div', 'banner');
    box.append(el('b', null, 'Page updated ' + fmtWhen(S.meta.updated)));
    const row = el('div', 'row');
    if (parts.length) row.append(el('span', 'note', parts.join(', ')));
    if (S.meta.seen_version) {
      const a = el('a', null, 'Previous version');
      a.href = location.pathname + '?v=' + encodeURIComponent(S.meta.seen_version);
      row.append(a);
    }
    if (row.childNodes.length) box.append(row);
    return box;
  }
  function roBanner() {
    const box = el('div', 'banner ro'), row = el('div', 'row');
    if (VERSION) {
      box.append(el('b', null, 'Previous version ' + VERSION + ' · read-only'));
      const a = el('a', null, 'to the current version'); a.href = location.pathname; row.append(a);
    } else if (S.meta.status === 'archived') {
      box.append(el('b', null, 'The page is archived: read-only'));
      const a = el('a', null, 'to all pages'); a.href = '/'; row.append(a);
    } else box.append(el('b', null, 'The page is read-only'));
    row.append(chatButton());
    box.append(row);
    return box;
  }

  // Delivery status and review.
  // "Open thread" after "Done": the page knows its thread (meta.session.url, claude.ai links only).
  function claudeUrl(u) {
    if (typeof u !== 'string') return null;
    try { const x = new URL(u); return x.protocol === 'https:' && x.hostname === 'claude.ai' ? x.href : null; } catch (e) { return null; }
  }
  function threadLink(msg) {
    const u = claudeUrl(S.meta && S.meta.session && S.meta.session.url);
    if (!u) return;
    const a = el('a', 'thread-link', 'Open thread');
    a.href = u; a.target = '_blank'; a.rel = 'noopener noreferrer';
    msg.append(' ', a);
  }
  const busy = () => submitting || Object.values(S.dirty).some(Boolean) || Object.values(S.inflight).some(Boolean) || Object.values(S.pending).some(Boolean);
  const lastSubmission = () => [...S.done].reverse().find(e => !e.again && e.version === S.meta.version);
  function header() {
    const h = el('header','editorHead'), top = el('div','topline');
    const back = el('a','quiet','← Inbox'); back.href = '/';
    if (window.nodSample) {
      back.textContent = 'Restart demo';
      back.href = location.href;
    }
    top.append(Nod.brand(),el('span','project', S.meta.project || ''),back);
    const line = el('div','spread');
    const status = el('span','pill',S.meta.demo ? 'Demo' : S.listening ? 'Agent online' : 'Draft');
    line.append(el('h1','pageTitle', S.data.title), status);
    reg.status = status;
    h.append(top,line);
    if (Array.isArray(S.data.skipped) && S.data.skipped.length) {
      const skipped = el('details','memory');
      skipped.append(el('summary','','Skipped questions'+' · '+S.data.skipped.length));
      for (const q of S.data.skipped) {
        const match = S.meta.screened?.find(r=>r.id===q.id);
        skipped.append(el('p','note',match?.preference || q.title + ' · duplicate'));
      }
      skipped.append(el('small','subtle','Ask your agent to include these for a fresh review.'));
      h.append(skipped);
    }
    if (S.data.intro) h.append(textBlock('intro',[S.data.intro]),notesBox('intro'));
    const pr = el('div','progress'), bar = el('div','bar');
    reg.count = el('span'); reg.bar = el('i'); bar.append(reg.bar);
    reg.switch = btn('', 'quiet', () => navigate(mode === 'step' ? 'all' : 'step', step));
    pr.append(reg.count,bar,reg.switch); h.append(pr); reg.progress = pr;
    return h;
  }
  function navigate(next, index = step) {
    step = Math.max(0, Math.min(index, S.data.questions.length-1));
    mode = next;
    displayMode();
    window.scrollTo(0,0);
    const title = document.querySelector('main > section:not([hidden]) h2, .result:not([hidden]) h2');
    if (title) {title.tabIndex = -1; title.focus({preventScroll:true});}
  }
  function installNavigation(app, list, gen) {
    reg.list = list; reg.general = gen;
    reg.panel = el('section','result');
    reg.bottom = el('footer','dock');
    reg.prev = btn('← ','quiet',()=>navigate('step',step-1));
    reg.prev.append(el('span','','Back'));
    reg.prev.setAttribute('aria-label', 'Back');
    reg.next = btn('','btn solid',()=>{
      if (mode === 'step' && step < S.data.questions.length-1) navigate('step',step+1);
      else navigate('review');
    });
    reg.bottom.append(reg.prev,reg.accept,chatButton(),reg.next);
    app.append(reg.panel,reg.bottom);
    displayMode();
  }
  function displayMode() {
    const review = mode === 'review', sent = mode === 'sent';
    const panel = reg.panel;
    reg.list.hidden = review || sent;
    reg.list.classList.toggle('focused',mode === 'step');
    reg.general.hidden = !review && mode !== 'all';
    reg.switch.textContent = mode === 'step' ? 'All questions' : 'One at a time';
    reg.progress.hidden = review || sent;
    reg.status.hidden = sent && !S.meta.demo;
    reg.bottom.hidden = review || sent;
    reg.prev.hidden = mode !== 'step' || !step;
    panel.hidden = !review && !sent;
    [...reg.list.children].forEach((card,i)=>{card.hidden = mode === 'step' && i !== step;});
    for (const block of $('app').querySelectorAll(':scope > .card:not(.general)')) block.hidden = sent || review;
    panel.replaceChildren();
    if (review) {
      panel.append(el('h2','','Review your decisions'));
      const qs = S.data.questions;
      qs.forEach((q,i)=>{
        const a = S.answers[q.id];
        const row = btn('','reviewRow',()=>navigate('step',i));
        const first = el('div');
        first.append(el('span','subtle',q.title),el('b',complete(q)?'':'warnline',complete(q)?summary(a):'Choose an answer'));
        if (a?.via === 'accept-all') first.append(el('small','tag','Suggested'));
        row.append(first,el('span','editLink','Edit'));
        panel.append(row);
      });
      const first = qs.findIndex(q=>!complete(q));
      const send = btn(first >= 0 ? 'Finish answering →' : S.meta.demo ? 'Finish demo →' : 'Send to agent →',
          'btn solid',()=>first >= 0 ? navigate('step',first) : submit(send));
      const foot = el('div','spread');
      foot.append(btn('All questions','quiet',()=>navigate('all')),chatButton(),send);
      if (S.meta.demo) panel.append(el('p','note','Practice only. No answers go to a live agent.'));
      if (!S.meta.demo && S.meta.project && qs.some(q=>{
        const a = S.answers[q.id];
        return q.risk==='routine' && !needsReview(q) && (!q.type || q.type==='choice') && a?.choice && !a.via &&
          !a.note && !a.images?.length && q.options?.some(o=>o.label===a.choice && o.reversible===true);
      })) {
        const label = el('label','rememberConsent'), check = el('input');
        check.type = 'checkbox'; check.id = 'suggestMemory'; check.checked = !!S.suggestMemory;
        check.onchange = () => {S.suggestMemory = check.checked;};
        label.append(check, el('span','','Suggest reversible choices for project memory. Review in Settings before sharing them as preferences.'));
        panel.append(label);
      }
      panel.append(foot);
    }
    if (sent) {
      const received = S.meta.done_read >= (lastSubmission()?.ordinal || S.done.length);
      const isDemo = S.meta.demo;
      const title = isDemo ? 'Demo complete' : received ? 'Agent received your answers' : 'Answers sent';
      const info = isDemo ? 'Connect your own agent from the inbox to get real decisions.' :
        received ? 'Your agent opened the submitted answers.' :
        (Date.now() - Date.parse(lastSubmission()?.at) > 30000 && !S.listening) ?
        'No receipt yet. Reopen the agent and tell it to read the submitted Nod answers. No need to resend.' :
        'Waiting for your agent to pick them up. You can close this page.';
      const msg = el('p','note',info); threadLink(msg);
      const inbox = el('a','btn solid','Back to inbox'); inbox.href='/';
      if (window.nodSample) {
        inbox.href = location.protocol === 'file:' ? location.href : '/login';
        inbox.textContent = location.protocol === 'file:' ? 'Restart demo' : 'Sign in';
        msg.textContent = 'Nothing was sent. Connect an agent to start your first project.';
      }
      panel.append(el('div','stamp',isDemo || received ? '✓' : '↗'),el('h2','',title),msg,inbox,
        btn('Review or change','quiet',()=>navigate('review')),chatButton());
      if (!isDemo) {
        const memory = el('a','quiet','Review project memory');
        memory.href = '/#memory'; panel.append(memory);
      }
    }
    updateProgress();
    layoutColumn();
    renderChat();
  }
  function summary(a) {
    return [a?.text ?? a?.choice, ...Object.values(a?.inputs || {}), a?.note, a?.images?.length ? 'Screenshots: '+a.images.length : ''].filter(Boolean).join(' · ') || '—';
  }
  async function submit(button) {
    if (submitting) return;
    button.disabled = true; submitting = true; changeNumber++;
    try {
      if (!(await flushAll())) throw new Error('Wait for pending edits to save.');
      const revisions = Object.fromEntries(Object.entries(S.answers).filter(([,v])=>v.revision).map(([k,v])=>[k,v.revision]));
      const r = await api('POST','/done',{version:S.meta.version,revisions,suggest_memory:!!$('suggestMemory')?.checked});
      S.done = r.done;
      S.suggestMemory = false;
      S.meta.sequence = lastSubmission()?.sequence;
      navigate('sent');
    } catch (e) {
      toast(e.status === 409 ? 'Answers changed. Review the latest version.' : e.message);
    } finally { submitting = false; button.disabled = false; }
  }
  async function resolveConflict(qid) {
    const box = el('section','banner conflict');
    box.setAttribute('role','alert');
    box.append(el('b','','Another edit needs review'),
      el('p','','Your draft: '+summary(S.answers[qid])));
    let newerPage = false;
    const fresh = btn('Open latest version','btn plain',()=>{
      if (!newerPage) {
        if (!confirm('Discard this local edit and load the saved answer?')) return;
        Nod.draft(S.meta,qid,null);
      }
      signingIn = true;
      location.reload();
    });
    box.append(fresh);
    $('app').prepend(box);
    window.scrollTo(0,0);
    try {
      const st = await api('GET','/state');
      newerPage = st.meta.version !== S.meta.version || st.readonly;
      if (newerPage) return;
      const remote = st.answers[qid] || {};
      box.insertBefore(el('p','','Other device: '+summary(remote)),fresh);
      box.append(btn('Keep my draft instead','btn solid',()=>{
        S.answers[qid].revision = remote.revision || 0;
        conflicts.delete(qid); box.remove(); touch(qid);
      }));
    } catch { /* The local draft is still available. */ }
  }
  async function refreshRemote() {
    if (window.nodSample || polling || document.hidden || !S.meta.id || busy() || VERSION || S.ro || S.pop || S.sheet || !ed.box.hidden || !lb.box.hidden) return;
    const generation = changeNumber;
    polling = true;
    try {
      const next = await api('GET','/state');
      if (busy() || generation !== changeNumber || S.pop || S.sheet || editing()) return;
      if (next.meta.version !== S.meta.version || next.readonly) { await reopen(); return; }
      const updated = !same(revisionMap(next.answers), revisionMap(S.answers));
      const newSubmission = next.done.length !== S.done.length && next.done.at(-1)?.version === next.meta.version && !next.done.at(-1)?.again;
      const newNotes = !same(next.notes,S.notes);
      if ((next.meta.rev || 0) > S.rev) S.chat = next.chat || [];
      const wasReceived = S.meta.done_read;
      S.meta = next.meta; S.listening = !!next.meta.listening; S.done = next.done;
      if (updated || newNotes || newSubmission) {
        S.answers = next.answers; S.notes = next.notes; S.rev = next.meta.rev || 0;
        if (newSubmission && lastSubmission()?.sequence === S.meta.sequence) mode='sent';
        else if (updated && (mode==='review' || mode==='sent')) mode = lastSubmission()?.sequence === S.meta.sequence ? 'sent' : 'all';
        renderAll();
        if (updated) toast('Updated from another device');
      } else if (mode === 'sent' && (wasReceived !== next.meta.done_read || !S.listening) && !S.meta.demo) {
        if (wasReceived !== next.meta.done_read || !document.activeElement?.closest('button,a')) displayMode();
      } else if (!S.meta.demo) reg.status.textContent = S.listening ? 'Agent online' : 'Draft';
    } catch { /* Keep edits in place when the connection drops. */ }
    finally { polling = false; }
  }
  // Typing in the page itself. The chat stands outside the page, so writing there does not hold updates back.
  const editing = () => { const a = document.activeElement; return !!(a && a.matches('textarea,input,select,[contenteditable]') && !a.closest('#chat')); };
  // A new version of the page: load it in place, so the chat, its draft and the current question stay.
  async function reopen() {
    const q = S.data.questions[step], was = mode, y = scrollY;
    olderDrafts.length = 0;
    await load();
    const i = q ? S.data.questions.findIndex(x => x.id === q.id) : -1;
    if (S.ro || mode === 'sent') return;
    if (i >= 0) step = i;
    mode = was === 'all' ? 'all' : 'step';
    displayMode();
    scrollTo(0, y);
  }
  const revisionMap = obj => Object.fromEntries(Object.entries(obj).filter(([,v])=>v.revision).sort(([a],[b])=>a.localeCompare(b)).map(([k,v])=>[k,v.revision]));
  function renderAll() {
    closePop();
    reg = {blocks: {}, notes: {}, layers: {}, shots: {}, cards: {}};
    const app = $('app'), d = S.data;
    app.replaceChildren();
    app.append(header());
    for (const pending of olderDrafts) {
      const box = el('section','banner');
      const q = d.questions.find(q=>q.id===pending.id);
      box.append(el('strong','','Unsent draft from version '+pending.version+' · '+(q?.title || pending.id)),
                 el('p','',summary(pending.answer)));
      const download = el('a','quiet','Download draft');
      download.download = 'draft.json';
      download.href = 'data:application/json;charset=utf-8,'+encodeURIComponent(JSON.stringify(pending.answer,null,2));
      box.append(download);
      function forget() {
        Nod.draft({...S.meta,version:pending.version},pending.id,null);
        olderDrafts.splice(olderDrafts.indexOf(pending),1);
        box.remove();
      }
      if (q && !S.ro) box.append(btn('Copy to comment','btn plain',()=>{
        const a = S.answers[q.id] || {};
        setAnswer(q.id,{note:[a.note,summary(pending.answer)].filter(Boolean).join('\n'),
          images:[...new Set([...(a.images || []),...(pending.answer.images || [])])]});
        step = d.questions.indexOf(q); mode='step'; touch(q.id); renderAll();
      }));
      box.append(btn('Discard old draft','quiet danger',()=>{
        if (confirm('Discard this old draft?')) forget();
      }));
      app.append(box);
    }
    app.classList.toggle('sample',!!S.meta.demo);
    if (S.ro) app.append(roBanner());
    if (S.prev && !S.ro) app.append(changeBanner());
    if (d.brief) app.append(briefCard(d.brief));
    (d.sections || []).forEach((s, i) => app.append(sectionCard(s, i)));
    reg.accept = btn('', 'quiet suggestions', acceptAll);
    const list = el('main'); list.style.cssText = 'display:flex;flex-direction:column;gap:16px';
    (d.questions || []).forEach((q, i) => list.append(questionCard(q, i)));
    app.append(list);
    const gen = el('section', 'card general');
    commentUI(gen, '_general', 'Anything that does not belong to the questions above', 3);
    if (!S.ro || (S.answers._general && S.answers._general.note)) app.append(gen);
    if (!S.ro) installNavigation(app, list, gen);
    else { mode = 'all'; reg.switch.hidden = true; }
    Object.keys(reg.notes).forEach(renderNotes);
    updateProgress();
    document.dispatchEvent(new CustomEvent('nod:rendered'));
  }

  // ---------- chat with the agent: one conversation for the whole page ----------
  // The panel lives outside #app, so redrawing the page never touches the text being written.
  const WIDE_Q = matchMedia('(min-width:1100px)'), THINK_MS = 300000;
  // By system, not by pointer: a laptop with a touch screen can report a coarse pointer too. An iPad calls itself a Mac.
  const PHONE = /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent) || /Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1;
  const chatKey = what => 'nod-chat-' + what + (what === 'closed' ? '' : ':' + PAGE_ID);
  const store = (area, key, value) => {
    try {
      if (value === undefined) return area.getItem(key);
      if (value === null) area.removeItem(key); else area.setItem(key, value);
    } catch (e) { /* Storage unavailable: the chat works without it. */ }
    return null;
  };
  const C = {box: null, open: false, target: null, files: [], rows: new Map()};
  const hasChat = () => !!S.meta.id && !S.meta.demo && !window.nodSample;
  // Everything is answered and sent: nobody listens to the page any more, the talk goes on where the agent works.
  const chatClosed = () => {
    const last = lastSubmission();
    return !!last && last.sequence === (S.meta.sequence || 0) && last.answered === last.total;
  };
  // The state of messages without an answer: thinking (the agent took one), waiting, late, idle (nobody listens). Null: none.
  function chatPending() {
    if (!hasChat()) return null;
    const list = S.chat, open = list.filter((m, i) => m.ask &&
      !(m.claimed_at && list.slice(i + 1).some(x => x.who === 'claude' && x.at >= m.claimed_at)));
    if (!open.length) return null;
    const taken = open.filter(m => m.claimed_at).pop();
    if (taken) return Date.now() - Date.parse(taken.claimed_at) > THINK_MS ? 'late' : 'thinking';
    return Date.now() - Date.parse(open[0].at) >= ASK_WAIT_MS && !S.listening ? 'idle' : 'waiting';
  }
  const chatStatus = {
    get thinking() { return 'The agent is thinking…'; },
    get waiting() { return 'Waiting for the agent…'; },
    get late() { return 'The agent took the message but has not answered for a while. You can write to it where it works.'; },
    get idle() { return 'The agent is not answering right now. Your message is saved.'; }
  };
  const agentCount = () => S.chat.filter(m => m.who === 'claude').length;
  const unread = () => Math.max(0, agentCount() - (Number(store(localStorage, chatKey('seen'))) || 0));
  function chatButton() {
    const b = btn('', 'btn plain chatBtn', () => openChat(!COARSE)); // a phone keyboard would cover the messages
    paintChatButton(b);
    return b;
  }
  function paintChatButton(b) {
    const n = unread();
    b.hidden = !hasChat() || C.open || (S.ro && !S.chat.length);
    b.textContent = 'Chat' + (n ? ' · ' + n : '');
    b.classList.toggle('fresh', n > 0);
    b.setAttribute('aria-label', 'Chat with the agent' + (n ? ', new: ' + n : ''));
  }
  async function sendChat(body) {
    const msg = await api('POST', '/chat', body);
    if (!S.chat.some(m => m.id === msg.id)) S.chat = S.chat.concat(msg);
    renderChat(true);
    ensurePolling();
  }
  // From a note: the question is written in the chat, the place is attached.
  function chatAsk(target, text) {
    C.target = target;
    if (text && !C.ta.value.trim()) C.ta.value = text;
    openChat(true);
    paintQuote(); sizeChatInput();
  }
  function placeName(t) {
    if (t.kind === 'text') return '“' + (t.quote.length > 140 ? t.quote.slice(0, 140) + '…' : t.quote) + '”';
    return t.context || 'Spot in the picture';
  }
  function goToPlace(t) {
    if (!WIDE_Q.matches) closeChat();
    const root = reg.blocks[t.block], card = root?.closest('main > .card') || (reg.shots[t.block] || reg.notes[t.block])?.closest('.card');
    if (!root && !card) { toast('This place is gone in the current version.'); return; }
    const i = reg.list ? [...reg.list.children].indexOf(card) : -1;
    if (mode !== 'all' && i >= 0) navigate('step', i);
    else if (mode === 'review' || mode === 'sent') navigate('all');
    const pos = root && t.kind === 'text' && locate(root, t);
    if (pos) wrapRange(root, pos[0], pos[1], 'chat');
    const place = root?.querySelector('mark[data-note=chat]') || (t.kind === 'image' && reg.shots[t.block]) || (root && !root.hidden ? root : card);
    place.scrollIntoView({block: 'center'});
    if (!pos) { place.classList.add('flash'); }
    setTimeout(() => { place.classList.remove('flash'); if (pos && reg.blocks[t.block] === root) rehighlight(t.block); }, 2500);
  }
  function chatRow(m) {
    const mine = m.who !== 'claude';
    const row = el('div', 'chatMsg ' + (mine ? 'mine' : 'agent') + (m.change ? ' change' : ''));
    row.append(el('span', 'sr', mine ? 'You: ' : 'Agent: '));
    if (m.change) row.append(el('b', null, 'Page changed'));
    if (m.target) {
      const q = btn(placeName(m.target), 'chatQuote', () => goToPlace(m.target));
      q.title = 'Show on the page';
      row.append(q);
      if (m.target.drawing) row.append(drawingPreview(uploadUrl(m.target.drawing), m.target.context));
    }
    if (m.images?.length) {
      const pics = el('div', 'chatPics' + (m.images.length === 1 ? ' one' : ''));
      const list = m.images.map((id, k) => ({src: uploadUrl(id), caption: pictureName(k)}));
      list.forEach((im, k) => pics.append(chatPicture(im.src, im.caption, () => openLightbox(list, k))));
      row.append(pics);
    }
    if (m.text) row.append(el('span', 'chatText', m.text));
    const id = m.change?.questions?.find(id => S.data.questions.some(q => q.id === id));
    if (id) row.append(btn('Show on the page', 'linkbtn', () => goToPlace({kind: 'question', block: 'q:' + id})));
    return row;
  }
  function paintQuote() {
    C.quote.hidden = !C.target;
    if (C.target) C.quote.firstChild.textContent = placeName(C.target);
  }
  const pictureName = k => 'Picture ' + (k + 1);
  function chatPicture(src, caption, open) {
    const b = btn('', 'chatPic', open), img = el('img');
    b.title = 'Enlarge';
    img.src = src; img.alt = caption;
    b.append(img);
    return b;
  }
  // Pictures wait in the form until the message is sent; `ready` is the picture made small enough for an upload.
  async function shrinkImage(file, url) {
    const img = new Image();
    img.src = url;
    try { await img.decode(); } catch (e) { throw new Error('Could not open the picture.'); }
    const k = Math.min(1, MAX_SIDE / Math.max(img.naturalWidth || 1, img.naturalHeight || 1));
    if (k === 1 && file.size <= MAX_UPLOAD && /^image\/(png|jpeg|webp|gif)$/.test(file.type)) return file;
    const c = document.createElement('canvas');
    c.width = Math.max(1, Math.round(img.naturalWidth * k)); c.height = Math.max(1, Math.round(img.naturalHeight * k));
    c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
    const blob = await fitBlob(c);
    if (!blob) throw new Error('The picture is too large.');
    return blob;
  }
  function addChatFiles(files) {
    C.err.textContent = '';
    for (const file of [...files].filter(f => f.type.startsWith('image/'))) {
      if (C.files.length >= MAX_IMAGES) { C.err.textContent = 'No more than ' + MAX_IMAGES + ' pictures per message.'; break; }
      const url = URL.createObjectURL(file), f = {url, name: file.name || 'picture.png', id: null};
      f.ready = shrinkImage(file, url);
      f.ready.catch(e => { dropChatFile(f); C.err.textContent = e.message; });
      C.files.push(f);
    }
    paintChatFiles();
  }
  function dropChatFile(f) {
    if (!C.files.includes(f)) return;
    C.files = C.files.filter(x => x !== f);
    URL.revokeObjectURL(f.url);
    paintChatFiles();
  }
  function paintChatFiles() {
    C.pics.hidden = !C.files.length;
    C.pics.replaceChildren(...C.files.map((f, k) => {
      const box = el('div', 'chatFile');
      const rm = btn('×', 'rm', () => {
        if (C.send.disabled) return;
        if (f.id) api('DELETE', '/uploads/' + f.id).catch(() => {}); // uploaded, but the message was not sent
        dropChatFile(f); C.ta.focus();
      });
      rm.setAttribute('aria-label', 'Remove picture ' + (k + 1));
      box.append(chatPicture(f.url, pictureName(k), () => openLightbox(C.files.map((x, i) => ({src: x.url, caption: pictureName(i)})), k)), rm);
      return box;
    }));
  }
  function sizeChatInput() {
    C.ta.style.height = 'auto';
    C.ta.style.height = Math.min(C.ta.scrollHeight + 2, 180) + 'px';
  }
  function buildChat() {
    const box = el('aside', 'chat'); box.id = 'chat'; box.hidden = true;
    box.setAttribute('aria-label', 'Chat with the agent');
    const head = el('header'), close = btn('×', 'x', () => { store(localStorage, chatKey('closed'), '1'); closeChat(); });
    close.setAttribute('aria-label', 'Hide the chat');
    C.dot = el('i'); C.state = el('small');
    head.append(C.dot, el('b', null, 'Chat with the agent'), C.state, close);
    C.log = el('div', 'chatLog'); C.log.setAttribute('role', 'log'); C.log.tabIndex = 0;
    C.log.setAttribute('aria-label', 'Messages');
    C.empty = el('p', 'chatEmpty', 'Ask anything about these questions, or ask to change the page. To ask about a place, select the text and press “Ask”.');
    C.wait = el('p', 'chatWait'); C.wait.setAttribute('role', 'status');
    C.form = el('form', 'chatForm');
    C.quote = el('div', 'chatAttach'); C.quote.hidden = true;
    const drop = btn('×', 'x', () => { C.target = null; paintQuote(); C.ta.focus(); });
    drop.setAttribute('aria-label', 'Remove the quote');
    C.quote.append(el('span'), drop);
    C.ta = el('textarea'); C.ta.rows = 1; C.ta.maxLength = 5000; C.ta.placeholder = 'Message…';
    C.ta.setAttribute('aria-label', 'Message to the agent');
    C.ta.value = store(sessionStorage, chatKey('draft')) || '';
    C.ta.oninput = () => { store(sessionStorage, chatKey('draft'), C.ta.value || null); sizeChatInput(); };
    C.send = el('button', 'btn solid chatSend', '↑'); C.send.type = 'submit';
    C.send.setAttribute('aria-label', 'Send');
    C.err = el('p', 'errline');
    // Enter sends, Shift+Enter breaks the line. A phone keyboard has no Shift+Enter, so there Enter breaks the line.
    if (!PHONE) C.send.title = 'Enter sends, Shift+Enter starts a new line';
    C.ta.onkeydown = e => {
      if (e.key !== 'Enter' || e.shiftKey || e.isComposing || PHONE) return;
      e.preventDefault(); C.form.requestSubmit();
    };
    C.ta.addEventListener('paste', e => {
      const cd = e.clipboardData;
      if (!cd || cd.getData('text/plain') || ![...cd.files].some(f => f.type.startsWith('image/'))) return;
      e.preventDefault(); addChatFiles(cd.files);
    });
    C.pics = el('div', 'chatFiles'); C.pics.hidden = true;
    const pick = el('label', 'btn plain chatPick', '+'), input = el('input');
    pick.title = 'Add a picture, or paste it with Ctrl+V';
    input.type = 'file'; input.accept = 'image/*'; input.multiple = true;
    input.setAttribute('aria-label', 'Add a picture');
    input.onchange = () => { const files = [...input.files]; input.value = ''; addChatFiles(files); };
    pick.append(input);
    const canDrop = e => !C.form.hidden && [...(e.dataTransfer?.items || [])].some(i => i.kind === 'file');
    box.addEventListener('dragover', e => { if (canDrop(e)) { e.preventDefault(); C.form.classList.add('drop'); } });
    box.addEventListener('dragleave', e => { if (!box.contains(e.relatedTarget)) C.form.classList.remove('drop'); });
    box.addEventListener('drop', e => {
      C.form.classList.remove('drop');
      if (canDrop(e)) { e.preventDefault(); addChatFiles(e.dataTransfer.files); }
    });
    C.form.onsubmit = async e => {
      e.preventDefault();
      const text = C.ta.value.trim(), target = C.target, files = C.files;
      if (!text && !files.length || C.send.disabled) return;
      C.send.disabled = true; C.err.textContent = '';
      try {
        for (const f of files) f.id ||= (await uploadImage(await f.ready, f.name)).id;
        await sendChat({text, ...(target && {target}), ...(files.length && {images: files.map(f => f.id)})});
        files.forEach(dropChatFile);
        // Text added while the message was on its way stays in the field.
        if (C.ta.value.trim() === text) C.ta.value = '';
        store(sessionStorage, chatKey('draft'), C.ta.value || null);
        if (C.target === target) C.target = null;
        paintQuote(); sizeChatInput();
      } catch (x) { C.err.textContent = 'Not sent: ' + x.message; }
      C.send.disabled = false;
    };
    const line = el('div', 'chatLine'); line.append(pick, C.ta, C.send);
    C.form.append(C.quote, C.pics, line, C.err);
    C.over = el('p', 'chatOver', 'Answers sent. Continue the conversation where the agent works.');
    box.append(head, C.log, C.wait, C.form, C.over);
    document.body.append(box);
    C.box = box;
    // Phone: the keyboard covers a fixed panel, so it follows the visible part of the screen.
    const view = window.visualViewport;
    if (view) {
      const fit = () => {
        box.style.setProperty('--chat-h', view.height + 'px');
        box.style.setProperty('--chat-y', view.offsetTop + 'px');
      };
      view.addEventListener('resize', fit); view.addEventListener('scroll', fit); fit();
    }
    WIDE_Q.addEventListener('change', () => {
      if (WIDE_Q.matches) { layerClose(closeChat); if (!store(localStorage, chatKey('closed'))) openChat(); }
      else closeChat();
      document.body.classList.toggle('chatFull', C.open && !WIDE_Q.matches);
    });
    document.addEventListener('keydown', e => {
      if (e.key === 'Escape' && C.open && !WIDE_Q.matches && lb.box.hidden && ed.box.hidden) closeChat();
    });
  }
  function renderChat(toEnd = false) {
    if (!hasChat()) return;
    if (!C.box) buildChat();
    const log = C.log, end = toEnd || log.scrollHeight - log.scrollTop - log.clientHeight < 60;
    const version = S.meta.version;
    if (C.version !== version || [...C.rows.keys()].some(id => !S.chat.some(m => m.id === id))) { log.replaceChildren(); C.rows.clear(); C.version = version; }
    if (S.chat.length) C.empty.remove(); else if (!C.empty.isConnected) log.append(C.empty);
    let added = false;
    for (const m of S.chat) if (!C.rows.has(m.id)) { const row = chatRow(m); C.rows.set(m.id, row); log.append(row); added = true; }
    const p = S.ro ? null : chatPending(), closed = chatClosed(), online = S.listening || p === 'thinking';
    const text = p ? chatStatus[p] : '';
    if (C.wait.textContent !== text) C.wait.textContent = text;
    C.wait.className = 'chatWait ' + (p || '');
    C.dot.className = online && !closed && !S.ro ? 'on' : '';
    C.state.textContent = S.ro || closed ? '' : online ? 'online' : 'offline';
    C.form.hidden = S.ro || closed; C.over.hidden = S.ro || !closed;
    if (C.open) {
      if (end && (added || toEnd || p)) log.scrollTop = log.scrollHeight;
      if (!document.hidden) store(localStorage, chatKey('seen'), String(agentCount()));
    }
    document.querySelectorAll('.chatBtn').forEach(paintChatButton);
  }
  function openChat(focus = false) {
    if (!hasChat()) return;
    if (!C.box) buildChat();
    if (!C.open) {
      C.open = true; C.box.hidden = false;
      if (WIDE_Q.matches) store(localStorage, chatKey('closed'), null);
      else layerOpen(closeChat);
      document.body.classList.add('chatOpen');
      document.body.classList.toggle('chatFull', !WIDE_Q.matches);
      sizeChatInput();
    }
    renderChat(true);
    if (focus && !C.form.hidden) C.ta.focus({preventScroll: true});
  }
  function closeChat() {
    if (!C.open) return;
    C.open = false; C.box.hidden = true;
    document.body.classList.remove('chatOpen', 'chatFull');
    layerClose(closeChat);
    renderChat();
  }

  // ---------- start ----------
  async function load() {
    const app = $('app');
    try {
      const st = await api('GET', '/state' + (VERSION ? '?v=' + encodeURIComponent(VERSION) : ''));
      S.meta = st.meta || {}; S.data = st.data || {questions: []}; S.prev = VERSION ? null : st.prev || null;
      S.level = st.level || 'beginner';
      Nod.ui.owner = S.meta.owner;
      S.answers = st.answers || {}; S.notes = st.notes || []; S.chat = st.chat || []; S.done = st.done || [];
      S.ro = !!st.readonly || !!VERSION || S.meta.status === 'archived';
      if (!S.ro) {
        const last = lastSubmission();
        if (last && last.sequence === (S.meta.sequence || 0)) mode = 'sent';
        else step = Math.max(0,S.data.questions.findIndex(q=>!complete(q)));
        for (const pending of Nod.restore(S.meta)) {
          if (pending.version !== S.meta.version) {olderDrafts.push(pending); continue;}
          S.answers[pending.id] = pending.answer;
          mode = 'all';
          touch(pending.id);
        }
      }
      S.rev = S.meta.rev || 0; S.listening = !!S.meta.listening;
      document.title = (S.data.title || 'Decision page') + ' — nod';
      renderAll();
      if (hasChat() && WIDE_Q.matches && !C.open && !(S.ro && !S.chat.length) && !store(localStorage, chatKey('closed'))) openChat();
      renderChat();
      ensurePolling();
      // The banner shows the changes on this visit only: the server marks them seen at once.
      if (S.prev && !S.ro) api('POST', '/seen').catch(() => {});
    } catch (e) {
      app.replaceChildren();
      const box = el('div', 'banner ro');
      box.append(el('b', null, 'The page did not open'), el('p', 'note', e.message), btn('Retry', 'btn small', load));
      app.append(box);
    }
  }
  initLightbox(); initEditor();
  let selTimer;
  if (!window.nodSample) document.addEventListener('selectionchange', () => { clearTimeout(selTimer); selTimer = setTimeout(onSelection, 200); });
  addEventListener('scroll', () => { if (selChip && !selChip.hidden && !COARSE) onSelection(); }, {passive: true});
  addEventListener('keydown', e => { if (e.key === 'Escape' && S.pop && lb.box.hidden && ed.box.hidden) closePop(); });
  addEventListener('online', () => flushAll());
  addEventListener('beforeunload', e => {
    if (!signingIn && busy()) { e.preventDefault(); e.returnValue = ''; }
  });
  Nod.ready.then(load).then(() => {
    setInterval(refreshRemote, 4000);
    document.addEventListener('visibilitychange', () => { refreshRemote(); if (!document.hidden) { renderChat(); ensurePolling(); } });
  });
})();

// nod decision page. Talks to the REST API documented in docs/plans/nod.md; no storage in the browser.
(() => {
  'use strict';
  const PAGE_ID = decodeURIComponent(location.pathname.split('/')[2] || '');
  const VERSION = new URLSearchParams(location.search).get('v');
  const MAX_IMAGES = 5, MAX_SIDE = 2000;
  const LABELS = {remove: 'remove', unclear: 'unclear', good: 'good'};
  const BRIEF = [['goal', 'Goal'], ['in', 'In scope'], ['out', 'Out of scope'], ['done', 'Done when'], ['files', 'Files'], ['model', 'Model'], ['assumptions', 'Assumptions']];
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  // ---------- state ----------
  const S = {meta: {}, data: {questions: []}, prev: null, answers: {}, notes: [], done: [], ro: false, roWhy: '',
    dirty: {}, timers: {}, inflight: {}, toDelete: {}, pending: {}, pinMode: {}, pendingPin: null, pop: null};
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
  const answered = a => !!(a && (a.choice || a.note || (a.images && a.images.length)));
  // An old version asks for its own pictures (?v=n); the current one needs no query.
  const assetUrl = name => '/p/' + encodeURIComponent(PAGE_ID) + '/asset/' + String(name).split('/').map(encodeURIComponent).join('/') +
    (VERSION ? '?v=' + encodeURIComponent(VERSION) : '');
  const uploadUrl = id => '/api/pages/' + encodeURIComponent(PAGE_ID) + '/uploads/' + encodeURIComponent(id);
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
  function plural(n, one, few, many) {
    return n === 1 ? one : many;
  }
  function toast(msg) {
    const t = $('toast');
    t.textContent = msg; t.hidden = false;
    clearTimeout(toast.t);
    toast.t = setTimeout(() => { t.hidden = true; }, 6000);
  }

  // JSON request to /api/pages/<id>/...; throws Error with the server's Russian text.
  async function api(method, path, body, headers) {
    const opt = {method, headers: Object.assign({Accept: 'application/json'}, headers), credentials: 'same-origin'};
    if (body instanceof Blob) opt.body = body;
    else if (body !== undefined) { opt.body = JSON.stringify(body); opt.headers['Content-Type'] = 'application/json'; }
    let r;
    try { r = await fetch('/api/pages/' + encodeURIComponent(PAGE_ID) + path, opt); }
    catch (e) { throw new Error('no connection to the service'); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || 'error ' + r.status);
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
  function noteItem(n, num) {
    const d = el('div', 'nt'), body = el('div', 'body');
    const head = el('div');
    if (n.target.kind === 'image') head.append(el('span', 'n', String(num)), document.createTextNode(' · '));
    if (n.label) head.append(el('span', 'lab ' + n.label, LABELS[n.label] || n.label), document.createTextNode(' '));
    if (n.text) head.append(document.createTextNode(n.text));
    if (n.target.kind === 'text') {
      const root = reg.blocks[n.target.block];
      const lost = !root || !locate(root, n.target);
      const q = el('div', 'qt' + (lost ? ' lost' : ''), '“' + (n.target.quote.length > 140 ? n.target.quote.slice(0, 140) + '…' : n.target.quote) + '”');
      if (lost) q.append(document.createTextNode(' '), el('span', 'chip', 'to the earlier text'));
      body.append(q);
    }
    body.append(head);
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
  }
  function drawPins(key) {
    let num = 0;
    const pins = S.notes.filter(n => n.target.block === key && n.target.kind === 'image').map(n => ({src: n.target.src, x: n.target.x, y: n.target.y, n: ++num}));
    for (const {layer, src} of reg.layers[key] || []) {
      layer.replaceChildren();
      for (const p of pins) if (p.src === src) layer.append(pin(p.x, p.y, String(p.n), false));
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
  function closePop() {
    if (S.pop) S.pop.remove();
    S.pop = null; S.pendingPin = null;
    for (const k of Object.keys(reg.layers || {})) drawPins(k);
  }
  // Popover with labels and a text field; saves one note for the given target.
  function openPop(key, target) {
    closePop();
    const box = reg.notes[key];
    if (!box) return;
    let label = null;
    const pop = el('div', 'pop');
    pop.append(el('h3', null, target.kind === 'text' ? 'Note on the selection' : 'Note on a spot in the picture'));
    if (target.kind === 'text') pop.append(el('div', 'qq', '“' + (target.quote.length > 140 ? target.quote.slice(0, 140) + '…' : target.quote) + '”'));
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
    const save = btn('Save', 'btn small', async () => {
      if (!ta.value.trim() && !label) { err.textContent = 'Write a note or pick a label.'; return; }
      save.disabled = true; err.textContent = '';
      try {
        const note = await api('POST', '/notes', {target, label, text: ta.value.trim()});
        S.notes.push(note);
        closePop();
        renderNotes(key);
      } catch (e) { err.textContent = 'Not saved: ' + e.message + '. The text is kept; you can press again.'; }
      save.disabled = false;
    });
    acts.append(btn('cancel', 'linkbtn', closePop), save);
    pop.append(labs, ta, err, acts);
    box.before(pop);
    S.pop = pop;
    // The popover opens only after an explicit tap, so focusing here cannot break a selection in progress.
    ta.focus({preventScroll: true});
    pop.scrollIntoView({block: 'center', behavior: 'smooth'});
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
    const list = images.map(im => ({src: assetUrl(im.src), caption: im.caption || ''}));
    const grid = el('div', 'shots' + (images.length === 1 || images.every(i => i.wide) ? ' wide' : ''));
    reg.shots[key] = grid;
    images.forEach((im, k) => {
      const fig = el('figure'), box = el('div', 'pinbox'), img = el('img'), layer = el('div', 'pinlayer');
      img.src = list[k].src; img.alt = im.caption || ''; img.loading = 'lazy';
      const zoom = btn('⤢', 'zoombtn', () => openLightbox(list, k));
      zoom.setAttribute('aria-label', 'Open enlarged');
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
    bar.append(b, hint);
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
    $('lbCap').textContent = (im.caption || '') + (lb.list.length > 1 ? ' · ' + (lb.i + 1) + ' of ' + lb.list.length : '');
    lb.img.alt = im.caption || '';
    lb.img.style.visibility = 'hidden';
    lb.img.onload = () => {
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
    lbStop(); lb.box.hidden = true; lb.img.removeAttribute('src');
    layerClose(closeLightbox);
    if (lb.back && lb.back.focus) lb.back.focus({preventScroll: true});
  }
  function initLightbox() {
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
      if (lb.box.hidden) return;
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
    g.drawImage(ed.base, 0, 0, canvas.width, canvas.height);
    if (!withShapes) return;
    for (const s of ed.shapes.concat(ed.cur ? [ed.cur] : [])) drawShape(g, s, lw);
  }
  function edPoint(e) {
    const r = ed.canvas.getBoundingClientRect();
    return {x: (e.clientX - r.left) * ed.canvas.width / r.width, y: (e.clientY - r.top) * ed.canvas.height / r.height};
  }
  function edFinish(plain) {
    const c = document.createElement('canvas');
    c.width = ed.canvas.width; c.height = ed.canvas.height;
    edRedraw(!plain, c);
    fitBlob(c).then(blob => {
      if (!blob) return;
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
      if (!e.isPrimary) return;
      try { cv.setPointerCapture(e.pointerId); } catch (err) { /* synthetic pointers in tests */ }
      const p = edPoint(e);
      ed.cur = {tool: ed.tool, pts: [p, p]};
      edRedraw();
    });
    cv.addEventListener('pointermove', e => {
      if (!ed.cur) return;
      const p = edPoint(e);
      if (ed.cur.tool === 'pen') ed.cur.pts.push(p); else ed.cur.pts[1] = p;
      edRedraw();
    });
    const end = () => { if (ed.cur) { ed.shapes.push(ed.cur); ed.cur = null; edRedraw(); } };
    cv.addEventListener('pointerup', end); cv.addEventListener('pointercancel', end);
    ed.box.querySelectorAll('[data-tool]').forEach(b => b.onclick = () => {
      ed.tool = b.dataset.tool;
      ed.box.querySelectorAll('[data-tool]').forEach(x => x.setAttribute('aria-pressed', String(x === b)));
    });
    $('edUndo').onclick = () => { ed.shapes.pop(); edRedraw(); };
    $('edCancel').onclick = edDrop;
    $('edLeave').onclick = edDrop;
    $('edStay').onclick = () => { $('edAsk').hidden = true; };
    $('edPlain').onclick = () => edFinish(true);
    $('edDone').onclick = () => edFinish(false);
    addEventListener('keydown', e => { if (!ed.box.hidden && e.key === 'Escape') $('edCancel').click(); });
  }
  // Open the editor for an image file; resolves with a PNG blob or null when cancelled.
  function openEditor(file) {
    return new Promise(resolve => {
      const url = URL.createObjectURL(file), img = new Image();
      img.onerror = () => { URL.revokeObjectURL(url); toast('Could not open the picture.'); resolve(null); };
      img.onload = () => {
        URL.revokeObjectURL(url);
        const k = Math.min(1, MAX_SIDE / Math.max(img.naturalWidth || 1, img.naturalHeight || 1));
        ed.canvas.width = Math.max(1, Math.round(img.naturalWidth * k));
        ed.canvas.height = Math.max(1, Math.round(img.naturalHeight * k));
        ed.base = img; ed.shapes = []; ed.cur = null; ed.done = resolve;
        $('edErr').textContent = '';
        ed.box.hidden = false;
        layerOpen(edBack);
        edRedraw();
      };
      img.src = url;
    });
  }

  // ---------- answers ----------
  function updateProgress() {
    const qs = S.data.questions || [];
    const n = qs.filter(q => answered(S.answers[q.id])).length;
    if (reg.count) {
      reg.count.textContent = 'Answered ' + n + ' of ' + qs.length;
      reg.bar.style.width = (qs.length ? 100 * n / qs.length : 0) + '%';
    }
    for (const q of qs) reg.cards[q.id]?.card.classList.toggle('done', answered(S.answers[q.id]));
    if (reg.accept) {
      const k = acceptable().length;
      reg.accept.hidden = k === 0 || S.ro;
      reg.accept.textContent = 'Accept all recommendations (' + k + ')';
    }
  }
  function setState(qid, text, isErr) {
    const p = reg.cards[qid];
    if (!p) return;
    p.state.textContent = text; p.state.classList.toggle('err', !!isErr);
  }
  // Mark a block as changed; the answer is sent 600 ms after the last change.
  function touch(qid) {
    S.dirty[qid] = true;
    clearTimeout(S.timers[qid]);
    S.timers[qid] = setTimeout(() => sendAnswer(qid), 600);
    updateProgress();
  }
  async function sendAnswer(qid) {
    clearTimeout(S.timers[qid]);
    if (!S.dirty[qid]) return true;
    if (S.inflight[qid]) return S.inflight[qid];
    S.dirty[qid] = false;
    const a = S.answers[qid] || {};
    const body = {choice: a.choice || '', note: a.note || '', images: a.images || []};
    if (a.via) body.via = a.via;
    setState(qid, 'Saving…');
    S.inflight[qid] = (async () => {
      try {
        await api('PUT', '/answers/' + encodeURIComponent(qid), body);
        setState(qid, S.dirty[qid] ? 'Saving…' : 'Saved');
        for (const id of (S.toDelete[qid] || []).splice(0)) {
          if (!(S.answers[qid].images || []).includes(id)) api('DELETE', '/uploads/' + encodeURIComponent(id)).catch(() => {});
        }
        return true;
      } catch (e) {
        S.dirty[qid] = true;
        setState(qid, 'Not saved: ' + e.message + '. The text on the page is kept; will try again.', true);
        S.timers[qid] = setTimeout(() => sendAnswer(qid), 10000);
        return false;
      } finally { S.inflight[qid] = null; }
    })();
    const ok = await S.inflight[qid];
    if (S.dirty[qid] && ok) return sendAnswer(qid);
    return ok;
  }
  async function flushAll() {
    const ids = Object.keys(S.dirty).filter(k => S.dirty[k]);
    const res = await Promise.all(ids.map(sendAnswer));
    return res.every(Boolean);
  }
  const setAnswer = (qid, patch) => { S.answers[qid] = Object.assign({}, S.answers[qid], patch); };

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
      a.href = list[k].src; a.title = 'Open enlarged';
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
    card.append(lab, att, pick, el('p', 'hint', 'You can paste a screenshot (Ctrl+V), drag it onto the card or pick a file; you can draw on it.'), state);
    drawAtt(qid);
  }

  // ---------- accept all ----------
  const recommended = q => (q.options || []).find(o => o.recommended);
  const acceptable = () => (S.data.questions || []).filter(q => recommended(q) && !(S.answers[q.id] && S.answers[q.id].choice));
  function acceptAll() {
    for (const q of acceptable()) {
      setAnswer(q.id, {choice: recommended(q).label, via: 'accept-all'});
      const p = reg.cards[q.id];
      p.card.querySelectorAll('.opt').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.label === recommended(q).label)));
      showVia(q.id);
      touch(q.id);
    }
  }
  function showVia(qid) {
    const p = reg.cards[qid];
    if (!p || !p.via) return;
    const a = S.answers[qid] || {};
    p.via.textContent = a.via === 'accept-all' && !S.ro ? 'Marked by the "Accept all" button. Check and press "Done".' : '';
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

  function optionEl(q, o) {
    const wrap = el('div', 'optwrap'), b = el('button', 'opt');
    b.type = 'button'; b.disabled = S.ro; b.dataset.label = o.label;
    b.setAttribute('aria-pressed', String((S.answers[q.id] || {}).choice === o.label));
    if (o.image) { const img = el('img'); img.src = assetUrl(o.image); img.alt = o.label; img.loading = 'lazy'; b.append(img); }
    const text = el('span'), line = el('span', 'line');
    text.append(el('b', null, o.label));
    if (o.recommended) text.append(el('span', 'rec', 'recommended'));
    if (o.desc) text.append(el('small', null, o.desc));
    line.append(el('span', 'dot'), text);
    b.append(line);
    b.onclick = () => {
      setAnswer(q.id, {choice: o.label, via: undefined});
      b.closest('.opts').querySelectorAll('.opt').forEach(x => x.setAttribute('aria-pressed', String(x === b)));
      showVia(q.id);
      touch(q.id);
    };
    wrap.append(b);
    if (o.image) {
      const z = btn('⤢', 'zoombtn optzoom', () => openLightbox([{src: assetUrl(o.image), caption: o.label}], 0));
      z.setAttribute('aria-label', 'Open the option picture enlarged');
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
    if (q.context) card.append(textBlock(key, [q.context]));
    else { const marker = el('div'); marker.dataset.block = key; marker.hidden = true; reg.blocks[key] = marker; card.append(marker); }
    appendPictures(card, key, q.images);
    card.append(notesBox(key));
    if (q.options && q.options.length) {
      const opts = el('div', 'opts');
      opts.setAttribute('role', 'group'); opts.setAttribute('aria-label', q.title);
      for (const o of q.options) opts.append(optionEl(q, o));
      card.append(opts);
    }
    const via = el('p', 'via');
    reg.cards[q.id] = {via};
    card.append(via);
    commentUI(card, q.id, q.options && q.options.length ? 'Comment (if needed)' : 'Answer', q.options && q.options.length ? 1 : 2);
    reg.cards[q.id].via = via;
    showVia(q.id);
    return card;
  }

  function changeBanner() {
    const d = S.data, p = S.prev, parts = [];
    const prevIds = new Set((p.questions || []).map(q => q.id));
    const nq = (d.questions || []).filter(q => !prevIds.has(q.id)).length;
    if (nq) parts.push(nq + ' ' + plural(nq, 'new question', 'new question', 'new questions'));
    const secKey = (s, i) => String(s.id ?? i), ps = new Map((p.sections || []).map((s, i) => [secKey(s, i), s]));
    const ns = (d.sections || []).filter((s, i) => !ps.has(secKey(s, i))).length;
    if (ns) parts.push(ns + ' ' + plural(ns, 'new section', 'new section', 'new sections'));
    const ch = [];
    if (d.brief && !same(d.brief, p.brief)) ch.push('task brief');
    if ((d.intro || '') !== (p.intro || '')) ch.push('intro');
    const pq = new Map((p.questions || []).map(q => [q.id, q]));
    const cq = (d.questions || []).filter(q => pq.has(q.id) && (pq.get(q.id).context || '') !== (q.context || '')).length;
    if (cq) ch.push(cq + ' ' + plural(cq, 'question', 'question', 'questions'));
    const cs = (d.sections || []).filter((s, i) => { const o = ps.get(secKey(s, i)); return o && (!same(s.text, o.text) || s.title !== o.title); }).length;
    if (cs) ch.push(cs + ' ' + plural(cs, 'section', 'section', 'sections'));
    if (ch.length) parts.push('changed: ' + ch.join(', '));
    const box = el('div', 'banner');
    box.append(el('b', null, 'Page updated ' + fmtWhen(S.meta.updated)));
    const row = el('div', 'row');
    if (parts.length) row.append(el('span', 'note', parts.join(', ')));
    if (S.meta.seen_version) {
      const a = el('a', null, 'previous version');
      a.href = location.pathname + '?v=' + encodeURIComponent(S.meta.seen_version);
      row.append(a);
    }
    if (row.childNodes.length) box.append(row);
    return box;
  }
  function roBanner() {
    const box = el('div', 'banner ro'), row = el('div', 'row');
    if (VERSION) {
      box.append(el('b', null, 'Previous version ' + VERSION + ': read-only'));
      const a = el('a', null, 'to the current version'); a.href = location.pathname; row.append(a);
    } else if (S.meta.status === 'archived') {
      box.append(el('b', null, 'The page is archived: read-only'));
      const a = el('a', null, 'to all pages'); a.href = '/'; row.append(a);
    } else box.append(el('b', null, 'The page is read-only'));
    if (row.children.length) box.append(row);
    return box;
  }

  // After "Done" the page says honestly whether the thread took the answers:
  // the server counts presses read by the waiting thread (meta.done_read, meta.done_read_at).
  const TAKE_WAIT_MS = 30000, SLOW_POLL_MS = 15000, SLOW_POLL_FOR_MS = 600000;
  let takeTimer = null, pressedAt = 0;  // pressedAt: this device's clock, so a skewed phone clock doesn't matter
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
  function taken() { return S.done.length > 0 && (S.meta.done_read || 0) >= S.done.length; }
  function showTake(msg, hint) {
    clearTimeout(takeTimer); takeTimer = null;
    msg.classList.remove('errline', 'warnline', 'okline');
    if (!S.done.length) {
      msg.textContent = 'Answers are saved automatically. "Done" tells Claude the answers can be read.';
      hint.hidden = true; return;
    }
    if (taken()) {
      msg.textContent = '✓ The thread took the answers ' + fmtWhen(S.meta.done_read_at || S.done[S.done.length - 1].at) + '.';
      msg.classList.add('okline'); threadLink(msg);
      hint.textContent = 'If you changed something, press "Done" again.'; hint.hidden = false; return;
    }
    // Age of the last press: from this device's own press, or (after a reload) from the server's time.
    const age = pressedAt ? Date.now() - pressedAt : Date.now() - new Date(S.done[S.done.length - 1].at).getTime();
    let next = 3000;
    if (!(age < TAKE_WAIT_MS)) {
      msg.textContent = '⚠ The thread is not listening right now. Open the thread and write "answered". No need to press again.';
      msg.classList.add('warnline'); threadLink(msg); hint.hidden = true;
      if (!pressedAt || age > SLOW_POLL_FOR_MS) return;
      next = SLOW_POLL_MS;  // keep checking slowly: the thread may still take the answers
    } else {
      msg.textContent = '⏳ Sent, waiting for the thread to take it…'; threadLink(msg); hint.hidden = true;
    }
    takeTimer = setTimeout(async () => {
      try {
        const st = await api('GET', '/state');
        S.meta = st.meta || S.meta; S.done = st.done || S.done;
      } catch (e) { /* keep the last known state; the next tick or the 30 s limit decides */ }
      showTake(msg, hint);
    }, next);
  }

  async function sendDone(button, msg, hint) {
    clearTimeout(takeTimer); takeTimer = null;
    button.disabled = true; msg.textContent = 'Sending…'; msg.classList.remove('errline', 'warnline', 'okline');
    try {
      if (!(await flushAll())) throw new Error('not all answers were saved, see the red lines in the cards');
      const r = await api('POST', '/done');
      S.done = r.done || S.done.concat([{at: new Date().toISOString()}]);
      pressedAt = Date.now();
      showTake(msg, hint);
    } catch (e) {
      msg.textContent = 'Not sent: ' + e.message;
      msg.classList.add('errline');
      hint.textContent = 'If it does not work, write "answered" in the thread.'; hint.hidden = false;
    }
    button.disabled = false;
  }
  function doneBar() {
    const bar = el('div', 'done-bar');
    const msg = el('p', 'note'), hint = el('p', 'hint');
    const b = btn('Done', 'btn solid block', () => sendDone(b, msg, hint));
    bar.append(b, msg, hint);
    showTake(msg, hint);
    return bar;
  }

  function header() {
    const d = S.data, h = el('header'), top = el('div', 'head-row');
    h.style.cssText = 'display:flex;flex-direction:column;gap:8px';
    top.style.alignItems = 'center';
    const eb = el('div', 'eyebrow', d.eyebrow || S.meta.project || '');
    const back = el('a', null, '← all pages'); back.href = '/';
    back.style.cssText = 'display:inline-flex;align-items:center;min-height:44px;font-size:.9rem;white-space:nowrap';
    top.append(eb, back);
    h.append(top, el('h1', null, d.title || S.meta.title || 'Decision page'));
    if (d.intro) {
      const card = el('div');
      card.append(textBlock('intro', [d.intro]), notesBox('intro'));
      reg.blocks.intro.firstChild.classList.add('note');
      h.append(card);
    }
    const pr = el('div', 'progress'), bar = el('div', 'bar'), fill = el('i');
    reg.count = el('span'); reg.bar = fill;
    bar.append(fill); pr.append(reg.count, bar);
    h.append(pr);
    return h;
  }

  function renderAll() {
    closePop();
    reg = {blocks: {}, notes: {}, layers: {}, shots: {}, cards: {}};
    const app = $('app'), d = S.data;
    app.replaceChildren();
    if (S.ro) app.append(roBanner());
    if (S.prev && !S.ro) app.append(changeBanner());
    app.append(header());
    if (d.brief) app.append(briefCard(d.brief));
    (d.sections || []).forEach((s, i) => app.append(sectionCard(s, i)));
    reg.accept = btn('', 'btn block', acceptAll);
    app.append(reg.accept);
    const list = el('main'); list.style.cssText = 'display:flex;flex-direction:column;gap:16px';
    (d.questions || []).forEach((q, i) => list.append(questionCard(q, i)));
    app.append(list);
    const gen = el('section', 'card'); gen.append(el('h2', null, 'General comment'));
    commentUI(gen, '_general', 'Anything that does not belong to the questions above', 3);
    if (!S.ro || (S.answers._general && S.answers._general.note)) app.append(gen);
    if (!S.ro) app.append(doneBar());
    Object.keys(reg.notes).forEach(renderNotes);
    updateProgress();
    document.dispatchEvent(new CustomEvent('nod:rendered'));
  }

  // ---------- start ----------
  async function load() {
    const app = $('app');
    try {
      const st = await api('GET', '/state' + (VERSION ? '?v=' + encodeURIComponent(VERSION) : ''));
      S.meta = st.meta || {}; S.data = st.data || {questions: []}; S.prev = VERSION ? null : st.prev || null;
      S.answers = st.answers || {}; S.notes = st.notes || []; S.done = st.done || [];
      S.ro = !!st.readonly || !!VERSION || S.meta.status === 'archived';
      document.title = (S.data.title || 'Decision page') + ' — nod';
      renderAll();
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
  document.addEventListener('selectionchange', () => { clearTimeout(selTimer); selTimer = setTimeout(onSelection, 200); });
  addEventListener('scroll', () => { if (selChip && !selChip.hidden && !COARSE) onSelection(); }, {passive: true});
  addEventListener('keydown', e => { if (e.key === 'Escape' && S.pop && lb.box.hidden && ed.box.hidden) closePop(); });
  addEventListener('beforeunload', () => { if (Object.values(S.dirty).some(Boolean)) flushAll(); });
  load();
})();

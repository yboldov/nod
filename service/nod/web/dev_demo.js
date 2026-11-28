// Dev-only: drives the page into a state named by ?demo=<state>; loaded only by dev_mock.py.
// States: popover, pins, editor, accept, done, ro. Add &out=1 to print metrics and errors on the page.
(() => {
  const demo = new URLSearchParams(location.search).get('demo');
  const errors = [];
  addEventListener('error', e => errors.push(String(e.message)));
  addEventListener('unhandledrejection', e => errors.push('promise: ' + (e.reason && e.reason.message || e.reason)));
  const $ = s => document.querySelector(s);
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const pointer = (cv, type, x, y) => {
    const r = cv.getBoundingClientRect();
    cv.dispatchEvent(new PointerEvent(type, {pointerId: 7, isPrimary: true, bubbles: true, clientX: r.left + x * r.width, clientY: r.top + y * r.height}));
  };
  const stroke = async (cv, pts) => {
    pointer(cv, 'pointerdown', pts[0][0], pts[0][1]);
    for (const p of pts.slice(1)) pointer(cv, 'pointermove', p[0], p[1]);
    pointer(cv, 'pointerup', pts[pts.length - 1][0], pts[pts.length - 1][1]);
  };
  // Screenshots cannot scroll: hide everything above the target block instead.
  function focusOn(node) {
    for (let n = node; n && n.id !== 'app'; n = n.parentElement) {
      for (let c = n.previousElementSibling; c; c = c.previousElementSibling) c.hidden = true;
    }
    window.scrollTo(0, 0);
  }
  async function run() {
    try { await steps(); } catch (e) { errors.push('demo: ' + e.message); }
    await report();
  }
  async function steps() {
    await wait(300);
    if (demo === 'popover') {
      const phrase = 'keep it next to the text';
      const w = document.createTreeWalker($('#q-where [data-block="q:where"]'), NodeFilter.SHOW_TEXT);
      let node = w.nextNode(); while (node && !node.data.includes(phrase)) node = w.nextNode();
      const i = node.data.indexOf(phrase), range = document.createRange();
      range.setStart(node, i); range.setEnd(node, i + phrase.length);
      getSelection().removeAllRanges(); getSelection().addRange(range);
      await wait(900);
      const ta = $('.pop textarea'); if (ta) { ta.value = 'What does "gets lost" mean? Does it close or move down?'; $('.pop .labs button:nth-child(2)').click(); }
      focusOn($('#q-where'));
    } else if (demo === 'pins') {
      $('#q-where .pinbar button').click();
      const imgs = document.querySelectorAll('#q-where .pinbox img');
      const r = imgs[1].getBoundingClientRect();
      imgs[1].dispatchEvent(new MouseEvent('click', {bubbles: true, clientX: r.left + r.width * 0.5, clientY: r.top + r.height * 0.5}));
      focusOn($('#q-where'));
    } else if (demo === 'editor') {
      const c = document.createElement('canvas'); c.width = 1200; c.height = 800;
      const g = c.getContext('2d'); g.fillStyle = '#243'; g.fillRect(0, 0, 1200, 800); g.fillStyle = '#6cc3a6'; g.fillRect(200, 300, 300, 120);
      g.fillStyle = '#fff'; g.font = '48px sans-serif'; g.fillText('Screenshot', 100, 120);
      const blob = await new Promise(r => c.toBlob(r, 'image/png'));
      const dt = new DataTransfer(); dt.items.add(new File([blob], 'shot.png', {type: 'image/png'}));
      const input = $('#q-free input[type=file]'); input.files = dt.files; input.dispatchEvent(new Event('change'));
      await wait(500);
      const cv = $('#edCanvas');
      await stroke(cv, [[0.1, 0.8], [0.45, 0.62]]);
      $('[data-tool=circle]').click();
      await stroke(cv, [[0.2, 0.35], [0.55, 0.65]]);
      $('[data-tool=pen]').click();
      await stroke(cv, [[0.6, 0.2], [0.65, 0.3], [0.72, 0.18], [0.8, 0.32]]);
      if (new URLSearchParams(location.search).get('finish')) { $('#edDone').click(); await wait(800); }
    } else if (demo === 'accept') {
      $('#app > button.btn').click();
      focusOn($('#q-size'));
    } else if (demo === 'done') {
      document.querySelector('.done-bar .btn').click();
      await wait(800);
      focusOn($('.done-bar'));
    } else if (demo === 'picopts') {
      focusOn($('#q-swipe'));
    }
  }
  async function report() {
    await wait(400);
    if (new URLSearchParams(location.search).get('out')) {
      const pre = document.createElement('pre');
      pre.id = 'demo-out';
      pre.textContent = JSON.stringify({scrollWidth: document.documentElement.scrollWidth, innerWidth: innerWidth, errors,
        marks: document.querySelectorAll('mark.hl').length, pins: document.querySelectorAll('.pin').length, notes: document.querySelectorAll('.nt').length,
        banner: document.querySelectorAll('.banner').length, att: document.querySelectorAll('.att img').length});
      document.body.prepend(pre);
    }
  }
  document.addEventListener('nod:rendered', function once() { document.removeEventListener('nod:rendered', once); run(); });
})();

// Width check: /dev/width?u=<path> loads the page in a 390 px iframe and prints its scrollWidth.
if (location.pathname === '/dev/width') {
  const f = document.createElement('iframe');
  f.style.cssText = 'width:390px;height:900px;border:0'; f.src = new URLSearchParams(location.search).get('u');
  document.body.append(f);
  f.onload = () => setTimeout(() => { const d = f.contentDocument.documentElement;
    const pre = document.createElement('pre'); pre.id = 'w'; pre.textContent = 'scrollWidth=' + d.scrollWidth + ' clientWidth=' + d.clientWidth; document.body.prepend(pre); }, 1500);
}

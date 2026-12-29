'use strict';
(() => {
  const {t, node: el, request, ui} = Nod;
  const app = document.querySelector('#app'), dialog = document.querySelector('#dialog');
  let pages = [], filter = '', term = '', selected = 'active';
  const byId = id => document.getElementById(id);
  const api = id => '/api/pages/' + encodeURIComponent(id);
  const open = id => '/p/' + encodeURIComponent(id);
  function notice(msg) {
    const b = byId('toast'); b.hidden = false; b.textContent = msg;
    clearTimeout(notice.timer); notice.timer = setTimeout(() => b.hidden = true, 6000);
  }
  function button(label, cls, action) {
    const b = el('button', cls, label); b.type = 'button';
    b.onclick = async () => {
      b.disabled = true;
      try { await action(); }
      catch (err) {
        if (dialog.open) byId('dialogError').textContent = err.message;
        else notice(err.message);
      } finally { b.disabled = false; }
    };
    return b;
  }
  function link(label, cls, href) {
    const l = el('a', cls, label); l.href = href; return l;
  }
  function field(label, child) {
    const l = el('label', 'field', label); child.setAttribute('aria-label', label); l.append(child); return l;
  }
  function select(options, value) {
    const s = el('select', 'control');
    for (const [v, text] of options) s.add(new Option(text, v));
    s.value = value;
    return s;
  }
  function modal(title) {
    dialog.replaceChildren();
    const head = el('div', 'spread'), body = el('div', 'stack'), error = el('div', 'errline');
    error.id = 'dialogError'; error.setAttribute('role','alert');
    const h = el('h2', '', title); h.id = 'dialogTitle'; dialog.setAttribute('aria-labelledby', h.id);
    head.append(h, button('Close', 'quiet', () => dialog.close()));
    dialog.append(head, body, error);
    if (!dialog.open) dialog.showModal();
    return body;
  }
  function projects() {
    return [...new Set(pages.map(p => p.project).filter(Boolean))].sort();
  }
  function memoryPanel(rows, project) {
    const box = el('details','memory'), title = el('summary'), list = el('div','stack');
    box.append(title,el('p','note','Only confirmed preferences reach your agent. They never grant permission.'),list);
    let limit = 20;
    function renderRows() {
      const shown = rows.filter(r=>!project.value || project.value === r.project);
      const pending = shown.filter(r=>r.status==='pending').length;
      title.textContent = 'Project memory' + ' · ' + shown.length +
        (pending ? ' · To review ' + pending : '');
      list.replaceChildren();
      if (!shown.length) list.append(el('p','note','When sending answers, select the memory checkbox to review suggestions here.'));
      for (const row of shown.slice(0,limit)) {
        const card = el('article','memoryRow'), actions = el('div','memoryActions');
        const status = {pending:'Review',active:'Active',paused:'Paused'};
        const info = el('small','subtle',row.project+' · '+new Date(row.at).toLocaleDateString('en'));
        const text = el('b','',row.text);
        const change = async (action,value) => {
          const result = await request('/api/memory','POST',{id:row.id,revision:row.revision,action,text:value});
          rows = result.items; renderRows();
        };
        const toggle = row.status==='active' ? button('Pause','quiet',()=>change('pause')) :
          button(row.status==='pending'?'Remember':'Enable','quiet',()=>change('approve'));
        const cancel = () => button('Cancel','quiet',renderRows);
        const edit = button('Edit','quiet',()=>{
          const area = el('textarea','control'); area.rows=3; area.maxLength=1000; area.value=row.text;
          area.setAttribute('aria-label','Preference');
          text.replaceWith(area);
          actions.replaceChildren(button('Save','quiet',()=>change('edit',area.value)),cancel());
          card.insertBefore(el('small','note','Edits become guidance only. The question can appear again.'),actions);
          area.focus();
        });
        const remove = button('Delete','quiet danger',()=>{
          actions.replaceChildren(button('Confirm deletion','quiet danger',()=>change('delete')),cancel());
        });
        actions.append(toggle,edit,remove);
        card.append(info,el('span','tag',status[row.status]),text,el('small','note',row.match ?
          'Skip exact repeats outside Detailed mode' :
          'Guidance for your agent'),actions);
        list.append(card);
      }
      if (shown.length > limit) list.append(button('Show more','quiet',()=>{
        limit += 20; renderRows();
      }));
    }
    project.addEventListener('change',()=>{limit=20;renderRows();});
    renderRows();
    return box;
  }
  async function settings(showMemory=false) {
    const body = modal('Preferences');
    const rows = (await request('/api/memory')).items;
    const names = [...new Set([...projects(), ...rows.map(r=>r.project)])].sort();
    const project = select([['','All projects · defaults'], ...names.map(p=>[p,p])], filter);
    const memory = memoryPanel(rows,project);
    memory.open = showMemory;
    const level = select([['beginner','Plain language · everyday examples'],
      ['builder','Practical · product details'],
      ['expert','Technical · implementation details']],'beginner');
    const mode = select([['autonomous','Autonomous · only key decisions'],
      ['balanced','Balanced · features, design and risks'],
      ['detailed','Detailed · review most decisions']], 'balanced');
    const theme = select([['light','Light'],['dark','Dark'],['auto','System']],ui.theme);
    const note = el('textarea','control'); note.rows = 4; note.maxLength = 3000;
    note.placeholder = 'Prefer free tools. Explain costs before adding a service.';
    const path = () => '/api/preferences?project=' + encodeURIComponent(project.value);
    const save = button('Save settings', 'btn solid', async () => {
      await request(path(), 'PUT', {level: level.value, mode: mode.value, preferences: note.value, theme: theme.value});
      if (project.value) { dialog.close(); notice('Project preferences saved'); }
      else location.reload();
    });
    async function read() {
      const expected = path(); save.disabled = true;
      const data = await request(expected);
      if (expected !== path()) return;
      level.value = data.level; mode.value = data.mode; note.value = data.preferences; theme.value = data.theme;
      theme.parentElement.hidden = !!project.value;
      save.disabled = false;
    }
    project.onchange = () => read().catch(e => byId('dialogError').textContent = e.message);
    body.append(field('Project',project), memory,
      field('Explanations',level), field('When should the agent ask?', mode),
      field('Preferences shared with your agent',note),
      el('small','note','The agent reads this before asking. Leave out passwords and private keys.'),
      field('Theme',theme),save);
    await read();
    const toggle = button(ui.pilot ? 'Use the classic editor' :
      'Use the new editor','btn plain',async ()=>{
      await request('/api/editor','PUT',{enabled:!ui.pilot});
      location.assign('/');
    });
    body.prepend(toggle, el('small','note','Changes the inbox and new pages on all devices. Existing links keep their editor.'));
  }
  async function demo() { location.assign(open((await request('/api/demo','POST',{})).id)); }
  function threadUrl(u) {
    try {const x = new URL(u); return x.protocol === 'https:' && x.hostname === 'claude.ai' ? x.href : null;} catch { return null; }
  }
  function row(p) {
    const card = el('div','entry');
    const a = link('','entryMain',open(p.id));
    const text = el('div','entryText');
    const time = new Intl.DateTimeFormat('en', {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'}).format(new Date(p.updated));
    text.append(el('span','subtle',[p.project, time, p.demo ? 'Demo' : p.decisions ? '' : 'Classic'].filter(Boolean).join(' · ')),el('b','',p.title));
    let state = p.answered + ' / ' + p.total;
    if (p.status === 'archived') state = 'Archived';
    else if (p.delivery === 'received') state = 'Received';
    else if (p.delivery === 'sent') state = p.demo ? 'Demo complete' : 'Sent';
    a.append(text,el('span','pill '+p.delivery,state));
    const menu = button('•••','quiet more', () => {
      const body = modal(p.title), thread = threadUrl(p.thread_url);
      if (thread) body.append(link('Open conversation','btn plain',thread));
      const archived = p.status === 'archived';
      body.append(button(archived ? 'Restore' : 'Archive', 'btn plain',async () => {
        await request(api(p.id)+(archived ? '/reopen':'/archive'),'POST',{}); dialog.close(); await refresh();
      }),link('All versions and attachments (ZIP)','btn plain',api(p.id)+'/export'),
      link('Export page and answers (JSON)','btn plain',api(p.id)+'/state'));
      body.querySelector('a[href$="/state"]').download = p.id+'.json';
    });
    menu.setAttribute('aria-label','Manage '+p.title); card.append(a,menu); return card;
  }
  function render() {
    const list = byId('list'); list.replaceChildren();
    const visible = pages.filter(p => (!filter || filter===p.project) && [p.title,p.project].join(' ').toLowerCase().includes(term.toLowerCase()));
    const active = visible.filter(p=>p.status !== 'archived' && p.delivery==='draft');
    const sent = visible.filter(p=>p.status !== 'archived' && p.delivery!=='draft');
    const archive = visible.filter(p=>p.status==='archived');
    const tabs = el('div','tabs inboxTabs');
    for (const [key,label,rows] of [['active','To decide',active],['sent','Sent',sent],['archive','Archive',archive]]) {
      const tab = button(label+' '+rows.length,'quiet',()=>{selected=key;render();});
      tab.setAttribute('aria-pressed',String(selected===key)); tabs.append(tab);
    }
    if (pages.length) list.append(tabs);
    const rows = {active,sent,archive}[selected];
    for (const p of rows) list.append(row(p));
    if (!rows.length) {
      const empty = el('section','empty');
      empty.append(el('div','stamp','✓'), el('h2','',!pages.length?'Make your first decision':'Nothing here right now'),
        el('p','note', !pages.length?'Compare two booking screens and try a recommendation. No agent or payment needed.':'New decisions will appear in your inbox.'));
      if (!pages.length) empty.append(button('Try a 3-question demo →','btn solid',demo));
      list.append(empty);
    }
  }
  async function refresh() {
    const data = await request('/api/pages');
    if (JSON.stringify(data.pages) === JSON.stringify(pages) && byId('list').childNodes.length) return;
    pages = data.pages;
    byId('filters').hidden = !pages.length;
    byId('demoBtn').hidden = !pages.length;
    const project = select([['','All projects'], ...projects().map(p=>[p,p])],filter);
    project.setAttribute('aria-label','Project'); project.onchange=()=>{filter=project.value;render();};
    byId('filters').lastChild.replaceWith(project); filter=project.value;
    render();
  }
  async function start() {
    await Nod.ready;
    document.title = 'Inbox · Nod';
    app.replaceChildren();
    const head = el('header','topline'), actions = el('div','actions');
    actions.append(button('Settings','quiet',settings));
    head.append(Nod.brand(),actions);
    const list = el('main','stack'); list.id='list';
    const filters = el('div','filters'); filters.id = 'filters';
    const query = el('input','control'); query.type='search'; query.placeholder = 'Search decisions';
    query.setAttribute('aria-label',query.placeholder); query.oninput=()=>{term=query.value;render();};
    filters.append(query,el('span'));
    const title = el('div','spread'); title.append(el('h1','','Inbox'));
    const demoBtn = button('Try demo','quiet',demo);
    demoBtn.id='demoBtn';
    const foot = el('footer','spread');
    foot.append(el('small','subtle','nod'), demoBtn);
    app.append(head,title,filters,list,foot);
    const error = el('p','errline'); app.append(error);
    const load = () => refresh().then(()=>error.textContent='').catch(e=>error.textContent=e.message);
    await load();
    if (location.hash === '#memory') {
      history.replaceState(null,'',location.pathname);
      await settings(true);
    }
    setInterval(()=>{if(!document.hidden && !dialog.open) load();},12000);
    document.addEventListener('visibilitychange',()=>{if(!document.hidden)load();});
  }
  start();
})();

"use strict";
(() => {
  const lessons = window.PS1_LESSONS;
  const tools = window.PS1_TOOL_INDEX || [];
  const guides = window.PS1_GUIDE_INDEX || [];
  const synonyms = window.PS1_TOOL_SYNONYMS || [];
  const docSearch = window.PS1_DOC_SEARCH;
  const firstLesson = lessons.find(l=>l.id==='outdoor-area') || lessons[0];
  // Numbers follow the sidebar's reading order; the Start group is unnumbered.
  const startIds = new Set(((window.PS1_LESSON_GROUPS||[]).find(g=>g[0]==='start')||[,,[]])[2]);
  const sequence = (window.PS1_LESSON_GROUPS||[]).flatMap(g=>g[2]).filter(id=>!startIds.has(id));
  const lessonNumber = l => String(sequence.indexOf(l.id)+1).padStart(2,'0');
  const moreLabs = window.PS1_MORE_LABS || {};
  const $ = (s, root = document) => root.querySelector(s);
  const $$ = (s, root = document) => [...root.querySelectorAll(s)];
  const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  // Step text is a sentence or two, or (for a step with several actions) its own paragraphs and list.
  const textBlock = s => /<(p|ol|ul)/.test(s) ? `<div class="step-body">${s}</div>` : `<p>${s}</p>`;
  const fmt = n => Number(n).toLocaleString('en', {maximumFractionDigits:2});
  const unitText = (n,unit='') => Number(n)===1 && unit===' tiles'?' tile':unit;
  let saved = {}, storageOK = true;
  try { saved = JSON.parse(localStorage.getItem('ps1-interactive-297') || '{}') || {}; } catch { storageOK = false; }
  const done = new Set(Array.isArray(saved.done) ? saved.done.filter(id => lessons.some(l => l.id === id)) : []);
  let current = firstLesson, currentTool = null, step = 0, labState = {};
  const defaults = {
    wall:{height:5,base:0,thickness:0.7}, mountain:{ledge:1.5,back:4,lean:10,side:'right'},
    terrace:{stage:0}, fill:{policy:'triangle',shape:'circle'}, rock:{amount:0.25,border:true,ports:true,roles:true},
    cave:{width:4,height:2.5,scale:1}, review:{width:4,threshold:2.5,version:'copy'},
    ...Object.fromEntries(Object.entries(moreLabs).map(([id,lab])=>[id,lab.defaults]))
  };
  const range = (key,label,min,max,value,stepSize=1,unit='') => `<label class="control" for="c-${key}"><span class="control-head"><span>${label}</span><output id="o-${key}" for="c-${key}">${fmt(value)}${unitText(value,unit)}</output></span><input id="c-${key}" data-control="${key}" type="range" min="${min}" max="${max}" step="${stepSize}" value="${value}" data-unit="${unit}"></label>`;
  const select = (key,label,opts,value) => `<label class="control" for="c-${key}"><span class="control-head">${label}</span><select id="c-${key}" data-control="${key}">${opts.map(([v,t])=>`<option value="${v}" ${v===value?'selected':''}>${t}</option>`).join('')}</select></label>`;
  const check = (key,label,value) => `<label class="check"><input type="checkbox" data-control="${key}" ${value?'checked':''}><span>${label}</span></label>`;
  const button = (action,label,cls='') => `<button data-action="${action}" class="${cls}">${label}</button>`;
  const line = (x1,y1,x2,y2,cls='wire') => `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" class="${cls}"/>`;
  const text = (x,y,t,cls='',anchor='start') => `<text x="${x}" y="${y}" class="${cls}" text-anchor="${anchor}">${esc(t)}</text>`;
  const circle = (x,y,r=5,cls='dot') => `<circle cx="${x}" cy="${y}" r="${r}" class="${cls}"/>`;
  const poly = (p,fill,cls='mesh') => `<polygon points="${p.map(p=>p.join(',')).join(' ')}" fill="${fill}" class="${cls}"/>`;
  const svg = (body,desc) => `<svg viewBox="0 0 580 330" role="img" aria-label="${esc(desc)}"><rect x="15" y="15" width="550" height="300" rx="6" fill="var(--diagram)"/>${body}</svg>`;
  const labHelpers = {range,select,check,button,line,text,circle,poly,svg,fmt};
  $('.version').textContent='Workshop '+window.PS1_WORKSHOP_META.version;
  const topbar = $('.topbar');
  const measureTopbar = () => document.documentElement.style.setProperty('--topbar-height', topbar.offsetHeight + 'px');
  measureTopbar();
  new ResizeObserver(measureTopbar).observe(topbar);
  function store() {
    try { localStorage.setItem('ps1-interactive-297', JSON.stringify({done:[...done],theme:document.documentElement.dataset.theme})); }
    catch { storageOK = false; }
  }
  $('#theme').addEventListener('click', store);
  const openForPrint = [];
  window.addEventListener('beforeprint', () => {$$('.all-steps').forEach(d=>{if(!d.open){d.open=true;openForPrint.push(d);}});});
  window.addEventListener('afterprint', () => {openForPrint.splice(0).forEach(d=>d.open=false);});
  $('#print').addEventListener('click', () => window.print());
  const routeLessons=(ids)=>ids.map(id=>lessons.find(l=>l.id===id)).filter(Boolean);
  $('#learning-routes').innerHTML=(window.PS1_LEARNING_ROUTES||[]).map(r=>`<div class="route-item"><h4>${esc(r.title)}</h4><p>${esc(r.why)}</p><ol>${routeLessons(r.lessons).map(l=>`<li><a href="#${l.id}">${esc(l.short)}</a></li>`).join('')}</ol></div>`).join('');
  $('.skip').addEventListener('click',e=>{e.preventDefault();$('#lesson').focus();$('#lesson').scrollIntoView({block:'start'});});
  const searchDialog = $('#search'), searchInput = $('#lesson-search');
  const searchResults = $('#search-results'), searchStatus = $('#search-status');
  let searchQuery = '', searchScope = 'all', searchOpener;
  const highlight = value => docSearch.highlight(value, searchQuery, synonyms);
  function lessonSummary(lesson) {
    const template = document.createElement('template');
    template.innerHTML = lesson.lead;
    const summary = template.content.textContent.trim();
    if (summary.length <= 150) return summary;
    const boundary = summary.lastIndexOf(' ', 150);
    return summary.slice(0, boundary > 0 ? boundary : 150) + '…';
  }
  const resultLimits = new Map();
  function openSearch(opener, query) {
    if (!searchDialog.open) {
      searchOpener = opener;
      searchDialog.showModal();
    }
    if (query !== undefined) {
      searchInput.value = query;
      setSearchScope('all');
      updateQuery();
    } else renderSearch();
    searchInput.focus();
  }
  function closeSearch(restoreFocus = false) {
    searchDialog.close();
    if (location.hash === '#search') {
      history.replaceState(null, '', '#' + (currentTool ? 'tool-' + currentTool.id : current.id));
    }
    if (restoreFocus) (searchOpener?.isConnected ? searchOpener : $('#open-search')).focus();
  }
  function updateQuery() {
    searchQuery = searchInput.value.trim();
    resultLimits.clear();
    renderSearch();
  }
  function setSearchScope(scope) {
    searchScope = scope;
    $$('[data-search-scope]').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.searchScope === scope));
    });
  }
  $$('[data-open-search]').forEach(button => button.addEventListener('click', () => openSearch(button)));
  $$('[data-search-scope]').forEach(button => button.addEventListener('click', () => {
    setSearchScope(button.dataset.searchScope);
    renderSearch();
  }));
  $('#close-search').addEventListener('click', () => closeSearch(true));
  searchDialog.addEventListener('cancel', event => { event.preventDefault(); closeSearch(true); });
  searchInput.addEventListener('input', updateQuery);
  // Escape on a search input can be consumed by the browser's clear action.
  searchInput.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || event.isComposing) return;
    event.preventDefault();
    closeSearch(true);
  });
  document.addEventListener('keydown', event => {
    if (event.key !== '/' || event.defaultPrevented || event.isComposing || event.repeat ||
        event.altKey || event.ctrlKey || event.metaKey || searchDialog.open ||
        event.target.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"])')) return;
    event.preventDefault();
    openSearch(document.activeElement);
  });
  searchResults.addEventListener('click', event => {
    const more = event.target.closest('[data-more]');
    if (more) {
      const kind = more.dataset.more, previous = resultLimits.get(kind) || 3;
      resultLimits.set(kind, previous + 10);
      renderSearch();
      $$(`[data-kind="${kind}"]`, searchResults)[previous].focus();
      return;
    }
    const link = event.target.closest('a[href^="#"]');
    if (!link || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    closeSearch();
    if (link.hasAttribute('data-browse-tools')) {
      $('#tools-az .tool-group summary')?.focus({preventScroll:true});
      $('#tools-az').scrollIntoView({block:'start'});
    } else if (location.hash === link.hash) $('#lesson').focus();
    else location.hash = link.hash;
  });
  const tagButtons = item => item.keywords?.length
    ? '<details class="search-tags"><summary>Search by tag</summary><div>' + item.keywords.map(tag =>
        `<button type="button" data-search-tag="${esc(docSearch.tagKey(tag))}" aria-label="Search tag: ${esc(tag)}">${esc(tag)}</button>`).join('') + '</div></details>' : '';
  $('#lesson').addEventListener('click', event => {
    const button = event.target.closest('[data-search-tag]');
    if (!button) return;
    openSearch(button, '#' + button.dataset.searchTag);
  });
  const panelGroup = tool => {
    const raw = (tool.where.find(path => path.startsWith('PS1 Tools ›')) || '').split(' › ')[1] || '';
    const cleaned = raw.replace(/\s*\([^)]*\)\s*$/, '').trim();
    return cleaned && cleaned !== 'panel lesson bookmark' && !cleaned.startsWith('?') ? cleaned : 'Shortcuts and other commands';
  };
  const toolGroups = new Map();
  for (const tool of tools) {
    const group = panelGroup(tool);
    if (!toolGroups.has(group)) toolGroups.set(group, []);
    toolGroups.get(group).push(tool);
  }
  $('#tools-az').innerHTML = '<h2 class="nav-heading">Tools A–Z</h2>' +
    [...toolGroups].sort(([a], [b]) => a.localeCompare(b, 'en')).map(([group, items]) =>
      `<details class="nav-group tool-group"><summary>${esc(group)}<span>${items.length}</span></summary>${items.map(tool =>
        `<a class="nav-link" href="#tool-${esc(tool.id)}"><span>${esc(tool.label)}</span></a>`).join('')}</details>`).join('');
  function renderSearch() {
    searchResults.hidden = !searchQuery;
    if (!searchQuery) {
      searchResults.replaceChildren();
      searchStatus.textContent = `${lessons.length} lessons · ${tools.length} tools · Tool Guide sections`;
      return;
    }
    const results = docSearch.search(searchQuery, {lessons, tools, guides, synonyms});
    const groups = [
      ['Lessons', 'lesson', results.lessons, l => '#' + l.id, l => l.short, lessonSummary],
      ['Tools', 'tool', results.tools, t => '#tool-' + t.id, t => t.label, t => t.summary],
      ['Guide', 'guide', results.guide, g => g.href, g => g.title, g => g.summary]
    ].filter(([, kind]) => searchScope === 'all' || searchScope === kind);
    // Put a directly named guide ahead of incidental matches buried in lesson prose.
    const topGuide = results.guide[0];
    const exactTopic = item => [item?.title, item?.short, ...(item?.keywords || [])]
      .some(value => value && docSearch.tagKey(value) === docSearch.tagKey(searchQuery));
    const lessonTitle = results.lessons[0]?.title || '';
    const startsWithTopic = docSearch.tagKey(lessonTitle).startsWith(docSearch.tagKey(searchQuery));
    if (searchScope === 'all' && exactTopic(topGuide) && !startsWithTopic) {
      groups.unshift(groups.pop());
    }
    const matching = groups.reduce((count, [, , items]) => count + items.length, 0);
    searchResults.innerHTML = matching ? groups.map(([title, kind, items, link, label, description]) => {
      if (!items.length) return '';
      const limit = resultLimits.get(kind) || 3;
      const links = items.slice(0, limit).map(item =>
        `<a class="search-hit" data-kind="${kind}" href="${esc(link(item))}"><strong>${highlight(label(item))}</strong><span>${highlight(description(item))}</span></a>`).join('');
      const more = items.length > limit
        ? `<button type="button" data-more="${kind}">More ${title.toLowerCase()} (${items.length - limit})</button>` : '';
      return `<section class="search-kind" aria-label="${title}"><h3>${title}</h3>${links}${more}</section>`;
    }).join('') : results.total
      ? '<p class="no-results">Choose All results to see matches of other types.</p>'
      : '<p class="no-results">No match. Try a simpler word, or <a href="#tools-az" data-browse-tools>browse Tools A–Z</a></p>';
    searchStatus.textContent = matching
      ? `${matching} ${matching === 1 ? 'match' : 'matches'}`
      : results.total ? `No matches in ${groups[0][0]}` : results.message;
  }
  function navigation() {
    const openGroups = new Set($$('#lessons .nav-group[open]').map(d=>d.dataset.group));
    const groups=window.PS1_LESSON_GROUPS;
    $('#lessons').innerHTML = groups.map(([id,title,ids])=>{
      const items=routeLessons(ids),active=!currentTool&&items.some(l=>l.id===current.id);
      if(!items.length)return '';
      return `<details class="nav-group" data-group="${id}" ${active||openGroups.has(id)?'open':''}><summary>${title}<span>${items.length}</span></summary>${items.map(l=>`<a class="nav-link" href="#${l.id}" ${!currentTool&&l.id===current.id?'aria-current="page"':''}><span class="nav-num">${startIds.has(l.id)?'•':lessonNumber(l)}</span><span>${l.short}</span>${done.has(l.id)?'<span class="nav-check" aria-label="Completed">✓</span>':''}</a>`).join('')}</details>`;
    }).join('');
    $$('#tools-az .nav-link').forEach(link => {
      if (currentTool && link.getAttribute('href') === '#tool-' + currentTool.id) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    });
    $('#progress').max = lessons.length;
    $('#progress').value = done.size;
    $('#progress-text').textContent = `${done.size} of ${lessons.length} explored`;
  }
  function inputCheck(lesson) {
    const c=lesson.preflight;
    if(!c)return '';
    return `<section class="input-check" aria-labelledby="input-check-title"><h4 id="input-check-title">Before you run the tool</h4><dl><dt>Mode & target</dt><dd>${esc(c.target)}</dd><dt>Select</dt><dd>${esc(c.selection)}</dd><dt>First settings</dt><dd>${esc(c.settings)}</dd></dl><p class="selection-reminder"><strong>Remember:</strong> ${esc(c.reminder)}</p><details class="operation-reminder"><summary>F9, repeats and saved checkpoints</summary><p>Use F9 immediately after a successful operation to compare its settings from the same input. Clicking a direct mesh builder again makes another edit. Use a named rebuild or bake-again workflow only as its lesson describes. Opening a checkpoint restores its saved mesh and selection, but not the previous session’s undo history or F9 panel.</p><p>Read the named settings each time: Blender can retain choices from an earlier attempt. After an operation, check which object, mode and elements are selected before starting the next one.</p></details></section>`;
  }
  // Optional real-result pictures: lesson.how (the idea, shown before the steps) and a step's 4th/5th entries.
  function stepFigure(image,alt) {
    return image?`<figure class="step-figure"><img src="../images/${image}" alt="${esc(alt||'')}" loading="lazy"></figure>`:'';
  }
  function howItWorks(lesson) {
    const h=lesson.how;
    if(!h)return '';
    return `<section class="how-it-works" aria-labelledby="how-title"><h3 id="how-title">How it works</h3>${h.text}${h.image?`<figure><img src="../images/${h.image}" alt="${esc(h.alt||'')}" loading="lazy">${h.caption?`<figcaption>${h.caption}</figcaption>`:''}</figure>`:''}</section>`;
  }
  function originCallout(lesson) {
    const b=lesson.origin;
    if(!b)return '';
    // A lesson's own creation steps replace the shared route for its group: showing both gave two different starts.
    const body=lesson.fromScratch?`<div class="from-scratch">${lesson.fromScratch}</div>`:`<dl class="origin-facts"><dt>Where</dt><dd>${esc(b.sidebar_tab)} &gt; ${esc(b.panel_path)}</dd><dt>Button</dt><dd>${esc(b.button_label)}</dd><dt>Mode</dt><dd>${esc(b.mode_required)}</dd></dl><p>${esc(b.blank_scene_tip)}</p>`;
    return `<details class="ps1-origin-callout"><summary>Optional: start from a blank scene</summary>${body}</details>`;
  }
  function renderTool(focus=false) {
    const tool = currentTool;
    document.title = `${tool.label} · PS1 Level Tools ${window.PS1_WORKSHOP_META.version}`;
    navigation();
    $('#lesson').innerHTML = `<article class="tool-card" id="tool-${esc(tool.id)}">
      <p class="eyebrow">TOOL REFERENCE</p><h2>${esc(tool.label)}</h2>
      <p class="lead">${esc(tool.summary)}</p>
      ${tagButtons(tool)}
      <dl class="tool-facts"><dt>Where</dt><dd>${tool.where.map(esc).join('<br>')}</dd>
      <dt>Works in</dt><dd>${tool.mode.map(esc).join('<br>') || 'See the Tool Guide'}</dd>
      <dt>Needs</dt><dd>${tool.needs.length ? `<ul>${tool.needs.map(need => `<li>${esc(need)}</li>`).join('')}</ul>` : 'No special selection requirements listed.'}</dd></dl>
      ${tool.details ? `<section class="tool-details"><h3>More detail</h3><p>${esc(tool.details)}</p></section>` : ''}
      ${tool.references?.length ? `<section class="tool-details"><h3>Quick reference</h3><ul>${tool.references.map(r => `<li><a href="${esc(r.href)}">${esc(r.title)}</a></li>`).join('')}</ul></section>` : ''}
      <section class="tool-learn"><h3>${tool.lesson_status==='reference'?'Reference':'Learn it'}</h3>${tool.taught.length
        ? `<ul>${tool.taught.map(lesson => `<li><a href="${esc(lesson.href)}">${esc(lesson.title)}</a></li>`).join('')}</ul>`
        : tool.lesson_status==='reference'
          ? `<p>${esc(tool.lesson_note)} Read the <a href="${esc(tool.guide)}">Tool Guide</a>.</p>`
          : tool.lesson_status==='deferred'
            ? `<p>Lesson deferred. ${esc(tool.lesson_note)} See the <a href="${esc(tool.guide)}">Tool Guide</a>.</p>`
            : `<p>No lesson yet — see the <a href="${esc(tool.guide)}">Tool Guide</a>.</p>`}
        ${tool.taught.length ? `<p><a href="${esc(tool.guide)}">Find this button in the Tool Guide →</a></p>` : ''}</section></article>`;
    if (focus) $('#lesson').focus({preventScroll:true});
  }
  function render(focus=false) {
    const ordered=routeLessons(window.PS1_LESSON_GROUPS.flatMap(g=>g[2]));
    const next = ordered[(ordered.indexOf(current)+1)%ordered.length];
    document.title = `${current.short} · PS1 Level Tools ${window.PS1_WORKSHOP_META.version}`;
    navigation();
    $('#lesson').innerHTML = `
      <div class="meta"><span>${startIds.has(current.id)?'START HERE':`LESSON ${lessonNumber(current)} / ${String(sequence.length).padStart(2,'0')}`}</span><span class="mode">${current.mode}</span><span>${current.time}</span><span>Workshop ${window.PS1_WORKSHOP_META.version}</span></div>
      <h2>${current.title}</h2><p class="lead">${current.lead}</p>
      ${tagButtons(current)}
      ${howItWorks(current)}
      <section class="lab" aria-labelledby="lab-title"><div class="lab-heading"><div><h3 id="lab-title">${current.labTitle||(current.labNote?'Explore the real geometry':'Try the idea')}</h3><p>${current.controls}</p></div><button id="reset-lab">Reset demo</button></div><div class="lab-body"><div class="diagram-wrap"><div class="graphic" id="graphic"></div><p class="diagram-note">${current.labNote||'Interactive teaching diagram · not a Blender preview'}</p></div><div class="lab-controls" id="controls"></div></div><div class="lab-status" id="lab-status" aria-live="polite" aria-atomic="true"></div></section>
      <p class="takeaway"><strong>Key idea</strong>${current.takeaway}</p>
      <section aria-labelledby="steps-title"><div class="section-head"><h3 id="steps-title">Now try it in Blender</h3><span>${current.steps.length} steps</span></div><p class="start">${current.start}</p>${inputCheck(current)}${current.practice||current.file?`<a class="file-link" href="${current.practice||'../../tutorials/'+current.file}" download>↓ ${esc(current.practiceLabel||'Practice file')} · ${esc((current.practice||current.file).split('/').pop())}</a>`:'<p class="file-note">Use a saved copy of your own mesh for this exercise.</p>'}${originCallout(current)}<div class="stepper"><nav class="step-tabs" aria-label="Lesson steps">${current.steps.map((s,i)=>`<button class="step-tab" data-step="${i}"><span>${String(i+1).padStart(2,'0')}</span>${s[0]}</button>`).join('')}</nav><div class="step-content" id="step-content"></div></div></section>
      ${current.checkpoints?`<section class="checkpoints" aria-label="Lesson checkpoints"><h3>Pick up from a checkpoint</h3><p>Open in Blender and Save As. Each file has the next selection prepared; it does not contain a saved undo history.</p><div class="checkpoint-grid">${current.checkpoints.map(([label,href,detail])=>`<a href="${href}" download><strong>↓ ${label}</strong><span>${detail}</span></a>`).join('')}</div></section>`:''}
      ${current.extra||''}
      ${routeLessons(current.related||[]).length?`<aside class="related-lessons" aria-label="Related lessons"><strong>Related lessons</strong><div>${routeLessons(current.related).map(l=>`<a href="#${l.id}">${esc(l.short)} →</a>`).join('')}</div></aside>`:''}
      <div class="resources"><details><summary>${current.image?'Reference illustration':'Detailed tool reference'}</summary>${current.image?`<figure><img src="../images/${current.image}" alt="${esc(current.caption)}" loading="lazy"><figcaption>${current.caption}</figcaption></figure>`:'<p>The interactive diagram illustrates the idea. Use the original guide for the tool reference and inspect the actual result in Blender.</p>'}<p style="margin-top:12px"><a href="../${current.source}">Read the detailed reference ↗</a></p></details><details><summary>If the result looks wrong</summary>${current.trouble.map(([a,b])=>`<div class="trouble-item"><h4>${a}</h4>${textBlock(b)}</div>`).join('')}</details></div>
      <section class="quiz" aria-labelledby="quiz-title"><p class="eyebrow">CHECK YOUR UNDERSTANDING</p><h3 id="quiz-title">${current.quiz.q}</h3><div class="quiz-options">${current.quiz.options.map((v,i)=>`<button data-answer="${i}" aria-pressed="false">${v}</button>`).join('')}</div><div class="quiz-feedback" id="quiz-feedback" role="status"></div></section>
      <div class="lesson-footer"><div><button class="complete ${done.has(current.id)?'':'primary'}" id="complete" aria-pressed="${done.has(current.id)}">${done.has(current.id)?'✓ Marked as explored':'Mark as explored'}</button><p class="storage-note">${storageOK?'Progress is saved in this browser when storage is available.':'Browser storage is unavailable; progress lasts for this session.'}</p></div><a class="next-lesson" href="#${next.id}">${next===firstLesson?'Back to the first lesson':'Next: '+next.short} →</a></div>
      <details class="all-steps"><summary>All steps on one page</summary><ol>${current.steps.map(([a,b,c,image,alt])=>`<li><strong>${a}</strong>${textBlock(b)}${stepFigure(image,alt)}<p><em>Check:</em> ${c}</p></li>`).join('')}</ol></details>
      <p class="sources"><a href="read.html#${current.id}">Read these same steps without interactions</a> · Based on the shipped guides and operator labels for ${window.PS1_WORKSHOP_META.version}. <a href="../${current.source}">Reference details</a> · <a href="../TOOL_GUIDE.html">Tool reference</a>. Diagrams simplify geometry; inspect actual output in Blender.</p>`;
    mountLab(); renderStep();
    $('#reset-lab').addEventListener('click',()=>{labState=structuredClone(defaults[current.lab]);mountLab();});
    $$('.step-tab').forEach(b=>b.addEventListener('click',()=>setStep(Number(b.dataset.step))));
    $$('[data-answer]').forEach(b=>b.addEventListener('click',()=>{
      $$('[data-answer]').forEach(x=>x.setAttribute('aria-pressed',String(x===b)));
      const correct=Number(b.dataset.answer)===current.quiz.answer;
      $('#quiz-feedback').classList.toggle('correct',correct);
      $('#quiz-feedback').textContent=(correct?'Exactly. ':'Try again. ')+(correct?current.quiz.why:'Think about the distinction highlighted above.');
    }));
    $('#complete').addEventListener('click',()=>{
      if(done.has(current.id))done.delete(current.id);else done.add(current.id);store();navigation();
      $('#complete').textContent=done.has(current.id)?'✓ Marked as explored':'Mark as explored';
      $('#complete').setAttribute('aria-pressed',String(done.has(current.id)));$('#complete').classList.toggle('primary',!done.has(current.id));
      $('.storage-note').textContent=storageOK?'Progress is saved in this browser when storage is available.':'Browser storage is unavailable; progress lasts for this session.';
    });
    if(focus)$('#lesson').focus({preventScroll:true});
  }
  function renderStep() {
    const [title,body,result,image,alt]=current.steps[step];
    $$('.step-tab').forEach((b,i)=>{if(i===step)b.setAttribute('aria-current','step');else b.removeAttribute('aria-current');});
    $('#step-content').innerHTML=`<h4>${step+1}. ${title}</h4>${textBlock(body)}${stepFigure(image,alt)}<div class="expect"><strong>What you should see</strong>${result}</div><div class="step-arrows"><button id="previous-step" ${step===0?'disabled':''}>← Previous</button><button id="next-step" ${step===current.steps.length-1?'disabled':''}>Next step →</button></div>`;
    $('#previous-step').onclick=()=>setStep(step-1);$('#next-step').onclick=()=>setStep(step+1);
  }
  function setStep(index) {
    step=index;renderStep();
    if(current.lab==='terrace'){labState.stage=Math.min(step,4);mountLab();}
    $('#step-content').setAttribute('tabindex','-1');
    $('#step-content').focus({preventScroll:true});
  }
  function mountLab() {
    const s=labState; let html='';
    switch(current.lab){
      case 'wall':html=range('height','Point height',1,7,s.height,.5,' tiles')+range('base','Point base elevation',0,2,s.base,.25,' tiles')+range('thickness','Wall thickness',.25,1.5,s.thickness,.05,' tiles');break;
      case 'mountain':html=range('ledge','Ledge depth',.5,3,s.ledge,.25,' tiles')+range('back','Back slope depth',1,6,s.back,.5,' tiles')+range('lean','Cliff lean',0,30,s.lean,1,'°')+select('side','Terrain extends',[['right','Right of this guide'],['left','Left of this guide']],s.side);break;
      case 'terrace':html=select('stage','Build stage',[['0','1 · Quad Fill'],['1','2 · Paved rim'],['2','3 · Cliff + ledge'],['3','4 · Doorway'],['4','5 · Raised centre']],String(s.stage))+'<p class="control-help">Purple outlines mark the region to work on. This reduced schematic illustrates the sequence; use the 12 × 12 checkpoint for the documented face counts.</p>';break;
      case 'fill':html=select('policy','Odd Count',[['triangle','One Triangle'],['split','Split Border Edge'],['merge','Merge Border Edge']],s.policy)+select('shape','Explore the outline',[['circle','15-point circle'],['concave','Concave outline']],s.shape)+'<p class="control-help">The border example isolates Odd Count. Border Vertices and Method can also affect the final topology.</p>';break;
      case 'rock':html=range('amount','Illustrated amount',0,.5,s.amount,.05,' tiles')+`<div>${check('border','Pin Patch Borders',s.border)}${check('ports','Pin Connection Ports',s.ports)}${check('roles','Protect Surface Roles',s.roles)}</div><p class="control-help">Outlined circles = pinned. Solid points = free to move. This example has a port on its left interior.</p>`;break;
      case 'cave':html=range('width','Point width',2,8,s.width,.5,' tiles')+range('height','Point height',1,5,s.height,.5,' tiles')+range('scale','Alt+S size factor',.5,1.5,s.scale,.1,'×')+'<p class="control-help">The size factor is a teaching comparison, not an extra add-on setting. It multiplies both dimensions.</p>';break;
      case 'review':html=range('width','Rectangle width',1,5,s.width,.25,' units')+range('threshold','Edge Ratio Above',1,4,s.threshold,.25)+'<p class="control-help">Height stays at 1 unit. The check compares the longest and shortest world-space edges; it is not a UV-stretch test.</p>';break;
      default: if(moreLabs[current.lab])html=moreLabs[current.lab].controls(s,labHelpers);
    }
    $('#controls').innerHTML=html;
    $$('[data-control]',$('#controls')).forEach(input=>{
      input.addEventListener('input',()=>{
        const key=input.dataset.control;
        labState[key]=input.type==='checkbox'?input.checked:input.type==='range'?Number(input.value):input.value;
        const extra=moreLabs[current.lab];
        if(extra?.changed)extra.changed(labState,key);
        if(extra&&input.tagName==='SELECT'){
          const focusId=input.id;mountLab();document.getElementById(focusId)?.focus({preventScroll:true});return;
        }
        const out=$(`#o-${key}`);if(out)out.textContent=fmt(labState[key])+unitText(labState[key],input.dataset.unit);
        updateLab();
      });
    });
    $$('[data-action]',$('#controls')).forEach(b=>b.addEventListener('click',()=>{
      const a=b.dataset.action;
      if(moreLabs[current.lab]?.action){
        moreLabs[current.lab].action(s,a);mountLab();$(`[data-action="${a}"]`)?.focus({preventScroll:true});return;
      }
      updateLab();
    }));
    updateLab();
  }
  function updateLab() {
    const s=labState;let graphic='',status='';
    if(current.lab==='wall'){
      const xs=[95,187,279,371,463], factor=[0,.45,1,.45,0];
      const bs=factor.map(f=>f*s.base), hs=factor.map(f=>3+(s.height-3)*f);
      const p=(i,z,back=false)=>[xs[i]+(back?s.thickness*29:0),274-z*25-(back?s.thickness*17:0)];
      let g=line(55,284,530,284)+text(58,304,'ground reference','minor');
      for(let i=3;i>=0;i--){
        g+=poly([p(i,bs[i]+hs[i],true),p(i+1,bs[i+1]+hs[i+1],true),p(i+1,bs[i+1]+hs[i+1]),p(i,bs[i]+hs[i])],'var(--rock)');
        for(let row=0;row<3;row++)g+=poly([p(i,bs[i]+hs[i]*row/3),p(i+1,bs[i+1]+hs[i+1]*row/3),p(i+1,bs[i+1]+hs[i+1]*(row+1)/3),p(i,bs[i]+hs[i]*(row+1)/3)],'var(--rock-dark)');
      }
      for(let i=0;i<5;i++)g+=circle(...p(i,bs[i]),i===2?7:4);
      const top=p(2,bs[2]+hs[2]),base=p(2,bs[2]);
      g+=line(top[0],top[1]-9,top[0],base[1],'selected');
      g+=text(top[0]+12,top[1]-15,`${fmt(s.height)} tiles above base`)+text(base[0]+10,base[1]+22,`base +${fmt(s.base)}`,'minor');
      g+=text(43,45,'Height ≠ elevation')+text(43,66,`Whole-wall thickness: ${fmt(s.thickness)} tiles`,'minor');
      graphic=svg(g,`Wall with selected centre point ${s.height} tiles tall, base ${s.base} tiles above ground, thickness ${s.thickness} tiles.`);
      status=`The centre top is ${fmt(Number(s.height)+Number(s.base))} tiles above the ground reference: ${fmt(s.base)} base elevation + ${fmt(s.height)} wall height. The purple point marks the guide’s base.`;
    }
    if(current.lab==='mountain'){
      const h=5,lean=Math.tan(s.lean*Math.PI/180), a=lean*h*.45,b=a+s.ledge,c=b+lean*h*.43,d=c+1,e=d+s.back;
      const map=(x,z)=>[s.side==='right'?115+x*30:465-x*30,266-z*35];
      const pts=[[0,0],[a,2.25],[b,2.25],[c,4.4],[d,5],[e,0]];
      let g=poly(pts.map(([x,z])=>map(x,z)),'var(--rock)');
      g+=line(...map(-2.3,0),...map(0,0),'selected');
      g+=line(...map(a,2.25),...map(b,2.25),'selected');
      g+=circle(...map(0,0),6);
      g+=text(290,46,'Mountain cross-section','','middle');
      g+=text(...map(-.1,-.65),'guide foot','minor','middle');
      g+=text(...map((a+b)/2,2.65),'ledge','',s.side==='right'?'start':'end');
      g+=text(...map(d,5.4),'ridge','','middle');
      g+=text(...map((d+e)/2,2.8),'back slope','','middle');
      g+=text(...map(-1.3,.35),'floor','minor','middle');
      graphic=svg(g,`Mountain section with ${s.ledge} tile ledge, ${s.back} tile back slope and ${s.lean} degree cliff lean. The bulk is on the ${s.side}.`);
      status=`A ${fmt(s.ledge)}-tile shelf and ${fmt(s.back)}-tile back slope occupy space ${s.side==='right'?'to the right':'to the left'} of this drawn guide. Here the illustrated floor is on the opposite side. In Blender, Right / Left is relative to point order, not a fixed world axis.`;
    }
    if(current.lab==='terrace'){
      const stage=Number(s.stage),p=(x,y,z=0)=>[284+(x-y)*34,68+(x+y)*14-z*22];let g='';
      const face=(ps,fill,cls='mesh')=>poly(ps.map(v=>p(...v)),fill,cls);
      if(stage>=2){g+=face([[-.5,-.5,-2],[6.5,-.5,-2],[6.5,6.5,-2],[-.5,6.5,-2]],'var(--grass)');}
      for(let y=0;y<6;y++)for(let x=0;x<6;x++){
        const edge=x===0||y===0||x===5||y===5;
        g+=face([[x,y,0],[x+1,y,0],[x+1,y+1,0],[x,y+1,0]],stage>=1&&edge?'var(--rock)':'var(--grass)');
      }
      if(stage>=2){
        for(let i=0;i<6;i++)for(let row=0;row<2;row++){
          g+=face([[6,i,-row],[6,i+1,-row],[6,i+1,-row-1],[6,i,-row-1]],'var(--rock)');
          g+=face([[i,6,-row],[i+1,6,-row],[i+1,6,-row-1],[i,6,-row-1]],'var(--rock-dark)');
        }
      }
      if(stage>=3){g+=face([[2,6,-.7],[4,6,-.7],[4,6,-2],[2,6,-2]],'var(--ink)');g+=face([[2,6,-2],[4,6,-2],[4,5.3,-2],[2,5.3,-2]],'var(--rock)');}
      if(stage>=4){
        g+=face([[2,4,0],[4,4,0],[4,4,1],[2,4,1]],'var(--rock-dark)');g+=face([[4,2,0],[4,4,0],[4,4,1],[4,2,1]],'var(--rock)');
        for(let y=2;y<4;y++)for(let x=2;x<4;x++)g+=face([[x,y,1],[x+1,y,1],[x+1,y+1,1],[x,y+1,1]],'var(--grass)');
      }
      const outline=stage===3?[[2,6,-.7],[4,6,-.7],[4,6,-2],[2,6,-2]]:stage===4?[[2,2,1],[4,2,1],[4,4,1],[2,4,1]]:[[0,0,0],[6,0,0],[6,6,0],[0,6,0]];
      g+=face(outline,'none','selected');g+=text(40,46,['Fill the selected face','Pave the outer strip','Use the outline as the cliff top','Select two lower wall faces','Raise a central face patch'][stage]);
      graphic=svg(g,`Build stage ${stage+1}: ${['Quad Fill grid','Paved outer rim','Cliff down with grass ledge','Doorway through lower wall','Raised centre'][stage]}. Purple marks the working region.`);
      status=[
        'The real checkpoint becomes a 12 × 12 grid (144 quads). Border points give later walls useful spacing.',
        'Rim Cap cuts a paved strip into the existing ground. It is more than an extra disconnected object around the edge.',
        'Faces selected? Wall from Edges uses their outline. Down places the cliff below those edges and adds the chosen far ledge.',
        'Cut Opening can meet a wall’s open foot, or its open top as a roofless doorway. An open side is refused; Arch and Cave Mouth still need wall above them.',
        'Raise Terrace moves the selected top patch and creates its side wall. The ground and raised region remain connected.'
      ][stage];
    }
    if(current.lab==='fill'){
      let n=s.policy==='split'?16:s.policy==='merge'?14:15;
      const boundary=Array.from({length:15},(_,i)=>{const a=-Math.PI/2+i*Math.PI*2/15;const r=s.shape==='concave'&&i>2&&i<7?48:104;return[290+Math.cos(a)*r,167+Math.sin(a)*r];});
      let points=boundary.map(p=>[...p]);
      const lengths=boundary.map((p,i)=>Math.hypot(p[0]-boundary[(i+1)%15][0],p[1]-boundary[(i+1)%15][1]));
      const target=s.policy==='split'?Math.max(...lengths):Math.min(...lengths);
      const edge=lengths.findIndex(n=>Math.abs(n-target)<0.00001),next=(edge+1)%15;
      const midpoint=[(boundary[edge][0]+boundary[next][0])/2,(boundary[edge][1]+boundary[next][1])/2];
      let changed=-1;
      if(s.policy==='split'){changed=edge+1;points.splice(changed,0,midpoint);}
      if(s.policy==='merge'){points[edge]=midpoint;points.splice(next,1);changed=next===0?edge-1:edge;}
      let g=poly(points,'var(--accent-soft)');
      points.forEach((p,i)=>{g+=circle(...p,i===changed?8:4);});
      if(s.policy==='triangle')g+=text(290,170,'Keep the odd border','','middle');
      else g+=text(290,170,s.policy==='split'?'Add one point':'Merge two ends','','middle');
      g+=text(45,45,`${n} boundary vertices`)+text(290,306,'Boundary-only schematic · interior fill intentionally omitted','minor','middle');
      if(s.policy==='split'){g+=line(...boundary[edge],...boundary[next],'selected');g+=circle(...midpoint,8);}
      graphic=svg(g,`${s.shape==='circle'?'Circle':'Concave outline'} using ${s.policy} policy, ${n} resulting border vertices. The interior topology is not drawn.`);
      status=s.shape==='circle'?({triangle:'Keep 15 border vertices and accept one triangle. With Method Auto and Border Vertices Keep, the default-radius circle reports 14 quads + 1 triangle.',split:'Split the longest border edge to make an even count. The supplied open-circle exercise reports 15 quads; a shared neighbour may acquire a triangle.',merge:'Merge the shortest border edge to make an even count, changing the outline. The supplied circle exercise reports 12 quads. Inspect any neighbouring face.'}[s.policy]):'For a concave outline, an even border count does not guarantee a clean grid. Auto may choose Tile Grid, whose transition band can contain triangles. This sketch shows only the odd-count choice, not its generated topology.';
    }
    if(current.lab==='rock'){
      const rows=6,cols=8;
      const pt=(x,y,move=true)=>{
        const border=x===0||y===0||x===cols||y===rows, role=y<=1||y>=5,port=x===1&&y===3;
        const pinned=(s.border&&border)||(s.roles&&role)||(s.ports&&port);
        const z=move&&!pinned?Math.sin(x*1.53+y*.84)*s.amount*52:0;
        return {xy:[90+x*46+y*8,82+y*29-z],pinned,border,role,port};
      };
      let g=text(40,43,'What is allowed to move?');
      for(let y=0;y<rows;y++)for(let x=0;x<cols;x++)g+=poly([pt(x,y).xy,pt(x+1,y).xy,pt(x+1,y+1).xy,pt(x,y+1).xy],y===0||y===5?'var(--grass)':'var(--rock)');
      let pinnedCount=0;
      for(let y=0;y<=rows;y++)for(let x=0;x<=cols;x++){
        const a=pt(x,y);if(a.pinned)pinnedCount++;
        g+=`<circle cx="${a.xy[0]}" cy="${a.xy[1]}" r="${a.port?7:3.5}" fill="${a.pinned?'var(--paper)':'var(--purple)'}" stroke="var(--purple)" stroke-width="${a.port?3:1.5}"/>`;
      }
      g+=text(44,184,'port →','minor');g+=text(290,300,`${pinnedCount} pinned / ${(rows+1)*(cols+1)-pinnedCount} free in this schematic`,'minor','middle');
      graphic=svg(g,`Grid showing ${pinnedCount} pinned vertices with border protection ${s.border}, port protection ${s.ports} and role protection ${s.roles}.`);
      status=`${!s.roles?'Grass-role vertices may move now. ':''}${!s.border?'Unprotected border vertices may move and break a join. ':''}${!s.ports?'The marked port may move unless another protection pins it. ':''}${s.roles&&s.border&&s.ports?'All protections are on: the editable rock interior can move while the grass, perimeter and port stay fixed. ':''}Protection categories can overlap; turning one off does not override the others.`;
    }
    if(current.lab==='cave'){
      const w=s.width*s.scale,h=s.height*s.scale,unit=33,cx=288,floor=273;
      const path=(ww,hh)=>`M ${cx-ww*unit/2},${floor} L ${cx-ww*unit/2},${floor-hh*unit*.63} Q ${cx-ww*unit/2},${floor-hh*unit} ${cx},${floor-hh*unit} Q ${cx+ww*unit/2},${floor-hh*unit} ${cx+ww*unit/2},${floor-hh*unit*.63} L ${cx+ww*unit/2},${floor} Z`;
      let g=text(42,45,'Conceptual cross-section')+`<path d="${path(2,2.5)}" fill="none" stroke="var(--muted)" stroke-dasharray="4 5"/>`;
      g+=`<path d="${path(w,h)}" fill="var(--rock)" fill-opacity=".35" stroke="var(--purple)" stroke-width="3"/>`;
      g+=line(cx-w*unit/2,floor+17,cx+w*unit/2,floor+17,'selected')+text(cx,floor+35,`${fmt(w)} tiles wide`,'','middle');
      g+=text(42,72,`${fmt(h)} tiles high`)+text(42,92,'Dashed line shows the 2 × 2.5 tile start','minor');
      graphic=svg(g,`Conceptual cave section ${fmt(w)} tiles wide and ${fmt(h)} tiles high after ${s.scale} size multiplier. The dashed outline shows the 2 by 2.5 tile starting section.`);
      status=`Width ${fmt(s.width)} × ${fmt(s.scale)} = ${fmt(w)} tiles. Height ${fmt(s.height)} × ${fmt(s.scale)} = ${fmt(h)} tiles. Adjust width alone to keep the height, or change the Alt+S comparison factor to scale both. The sections blend along the guide in Blender.`;
    }
    if(current.lab==='review'){
      const ratio=s.width,flag=ratio>s.threshold;const w=s.width*65;
      let g=text(42,45,'Longest edge ÷ shortest edge')+`<rect x="${290-w/2}" y="90" width="${w}" height="65" fill="${flag?'var(--purple-soft)':'var(--accent-soft)'}" stroke="${flag?'var(--purple)':'var(--accent)'}" stroke-width="2"/>`;
      g+=text(290,80,`${fmt(s.width)} units`,'minor','middle')+text(290+w/2+12,128,'1','minor');
      g+=text(290,192,`${fmt(ratio)} ${flag?'>':'≤'} ${fmt(s.threshold)} · ${flag?'selected as long':'not selected'}`,'','middle');
      // The version comparison is a separate concept; keep it in accessible HTML below the drawing.
      graphic=svg(g,`Rectangle edge ratio ${ratio}; threshold ${s.threshold}; ${flag?'selected':'not selected'} because the test is strictly above the threshold.`).replace('viewBox="0 0 580 330"','viewBox="0 0 580 215"')+
        `<div class="version-cards">${[['previous','Earlier mesh','Original geometry'],['copy','Editable copy','Independent mesh data'],['rebuild','Recipe rebuild','Fresh generated result']].map(([id,label,sub])=>`<button class="version-card" data-version="${id}" aria-pressed="${s.version===id}"><strong>${label}</strong>${sub}</button>`).join('')}</div><p class="version-detail">${{previous:'View Previous shows the earlier mesh in the viewport. The newer copy still renders.',copy:'Save & Edit Mesh Copy keeps an earlier version. Materials and images remain shared; save the .blend to keep both on disk.',rebuild:'Rebuild starts from the stored recipe. Earlier hand edits stay on the earlier mesh; they are not automatically replayed.'}[s.version]}</p>`;
      status=`A ${fmt(s.width)} × 1 rectangle has edge ratio ${fmt(ratio)}. ${flag?'It exceeds':'It does not exceed'} the ${fmt(s.threshold)} threshold. This says nothing about whether an open border is intentional, whether UVs stretch, or whether the shape intersects itself.`;
    }
    if(moreLabs[current.lab])({graphic,status}=moreLabs[current.lab].draw(s,labHelpers));
    $('#graphic').innerHTML=graphic;$('#lab-status').textContent=status;
    $$('[data-version]').forEach(b=>b.onclick=()=>{labState.version=b.dataset.version;updateLab();$(`[data-version="${labState.version}"]`).focus({preventScroll:true});});
  }
  function route(initial=false) {
    const id=location.hash.slice(1);
    if (id === 'search' && !initial) { openSearch(); return; }
    if (searchDialog.open) closeSearch();
    const tool=id.startsWith('tool-')?tools.find(t=>t.id===id.slice(5)):null;
    currentTool=tool;
    if(tool)renderTool(!initial);
    else {const match=lessons.find(l=>l.id===id);current=match||firstLesson;step=0;labState=structuredClone(defaults[current.lab]);render(!initial);}
    if (id === 'search') openSearch();
    if(!initial){
      if(id==='tools-az')$('#tools-az').scrollIntoView({block:'start',behavior:'instant'});
      else $('#lesson').scrollIntoView({block:'start',behavior:'instant'});
    }
  }
  window.addEventListener('hashchange',()=>route());route(true);
})();


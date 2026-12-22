/* The page: theme, layout switch, router, and the open task. Runs last, so every
   other script is ready when it starts the page. */

/* ── Theme toggle ── */
(function() {
  var saved = localStorage.getItem('dashboard-theme') || 'light';
  document.documentElement.setAttribute('data-theme', saved);
})();

function toggleTheme() {
  var html = document.documentElement;
  var next = html.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
  html.setAttribute('data-theme', next);
  localStorage.setItem('dashboard-theme', next);
  document.querySelectorAll('iframe.artifact-html-frame').forEach(postHtmlFrameTheme);
  document.querySelectorAll('a[href*="/api/artifact-frame?"]').forEach(function(a) {
    a.setAttribute('href', a.getAttribute('href').replace(/([?&]theme=)[^&]*/, '$1' + next));
  });
}

function dashboardTheme() {
  return document.documentElement.getAttribute('data-theme') || '';
}

/* The framed page's injected theme script accepts this message only from its
   parent; the opaque-origin frame leaves '*' as the only usable target. */
function postHtmlFrameTheme(frame) {
  if (frame.contentWindow) {
    frame.contentWindow.postMessage({ type: 'superra-theme', theme: dashboardTheme() }, '*');
  }
}

function updateNavigationToggle() {
  var button=document.getElementById('navigation-toggle');if(!button)return;
  var graph=currentView==='reproduction',visible=graph?!_reproReaderClosed:!_treeSidebarHidden;
  button.textContent=graph?'Details':(visible?'Hide sidebar':'Show sidebar');
  button.setAttribute('aria-label',graph?(visible?'Hide details':'Show details'):button.textContent);
  button.setAttribute('aria-controls',graph?'task-preview':'sidebar');button.setAttribute('aria-expanded',String(visible));
  document.getElementById('workspace').classList.toggle('tree-sidebar-hidden',_treeSidebarHidden);
  var hamburger=document.getElementById('nav-hamburger');if(hamburger)hamburger.hidden=graph;
}
function toggleNavigationPane() {
  if(currentView==='reproduction'){reproSetReader(_reproReaderClosed);return;}
  _treeSidebarHidden=!_treeSidebarHidden;
  try{localStorage.setItem('dashboard-tree-hidden',JSON.stringify(_treeSidebarHidden));}catch(e){}
  updateNavigationToggle();
}
function initProjectMenu() {
  var toggle=document.getElementById('project-toggle'), info=document.getElementById('project-info');
  function expanded(){return toggle.getAttribute('aria-expanded')==='true';}
  function close(){toggle.setAttribute('aria-expanded','false');}
  toggle.onclick=function(){
    info.querySelector('.project-title').textContent=document.getElementById('header-title').textContent;
    toggle.setAttribute('aria-expanded',String(!expanded()));
  };
  function dismiss(e){if(expanded()&&!info.contains(e.target)&&!toggle.contains(e.target))close();}
  document.addEventListener('pointerdown',dismiss);
  document.addEventListener('focusin',dismiss);
  document.addEventListener('keydown',function(e){
    if(e.key==='Escape'&&expanded()){close();toggle.focus({preventScroll:true});}
  });
  window.addEventListener('resize',function(){if(!toggle.offsetWidth)close();});
}
function initWorkspaceControls() {
  initProjectMenu();
  try{_treeSidebarHidden=JSON.parse(localStorage.getItem('dashboard-tree-hidden'))===true;}catch(e){}
  updateNavigationToggle();
  var bar=document.getElementById('workspace-filter-bar');if(bar)bar.addEventListener('click',onWorkspaceFilterBarClick);
  window.addEventListener('resize',workspacePopPosition);
  if(window.visualViewport){
    window.visualViewport.addEventListener('resize',positionDialogs);
    window.visualViewport.addEventListener('scroll',positionDialogs);
  }
  document.addEventListener('scroll',function(e){if(_wfPop&&!_wfPop.el.contains(e.target))workspacePopPosition();},{capture:true,passive:true});
  initRowMenu();
  loadReproData(false).then(function(){renderReproDetail(_reproSelected);reproReaderControls();workspacePopRender();}).catch(function(){});
}

/* ── View switching ── Tree and Graph ── */
var currentView = 'workspace';
/* The passage at the top of the reader and its offset, so a layout switch that
   reflows the reader keeps the same passage in view. */
function readerAnchor() {
  var pane=document.getElementById('task-preview'),box=pane.getBoundingClientRect();
  var bar=pane.querySelector('.reader-topline').getBoundingClientRect();
  var el=pane.scrollTop&&box.width?document.elementFromPoint(box.left+box.width/2,Math.max(bar.bottom,box.top)+8):null;
  return {top:pane.scrollTop,el:el&&el!==pane&&pane.contains(el)?el:null,offset:el?el.getBoundingClientRect().top-box.top:0};
}
function restoreReaderAnchor(anchor) {
  var pane=document.getElementById('task-preview');
  if(!anchor.el||!anchor.el.isConnected){pane.scrollTop=anchor.top;return;}
  pane.scrollTop+=anchor.el.getBoundingClientRect().top-pane.getBoundingClientRect().top-anchor.offset;
}

function showView(view) {
  view=view==='reproduction'?'reproduction':'workspace';
  var reader=document.getElementById('task-preview'), anchor=readerAnchor(), pageScroll=window.scrollY;
  var previewToken = _artifactPreviewToken;
  var previousView=currentView;currentView=view;
  if(!restoring && previousView==='workspace' && view==='reproduction')_reproPhoneReader=false;
  if(previousView!==view)reproCloseGraphDetail(false);
  if(view==='reproduction')closeDrawer();
  ['workspace','reproduction'].forEach(function(v){
    var button=document.getElementById('btn-'+v);
    button.classList.toggle('active',v===view);
    button.setAttribute('aria-pressed',String(v===view));
  });
  var workspace=document.getElementById('workspace');
  workspace.classList.remove('hidden');workspace.classList.toggle('dag-mode',view==='reproduction');
  workspace.classList.toggle('dag-reader-closed',_reproReaderClosed);
  document.getElementById('view-reproduction').classList.toggle('hidden',view!=='reproduction');
  document.getElementById('dag-reader-controls').classList.toggle('hidden',view!=='reproduction');
  updateNavigationToggle();
  if(view==='reproduction') {
    reproSizeWorkspace();_reproEntered=true;
    if(!restoring&&previousView==='workspace'&&activePath)reproRevealOwner(_reproSelected?activePath:parentPath(activePath));
    renderReproView(false);
  } else {
    _lastSidebarUpdate=updateSidebar(activePath);
    renderReproDetail(_reproSelected);
  }
  /* The layout is a view of the current entry, not a step Back retraces. */
  if(!restoring)history.replaceState(history.state,'',reproHash());
  requestAnimationFrame(function(){
    if(_readerReturn)restoreReaderPosition();
    /* An offline file can finish loading before this frame. Its destination
       takes priority over the previous document's scroll position. */
    else if (previewToken === _artifactPreviewToken) restoreReaderAnchor(anchor);
    if(view==='workspace')window.scrollTo(0,pageScroll);
  });
}

/* ── Uncap helper: remove max-height after expand transition finishes ── */
function uncapAfterTransition(el) {
  var done = false;
  function finish() {
    if (done) return;
    done = true;
    el.removeEventListener('transitionend', handler);
    if (el.classList.contains('open')) el.classList.add('uncapped');
  }
  /* Wait for el's OWN max-height transition (0.3s) — not the shorter opacity/
     padding transitions (0.2s), and not a child's bubbled transitionend.
     Removing the listener on the first event of any property would fire before
     max-height finishes and leave content clipped at the animated cap. */
  function handler(e) {
    if (e.target === el && e.propertyName === 'max-height') finish();
  }
  el.addEventListener('transitionend', handler);
  /* Fallback: transitionend can be missed (interrupted/reduced-motion, or
     content shorter than the animated cap). Uncap unconditionally after the
     transition window so long bodies are never left capped. */
  setTimeout(finish, 400);
}

function recapForCollapse(el) {
  el.classList.remove('uncapped');
  el.style.maxHeight = el.scrollHeight + 'px';
  el.offsetHeight; /* force layout */
  el.classList.remove('open');
  el.style.maxHeight = '';
}

/* ── Section expand/collapse (inside task body) ── */
function toggleSection(toggleEl, event) {
  event.stopPropagation();
  var content = toggleEl.nextElementSibling;
  var icon = toggleEl.querySelector('.section-icon');
  var preview = toggleEl.querySelector('.section-preview');

  scheduleEmbedWatch();
  var wasOpen = content.classList.contains('open');

  if (wasOpen) {
    /* Collapse */
    icon.classList.remove('expanded');
    recapForCollapse(content);
    if (preview) preview.style.display = '';
  } else {
    var taskNode = toggleEl.closest('.task-node');
    revealCardSection(toggleEl.parentElement, taskNode ? taskNode.dataset.path : '');
    if (taskNode) loadComments(taskNode.dataset.path);
  }
}

/* ════════════════════════════════════════════════════════════════════════
   activePath hash router — the single source of truth for navigation.
   ──────────────────────────────────────────────────────────────────────
   `activePath` names the task currently shown in the main panel. Everything
   else (sidebar highlight, breadcrumb, active-node body, Subtasks list) is a
   pure function of it. The URL hash mirrors it verbatim: `#/<task/path>`,
   `#/` (or empty) = the root. setActive() is the one entry point; the
   browser's own back/forward stack drives navigation via popstate.
   ════════════════════════════════════════════════════════════════════════ */

var activePath = '';        /* owning task; '' = root */
var activeArtifactPath = ''; /* attachment or project file in the normal reading pane */
var activeArtifactAnchor = '';
var restoring = false;      /* true while applying a load/popstate hash — suppress pushState */
updateWorktreeOpenHref();   /* show the button before the worktree list arrives */
/* Each history entry records how many dashboard entries precede it, so the
   reader's Back is enabled only when an earlier selection exists. A plain hash
   link adds an entry without state; popstate numbers it on arrival. */
var _historyDepth = history.state && history.state.depth || 0;
/* A history step to an entry this page has not numbered: a followed or edited hash link. */
var _linkEntry = false;
(function() {
  var push = history.pushState.bind(history), replace = history.replaceState.bind(history);
  history.pushState = function(state, title, url) { push(Object.assign({}, state, { depth: ++_historyDepth }), title, url); reproReaderBack(); };
  history.replaceState = function(state, title, url) { replace(Object.assign({}, state, { depth: _historyDepth }), title, url); };
  window.addEventListener('popstate', function() {
    _linkEntry = !(history.state && history.state.depth != null);
    if (!_linkEntry) _historyDepth = history.state.depth;
    else replace(Object.assign({}, history.state, { depth: ++_historyDepth }), '', location.href);
    reproReaderBack();
  });
})();
var _moveFocusOnLoad = false; /* set per user-nav so loadActiveNode lands focus on the new heading */
/* The in-flight (or last-settled) updateSidebar() promise from the current
   setActive() call — a completion hook that patchCardBadgeWhenReady awaits
   instead of polling for the sidebar row to land. */
var _lastSidebarUpdate = Promise.resolve();

/* A path -> display-title lookup. sidebar-nav populates this from /nav; until
   then the breadcrumb falls back to the path slug. */
var pathTitles = {};

/* ── Tab title ──
   Dashboards of the same repo differ only by worktree, so the tab reads
   "<active page> · <where it lives>" — the page leads because tabs truncate
   from the right. SITE_TITLE is the server-rendered <title>, i.e. the tree's
   own name: the right name for the root node, and the second half wherever
   there is no worktree to name. The page half tracks navigation in every mode;
   only the second half is mode-dependent. */
var SITE_TITLE = document.title;
var _tabTaskTitle = '';   /* display title of the task the main panel shows */

/* Name the active task in the tab. */
function setTabTitle(title) {
  _tabTaskTitle = title || '';
  refreshTabTitle();
}

/* Repaint from current state — also called when the worktree half lands
   (fetchWorktrees resolves after the first render) or changes. */
function refreshTabTitle() {
  var name = _tabTaskTitle || SITE_TITLE;
  /* A doc site and a downloaded export have no worktree — and must not name one
     that does not exist where the file ends up — so they carry their own name as
     the second half. Live, that half is the worktree, absent until its fetch
     lands. */
  var context = (window.DOC_MODE || window.STANDALONE)
    ? SITE_TITLE
    : (_wtTabLabels[ACTIVE_WT || _launchWtId] || '');
  document.title = (context && context !== name) ? (name + ' · ' + context) : name;
}

/* Read location.hash as `#/<task/path>` -> the path verbatim ('' for root). */
function parseHash() {
  var h = location.hash || '';
  if (h.charAt(0) === '#') h = h.slice(1);   /* strip leading # */
  if (h.charAt(0) === '/') h = h.slice(1);   /* strip leading / */
  var query = h.indexOf('?');
  return query === -1 ? h : h.slice(0, query);
}

function readerParams(hash) {
  var query = hash.indexOf('?');
  return new URLSearchParams(query === -1 ? '' : hash.slice(query + 1));
}

function parseArtifactHash() {
  var params = readerParams(location.hash);
  return params.get('attachment') || (params.get('file') ? '/' + params.get('file') : '');
}

/* The one navigation entry point. Sets activePath, writes history (unless
   restoring), then refreshes every derived region. */
function setActive(path, artifactPath, anchor) {
  reproCloseGraphDetail(false);
  path = path || '';
  if(!restoring){leaveFileNeighborhood();_reproSelected='';_reproNav.selected='';_reproFile='';renderReproDetail('');}
  activePath = path;
  activeArtifactPath = artifactPath || '';
  if (restoring) anchor = readerParams(location.hash).get('anchor');
  activeArtifactAnchor = activeArtifactPath ? anchor || '' : '';

  if (!restoring) {
    var hash = reproHash();
    /* Relative '#/...' keeps location.search (the ?wt=) intact, so a task-path
       navigation never drops the active worktree from the URL. */
    if (location.hash !== hash) history.pushState({ path: path, wt: ACTIVE_WT }, '', hash);
    /* User-initiated navigation: land focus on the new card heading once it
       paints (a11y — SR users follow focus to the new content). Suppressed on
       initial load / popstate restores (restoring=true), which must not steal
       focus from the page. */
    _moveFocusOnLoad = true;
  }

  /* A node click always means "show me the workspace." */
  if (activeArtifactPath) showView('workspace');

  updateBreadcrumb(path, activeArtifactPath);
  /* The header VS Code button opens the active task's file, so it follows nav. */
  updateWorktreeOpenHref();
  _lastSidebarUpdate = updateSidebar(path).then(renderSubtasks);
  var loading = activeArtifactPath ? loadActiveArtifact(path, activeArtifactPath) : loadActiveNode(path);

  /* Chrome: a selection means "done navigating" — auto-hide the unpinned
     overlay and close the narrow-screen drawer. */
  onNavigationChrome();
  renderWorkspaceFilterBar();
  return loading;
}

/* Rebuild the breadcrumb from the active path: root › seg › … › active.
   Each non-active crumb is a button that ascends by setting that ancestor
   active; the active crumb is inert. */
function updateBreadcrumb(path, artifactPath) {
  var crumbs = document.getElementById('crumbs');
  if (!crumbs) return;
  crumbs.innerHTML = '';

  var segs = path ? path.split('/') : [];

  function addCrumb(label, crumbPath, isActive) {
    var btn = document.createElement('button');
    btn.className = 'crumb' + (isActive ? ' active' : '');
    btn.textContent = label;
    if (isActive) {
      btn.setAttribute('aria-current', 'page');
      btn.disabled = !_reproSelected;
    }
    btn.addEventListener('click', function() { reproFollowTask(crumbPath); });
    crumbs.appendChild(btn);
  }

  function addSep() {
    var sep = document.createElement('span');
    sep.className = 'crumb-sep';
    sep.textContent = '›';
    crumbs.appendChild(sep);
  }

  /* Root crumb (active when at the root). In doc-mode the literal "root" slug is
     task anatomy — label it with the site title (the tree root's title, carried
     by the header-title element). */
  var rootLabel = 'root';
  if (window.DOC_MODE) {
    var hdr = document.getElementById('header-title');
    if (hdr && hdr.textContent.trim()) rootLabel = hdr.textContent.trim();
  }
  addCrumb(rootLabel, '', segs.length === 0 && !artifactPath);

  var accumulated = '';
  for (var i = 0; i < segs.length; i++) {
    accumulated = i === 0 ? segs[i] : accumulated + '/' + segs[i];
    addSep();
    /* Prefer the real title once the sidebar supplies it; fall back to slug. */
    var label = pathTitles[accumulated] || segs[i];
    addCrumb(label, accumulated, i === segs.length - 1 && !artifactPath);
  }
  if (artifactPath) {
    addSep();
    addCrumb(artifactPath.replace(/^attachments\/|^\//, ''), path, true);
  }
}

/* ── Region content loaders ──
   updateSidebar is in dashboard-tree.js; loadActiveNode fills the
   reader with the active node's body, a pure function of activePath refetched
   on every nav. */

document.addEventListener('click',function(e){
  var link=e.target.closest&&e.target.closest('a.task-link');
  if(!link||e.button!==0||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
  var href=link.getAttribute('href');if(!href||!href.startsWith('#/'))return;
  e.preventDefault();var parts=href.slice(2).split('?'),params=new URLSearchParams(parts.slice(1).join('?'));
  if(params.has('step'))revealReproStep(params.get('step'),parts[0]);else reproFollowTask(parts[0]);
});

/* Leave a draft attached to its original paragraph. Once the last editor
   closes, read the latest version, even if several saves arrived meanwhile. */
function deferForComment(card) {
  var editors = '.comment-form textarea, .comment-edit-textarea';
  if (!card.querySelector(editors)) return false;
  if (!card._waiting) {
    card._waiting = new MutationObserver(function() {
      if (card.isConnected && card.querySelector(editors)) return;
      card._waiting.disconnect();
      card._waiting = null;
      if (card.isConnected && card._wt === ACTIVE_WT && card.dataset.path === activePath && !activeArtifactPath)
        loadActiveNode(activePath);
    });
    card._waiting.observe(card.parentNode, {childList:true, subtree:true});
  }
  return true;
}

/* Active-node card: the focused detail view for the current task. Fetch the
   body-only /node/<path> partial and wrap it in a `.task-node[data-path]` so
   the existing section + comment pipeline (toggleSection, loadComments,
   updateSectionBadges, the comment forms) works byte-for-byte as in the old
   tree body — every one of those walks up to `.task-node[data-path]`. The
   breadcrumb already shows the path, so the card header is just title + status.
   Sections default to EXPANDED here (this is the detail view, not a tree row). */
async function loadActiveNode(path) {
  var region = document.getElementById('active-node');
  if (!region) return;
  var card = region.querySelector('.active-node-body');
  if (card && (card._wt !== ACTIVE_WT || card.dataset.path !== path || _moveFocusOnLoad)) card = null;
  if (card && deferForComment(card)) return;
  resetArtifactPreview();

  /* Guard against a slow fetch landing after the user has navigated away. */
  var token = (loadActiveNode._token = (loadActiveNode._token || 0) + 1);

  var slug = path ? path.split('/').pop() : '';

  try {
    var resp = await fetch(wtUrl('/node/' + path));
    if (token !== loadActiveNode._token) return;  /* superseded */
    if (!resp.ok) {
      if (card) return;
      region.innerHTML = '<p style="color:var(--text-mute)">Could not load this task.</p>';
      /* The card names no task now, so neither may the tab — leaving the
         previously shown task there would describe a page that is gone. Falls
         back to the tree's own name, exactly as a cold load of a bad link. */
      setTabTitle('');
      return;
    }
    var body = await resp.text();
    if (token !== loadActiveNode._token) return;  /* superseded */
    if (card && deferForComment(card)) return;

    /* Read title + status after the fetch resolves: updateSidebar (started in
       the same setActive tick) has had time to materialize the row, so its
       data-status and the indexed title are usually available even on a fresh
       descent. Both fall back gracefully when the sidebar row isn't in yet. */
    /* At the root, path/slug are empty; the tracker falls back to "root", but a
       doc page's root is the site itself, so use the site title there. */
    var rootTitle = 'root';
    if (window.DOC_MODE) {
      var hdrEl = document.getElementById('header-title');
      if (hdrEl && hdrEl.textContent.trim()) rootTitle = hdrEl.textContent.trim();
    }
    var title = pathTitles[path] || slug || rootTitle;
    /* The tab names this task; at the root the tree's own name is that name. */
    setTabTitle(path ? title : SITE_TITLE);
    var status = navRowStatus(path);
    var pane = document.getElementById('task-preview');
    var top = pane.scrollTop;
    var folded = new Set();
    if (card) {
      if (card._source === body && card._title === title && card._status === status) {
        loadComments(path);
        return;
      }
      card.querySelectorAll(':scope > [data-section]').forEach(function(section) {
        if (!section.querySelector(':scope > .section-content.open')) folded.add(section.dataset.section);
      });
    }
    /* With the local-open route the button hands task.md to whatever application
       this machine uses for markdown.  An export without a repository, or a live
       page on another machine, has nothing to open it with, and the card already
       shows it, so it gets no button. */
    var openNative = window.LOCAL_OPEN && !REPO_FILE_BASE;
    var fileButtonTitle = REPO_FILE_BASE ? 'Open task.md on GitHub' : 'Open task.md in the default application';
    var fileButtonLabel = REPO_FILE_BASE ? 'GitHub' : 'Open task.md';
    var fileButtonIcon = openNative ? OPEN_ICON : EDITOR_ICON;

    /* Doc mode hides workflow chrome: no kind label, slug, or badge. */
    region.innerHTML =
      readerHeadHTML(window.DOC_MODE ? '' : 'Task', title, window.DOC_MODE ? '' : path,
        (status && !window.DOC_MODE) ? '<span class="badge badge-' + status + '">' + status + '</span>' + taskCountsHTML(path) : '', { cls: 'active-node-head', titleCls: 'active-node-title' })
      + '<div class="reader-actions active-node-actions">'
      /* Open this task's task.md in the configured file target. */
      + ((openNative || REPO_FILE_BASE) ? '<a class="open-btn reader-btn" target="_blank" title="' + fileButtonTitle + '">'
      + fileButtonIcon + '<span>' + fileButtonLabel + '</span></a>' : '')
      /* Share/Export: download this node's subtree as a standalone HTML file.
         Server-backed (/export), so it is omitted in standalone mode — a
         downloaded file has no server to re-export from. */
      + (window.STANDALONE ? '' :
         '<button class="share-btn reader-btn" type="button" title="Download this subtree as a standalone HTML file">Share</button>')
      + ((path && !window.DOC_MODE) ? '<button class="share-btn lineage-btn reader-btn" type="button" title="Show only this task and what depends on it; the filter chip changes direction">Filter to dependencies</button>' : '')
      + '</div>'
      /* Wrap the body in a real .task-node so the comment/section helpers,
         which all resolve via `.task-node[data-path]`, find their context. */
      + '<div class="task-node active-node-body" data-path="' + escapeAttr(path) + '">' + body + '</div>'
      + '';

    var actions = region.querySelector('.active-node-actions');
    actions.after(reproTaskRelations);
    var bodyNode = region.querySelector('.active-node-body');
    var results = bodyNode.querySelector(':scope > [data-section="Results"]');
    if (results) results.after(readerSubtasks);
    else bodyNode.append(readerSubtasks);
    actions.onclick = function(e) { if (e.target.closest('[data-rp-action]')) onReproClick(e); };
    readerTaskBuild(actions, path);
    renderSubtasks();

    /* Set the title via textContent (avoids HTML injection from titles). In
       doc-mode the slug is task anatomy — show the title alone. */
    var titleEl = region.querySelector('.active-node-title');
    titleEl.textContent=title;
    if(slug&&!window.DOC_MODE)titleEl.title=path;

    reproReaderControls();

    /* Point the file button at this task's task.md. Set the href as a property
       (not an attribute string) so the path needs no escaping; it stays the
       modifier-click target even when the plain click goes through /api/open. */
    var vsBtn = region.querySelector('.open-btn');
    if (vsBtn) {
      vsBtn.href = taskFileVscodeHref(path);
      if (openNative) vsBtn.setAttribute('data-open-path', taskFileOpenPath(path));
    }

    /* Wire the Share button via a closure over `path` — an inline onclick can't
       carry the path safely (a quoted path breaks the double-quoted attribute). */
    var shareBtn = region.querySelector('.share-btn:not(.lineage-btn)');
    if (shareBtn) shareBtn.onclick = function() { shareSubtree(path); };
    var lineageBtn = region.querySelector('.lineage-btn');
    if (lineageBtn) lineageBtn.onclick = function() { addLineageAnchor({ task: path }); };

    /* a11y: on a user-initiated navigation, move focus to the new heading so
       keyboard/SR users land on the freshly-loaded content. Consume the flag so
       SSE-driven re-renders of the same card never yank focus. */
    if (_moveFocusOnLoad && titleEl) {
      _moveFocusOnLoad = false;
      titleEl.focus({ preventScroll: true });
    }

    var taskNode = region.querySelector('.task-node[data-path]');
    if (taskNode) {
      Object.assign(taskNode, {_wt:ACTIVE_WT, _source:body, _title:title, _status:status});
      taskNode.querySelectorAll(':scope > [data-section]').forEach(function(wrapper) {
        if (folded.has(wrapper.dataset.section)) return;
        /* A live replacement must have its final height before restoring scroll. */
        if (card) wrapper.querySelector('.section-content').classList.add('uncapped');
        revealCardSection(wrapper, path);
      });
      renderTaskGraph(taskNode, _reproData);
      if (card) pane.scrollTop = top;
      loadComments(path);
    }

    /* If the sidebar row hadn't landed yet, the status badge is missing. The
       deep-descent ancestor-walk in updateSidebar can outlast this fetch, so
       patch the badge once the row materializes (best-effort, single retry). */
    if (!status) patchCardBadgeWhenReady(path, token);
    /* Same race for the title: the tab is on the path slug until that row lands. */
    if (path && !pathTitles[path]) patchTabTitleWhenReady(path, token);
  } catch (e) {
    if (token !== loadActiveNode._token) return;
    if (card && card.isConnected) return;
    region.innerHTML = '<p style="color:var(--st-rev-t)">Load error: ' + escapeHtml(e.message) + '</p><button type="button" class="hc-btn" id="retry-task-load">Retry</button>';
    region.querySelector('#retry-task-load').onclick=function(){loadActiveNode(path);};
    setTabTitle('');   /* same card/tab agreement as the not-ok branch above */
  }
}

/* Share/Export: hand off to the server's /export route, which returns the
   subtree's standalone HTML with Content-Disposition: attachment so the browser
   saves it directly. A bare-path root exports the whole tree; a task path scopes
   to that subtree. We navigate a hidden anchor (not location.href) so the
   attachment download never replaces the dashboard page. Server-only — the
   button is omitted in standalone mode. */
function shareSubtree(path) {
  var url = wtUrl('/export' + (path ? '?root=' + encodeURIComponent(path) : ''));
  var a = document.createElement('a');
  a.href = url;
  if (!window.REMOTE_DASHBOARD) a.download = '';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}

/* Open one section in the active-node card: mirror toggleSection's expand
   branch (open + uncap + lazy-render the x-markdown payload) without the toggle
   event, since the card opens sections programmatically rather than on click. */
function revealCardSection(wrapper, taskPath) {
  var content = wrapper.querySelector(':scope > .section-content');
  var toggle = wrapper.querySelector(':scope > .section-toggle');
  if (!content) return;
  var icon = toggle ? toggle.querySelector('.section-icon') : null;
  var preview = toggle ? toggle.querySelector('.section-preview') : null;
  var sectionName = wrapper.getAttribute('data-section') || '';

  content.classList.add('open');
  if (icon) icon.classList.add('expanded');
  uncapAfterTransition(content);
  if (preview) preview.style.display = 'none';

  var renderedMd = content.querySelector('.rendered-md');
  if (renderedMd && !renderedMd.dataset.rendered) {
    var tmpl = renderedMd.querySelector('script[type="text/x-markdown"]');
    if (tmpl) {
      renderedMd.innerHTML = renderMarkdown(tmpl.textContent, sectionName, taskPath);
      renderedMd.dataset.rendered = 'true';
      hydrateEmbeds(renderedMd);
    }
    if (sectionName === REPRO_SECTION || wrapper.hasAttribute('data-repro-start')) renderReproCards(renderedMd, taskPath);
  }
}

/* Status of a task from its sidebar row, when that row is in the DOM (the
   nav rows carry data-status). Falls back to '' so the caller omits the badge
   for a deep-link target whose row hasn't materialized yet. */
function navRowStatus(path) {
  var row = document.getElementById(navNodeId(path));
  return row ? (row.dataset.status || '') : '';
}

/* Wait for the sidebar update kicked off by the same setActive() call to
   finish materializing the row (a completion hook on updateSidebar's promise,
   not a fixed-interval poll), then inject the status badge into the card
   header. Bails if the card has since navigated away (token mismatch) or the
   row never appeared. Best-effort cosmetic fill for fresh deep descents. */
function patchCardBadgeWhenReady(path, token) {
  _lastSidebarUpdate.then(function() {
    if (token !== loadActiveNode._token || window.DOC_MODE) return;        /* navigated away; doc mode shows no badge */
    var status = navRowStatus(path);
    var head = document.querySelector('#active-node .active-node-head');
    if (status && head && !head.querySelector('.badge')) {
      var badge = document.createElement('span');
      badge.className = 'badge badge-' + status;
      badge.textContent = status;
      var meta = head.querySelector('.reader-meta');
      if (!meta) { meta = document.createElement('p'); meta.className = 'reader-meta'; head.appendChild(meta); }
      meta.appendChild(badge);
      badge.insertAdjacentHTML('afterend', taskCountsHTML(path));
    }
  });
}
/* The task reader's Build menu trigger, once the graph says the task has steps. */
function readerTaskBuild(actions, path) {
  if (!reproActionsOn()) return;
  var token = loadActiveNode._token;
  loadReproData(false).then(function(data) {
    if (token !== loadActiveNode._token || !actions.isConnected || actions.querySelector('.rp-build-chip')) return;
    if ((data.graph.steps || []).some(function(s) { return reproWithin(s.task, path); }))
      actions.insertAdjacentHTML('beforeend', reproChipHTML(reproTaskTarget(path), '▶ Build', 'reader-btn rp-build-chip-reader', reproTaskTitle(path)));
  }).catch(function() {});
}

/* Same deep-descent race for the tab: pathTitles is harvested from the sidebar
   row, so a fresh descent names the tab after the path slug until the row lands.
   Re-read the title once this tick's sidebar update settles. */
function patchTabTitleWhenReady(path, token) {
  _lastSidebarUpdate.then(function() {
    if (token !== loadActiveNode._token) return;        /* navigated away */
    if (pathTitles[path]) setTabTitle(pathTitles[path]);
  });
}

/* The reader's Subtasks list: the active task's direct children with their
   status, read off its sidebar rows, which SSE swaps keep current. Archived
   children are left out. */
var readerSubtasks = document.getElementById('task-subtasks');
function refreshTaskReferences() {
  document.querySelectorAll('a.ref-task[data-ref-task]').forEach(updateProseRecord);
  document.querySelectorAll('button.record-task,.ref-task[role=button]').forEach(function(button) {
    var path = button.dataset.value, status = reproTaskStatus(path), title = workspaceTaskTitle(path);
    var label = button.querySelector('.record-title,.ref-name'), shown = button.dataset.refLabel || title;
    if (button.classList.contains('ref')) button.title = reproTaskNote(path, shown);
    if (label.textContent === shown && button.dataset.status === status) return;
    var template = document.createElement('template');
    template.innerHTML = button.classList.contains('record-task')
      ? taskCardButton(path, button.classList.contains('fn-task')) : reproTaskLink(path, button.dataset.refLabel);
    var next = template.content.firstElementChild;
    button.dataset.status = status;
    if (next.title) button.title = next.title;
    button.replaceChildren(...next.childNodes);
  });
  syncTaskCounts();
}
function renderSubtasks() {
  var host = readerSubtasks;
  if (!host) return;
  var node = document.getElementById(navNodeId(activePath));
  var box = node ? node.querySelector(':scope > .task-children') : (activePath ? null : document.getElementById('nav-tree'));
  var rows = box ? Array.from(box.querySelectorAll(':scope > .task-node')).filter(function(n) { return n.dataset.status !== 'archived'; }) : [];
  var html = rows.map(function(n) {
    return '<li>' + taskCardButton(n.dataset.path) + '</li>';
  }).join('');
  host.hidden = !rows.length;
  host.querySelector('summary').innerHTML = 'Subtasks <span class="reader-count">' + rows.length + '</span>';
  var list = host.querySelector('ul');
  if (list._html !== html) { list.innerHTML = html; list._html = html; }
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"]/g, function(c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
  });
}
function escapeAttr(s) { return escapeHtml(s).replace(/'/g, '&#39;'); }

/* popstate (back/forward): re-apply the URL without writing new history.
   The worktree lives in location.search and the task path in location.hash, so a
   single back/forward step can cross a ?wt= boundary. Detect that first: if the
   active worktree changed, re-point everything to the new worktree (sidebar, SSE,
   PROJECT_ROOT) before applying the hash; otherwise it's a plain task-path step. */
window.addEventListener('popstate', function() {
  queueReaderReturn(history.state&&history.state.rpReader);
  var urlWt = readActiveWt();
  if (urlWt !== ACTIVE_WT) {
    applyWorktree(urlWt, parseHash(), parseArtifactHash());
    return;
  }
  restoring = true;
  setActive(parseHash(), parseArtifactHash());
  restoring = false;
  reproReadHash(true);
});

/* hashchange (manual address-bar hash edit): navigate to the new hash without
   writing new history. setActive's own pushState mutates location.hash and
   re-fires this event, so no-op when the hash already matches activePath;
   otherwise apply it in restoring mode (no extra pushState/history entry). */
window.addEventListener('hashchange', function() {
  queueReaderReturn(history.state&&history.state.rpReader);
  if (parseHash() === activePath && parseArtifactHash() === activeArtifactPath
      && (readerParams(location.hash).get('anchor') || '') === activeArtifactAnchor) {
    reproReadHash(true);
    return;
  }
  restoring = true;
  setActive(parseHash(), parseArtifactHash());
  restoring = false;
  reproReadHash(true);
});

/* Resolve the initial hash on load (default the root), normalize it with
   replaceState so reload/back land cleanly, then activate it. */
function initRouter() {
  var path = parseHash();
  var artifactPath = parseArtifactHash();
  var routeParams = readerParams(location.hash);
  var reproState = routeParams.get('repro'), stepState=routeParams.get('step');
  restoring = true;
  history.replaceState(
    Object.assign({},history.state,{path:path,attachment:artifactPath,wt:ACTIVE_WT}),
    '',
    '#/'+path+(routeParams.toString()?'?'+routeParams.toString():'')
  );
  setActive(path, artifactPath);
  restoring = false;
  if (reproState || stepState) reproReadHash();
}

/* ── Page load: populate the sidebar, then start the hash router ──
   The nav rows must exist before initRouter's first setActive so the active
   highlight lands on a real row (deep hashes still lazy-load their ancestors
   inside updateSidebar). Sidebar load is awaited but best-effort. */
document.addEventListener('DOMContentLoaded', async function() {
  initReproReader();
  initReaderHistory();
  initSidebarChrome();    /* pin/resize/drawer chrome — pure presentation */
  initSidebarEvents();
  initTreeKeyboard();      /* roving-tabindex keyboard nav on #nav-tree */
  await loadNavTree();
  initRouter();
  initWorkspaceControls();
  updateTreeCommentBadges();
});

/* Where the page gets its data: the offline copy or the server, which worktree,
   and the event stream that keeps it current. */

/* ══════════════════════════════════════════════════════════════════════════
   STANDALONE MODE — server-less single-file export.
   ──────────────────────────────────────────────────────────────────────────
   The live dashboard fetches HTML/JSON fragments from the FastAPI server
   (/nav, /nav/<path>, /node/<path>, /api/*). A file
   opened via file:// has no server, so generate_dashboard() pre-renders every
   one of those fragments with the SAME Jinja partials the server uses and
   embeds them here as a {url -> fragment} map. The fetch shim below resolves
   the client's fetch() calls from that map (and no-ops the server-only /api/*
   writes), so navigation, view-switching, lazy nav loads, and markdown/figure
   rendering all work offline with zero network calls for task data. Server-only
   affordances (comments, worktree switch, SSE auto-refresh) are degraded: their
   controls are hidden in the template and their fetches resolve to empty.
   ══════════════════════════════════════════════════════════════════════════ */
/* Build a fake Response that yields a pre-rendered fragment (or [] for the
   comment/summary JSON endpoints). Mirrors just enough of the fetch Response
   contract for the existing loaders: ok, status, text(), json(). */
function _standaloneResponse(payload, found) {
  return Promise.resolve({
    ok: found,
    status: found ? 200 : 404,
    text: function () { return Promise.resolve(found ? payload : ''); },
    json: function () { return Promise.resolve(found ? payload : null); },
  });
}

/* Resolve a fetch URL against the embedded data instead of the network.
   - Exact fragment hits (/nav, /node/<path>, /nav/<path>, /api/repro/*) return
     their pre-rendered HTML/JSON. The map is keyed by the raw (decoded) path;
     an encoded request is decoded before the lookup.
   - Comment GETs return [] / {} so loadComments + the summary badge no-op.
   - Worktree GET returns a single-entry payload so the selector stays hidden.
   - Server-only writes (POST/PATCH/DELETE /api/*) resolve ok with no effect;
     their UI controls are hidden in standalone mode, so they are never reached
     in normal use — this only keeps a stray call from throwing. */
function standaloneFetch(url) {
  if (STANDALONE_FRAGMENTS.hasOwnProperty(url)) {
    return _standaloneResponse(STANDALONE_FRAGMENTS[url], true);
  }
  var decoded = decodeURIComponent(url);
  if (decoded !== url && STANDALONE_FRAGMENTS.hasOwnProperty(decoded)) {
    return _standaloneResponse(STANDALONE_FRAGMENTS[decoded], true);
  }
  if (/\/comments($|\?)/.test(url)) return _standaloneResponse([], true);
  if (url.indexOf('/api/comments/summary') !== -1) return _standaloneResponse({}, true);
  if (url.indexOf('/api/worktrees') !== -1) {
    return _standaloneResponse({ launch_wt_id: '', worktrees: [] }, true);
  }
  return _standaloneResponse(null, false);
}

/* Replace window.fetch wholesale when window.STANDALONE is true (set by the
   inline config script in base.html before this file loads). Every task-data
   load in this page goes through fetch(); routing them here guarantees zero
   network calls for task content from a file:// open. */
if (window.STANDALONE) {
  window.fetch = function (input) {
    var url = typeof input === 'string' ? input : (input && input.url) || '';
    return standaloneFetch(url);
  };
}

/* ── Active worktree (the ?wt= dimension of the URL) ──
   The active worktree is carried in location.search as `?wt=<id>`, separate from
   the task path in location.hash. ACTIVE_WT is the resolved id ('' = the launch
   worktree, which the server serves by default and keeps out of the URL). Every
   server fetch goes through wtUrl() so all panels render this worktree; the SSE
   connect and PROJECT_ROOT follow it too. In standalone (file://) mode there is
   no server and ?wt= is meaningless: ACTIVE_WT stays '' and wtUrl() returns the
   URL untouched so the exact-string fetch shim still matches. */
function readActiveWt() {
  if (window.STANDALONE) return '';
  try { return new URLSearchParams(location.search).get('wt') || ''; }
  catch (e) { return ''; }
}
var ACTIVE_WT = readActiveWt();

/* HTTP/1.1 has a small per-origin connection pool. One permanent stream
   per tab can occupy every slot before /node finishes. Keep the pairing
   service worker in charge of authenticated remote streams. */
if (!window.STANDALONE && !window.REMOTE_DASHBOARD && window.SharedWorker && window.htmx) {
  var streamScript = new URL('dashboard-stream.js', document.currentScript.src);
  streamScript.search = new URL(document.currentScript.src).search;
  var directStream = htmx.createEventSource;
  htmx.createEventSource = function(url) {
    var script = new URL(streamScript);
    script.searchParams.set('wt', new URL(url, location.href).searchParams.get('wt') || '');
    var worker;
    try { worker = new SharedWorker(script); }
    catch (e) { return directStream(url); }
    var port = worker.port, source = new EventTarget(), names = new Set(), pending = [];
    source.url = new URL(url, location.href).href;
    source.readyState = EventSource.CONNECTING;
    source.addEventListener = function(name, handler) {
      EventTarget.prototype.addEventListener.call(this, name, handler);
      if (names.has(name)) return;
      names.add(name);
      if (!pending.length) queueMicrotask(function() { port.postMessage(pending); pending = []; });
      pending.push(name);
    };
    source.setEmbedFiles = files => port.postMessage({files});
    source.close = function() {
      if (source.readyState === EventSource.CLOSED) return;
      source.readyState = EventSource.CLOSED;
      port.postMessage('close');
      port.close();
      window.removeEventListener('pagehide', source.close);
    };
    window.addEventListener('pagehide', source.close);
    port.onmessage = function(e) {
      if (source.readyState === EventSource.CLOSED) return;
      var msg = e.data;
      if (msg.type === 'open') {
        source.readyState = EventSource.OPEN;
        source.onopen(e);
      } else if (msg.type === 'error') {
        if (msg.state === EventSource.CLOSED) source.close();
        else source.readyState = msg.state;
        source.onerror(e);
      } else if (msg.type === 'embed-versions') receiveEmbedVersions(source, new Map(msg.data));
      else source.dispatchEvent(new MessageEvent(msg.type, {data:msg.data}));
    };
    worker.onerror = function(e) {
      if (source.readyState === EventSource.CLOSED) return;
      htmx.createEventSource = directStream;
      source.close();
      source.onerror(e);
    };
    return source;
  };
  window.addEventListener('pageshow', function(e) {
    if (e.persisted) { reconnectSse(); onFullReload(); }
  });
}

/* Append the active `?wt=` to a same-origin server URL, merging with any query
   string the URL already carries (e.g. /export?root=<path>).
   No-op when ACTIVE_WT is '' (launch worktree) or in standalone mode. */
function wtUrl(url) {
  if (!ACTIVE_WT) return url;
  var sep = url.indexOf('?') === -1 ? '?' : '&';
  return url + sep + 'wt=' + encodeURIComponent(ACTIVE_WT);
}

/* ── Live sidebar and reader updates ── */
/* parent('a/b/c') -> 'a/b'; parent('a') -> '' (root); parent('') -> null. */
function parentPath(path) {
  if (!path) return null;
  var i = path.lastIndexOf('/');
  return i === -1 ? '' : path.slice(0, i);
}

/* Capture open branches before htmx replaces the node, then hydrate only
   that subtree. A parent edit can replace the active row too. */
function onTaskUpdate(path) {
  searchNeedsRefresh = true;
  if (document.getElementById('search-palette').classList.contains('open')) {
    clearTimeout(onTaskUpdate.searchTimer);
    onTaskUpdate.searchTimer = setTimeout(refreshSearchIndex, 100);
  }
  var oldNode = document.getElementById(navNodeId(path));
  var folds = oldNode ? expandedNavPaths(oldNode) : [];
  var wt = ACTIVE_WT;
  setTimeout(async function() {
    var node = document.getElementById(navNodeId(path));
    if (!node || node === oldNode || wt !== ACTIVE_WT) return;
    initNavRows(node);
    await restoreExpandedNavPaths(folds);
    if (reproWithin(activePath, path)) await restoreActiveRow(activePath);
    if (!node.isConnected || wt !== ACTIVE_WT) return;
    if (reproWithin(activePath, path)) highlightSidebar(document.getElementById(navNodeId(activePath)));
    updateBreadcrumb(activePath, activeArtifactPath);
    refreshTaskReferences();
    if (reproWithin(activePath, path) && !activeArtifactPath) loadActiveNode(activePath);
    if (path !== activePath && parentPath(path) === activePath) renderSubtasks();
  }, 0);
}

/* A tree change or reconnect is navigation only when the selection vanished. */
async function onFullReload() {
  var wt = ACTIVE_WT;
  var nav = document.getElementById('nav-tree');
  var top = nav.scrollTop;
  var focused = nav.contains(document.activeElement) && document.activeElement.closest('.task-node');
  /* Capture the open branches before the rebuild wipes them, so the tree
     reopens where the user left it instead of folding back to the root. */
  var expanded = getExpandedNavPaths();
  _artifactManifests = Object.create(null);
  var metadata = Promise.all([refreshSearchIndex(), fetchWorktrees()]);
  if (!await loadNavTree() || wt !== ACTIVE_WT) return;
  await Promise.all([restoreExpandedNavPaths(expanded), restoreActiveRow(activePath), metadata]);
  if(wt!==ACTIVE_WT)return;
  var wanted=activePath,target = resolveSurvivingPath(wanted);
  if (target !== wanted) {
    restoring = true;
    history.replaceState({ path: target, wt: ACTIVE_WT }, '', '#/' + target);
    setActive(target);
    restoring = false;
  } else {
    highlightSidebar(document.getElementById(navNodeId(target)));
    if (focused && document.activeElement === document.body) {
      var row = document.getElementById(focused.id);
      if (row) row.querySelector('.task-row').focus({preventScroll:true});
    }
    nav.scrollTop = top;
    updateBreadcrumb(target, activeArtifactPath);
    renderSubtasks();
    if (activeArtifactPath) loadActiveArtifact(target, activeArtifactPath, true);
    else loadActiveNode(target);
  }
  onReproUpdated();
}

/* The search index includes tasks whose sidebar rows are still lazy. */
function resolveSurvivingPath(path) {
  var p = path;
  var tasks = workspaceTaskIndex().searchByPath;
  while (p) {
    if (tasks[p] || document.getElementById(navNodeId(p))) return p;
    p = parentPath(p);
  }
  return '';  /* root */
}

/* ── Comment UI: suppress SSE node-swap after local comment changes ── */
var _commentEditPaths = {};  /* taskPath -> timestamp of last local comment op */
var _activeCommentEdit = null; /* { textarea: el, ... } — at most one open editor */

/* ── htmx SSE pre-message: the single dispatch point for task:<path> edits ──
   htmx owns the declarative `sse-swap="task:<path>"` swap of the body-free
   sidebar row. We hook sseBeforeMessage (not sseMessage) because the row swap is
   `hx-swap="outerHTML"`: htmx fires sseMessage on the *old* element AFTER it has
   been detached by the swap, so a body-level sseMessage listener never sees it.
   sseBeforeMessage fires on the still-attached row, before the swap, and bubbles
   to body — so it's the reliable place to react.

   event.target is the matched sidebar row (data-path); event.data is the new
   body-free fragment. Two responsibilities:
     1. Comment-edit suppression: a local comment write records a timestamp in
        _commentEditPaths; when the watcher's own echo for that path lands within
        3s, preventDefault so htmx doesn't clobber the freshly-edited row, clear
        the window, and skip the detail-panel refresh (re-fetching /node mid-edit
        would clobber the open editor).
     2. Dispatch onTaskUpdate to restore navigation and refresh the reader. */
function withinCommentEditWindow(taskPath) {
  var ts = _commentEditPaths[taskPath];
  return !!(ts && (Date.now() - ts) < 3000);
}
document.body.addEventListener('htmx:sseBeforeMessage', function(event) {
  var artifactOwner = event.target && event.target.dataset
    ? event.target.dataset.artifactOwner
    : undefined;
  if (artifactOwner !== undefined) {
    event.preventDefault();
    try {
      var artifactData = event.detail && event.detail.data !== undefined
        ? event.detail.data
        : event.data;
      refreshAttachmentManifest(artifactOwner, JSON.parse(artifactData));
    } catch (e) {
      if (artifactOwner === activePath && activeArtifactPath) {
        var activeRegion = document.getElementById('active-node');
        if (activeRegion) {
          activeRegion.replaceChildren(artifactStateNote('The updated attachment list could not be read.'));
        }
      }
    }
    return;
  }
  var taskPath = event.target && event.target.dataset ? event.target.dataset.path : undefined;
  if (taskPath === undefined) return;  /* not a sidebar row (summary bar / full-reload) */
  if (withinCommentEditWindow(taskPath)) {
    event.preventDefault();
    delete _commentEditPaths[taskPath];
    return;
  }
  onTaskUpdate(taskPath);
  /* Recompute the sidebar comment-count badges after the row swap settles.
     Debounced so a burst of task: events (e.g. a script touching several
     tasks) collapses to a single /api/comments/summary fetch and a single
     badge repaint instead of one per event. */
  scheduleTreeCommentBadgeRefresh();
});

/* ── Worktree selector ──
   "Switching" is a navigation, not a server mutation: the selector pushes a new
   ?wt= into the URL and re-renders this tab's panels against that worktree. No
   POST, no all-clients SSE reload — other tabs viewing other worktrees are
   untouched. The option value is the worktree's ?wt= token (wt_id); the launch
   worktree's token is '' so its URL stays clean (`/` with no ?wt=). The current
   selection follows the URL (ACTIVE_WT), falling back to the launch worktree. */

/* The launch worktree's id from the last /api/worktrees fetch, used to map the
   empty (default) selector value <-> the launch worktree. */
var _launchWtId = '';
/* path (project root) of each worktree by its wt_id, so PROJECT_ROOT can follow
   the active ?wt= without another round-trip. */
var _wtProjectRoots = {};
/* resolved task-root absolute path of each worktree by its wt_id, so
   RESOLVED_ROOT / ROOT_PREFIX (the file-link base) can follow the active ?wt=. */
var _wtResolvedRoots = {};
/* Human name of each worktree by its wt_id, for the tab title's worktree half. */
var _wtTabLabels = {};

/* What to call a worktree: its branch, or its directory name when it has none
   (detached HEAD). The selector decorates this with the tree's title and the
   agent marker; the tab title uses it bare. */
function worktreeLabel(wt) {
  return wt.branch || wt.path.split('/').pop();
}

/* Signature of the last-rendered worktree option set (ids + labels + active
   id). Lets a refresh-on-open re-fetch skip the innerHTML rebuild when nothing
   changed, so reopening the dropdown never flickers the native popup. */
var _wtSignature = '';
/* The picker may be open: a press or a key opens it. */
var _wtPicking = false;
/* The last list the server gave. */
var _wtData = null;

function populateWorktreeSelector(data) {
  var selector = document.getElementById('worktree-selector');
  var select = document.getElementById('worktree-select');
  if (!selector || !select) return;

  var current = document.getElementById('header-worktree');

  /* The active worktree = the URL's ?wt=, defaulting to the launch worktree when
     the URL names none. Match the option whose token equals that id. A page whose
     worktree left the list keeps it as a choice that is not available, so the
     others stay in reach. */
  var activeId = ACTIVE_WT || _launchWtId;
  var worktrees = data && data.worktrees || [];
  if (worktrees.length && !worktrees.some(function(wt) { return (wt.wt_id || '') === activeId; })) {
    worktrees = [{ wt_id: activeId, gone: true }].concat(worktrees);
  }

  /* Hide if single worktree or no data */
  if (worktrees.length <= 1) {
    selector.style.display = 'none';
    if (current) current.hidden = true;
    _wtSignature = '';
    return;
  }

  if (current) {
    current.textContent = '⎇ ' + (_wtTabLabels[activeId] || activeId);
    current.hidden = false;
  }

  /* Rewriting the options under an open picker loses the choice being made.
     Leaving the selector fetches the list again. */
  var active = activeId === data.launch_wt_id ? '' : activeId;
  if (_wtPicking &&
      Array.from(select.options).some(function(opt) { return opt.value === active; })) {
    select.value = active;
    return;
  }

  /* Skip the rebuild when the option set and selection are unchanged. */
  var signature = activeId + '|' + worktrees.map(function(wt) {
    return (wt.wt_id || '') + ':' + (wt.branch || '') + ':' + (wt.plan_title || '') + ':' + (wt.is_agent ? 1 : 0) + (wt.gone ? 1 : 0);
  }).join('|');
  if (signature === _wtSignature && select.options.length) {
    selector.style.display = 'flex';
    return;
  }
  _wtSignature = signature;

  /* Build options */
  select.innerHTML = '';
  worktrees.forEach(function(wt) {
    var opt = document.createElement('option');
    /* Value is the ?wt= token. The launch worktree carries '' so selecting it
       navigates to a clean `/` (handled in switchWorktree). */
    var token = (wt.wt_id === data.launch_wt_id) ? '' : (wt.wt_id || '');
    opt.value = token;
    var label = wt.gone ? 'Not available: ' + (_wtTabLabels[activeId] || activeId) : worktreeLabel(wt);
    opt.disabled = !!wt.gone;
    if (wt.plan_title) label += ' — ' + wt.plan_title;
    if (wt.is_agent) label = '[agent] ' + label;
    opt.textContent = label;
    if (wt.is_agent) opt.style.opacity = '0.6';
    if ((wt.wt_id || '') === activeId) opt.selected = true;
    select.appendChild(opt);
  });

  selector.style.display = 'flex';
}

/* The header VS Code button. With the local-open route it opens the ACTIVE task's
   file in the VS Code window already holding this worktree (the route passes the
   worktree folder alongside the file, so several worktrees of one repo each land
   in their own window); setActive re-points it as the researcher navigates.
   Without the route it keeps its vscode:// deep link to the worktree root
   (PROJECT_ROOT, re-pointed per ?wt= in fetchWorktrees). Labelled "VS Code" —
   "Workspace" is the #btn-workspace view toggle in the same header. Hidden in
   GitHub-file mode, which has no local checkout; doc-mode hides it via the shared
   .open-btn rule and standalone omits it from the template. Idempotent. */
function updateWorktreeOpenHref() {
  var btn = document.getElementById('worktree-open-btn');
  if (!btn) return;
  /* Only a browser on this machine has an editor to open; elsewhere a vscode://
     link would name the server's paths on the viewer's disk. */
  if (REPO_FILE_BASE || !window.LOCAL_OPEN) { btn.style.display = 'none'; return; }
  if (!btn.innerHTML) btn.innerHTML = EDITOR_ICON + '<span>VS Code</span>';
  btn.href = taskFileVscodeHref(activePath);
  btn.setAttribute('data-open-path', taskFileOpenPath(activePath));
  btn.setAttribute('data-open-target', 'editor');
  btn.title = "Open this task's file in this worktree's VS Code window";
  btn.style.display = '';
}

function fetchWorktrees() {
  /* Returns the fetch promise so onFullReload / applyWorktree can await the
     refreshed worktree metadata before re-rendering the active card (whose VS
     Code button bakes in PROJECT_ROOT). */
  return fetch(wtUrl('/api/worktrees'))
    .then(function(r) { return r.ok ? r.json() : null; })
    .then(function(data) {
      if (!data) return;
      _wtData = data;
      _launchWtId = data.launch_wt_id || '';
      /* Index each worktree's project root and resolved task root by its ?wt=
         token so PROJECT_ROOT / RESOLVED_ROOT / ROOT_PREFIX can follow the
         active worktree (each worktree's root may sit at a different path and
         even a different basename). */
      _wtProjectRoots = {};
      _wtResolvedRoots = {};
      data.worktrees.forEach(function(wt) {
        _wtProjectRoots[wt.wt_id || ''] = wt.path;
        _wtResolvedRoots[wt.wt_id || ''] = wt.plan_root || '';
        _wtTabLabels[wt.wt_id || ''] = worktreeLabel(wt);
      });
      /* Point PROJECT_ROOT / RESOLVED_ROOT at the URL's worktree so every
         vscode://file/ href resolves against the worktree this tab is bound to.
         The non-empty guard preserves the project-relative roots of a standalone
         export, where the fetch shim returns an empty worktree list. */
      var activeId = ACTIVE_WT || _launchWtId;
      var root = _wtProjectRoots[activeId];
      if (root) PROJECT_ROOT = root;
      var resolved = _wtResolvedRoots[activeId];
      if (resolved) {
        RESOLVED_ROOT = resolved;
        ROOT_PREFIX = resolved.split('/').filter(function(s) { return s; }).pop() || '';
      }
      populateWorktreeSelector(data);
      updateWorktreeOpenHref();
      /* This fetch lands after the first card render, and again on every
         worktree switch — the tab's worktree half follows it. */
      refreshTabTitle();
    })
    .catch(function() { /* graceful: hide selector */ });
}

/* Selector onchange: navigate this tab to the chosen worktree. The empty value
   is the launch worktree (clean `/`); a non-empty value sets ?wt=<token>. We
   keep the current task path (location.hash) so the same task opens in the new
   worktree when it exists; applyWorktree's sidebar rebuild falls back to the
   nearest surviving ancestor when it does not. */
function switchWorktree(token) {
  token = token || '';
  if (token === ACTIVE_WT) return;
  /* On a phone the selector sits in a menu that covers the page it switches. */
  var toggle = document.getElementById('project-toggle');
  if (toggle && toggle.offsetWidth) {
    toggle.setAttribute('aria-expanded', 'false');
    toggle.focus({ preventScroll: true });
  }
  var hash = location.hash || '';
  var search = token ? ('?wt=' + encodeURIComponent(token)) : '';
  history.pushState(
    { path: parseHash(), attachment: parseArtifactHash(), wt: token },
    '',
    location.pathname + search + hash
  );
  applyWorktree(token, parseHash(), parseArtifactHash());
}

/* Re-point the whole tab at worktree *wtId* (the ?wt= token) without a full page
   reload: update ACTIVE_WT, reconnect the live-reload stream to the new
   worktree, refresh PROJECT_ROOT + the selector, then rebuild the sidebar and
   re-render the panels for *path* (or its nearest surviving ancestor). Used by
   the selector and by back/forward across a ?wt= boundary. */
async function applyWorktree(wtId, path, artifactPath) {
  /* Finish an existing inline edit against its owner before changing routes.
     Old controls and in-flight reader responses must not reach the next tree. */
  _dismissActiveEdit();
  _commentEditPaths = {};
  loadActiveNode._token = (loadActiveNode._token || 0) + 1;
  resetArtifactPreview();
  filePeekClose();
  releaseReaderPreview(document.querySelector('#repro-detail .repro-file-preview'));
  document.getElementById('repro-detail').replaceChildren();
  document.getElementById('active-node').replaceChildren();
  _reproWorktrees[ACTIVE_WT]={projectMap:_projectMap,file:_reproFile,fileOverview:_fileOverview,nav:JSON.parse(JSON.stringify(_reproNav)),viewport:Object.assign({},_reproViewport),entered:_reproEntered,view:currentView,phoneReader:_reproPhoneReader,inspectorClosed:_reproInspectorClosed,notice:_reproNotice,filters:JSON.parse(JSON.stringify(_workspaceFilters))};
  stopEmbedWatch();
  ACTIVE_WT = wtId || '';
  populateWorktreeSelector(_wtData);
  reproCloseFloats(false);
  _reproExplainCache = {};
  reproBuildSession();
  if (reproActionsOn()) reproPollBuild();
  var remembered=_reproWorktrees[ACTIVE_WT];
  _workspaceFilters=normalizeWorkspaceFilters(remembered&&remembered.filters);
  _projectMap=!!(remembered&&remembered.projectMap);
  _fileOverview=remembered&&remembered.fileOverview||null;_reproFile=remembered&&remembered.file||'';
  _reproNav=remembered?remembered.nav:{selected:'',expanded:[]};
  _reproViewport=remembered?remembered.viewport:{x:0,y:0,zoom:1};
  _reproPhoneReader=!!remembered?.phoneReader;
  reproSizeWorkspace();
  document.getElementById('workspace').classList.toggle('dag-full-reader',_reproReaderCompact);
  document.getElementById('workspace').classList.toggle('dag-reader-closed',_reproReaderClosed);
  _reproEntered=!!remembered;_reproSelected=_reproNav.selected;
  _reproData=null;_reproPending=null;_reproLoadSeq++;_reproLayoutCache=null;_reproInspectorClosed=!!(remembered&&remembered.inspectorClosed);_reproNotice=remembered?remembered.notice:'';_reproViewNext=remembered?'':'open';
  _artifactManifests = Object.create(null);
  _attachmentExpanded = {};
  SEARCH_INDEX = [];
  pathTitles = {};
  reconnectSse();
  await Promise.all([loadNavTree(), refreshSearchIndex(), fetchWorktrees()]);
  if (ACTIVE_WT !== (wtId || '')) return;
  var target = resolveSurvivingPath(path || '');
  restoring = true;
  if (target !== (path || '')) {
    history.replaceState({ path: target, wt: ACTIVE_WT }, '', location.pathname + location.search + '#/' + target);
  }
  setActive(target, target === (path || '') ? (artifactPath || '') : '');
  scheduleTreeCommentBadgeRefresh();
  showView(remembered?remembered.view:'workspace');
  history.replaceState({wt:ACTIVE_WT,fileOverview:_fileOverview},'',reproHash());
  applyWorkspaceFilters(false);
  restoring = false;
  if (currentView === 'workspace') loadReproData(false).then(function(data) {
    if (data === _reproData) renderReproDetail(_reproSelected);
  }).catch(function() {});
}

/* Re-point the htmx SSE stream at the active worktree's /events. The htmx sse
   extension caches its EventSource in the connect element's internalData; close
   the old one (left open, it keeps delivering the previous worktree's summary
   and reload events to this page), rewrite sse-connect to carry the new ?wt=, then re-process the
   element so the extension opens a fresh source and re-binds every sse-swap
   listener under it (summary bar, full-reload sentinel, and — after the sidebar
   rebuild re-runs htmx.process — the nav rows). No-op in standalone mode. */
function reconnectSse() {
  if (window.STANDALONE || !window.htmx) return;
  var main = document.querySelector('.main-content');
  if (!main) return;
  /* htmx 2 keeps that record on the element and exposes no getter for it; the
     stream the last htmx:sseOpen reported covers a build that stores it elsewhere. */
  var data = main['htmx-internal-data'], source = (data && data.sseEventSource) || _sseSource;
  if (source) { try { source.close(); } catch (e) {} }
  if (data) data.sseEventSource = null;
  main.setAttribute('sse-connect', wtUrl('/events'));
  _sseOpened = false;
  _sseSource = null;
  htmx.process(main);
}

/* Refresh the worktree list as the user reaches for the selector, so a worktree
   created or removed since page load shows up. On a phone, opening the menu
   that holds it does this (initProjectMenu). */
function initWorktreeSelectorRefresh() {
  var select = document.getElementById('worktree-select');
  if (!select) return;
  function done() { _wtPicking = false; }
  select.addEventListener('pointerenter', fetchWorktrees);
  select.addEventListener('focus', fetchWorktrees);
  select.addEventListener('pointerdown', function() { _wtPicking = true; });
  select.addEventListener('keydown', function(e) { if (e.key !== 'Tab') _wtPicking = true; });
  select.addEventListener('change', done);
  select.addEventListener('blur', function() { done(); fetchWorktrees(); });
  document.addEventListener('pointerdown', function(e) { if (e.target !== select) done(); });
}

/* Fetch worktrees on page load */
fetchWorktrees();
initWorktreeSelectorRefresh();

/* ── SSE full-reload: structural changes (task added/deleted, worktree switch) ──
   #sse-full-reload carries hx-swap="none", so htmx never mutates the DOM for this
   event — the sse extension calls api.swap with a none-spec and fires no
   htmx:beforeSwap. The reliable signal is htmx:sseBeforeMessage on the element
   itself (the same hook task:<path> rows use); use it purely as a trigger to
   rebuild the sidebar and restore activePath. */
var fullReloadEl = document.getElementById('sse-full-reload');
if (fullReloadEl) {
  fullReloadEl.addEventListener('htmx:sseBeforeMessage', function() { onFullReload(); });
}

/* ── SSE reopen: the stream dropped, so events may have been missed ──
   The server reloads a page on its first connect only when the tree changed
   since the cache it was rendered from. Every later open of the same stream
   (a server restart, a network drop) refetches here, since the page may be
   older than that cache. reconnectSse resets the flag: a worktree switch
   reloads by itself. */
var _sseOpened = false, _sseSource = null;
document.body.addEventListener('htmx:sseOpen', function(e) {
  var source = e.detail?.source;
  if (source && source !== _sseSource) {
    _sseSource = source;
    if (!source.setEmbedFiles) {
      source.setEmbedFiles = bindEmbedChannel(source, versions => receiveEmbedVersions(source, versions));
    }
    watchedEmbeds = [];
    scheduleEmbedWatch();
  }
  if (_sseOpened) onFullReload();
  _sseOpened = true;
});

/* ── SSE repro-updated: a build rewrote the committed lock ──
   Same hx-swap="none" trigger-only pattern as full-reload; the payload is empty
   because the client re-fetches both reproduction payloads itself. */
var reproUpdatedEl = document.getElementById('sse-repro-updated');
if (reproUpdatedEl) {
  reproUpdatedEl.addEventListener('htmx:sseBeforeMessage', function() { onReproUpdated(); });
}

/* ════════════════════════════════════════════════════════════════════════
   Sidebar navigation tree — fills #nav-tree and is the only place the sidebar's
   fold state and active highlight live.
   ──────────────────────────────────────────────────────────────────────
   The sidebar is navigation-only: rows carry no task body. Two affordances per
   row — the disclosure caret folds children *in the sidebar only* (a local
   state independent of activePath), and the row label calls setActive(). The
   active highlight, ancestor auto-expand, and scroll-into-view are derived
   from activePath via updateSidebar(), so there is no second source of truth.
   ════════════════════════════════════════════════════════════════════════ */

/* Fetch the body-free nav tree, populate #nav-tree, then index its titles so
   the breadcrumb can show real titles. Resolves once the inline rows exist;
   deeper (>=3) branches stay lazy until their caret first opens. */
async function loadNavTree() {
  var container = document.getElementById('nav-tree');
  return container && loadNavFragment(container, '/nav');
}

/* Only newly inserted rows need titles, tree levels and attachment branches.
   Selection changes leave these rows and their step summaries intact. */
function initNavRows(scope) {
  var nodes = Array.from(scope.querySelectorAll('.task-node'));
  if (scope.matches('.task-node')) nodes.unshift(scope);
  nodes.forEach(function(node) {
    var row = node.querySelector(':scope > .task-row');
    row.setAttribute('aria-level', String(nodeDepth(node)));
    if (node.dataset.path !== undefined) pathTitles[node.dataset.path] = row.querySelector('.task-title-text').textContent;
  });
  syncTreeRollups(nodes);
  if (workspaceFilterCount()) applyWorkspaceFilters(false);
  else refreshRovingTabindex();
  loadAttachmentBranches(nodes);
}

async function loadNavFragment(container, url) {
  var wt = ACTIVE_WT;
  try {
    var resp = await fetch(wtUrl(url));
    if (!resp.ok) return false;
    var html = await resp.text();
    if (wt !== ACTIVE_WT || !container.isConnected) return false;
    container.innerHTML = html;
    initNavRows(container);
    /* innerHTML bypasses htmx's automatic SSE wiring. */
    if (window.htmx) htmx.process(container);
    return true;
  } catch (e) { return false; }
}

/* DOM id of a nav row, mirroring nav_node.html's id attribute (path with '/'
   replaced by '-', falling back to 'root' when empty) — the root task (empty
   path) is `task-root`, not `task-`. */
function navNodeId(path) {
  return 'task-' + ((path || '').replace(/\//g, '-') || 'root');
}

/* Caret/label click handling, delegated from #nav-tree so it survives the
   innerHTML swaps from /nav and lazy /nav/{path} loads. */
function initSidebarEvents() {
  var container = document.getElementById('nav-tree');
  if (!container) return;
  container.addEventListener('click', function(ev) {
    var toggle = ev.target.closest('.task-toggle');
    if (toggle && container.contains(toggle) && !toggle.classList.contains('leaf')) {
      ev.stopPropagation();
      toggleNavCaret(toggle.closest('.task-node'));
      return;
    }
    var row = ev.target.closest('.task-row');
    if (row && container.contains(row)) {
      var node = row.closest('.task-node');
      if (node && node.dataset.path !== undefined) reproFollowTask(node.dataset.path);
    }
  });
}

/* Fold/unfold one node's children in the sidebar only — never touches
   activePath. On first open of a lazy (>=3 depth) branch, fetch its children
   via /nav/{path} and index the new titles. */
async function toggleNavCaret(node) {
  if (!node) return;
  var toggle = node.querySelector(':scope > .task-row > .task-toggle');
  var children = node.querySelector(':scope > .task-children');
  if (!toggle || !children) return;

  var row = node.querySelector(':scope > .task-row');

  if (toggle.classList.contains('expanded')) {
    _openNavPaths.delete(node.dataset.path);
    toggle.classList.remove('expanded');
    children.style.display = 'none';
    if (row) row.setAttribute('aria-expanded', 'false');
    refreshRovingTabindex();   /* rows just hidden may have held the tabbable row */
    return;
  }

  await expandNavNode(node);
  refreshRovingTabindex();
}

/* Paths of the open branches. A live update replaces rows with folded ones, and
   the next update can land before the last has reopened its branches, so the
   rows on the page cannot say what was open. */
var _openNavPaths = new Set();

/* Expand a node's children in the sidebar (no toggle of activePath). Loads
   lazily if needed so the next segment of an ancestor walk is present. */
async function expandNavNode(node) {
  if (!node) return;
  var toggle = node.querySelector(':scope > .task-row > .task-toggle');
  var children = node.querySelector(':scope > .task-children');
  if (!toggle || toggle.classList.contains('leaf') || !children) return;
  _openNavPaths.add(node.dataset.path);
  toggle.classList.add('expanded');
  children.style.display = '';
  var row = node.querySelector(':scope > .task-row');
  if (row) row.setAttribute('aria-expanded', 'true');
  await loadNavChildren(node);
}

async function loadNavChildren(node) {
  if (node.dataset.needsLoad === 'true') {
    if (!node._loading) {
      var children = node.querySelector(':scope > .task-children');
      node._loading = loadNavFragment(children, '/nav/' + node.dataset.path).then(function(ok) {
        if (ok) delete node.dataset.needsLoad;
        node._loading = null;
        return ok && restoreOpenBranches(node.dataset.path);
      });
    }
    await node._loading;
  }
}

/* A collapsed ancestor may hide a lazy branch. Keep the selected task's
   event listeners attached without changing which branches are open. */
async function restoreActiveRow(path) {
  var node = document.getElementById(navNodeId(path));
  if (!node && path) {
    var parent = await restoreActiveRow(parentPath(path));
    if (parent && parent.isConnected) await loadNavChildren(parent);
    node = document.getElementById(navNodeId(path));
  }
  return node;
}

/* Reopen the open branches at or below *path* after their rows were replaced. */
function restoreOpenBranches(path) {
  return restoreExpandedNavPaths(Array.from(_openNavPaths).filter(function(p) { return reproWithin(p, path); }));
}

/* Re-open the given paths after a fresh /nav rebuild. Shallow-to-deep so each
   parent is expanded (lazy-loading its children into the DOM) before its
   descendants are reached — deeper paths need their ancestor's lazy-loaded
   children in the DOM to be found at all. Paths that share a depth have no
   such dependency on each other, so each depth level's expandNavNode fetches
   run concurrently; only crossing to the next depth level waits. Best-effort:
   paths whose task was deleted are simply absent and skipped. */
async function restoreExpandedNavPaths(paths) {
  if (!paths || !paths.length) return;
  var byDepth = {};
  paths.forEach(function(p) {
    var depth = p ? p.split('/').length : 0;
    (byDepth[depth] = byDepth[depth] || []).push(p);
  });
  var depths = Object.keys(byDepth).map(Number).sort(function(a, b) { return a - b; });
  for (var i = 0; i < depths.length; i++) {
    await Promise.all(byDepth[depths[i]].map(function(p) {
      var node = document.getElementById(navNodeId(p));
      return node ? expandNavNode(node) : Promise.resolve();
    }));
  }
}

/* updateSidebar(path): the activePath-derived sidebar refresh. Highlights
   exactly the matching row, opens the branches above it and its own children,
   and scrolls it into view. Entirely best-effort — a failed sidebar branch
   never throws and never blocks the main panel, which fetches by full path. */
async function updateSidebar(path) {
  var container = document.getElementById('nav-tree');
  if (!container) return;

  /* Exactly one active row: clear the previous highlight + aria-selected. */
  container.querySelectorAll('.task-row.nav-active').forEach(function(r) {
    r.classList.remove('nav-active');
    r.removeAttribute('aria-selected');
  });

  var target = await openNavPath(path).catch(function() {});
  if (target && path === activePath) highlightSidebar(target, true);
}

/* Open every branch from the root row down to *path*, loading each level before
   looking for the next, and return the node of *path*. An update can replace
   rows behind the walk, which then starts over. */
async function openNavPath(path) {
  var segs = path ? path.split('/') : [], walked = [], node;
  for (var i = 0; i <= segs.length; i++) {
    node = document.getElementById(navNodeId(segs.slice(0, i).join('/')));
    if (!node) continue;
    walked.push(node);
    await expandNavNode(node);
  }
  if (path !== activePath || walked.every(function(n) { return n.isConnected; })) return node;
  return openNavPath(path);
}

function highlightSidebar(target, reveal) {
  var row = target && target.querySelector(':scope > .task-row');
  if (row) {
    row.classList.add('nav-active');
    row.setAttribute('aria-selected', 'true');
    refreshRovingTabindex();
    if (reveal) requestAnimationFrame(revealActiveRow);
  }
}

/* Where a row sits below the top of the sidebar, and whether any of it shows. */
function navRowSpot(row) {
  var box = document.getElementById('nav-tree').getBoundingClientRect(), r = row.getBoundingClientRect();
  return { top: r.top - box.top, shown: r.height > 0 && r.bottom > box.top && r.top < box.bottom };
}

/* The row of the open file when the sidebar shows it, else the active task's. */
function activeNavRow() {
  var nav = document.getElementById('nav-tree');
  var file = activeArtifactPath && Array.from(nav.querySelectorAll('.attachment-file-row')).find(function(row) {
    return row.offsetHeight && row.dataset.artifactOwner === activePath && row.dataset.artifactPath === activeArtifactPath;
  });
  return file || nav.querySelector('.task-row.nav-active');
}

/* Bring the active row into view: to the middle when it was out of sight, so
   the tasks around it show too. */
function revealActiveRow() {
  if (_sidebarHold) _sidebarHold.reveal = true;
  var row = activeNavRow();
  if (row) row.scrollIntoView({ block: navRowSpot(row).shown ? 'nearest' : 'center' });
}

/* The reader's place in the sidebar: the active row while it shows, else the
   top row. */
function sidebarSpot() {
  var nav = document.getElementById('nav-tree');
  var shown = function(row) { return row && navRowSpot(row).shown; };
  var row = shown(activeNavRow()) ? nav.querySelector('.task-row.nav-active')
    : Array.from(nav.querySelectorAll('.task-row')).find(shown);
  return { scroll: nav.scrollTop, row: row && row.parentElement.id, top: row && navRowSpot(row).top };
}

/* Run *update*, which redraws sidebar rows, and return the reader to the same
   place. Updates overlap, so the first records the place and the last restores
   it. In between, a reader who scrolls moves the place, and a row brought into
   view is brought back at the end. */
var _sidebarHold = null;
async function holdSidebar(update) {
  var hold = _sidebarHold = _sidebarHold || Object.assign({ updates: 0 }, sidebarSpot());
  hold.updates++;
  try { return await update(); }
  finally {
    if (!--hold.updates) {
      _sidebarHold = null;
      var nav = document.getElementById('nav-tree'), held = hold.row && document.getElementById(hold.row);
      if (held && held.offsetHeight) nav.scrollTop += navRowSpot(held.querySelector(':scope > .task-row')).top - hold.top;
      else nav.scrollTop = hold.scroll;
      if (hold.reveal) revealActiveRow();
    }
  }
}
function initSidebarHold() {
  var nav = document.getElementById('nav-tree');
  ['wheel', 'touchmove', 'keydown'].forEach(function(type) {
    nav.addEventListener(type, function() {
      if (_sidebarHold) Object.assign(_sidebarHold, { reader: true, reveal: false });
    }, { capture: true, passive: true });
  });
  nav.addEventListener('scroll', function() {
    if (_sidebarHold && _sidebarHold.reader) Object.assign(_sidebarHold, sidebarSpot());
  }, { passive: true });
}

/* ════════════════════════════════════════════════════════════════════════
   Sidebar chrome — pin/unpin auto-hide, resizable width, narrow-screen drawer.
   ──────────────────────────────────────────────────────────────────────
   Pure presentation: none of this touches activePath. The workspace carries
   the mode class (.sb-pinned / .sb-unpinned / .sb-drawer) and the live
   --sidebar-width custom property; the sidebar slides via transform so pin and
   reveal stay smooth. Pin state + chosen width persist in localStorage.
   ════════════════════════════════════════════════════════════════════════ */
var SB_WIDTH_MIN = 200, SB_WIDTH_DEFAULT = 280;
var SB_NARROW = 860;                 /* px: below this the sidebar is a drawer */
var sbPinned = true;                 /* set from localStorage on init */
var sbWidth = SB_WIDTH_DEFAULT;
var _sbHideTimer = null;             /* auto-hide grace-delay timer (unpinned) */

function workspaceEl() { return document.getElementById('workspace'); }

/* Capability detection: a coarse-pointer / no-hover device (phone, tablet) has
   no usable hover, so the hover-reveal .sb-unpinned mode is unreachable by tap.
   Cached matchMedia, re-evaluated when an iPad gains/loses a trackpad keyboard
   (the `change` listener in initSidebarChrome re-applies the mode). */
var _sbTouchMQ = (typeof window.matchMedia === 'function')
  ? window.matchMedia('(hover: none), (pointer: coarse)') : null;
function sbIsTouch() { return !!(_sbTouchMQ && _sbTouchMQ.matches); }

/* Portrait orientation (touch tablets in portrait always get the drawer, so a
   12.9" iPad at 1024×1366 portrait is treated as a tablet, not a desktop). */
var _sbPortraitMQ = (typeof window.matchMedia === 'function')
  ? window.matchMedia('(orientation: portrait)') : null;
function sbIsPortrait() { return !!(_sbPortraitMQ && _sbPortraitMQ.matches); }

/* Apply the chosen width as the workspace custom property + sync the resizer's
   aria-valuenow. Clamped by the caller. */
function applySidebarWidth(w) {
  sbWidth = w;
  renderSidebarWidth(w);
}

/* Paint a width without touching the sbWidth preference: the mode re-clamp
   in applySidebarMode shows a narrower width while a drawer cap binds, but the
   user's chosen width must survive rotating back to a roomier layout. */
function renderSidebarWidth(w) {
  var ws = workspaceEl();
  if (ws) ws.style.setProperty('--sidebar-width', w + 'px');
  var rz = document.getElementById('sidebar-resizer');
  if (rz) {
    rz.setAttribute('aria-valuenow', String(w));
    rz.setAttribute('aria-valuemax', String(sidebarWidthMax()));
  }
}

/* Reachable max for the current mode: the drawer is CSS-capped at 86vw, so
   the JS cap matches and the handle never runs past the drawer's real edge. */
function sidebarWidthMax() {
  var ws = workspaceEl();
  if (ws && ws.classList.contains('sb-drawer')) {
    return Math.max(SB_WIDTH_MIN, Math.floor(window.innerWidth * 0.86));
  }
  return Math.max(SB_WIDTH_MIN,ws.clientWidth-360);
}

function clampSidebarWidth(w) {
  if (isNaN(w)) return SB_WIDTH_DEFAULT;
  return Math.max(SB_WIDTH_MIN, Math.min(sidebarWidthMax(), Math.round(w)));
}

/* A collapsed touch sidebar opens as a drawer. Only a mouse can reveal a rail. */
function applySidebarMode() {
  var ws = workspaceEl();
  if (!ws) return;
  var touch = sbIsTouch();
  var forcedDrawer = ws.clientWidth <= SB_NARROW || (touch && sbIsPortrait());
  var drawer = forcedDrawer || (touch && !sbPinned);
  var unpinned = !drawer && !sbPinned;
  document.getElementById('pin-toggle').hidden = forcedDrawer;
  ws.classList.toggle('sb-touch', touch);
  ws.classList.toggle('sb-drawer', drawer);
  document.getElementById('sidebar').inert = drawer && !ws.classList.contains('sb-drawer-open');
  ws.classList.toggle('sb-pinned', !drawer && sbPinned);
  ws.classList.toggle('sb-unpinned', unpinned);
  /* Mirror drawer mode onto <body>: the hamburger lives in the header (outside
     the workspace), so the header chrome keys off the body class to show it
     above the 860px width breakpoint (touch landscape collapsed to drawer). */
  document.body.classList.toggle('sb-drawer-mode', drawer);
  /* The drawer cap (86vw) can be tighter than the desktop max: show the
     clamped width but keep the sbWidth preference intact. */
  renderSidebarWidth(clampSidebarWidth(sbWidth));
  if (!unpinned) {
    /* Leaving the unpinned hover context: clear any reveal state. */
    ws.classList.remove('sb-revealed');
    clearTimeout(_sbHideTimer);
  }
  if (!drawer) closeDrawer();   /* a resize/rotate out of drawer drops it */
  syncPinToggle();
}

function syncPinToggle() {
  var btn = document.getElementById('pin-toggle');
  if (!btn) return;
  btn.setAttribute('aria-pressed', sbPinned ? 'true' : 'false');
  if (sbIsTouch()) {
    /* On touch the two pin states map to persistent-pinned <-> drawer, not
       pinned <-> auto-hide (there is no hover to reveal an auto-hidden bar). */
    if (sbPinned) {
      btn.setAttribute('aria-label', 'Collapse sidebar to drawer');
      btn.title = 'Pinned — tap to collapse to a drawer';
    } else {
      btn.setAttribute('aria-label', 'Pin sidebar (keep open)');
      btn.title = 'Drawer — tap to pin open';
    }
  } else if (sbPinned) {
    btn.setAttribute('aria-label', 'Unpin sidebar (auto-hide)');
    btn.title = 'Pinned — click to auto-hide';
  } else {
    btn.setAttribute('aria-label', 'Pin sidebar (keep open)');
    btn.title = 'Auto-hide — click to pin';
  }
}

/* Pin toggle: flip pinned/unpinned, persist, re-apply mode. On touch this maps
   pinned <-> drawer; on desktop pinned <-> auto-hide. */
function toggleSidebarPin() {
  sbPinned = !sbPinned;
  try { localStorage.setItem('dashboard-sidebar-pinned', sbPinned ? '1' : '0'); } catch (e) {}
  applySidebarMode();
}

/* ── Unpinned auto-hide: hover the rail/edge to reveal, mouse-leave to hide ── */
function revealSidebar() {
  var ws = workspaceEl();
  if (!ws || !ws.classList.contains('sb-unpinned')) return;
  clearTimeout(_sbHideTimer);
  ws.classList.add('sb-revealed');
}
/* Hide after a short grace delay so a brief cursor slip off the edge doesn't
   snap it shut. A navigation selection calls this with delay=0. */
function hideSidebar(delay) {
  var ws = workspaceEl();
  if (!ws || !ws.classList.contains('sb-unpinned')) return;
  clearTimeout(_sbHideTimer);
  _sbHideTimer = setTimeout(function() {
    ws.classList.remove('sb-revealed');
  }, delay == null ? 220 : delay);
}

function initSidebarChrome() {
  /* Restore persisted pin + width. */
  try {
    var savedPin = localStorage.getItem('dashboard-sidebar-pinned');
    if (savedPin !== null) sbPinned = savedPin === '1';
    var savedW = parseInt(localStorage.getItem('dashboard-sidebar-width'), 10);
    if (!isNaN(savedW)) sbWidth = Math.max(SB_WIDTH_MIN,savedW);
  } catch (e) {}
  applySidebarMode();
  // Start at the saved width or a closed drawer. Only later changes should slide.
  workspaceEl().querySelectorAll(':scope > .sidebar-spacer, :scope > .nav-tree').forEach(function(el) {
    el.getAnimations().forEach(function(a) { a.finish(); });
  });

  var sidebar = document.getElementById('sidebar');

  /* Hover-reveal: the retracted sidebar's visible edge is the hover target (the
     rail is pure decoration above it). Entering reveals; leaving starts the
     grace-delay hide. */
  if (sidebar) {
    sidebar.addEventListener('mouseenter', revealSidebar);
    sidebar.addEventListener('mouseleave', function() { hideSidebar(); });
  }

  initSidebarResizer();

  /* Re-evaluate mode on viewport changes (debounced via rAF). */
  var rafPending = false;
  window.addEventListener('resize', function() {
    if (rafPending) return;
    rafPending = true;
    requestAnimationFrame(function() { rafPending = false; applySidebarMode(); });
  });

  /* Re-evaluate when input capability changes (an iPad gains/loses a pointer
     when a trackpad keyboard attaches/detaches) or the device is rotated —
     a portrait iPad must drop the persistent sidebar for the drawer. */
  function onCapabilityChange() { applySidebarMode(); }
  [_sbTouchMQ, _sbPortraitMQ].forEach(function(mq) {
    if (!mq) return;
    if (mq.addEventListener) mq.addEventListener('change', onCapabilityChange);
    else if (mq.addListener) mq.addListener(onCapabilityChange);  /* older Safari */
  });
}

/* ── Resizable width: pointer drag + keyboard (←/→) on the separator handle ── */
function initSidebarResizer() {
  var rz = document.getElementById('sidebar-resizer');
  var ws = workspaceEl();
  if (!rz || !ws) return;

  var dragging = false;

  function onMove(ev) {
    if (!dragging) return;
    /* Width = pointer X relative to the sidebar's left edge: the workspace
       edge when laid out beside the content, the viewport edge (0) when the
       drawer is fixed to the viewport. */
    var left = ws.classList.contains('sb-drawer') ? 0 : ws.getBoundingClientRect().left;
    applySidebarWidth(clampSidebarWidth(ev.clientX - left));
  }
  function onUp(ev) {
    if (!dragging) return;
    dragging = false;
    ws.classList.remove('sb-resizing');
    document.body.classList.remove('sb-resizing-active');
    try { rz.releasePointerCapture(ev.pointerId); } catch (e) {}
    window.removeEventListener('pointermove', onMove);
    window.removeEventListener('pointerup', onUp);
    window.removeEventListener('pointercancel', onUp);
    persistSidebarWidth();
  }
  rz.addEventListener('pointerdown', function(ev) {
    /* The handle is laid out beside the content (pinned/unpinned) or on the
       open drawer's edge; a closed drawer hides it, so refuse a stray press. */
    if (ws.classList.contains('sb-drawer') && !ws.classList.contains('sb-drawer-open')) return;
    ev.preventDefault();
    dragging = true;
    ws.classList.add('sb-resizing');
    document.body.classList.add('sb-resizing-active');
    /* Unpinned + drag: keep the sidebar revealed so the user sees the resize. */
    revealSidebar();
    /* Capture the pointer so a touch that leaves the strip keeps driving the
       drag; the listeners sit on window so the drag still ends cleanly when
       capture is unavailable. */
    try { rz.setPointerCapture(ev.pointerId); } catch (e) {}
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onUp);
  });

  /* Keyboard: ←/← nudge by 16px, Home/End jump to clamp bounds. */
  rz.addEventListener('keydown', function(ev) {
    var step = ev.shiftKey ? 48 : 16;
    var next = null;
    var shown=Number(rz.getAttribute('aria-valuenow'));
    if (ev.key === 'ArrowLeft')       next = shown - step;
    else if (ev.key === 'ArrowRight') next = shown + step;
    else if (ev.key === 'Home')       next = SB_WIDTH_MIN;
    else if (ev.key === 'End')        next = sidebarWidthMax();
    if (next === null) return;
    ev.preventDefault();
    revealSidebar();
    applySidebarWidth(clampSidebarWidth(next));
    persistSidebarWidth();
  });
}

function persistSidebarWidth() {
  try { localStorage.setItem('dashboard-sidebar-width', String(sbWidth)); } catch (e) {}
}

/* ── Narrow-screen overlay drawer ──
   Toggled by the header hamburger. Open: show backdrop, trap focus inside the
   sidebar, Esc closes, and any navigation (setActive) closes it. Works only in
   drawer mode (narrow); on desktop the hamburger is hidden. */
var _drawerLastFocus = null;       /* element to restore focus to on close */

function toggleDrawer() {
  var ws = workspaceEl();
  if (!ws) return;
  if (ws.classList.contains('sb-drawer-open')) closeDrawer();
  else openDrawer();
}

function openDrawer() {
  var ws = workspaceEl();
  if (!ws || !ws.classList.contains('sb-drawer')) return;
  _drawerLastFocus = document.activeElement;
  ws.classList.add('sb-drawer-open');
  document.getElementById('sidebar').inert = false;
  var ham = document.getElementById('nav-hamburger');
  if (ham) { ham.setAttribute('aria-expanded', 'true'); ham.setAttribute('aria-label', 'Close navigation'); }
  /* Move focus into the drawer so SR/keyboard users land inside it. */
  var first = drawerFocusables()[0];
  if (first) first.focus();
  document.addEventListener('keydown', drawerKeydown);
}

function closeDrawer() {
  var ws = workspaceEl();
  if (!ws || !ws.classList.contains('sb-drawer-open')) return;
  ws.classList.remove('sb-drawer-open');
  document.getElementById('sidebar').inert = ws.classList.contains('sb-drawer');
  var ham = document.getElementById('nav-hamburger');
  if (ham) { ham.setAttribute('aria-expanded', 'false'); ham.setAttribute('aria-label', 'Open navigation'); }
  document.removeEventListener('keydown', drawerKeydown);
  /* Restore focus to the opener (hamburger) for keyboard continuity. */
  if (_drawerLastFocus && document.contains(_drawerLastFocus)) _drawerLastFocus.focus();
  else if (ham) ham.focus();
  _drawerLastFocus = null;
}

/* Focusable elements inside the open drawer, for the focus trap. */
function drawerFocusables() {
  return Array.from(document.querySelectorAll(
    '#sidebar .sidebar-head button, #nav-tree [tabindex="0"], #sidebar-resizer'
  )).filter(function(el) { return el.getClientRects().length; });
}

/* Esc closes; Tab/Shift+Tab cycle within the drawer (focus trap). */
function drawerKeydown(ev) {
  if (ev.defaultPrevented) return;
  if (ev.key === 'Escape') {
    ev.preventDefault();
    closeDrawer();
    return;
  }
  if (ev.key !== 'Tab') return;
  var f = drawerFocusables();
  if (f.length === 0) return;
  var first = f[0], last = f[f.length - 1];
  if (ev.shiftKey && document.activeElement === first) {
    ev.preventDefault(); last.focus();
  } else if (!ev.shiftKey && document.activeElement === last) {
    ev.preventDefault(); first.focus();
  }
}

/* Called from setActive after a navigation: auto-hide the unpinned overlay and
   close the drawer (a selection is a "done navigating" signal). */
function onNavigationChrome() {
  hideSidebar(0);
  closeDrawer();
}

/* ════════════════════════════════════════════════════════════════════════
   Keyboard navigation for the sidebar tree (role="tree", roving tabindex).
   ──────────────────────────────────────────────────────────────────────
   Exactly one row is tab-focusable at a time (roving tabindex); arrows move
   focus among the *visible* rows, →/← expand/collapse (or move in/out), and
   Enter/Space activate via setActive. ARIA (role, aria-expanded, aria-level,
   aria-selected) is applied to the injected rows after every nav load.
   ════════════════════════════════════════════════════════════════════════ */

/* 1-based aria-level from the number of .task-children ancestors. */
function nodeDepth(node) {
  var level = 1, p = node.parentElement;
  while (p) {
    if (p.classList && p.classList.contains('task-children')) level++;
    p = p.parentElement;
  }
  return level;
}

/* Ensure exactly one row is tabbable (tabindex=0): the active row if present,
   else the first visible row. Everything else is tabindex=-1. */
function refreshRovingTabindex() {
  var root = document.getElementById('nav-tree');
  if (!root) return;
  var active = root.querySelector('.attachment-file-row.nav-active')
    || root.querySelector('.task-row.nav-active');
  var target = (active && isRowVisible(active)) ? active : firstVisibleRow();
  setTabStop(root, target);
}

function setTabStop(root, row) {
  root.querySelectorAll('[role="treeitem"][tabindex="0"]').forEach(function(previous) {
    if (previous !== row) previous.tabIndex = -1;
  });
  if (row && row.tabIndex !== 0) row.tabIndex = 0;
}

/* Visible = the row's node and all ancestor groups are displayed (not folded,
   not filtered out). */
function isRowVisible(row) {
  var el = row;
  while (el && el.id !== 'nav-tree') {
    if (el.nodeType === 1) {
      if (el.hidden) return false;
      var cs = el.style && el.style.display === 'none';
      if (cs || (el.classList && el.classList.contains('hidden'))) return false;
    }
    el = el.parentElement;
  }
  return true;
}

function firstVisibleRow() {
  var root = document.getElementById('nav-tree');
  if (!root) return null;
  var rows = root.querySelectorAll('[role="treeitem"]');
  for (var i = 0; i < rows.length; i++) {
    if (isRowVisible(rows[i])) return rows[i];
  }
  return null;
}

/* Ordered list of currently-visible rows (document order = visual order). */
function visibleRows() {
  var root = document.getElementById('nav-tree');
  if (!root) return [];
  return Array.prototype.filter.call(
    root.querySelectorAll('[role="treeitem"]'), isRowVisible);
}

/* Move roving focus to a row: make it the only tabbable row and focus it. */
function focusRow(row) {
  if (!row) return;
  var root = document.getElementById('nav-tree');
  if (root) setTabStop(root, row);
  row.focus();
  row.scrollIntoView({ block: 'nearest' });
}

/* Keyboard handler for the tree, delegated from #nav-tree (survives row swaps).
   ↑/↓ move among visible rows; →/← expand/collapse or move in/out; Enter/Space
   activate; Home/End jump to first/last visible row. */
function initTreeKeyboard() {
  var root = document.getElementById('nav-tree');
  if (!root) return;
  root.addEventListener('keydown', function(ev) {
    var row = ev.target.closest ? ev.target.closest('[role="treeitem"]') : null;
    if (!row || !root.contains(row)) return;
    var isTask = row.classList.contains('task-row');
    var node = isTask ? row.closest('.task-node') : null;
    var toggle = isTask ? row.querySelector(':scope > .task-toggle') : null;
    var isAttachmentParent = row.classList.contains('attachment-branch-toggle')
      || row.classList.contains('attachment-directory-row');
    var isParent = isAttachmentParent
      || (toggle && !toggle.classList.contains('leaf'));
    var expanded = isAttachmentParent
      ? row.getAttribute('aria-expanded') === 'true'
      : (isParent && toggle.classList.contains('expanded'));
    var rows = visibleRows();
    var idx = rows.indexOf(row);

    switch (ev.key) {
      case 'ArrowDown':
        ev.preventDefault();
        if (idx >= 0 && idx < rows.length - 1) focusRow(rows[idx + 1]);
        break;
      case 'ArrowUp':
        ev.preventDefault();
        if (idx > 0) focusRow(rows[idx - 1]);
        break;
      case 'ArrowRight':
        ev.preventDefault();
        if (isTask) {
          var attachmentChild = node.querySelector(
            ':scope > .attachment-branch > .attachment-branch-toggle'
          );
          if (attachmentChild) {
            focusRow(attachmentChild);
          } else if (isParent && !expanded) {
            toggleNavCaret(node);
          } else if (isParent && expanded && idx < rows.length - 1) {
            focusRow(rows[idx + 1]);
          }
        } else if (isParent && !expanded) {
          row.click();
        } else if (isParent && expanded && idx < rows.length - 1) {
          focusRow(rows[idx + 1]);
        }
        break;
      case 'ArrowLeft':
        ev.preventDefault();
        if (!isTask && isParent && expanded) {
          row.click();
        } else if (!isTask) {
          if (row.classList.contains('attachment-branch-toggle')) {
            var ownerRow = row.closest('.task-node')
              .querySelector(':scope > .task-row');
            if (ownerRow) focusRow(ownerRow);
            break;
          }
          var parentGroup = row.parentElement
            ? row.parentElement.parentElement : null;
          var parentDirectory = parentGroup
            ? parentGroup.closest('.attachment-directory') : null;
          var parentControl = parentDirectory
            ? parentDirectory.querySelector(':scope > .attachment-directory-row')
            : row.closest('.attachment-branch')
              .querySelector(':scope > .attachment-branch-toggle');
          if (parentControl) focusRow(parentControl);
        } else if (isParent && expanded) {
          toggleNavCaret(node);                 /* collapse */
        } else {
          /* Move to parent row. */
          var parentNode = node.parentElement
            ? node.parentElement.closest('.task-node') : null;
          var prow = parentNode
            ? parentNode.querySelector(':scope > .task-row') : null;
          if (prow) focusRow(prow);
        }
        break;
      case 'Enter':
      case ' ':
        if (isTask) {
          ev.preventDefault();
          if (node && node.dataset.path !== undefined) reproFollowTask(node.dataset.path);
        }
        break;
      case 'Home':
        ev.preventDefault();
        if (rows.length) focusRow(rows[0]);
        break;
      case 'End':
        ev.preventDefault();
        if (rows.length) focusRow(rows[rows.length - 1]);
        break;
    }
  });
}

function syncTreeRollups(nodes) {
  var index = workspaceStepIndex();
  if (!index) return;
  var statuses = reproStatusIndex(_reproData);
  (nodes || document.querySelectorAll('#nav-tree .task-node')).forEach(function(node) {
    var names = index.under.get(node.dataset.path);
    var row = node.querySelector(':scope > .task-row');
    var badge = row.querySelector(':scope > .nav-repro-rollup');
    if (!names) { if (badge) badge.remove(); return; }
    var rollup = reproRollup(names, statuses);
    if (!badge) {
      badge = document.createElement('span');
      row.insertBefore(badge, row.querySelector(':scope > .task-row-more'));
    }
    badge.className = 'nav-repro-rollup';
    badge.innerHTML = rollup.html;
    badge.title = names.length + (names.length === 1 ? ' step: ' : ' steps: ') + rollup.all;
  });
}

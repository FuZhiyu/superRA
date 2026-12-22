/* ── Graph actions: the Build menu, card timings, and the explain hover card ──
   A card's Build menu runs `superra repro build` through POST /api/repro/build
   and polls GET /api/repro/build while it runs. The estimate reads cached
   status on the server. Only an explicit request for details
   fetches /api/repro/explain, once per target until the next refresh. */
var _reproBuild = { steps: {}, wt: null }, _reproBuilds = new Map();
var _reproBuildTimer = null, _reproExplainCache = {}, _reproExplainTimer = null, _reproExplainPinned = false;
var REPRO_BUILD_POLL_MS = 1500, REPRO_EXPLAIN_DELAY_MS = 350, REPRO_BUILD_RECENT_S = 900;

function reproActionsOn() { return !!window.REPRO_ACTIONS && !window.STANDALONE; }
function reproExplainable(state) { return !reproSettled(state) && state !== 'unknown' || state === 'accepted'; }
function reproStepTarget(step) { return (step.task || '.') + '#' + step.name; }
function reproTaskTarget(path) { return path || '.'; }
function reproShellWord(word) { return /^[A-Za-z0-9_.\/-]+$/.test(word) ? word : "'" + word.replace(/'/g, "'\\''") + "'"; }
function reproBuildCommand(target, mode) {
  return 'superra repro build ' + reproShellWord(target) + (mode === 'only' ? ' --only' : mode === 'force' ? ' --force' : '');
}
function reproIsRunning(name, entry) { return !!_reproBuild.steps[name] || !!(entry && entry.running); }
/* A live build outranks the state in the last status payload. */
function reproNodeLabelHTML(base, name, entry) {
  var time = entry && entry.duration;
  if (reproIsRunning(name, entry)) {
    var started = (_reproBuild.steps[name] || {}).started_at || (entry && entry.started_at);
    base = 'running';
    time = started ? Math.max(0, Math.round(Date.now() / 1000 - started)) : null;
  }
  return escapeHtml(base) + reproTimeHTML(time);
}
/* The last run time after a card's state. Nothing when no run is recorded. */
function reproTimeHTML(seconds) {
  return seconds == null ? '' : ' <span class="repro-node-time">· ' + reproDuration(seconds) + '</span>';
}
/* The Build menu's button. A check is run, not built. */
function reproChipHTML(target, label, cls, name, style, check) {
  if (!reproActionsOn()) return '';
  var job = _reproBuild.job, building = _reproBuild.running && job && job.alive && job.target === target;
  var verb = check ? 'Run check' : 'Build';
  if (check) label = label.replace('Build', verb);
  return '<button type="button" class="rp-build-chip' + (cls ? ' ' + cls : '') + (building ? ' is-building' : '') + '" data-rp-action="build-menu" data-value="' + escapeAttr(target)
    + '" data-label="' + escapeAttr(label) + '" aria-haspopup="menu" aria-expanded="false" aria-label="' + verb + ' options for ' + escapeAttr(name) + '" title="' + verb + ' options"'
    + (style ? ' style="' + style + '"' : '') + '>' + escapeHtml(building && !cls ? 'Building…' : label) + '</button>';
}

function reproBuildEstimate(plan) {
  if (!plan) return 'Estimate unavailable';
  if (plan.refusal) return 'Would run nothing: ' + plan.refusal;
  var blocked = '', n = plan.run;
  if (plan.blocked) {
    var count = plan.file_count;
    blocked = (n ? ' · ' + plan.blocked + ' blocked: ' : 'Would run nothing: ')
      + count + ' file' + (count === 1 ? '' : 's') + ' not on this machine'
      + (plan.bytes != null ? ' (' + formatArtifactBytes(plan.bytes) + ')' : '') + ': '
      + plan.files.join(', ') + (count > plan.files.length ? ', +' + (count - plan.files.length) + ' more' : '');
    if (!n) return blocked;
  }
  var tail = (plan.maybe ? ' · ' + plan.maybe + ' more if their inputs change' : '')
    + (plan.needs ? ' · ' + plan.needs + ' need online-only files if their inputs change' : '')
    + (plan.online ? ' · ' + plan.online + ' online-only, not run' : '') + blocked;
  if (!n) return 'Nothing stale' + tail;
  return n + ' step' + (n === 1 ? '' : 's') + ' would run'
    + (n > plan.unknown ? ' · ~' + reproDuration(plan.duration) + ' by last runs' : '')
    + (plan.unknown ? ' · ' + plan.unknown + ' never ran' : '') + tail;
}

async function reproLoadEstimates(menu, chip, stage) {
  var wt = ACTIVE_WT, data = _reproData, plans = {};
  try {
    var response = await fetch(wtUrl('/api/repro/estimate?target=' + encodeURIComponent(menu.dataset.target)));
    if (response.ok) plans = await response.json();
  } catch (e) { /* The commands still work without an estimate. */ }
  if (!menu.isConnected || wt !== ACTIVE_WT || data !== _reproData) return;
  menu.querySelectorAll('[data-mode]').forEach(function(item) {
    item.querySelector('.rp-build-est').textContent = reproBuildEstimate(plans[item.dataset.mode]);
  });
  reproPlaceFloat(menu, chip, stage);
}

/* A panel in the graph stage scrolls with it, so it is placed from the stage's
   corner; with a null *stage* it floats over the window. */
function reproPlaceFloat(panel, anchor, stage) {
  var a = anchor.getBoundingClientRect(), s = stage ? stage.getBoundingClientRect() : { left: 0, top: 0, width: window.innerWidth, height: window.innerHeight };
  panel.style.maxHeight = Math.max(0, s.height - 16) + 'px';
  placeFloat(panel, { left: a.left - s.left, below: a.bottom - s.top + 5, above: a.top - s.top - 5 }, { width: s.width, height: s.height });
}
function reproCloseFloats(focusChip) {
  reproCloseBuildMenu(focusChip);
  reproCloseExplain(true);
}

function reproOpenBuildMenu(chip) {
  var open = document.getElementById('rp-build-menu');
  if (open && open.dataset.target === chip.dataset.value) { reproCloseBuildMenu(true); return; }
  reproCloseFloats(false);
  var stage = chip.closest('#view-reproduction') && chip.closest('#view-reproduction').querySelector('.repro-stage');
  if (!_reproData) return;
  var target = chip.dataset.value, hash = target.indexOf('#'), busy = reproBuildBusy();
  var title = hash >= 0 ? target.slice(hash + 1) : reproTaskTitle(target === '.' ? '' : target);
  var noun = hash >= 0 ? 'step' : 'task';
  var items = [['', 'Build with producers'], ['only', 'Build only this ' + noun], ['force', 'Force rebuild this ' + noun]];
  var menu = document.createElement('div');
  menu.id = 'rp-build-menu';
  menu.className = 'rp-menu-body rp-float' + (stage ? '' : ' rp-float-fixed');
  menu.setAttribute('role', 'menu');
  menu.setAttribute('aria-label', 'Build ' + title);
  menu.dataset.target = target;
  menu.innerHTML = '<p class="rp-float-head">' + escapeHtml(title) + '</p>' + items.map(function(item) {
    return (item[0] === 'force' ? '<hr>' : '') + '<button type="button" class="hc-btn rp-build-item" role="menuitem" data-rp-action="build" data-value="' + escapeAttr(target)
      + '" data-mode="' + item[0] + '"' + (busy ? ' disabled' : '') + '><span class="rp-build-label">' + item[1] + '</span><code>' + escapeHtml(reproBuildCommand(target, item[0]))
      + '</code><span class="rp-build-est">Estimating…</span></button>';
  }).join('') + '<p class="repro-hint"' + (busy ? '>' + escapeHtml(reproBuildMessage()) : ' hidden>') + '</p>';
  menu.onkeydown = function(e) {
    var items = Array.from(menu.querySelectorAll('button:not([disabled])')), at = items.indexOf(document.activeElement);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); if (items.length) items[(at + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length].focus(); }
  };
  /* Outside the graph (the reader's Freshness section) the menu floats over the page. */
  if (stage) stage.appendChild(menu); else { menu.onclick = onReproClick; document.body.appendChild(menu); }
  trackFloat(menu, function(target) { return target.closest('.rp-build-chip'); }, reproCloseBuildMenu);
  chip.setAttribute('aria-expanded', 'true');
  reproPlaceFloat(menu, chip, stage);
  reproLoadEstimates(menu, chip, stage);
  var first = menu.querySelector('button:not([disabled])');
  if (first) first.focus({ preventScroll: true });
}
function reproCloseBuildMenu(focusChip) {
  var menu = document.getElementById('rp-build-menu');
  if (!menu) return;
  var chip = Array.from(document.querySelectorAll('.rp-build-chip[aria-expanded="true"]'));
  menu.remove();
  chip.forEach(function(c) { c.setAttribute('aria-expanded', 'false'); if (focusChip) returnFocus(c); });
}

async function reproBuildRequest(url, body) {
  var response = await fetch(wtUrl(url), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  var payload = await response.json().catch(function() { return {}; });
  if (!response.ok) {
    var error = new Error(payload.detail || ('Request failed (' + response.status + ')'));
    error.refused = response.status < 500;
    throw error;
  }
  return payload;
}
function reproBuildBusy() {
  return !!(_reproBuild.pending || _reproBuild.running || _reproBuild.unknown);
}
function reproBuildMessage() {
  if (_reproBuild.pending === 'start') return 'Starting build…';
  if (_reproBuild.unknown) return 'Build status unavailable. Checking again…';
  if (_reproBuild.stopping || _reproBuild.pending === 'stop') return 'Stopping build…';
  return 'A build is running in this worktree.';
}
/* A POST belongs to its worktree even while another worktree is visible.
   A status read belongs only to the current visit. */
function reproBuildSession(next) {
  clearTimeout(_reproBuildTimer);
  _reproBuildTimer = null;
  _reproBuild.polling = null;
  var saved = !next && _reproBuilds.get(ACTIVE_WT);
  _reproBuild = saved || Object.assign({steps:{}, wt:ACTIVE_WT}, next);
  _reproBuilds.set(ACTIVE_WT, _reproBuild);
  if (saved?.running && !saved.pending) saved.unknown = true;
  reproCloseBuildMenu(false);
  reproPaintBuild();
  return _reproBuild;
}
async function reproStartBuild(target, mode) {
  if (!reproActionsOn() || reproBuildBusy()) return;
  var seen = _reproBuilds.get(ACTIVE_WT), build = reproBuildSession({pending:'start'});
  try {
    var job = await reproBuildRequest('/api/repro/build', {target:target, only:mode==='only', force:mode==='force'});
    if (!job.id) throw new Error('Missing build identifier');
    build.job = Object.assign({alive:true}, job);
    build.running = true;
  } catch (e) {
    if (e.refused) {
      build.error = 'Build not started. ' + e.message;
      build.startFailed = true;
    } else {
      // The launch may have reached the server. Only the status read is safe to retry,
      // and only the job seen before the start is someone else's.
      build.unknown = true;
      build.unconfirmed = true;
      if (typeof seen?.running === 'boolean') build.ignoreId = seen.job?.id ?? seen.ignoreId;
    }
  }
  build.pending = '';
  if (build !== _reproBuild || build.wt !== ACTIVE_WT) return;
  reproPaintBuild();
  if (!build.error) reproPollBuild();
}
async function reproStopBuild(id) {
  var old = _reproBuild;
  if (!reproActionsOn() || old.wt !== ACTIVE_WT || !old.running || !old.job?.alive ||
      old.job.id !== id || old.pending || old.stopping || old.unknown) return;
  var build = reproBuildSession({pending:'stop', job:old.job, steps:old.steps, running:true});
  try {
    await reproBuildRequest('/api/repro/build/stop', {id:id});
    build.stopping = true;
  } catch (e) {
    build.error = e.refused ? e.message : 'Could not confirm the stop request. ' + e.message;
  }
  build.pending = '';
  if (build !== _reproBuild || build.wt !== ACTIVE_WT) return;
  reproPaintBuild();
  reproPollBuild();
}
async function reproPollBuild() {
  if (!reproActionsOn()) return;
  var build = _reproBuild.wt === ACTIVE_WT ? _reproBuild : reproBuildSession();
  if (build.pending || build.polling) return;
  clearTimeout(_reproBuildTimer);
  _reproBuildTimer = null;
  var was = build.running, tracked = was && build.job?.alive && build.job;
  var poll = build.polling = {};
  try {
    var response = await fetch(wtUrl('/api/repro/build'));
    var state = response.ok && await response.json();
    if (build.polling !== poll) return;
    if (typeof state.running !== 'boolean') throw new Error('No build status');
    var job = state.job;
    if (tracked && job?.id !== tracked.id) {
      if (!job || !(job.started_at > tracked.started_at)) throw new Error('No matching job');
      if (!build.error) build.error = 'The previous outcome is unknown. Showing the newer build.';
      build.stopping = false;
    }
    // Stop can arrive before the child starts. Give the reaper a poll to record its exit.
    if (build.stopping && !state.running && job?.returncode == null && !build.awaitedExit) {
      build.awaitedExit = true;
      _reproBuildTimer = setTimeout(reproPollBuild, REPRO_BUILD_POLL_MS);
      return;
    }
    if (build.unconfirmed && !state.running) {
      build.error = 'The start request could not be confirmed. No build is running.';
      build.startFailed = true;
    }
    if (build.startFailed) {
      if (!Object.hasOwn(build, 'ignoreId')) build.ignoreId = job?.id;
      if (state.running || (job && job.id !== build.ignoreId)) {
        build.startFailed = false;
        build.error = '';
      }
    }
    build.unknown = build.unconfirmed = false;
    build.running = state.running;
    build.external = state.running && !job?.alive;
    // An external process can hold the lock alongside a previous dashboard result.
    if (build.external) build.ignoreId = job?.id;
    build.job = build.external || (job && !job.alive && job.id === build.ignoreId) ? null : job;
    if (!state.running || build.external) build.stopping = false;
    build.steps = Object.create(null);
    (state.steps || []).forEach(function(s) { build.steps[s.name] = s; });
    if (build.running) _reproBuildTimer = setTimeout(reproPollBuild, REPRO_BUILD_POLL_MS);
  } catch (e) {
    if (build.polling !== poll) return;
    build.unknown = true;
    _reproBuildTimer = setTimeout(reproPollBuild, REPRO_BUILD_POLL_MS);
  } finally {
    if (build.polling === poll) build.polling = null;
  }
  reproPaintBuild();
  if (was && !build.running && !build.unknown) onReproUpdated(true);
}

function reproBuildStatusHTML() {
  var build = _reproBuild, job = build.job;
  if (build.wt !== ACTIVE_WT) return '';
  var html = build.error ? '<span class="rp-build-error">' + escapeHtml(build.error) + '</span>' : '';
  if (build.pending || build.unknown || build.stopping) {
    html += '<span class="rp-build-live">' + reproBuildMessage() + '</span>';
  } else if (build.running) {
    var running = Object.keys(build.steps), target = job?.target || '';
    var step = target.includes('#') ? target.slice(target.indexOf('#') + 1) : '';
    var title = step ? (_reproData ? reproStepTitle(step) : step) : reproTaskTitle(target === '.' ? '' : target);
    var label = job?.alive ? 'Building · ' + escapeHtml(title) : 'Building outside the dashboard';
    var progress = running.length && (running.length > 1 || running[0] !== step) ? ' · ' + running.length + ' running' : '';
    html += '<span class="rp-build-live">▶ ' + label + progress + '</span>'
      + (job?.alive ? readerButton('Stop', 'build-stop', job.id) : '');
  } else if (job && job.summary && (!job.ended_at || Date.now()/1000 - job.ended_at < REPRO_BUILD_RECENT_S)) {
    var outcome = job.interrupted ? 'Build stopped' : job.returncode ? 'Build failed' : job.returncode === 0 ? 'Build complete' : 'Last build';
    html += '<span class="rp-build-done' + (job.returncode ? ' is-failed' : '') + '">' + outcome + ' · ' + escapeHtml(job.summary) + '</span>';
  } else return html;
  if (job && (job.command || job.log_tail || job.detail?.length)) {
    html += '<details class="rp-menu rp-build-log"><summary class="reader-btn">Log</summary><div class="rp-menu-body">'
      + (job.command ? '<p><code>' + escapeHtml(job.command) + '</code></p>' : '')
      + (job.detail?.length ? '<pre class="rp-build-detail">' + escapeHtml(job.detail.join('\n')) + '</pre>' : '')
      + (job.log_tail ? '<pre class="repro-log">' + escapeHtml(job.log_tail) + '</pre>' : '') + '</div></details>';
  }
  return html;
}
/* Repaint build state in place, so polling never re-lays out the graph. */
function reproPaintBuild() {
  var host = document.getElementById('repro-build-status'), html = reproBuildStatusHTML();
  if (host && host._html !== html) {
    var log = host.querySelector('details[open] .rp-menu-body');
    var scroll = log && log.scrollTop;
    var focus = host.contains(document.activeElement) && document.activeElement;
    host.innerHTML = html;
    host._html = html;
    var details = host.querySelector('details');
    if (log && details) {
      details.open = true;
      details.lastElementChild.scrollTop = scroll;
    }
    if (focus) host.querySelector(focus.tagName)?.focus({preventScroll:true});
  }
  var menu = document.getElementById('rp-build-menu');
  if (menu) {
    var busy = reproBuildBusy(), hint = menu.querySelector('.repro-hint');
    menu.querySelectorAll('[data-mode]').forEach(item => { item.disabled = busy; });
    hint.hidden = !busy;
    hint.textContent = busy ? reproBuildMessage() : '';
  }
  var container = document.getElementById('view-reproduction');
  if (!container || !_reproData) return;
  var statuses = reproStatusIndex(_reproData), job = _reproBuild.job;
  container.querySelectorAll('.repro-node[data-step]').forEach(function(node) {
    var name = node.dataset.step, entry = statuses[name], label = node.querySelector('.repro-node-label');
    var running = reproIsRunning(name, entry), ch = reproChannels(entry, node.classList.contains('is-check'));
    node.classList.toggle('is-running', running);
    node.classList.toggle('rp-running', running);
    node.classList.toggle(ch.cls, !running || ch.state === 'running');
    var mark = node.querySelector('.repro-node-state .rp-mark'), state = running ? 'running' : ch.state;
    if (mark.dataset.state !== state) mark.outerHTML = reproStateMark(state, ch.check);
    label.innerHTML = reproNodeLabelHTML(label.dataset.base, name, entry);
  });
  document.querySelectorAll('.rp-build-chip').forEach(function(chip) {
    var building = _reproBuild.running && job && job.alive && job.target === chip.dataset.value;
    chip.classList.toggle('is-building', building);
    if (!chip.classList.contains('rp-build-chip-step')) chip.textContent = building ? 'Building…' : chip.dataset.label;
  });
}

/* ── The explain hover card ── */
function reproBindExplain(container) {
  if (container._rpExplainBound) return;
  container._rpExplainBound = true;
  function anchorOf(target) { return target && target.closest ? target.closest('[data-rp-explain]') : null; }
  container.addEventListener('pointerover', function(e) {
    if (e.target.closest('#rp-explain-card')) { clearTimeout(_reproExplainTimer); return; }
    var anchor = anchorOf(e.target);
    if (anchor) reproScheduleExplain(anchor);
  });
  container.addEventListener('pointerout', function(e) {
    var to = e.relatedTarget;
    if (to && (to.closest('#rp-explain-card') || anchorOf(to) === anchorOf(e.target))) return;
    if (anchorOf(e.target) || e.target.closest('#rp-explain-card')) reproScheduleExplain(null);
  });
  container.addEventListener('focusin', function(e) {
    var anchor = anchorOf(e.target);
    if (anchor && e.target.matches(':focus-visible')) reproScheduleExplain(anchor);
  });
  container.addEventListener('focusout', function(e) {
    if (anchorOf(e.target) && !(e.relatedTarget && e.relatedTarget.closest && e.relatedTarget.closest('#rp-explain-card'))) reproScheduleExplain(null);
  });
  container.addEventListener('wheel', function() { reproCloseBuildMenu(false); if (!_reproExplainPinned) reproCloseExplain(false); }, { passive: true });
}
function reproScheduleExplain(anchor) {
  clearTimeout(_reproExplainTimer);
  if (_reproExplainPinned && document.getElementById('rp-explain-card')) return;
  _reproExplainPinned = false;
  _reproExplainTimer = setTimeout(function() { if (anchor && anchor.isConnected) reproShowExplain(anchor); else reproCloseExplain(false); }, anchor ? REPRO_EXPLAIN_DELAY_MS : 200);
}
function reproExplainFetch(target, diff) {
  var key = target + (diff ? '\n--diff' : '');
  if (!_reproExplainCache[key]) {
    _reproExplainCache[key] = fetch(wtUrl('/api/repro/explain?target=' + encodeURIComponent(target) + (diff ? '&diff=1' : ''))).then(function(response) {
      return response.json().catch(function() { return {}; }).then(function(body) {
        if (!response.ok) throw new Error(body.detail || ('explain failed (' + response.status + ')'));
        return body;
      });
    });
    _reproExplainCache[key].catch(function() { delete _reproExplainCache[key]; });
  }
  return _reproExplainCache[key];
}
function reproShowExplain(anchor) {
  var target = anchor.dataset.rpExplain, card = document.getElementById('rp-explain-card');
  if (card && card.dataset.target === target) return;
  var stage = anchor.closest('#view-reproduction') && anchor.closest('#view-reproduction').querySelector('.repro-stage');
  if (!stage || !_reproData) return;
  reproCloseExplain(false);
  card = document.createElement('div');
  card.id = 'rp-explain-card';
  card.className = 'rp-menu-body rp-float rp-explain';
  card.setAttribute('role', 'dialog');
  card.setAttribute('aria-label', 'Why ' + target + ' is not fresh');
  card.dataset.target = target;
  card._anchor = anchor;
  stage.appendChild(card);
  reproRenderExplain(card, null);
}
function reproPinExplain() {
  var card = document.getElementById('rp-explain-card');
  if (!card || _reproExplainPinned) return;
  _reproExplainPinned = true;
  clearTimeout(_reproExplainTimer);
  card.classList.add('is-pinned');
  var target = card.dataset.target, task = target.indexOf('#') < 0;
  reproRenderExplain(card, null);
  reproExplainFetch(target, task).then(function(result) { if (card.isConnected) reproRenderExplain(card, result); })
    .catch(function(e) { if (card.isConnected) reproRenderExplain(card, { error: e.message }); });
}
function reproCloseExplain(force) {
  if (_reproExplainPinned && !force) return;
  clearTimeout(_reproExplainTimer);
  _reproExplainPinned = false;
  var card = document.getElementById('rp-explain-card');
  if (card) card.remove();
}
function reproExplainRow(row, withStep) {
  return '<li>' + (row.kind === 'spec' ? '<code>' + escapeHtml(row.node) + '</code>' : reproFileLink(row.node)) + ' <span class="repro-hint">' + escapeHtml(row.kind) + '</span>' + (withStep ? ' · ' + reproStepLink(row.step) : '')
    + (row.evidence ? '<div class="rp-explain-evidence">' + reproLinkStepNames(row.evidence) + '</div>' : '')
    + (row.diff ? '<pre class="repro-log">' + escapeHtml(row.diff) + '</pre>' : row.diffstat ? '<div class="repro-hint">' + escapeHtml(row.diffstat) + '</div>' : '') + '</li>';
}
function reproRenderExplain(card, result) {
  var target = card.dataset.target, hash = target.indexOf('#'), pinned = _reproExplainPinned, statuses = reproStatusIndex(_reproData), head, body = '';
  if (hash >= 0) {
    var name = target.slice(hash + 1), entry = statuses[name], step = workspaceStepIndex().byName[name];
    head = readerHeadHTML(step && step.kind === 'check' ? 'Check' : 'Step', reproStepTitle(name), name, readerStepState(reproChannels(entry)), { card: true, task: step && step.task, cls: 'reader-head-card', after: stepDescription(step) })
      + '<div class="rp-explain-reason">' + reproCausesHTML(entry, pinned, statuses) + '</div>';
  } else {
    var path = target === '.' ? '' : target, steps = (_reproData.graph.steps || []).filter(function(s) { return reproWithin(s.task, path); });
    var stale = steps.filter(function(s) { return !reproSettled(reproDisplayState(statuses[s.name], s.kind === 'check')); }), status = reproTaskStatus(path);
    head = readerHeadHTML('Task', reproTaskTitle(path), path, status && !window.DOC_MODE ? '<span class="badge badge-' + escapeAttr(status) + '">' + escapeHtml(status) + '</span>' + taskCountsHTML(path) : '', { card: true, cls: 'reader-head-card' })
      + (stale.length?'<div class="rp-explain-reason">'+reproStepLink(stale[0].name)+reproCausesHTML(statuses[stale[0].name],false,statuses)+'</div>':'');
  }
  if (pinned && !result) body = '<p class="repro-hint">Loading details…</p>';
  else if (result?.error) body = '<p class="rp-build-error">' + escapeHtml(result.error) + '</p>';
  else if (result) {
    body = (result.groups||[]).map(function(group) {
      return '<section><h4>' + escapeHtml(group.hint || group.cause) + '</h4><ul>' + group.rows.map(row=>reproExplainRow(row,hash<0)).join('') + '</ul></section>';
    }).join('');
    var bare = (result.steps || []).filter(s=>s.status!=='fresh' && (!s.rows.length || s.status==='failed'));
    if (hash < 0 && bare.length) body += '<section><h4>Step status</h4><ul>' + bare.map(function(s) { return '<li>' + reproStepLink(s.name) + ' <span class="repro-hint">' + escapeHtml(reproChannels(statuses[s.name]||s).label) + '</span>' + reproCausesHTML(statuses[s.name]||s,true,statuses) + '</li>'; }).join('') + '</ul></section>';
    if (result.errors?.length) body += '<section><h4>Graph errors</h4><ul>' + result.errors.map(f=>'<li>'+escapeHtml(f.message)+'</li>').join('') + '</ul></section>';
    if (!body) body = '<p class="repro-hint">No further file differences recorded.</p>';
  }
  if(reproActionsOn())body += '<div class="rp-explain-actions">' + (pinned ? readerButton('Close', 'explain-close') : readerButton('Show details', 'explain-pin')) + '</div>';
  card.innerHTML = head + '<div class="rp-explain-body">' + body + '</div>';
  var stage = card.parentElement;
  if (stage && card._anchor && card._anchor.isConnected) reproPlaceFloat(card, card._anchor, stage);
}

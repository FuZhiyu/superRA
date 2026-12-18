/* ── Graph actions: the Build menu, card timings, and the explain hover card ──
   A card's Build menu runs `superra repro build` through POST /api/repro/build
   and polls GET /api/repro/build while it runs. The estimate reads cached
   status on the server. Only an explicit request for details
   fetches /api/repro/explain, once per target until the next refresh. */
var _reproBuild = { running: false, job: null, steps: {}, wt: null, error: '', seen: false };
var _reproBuildTimer = null, _reproExplainCache = {}, _reproExplainTimer = null, _reproExplainPinned = false;
var REPRO_BUILD_POLL_MS = 1500, REPRO_EXPLAIN_DELAY_MS = 350, REPRO_BUILD_RECENT_S = 900;

function reproActionsOn() { return !!window.REPRO_ACTIONS && !window.STANDALONE; }
function reproExplainable(state) { return ['stale', 'missing', 'failed', 'unverified'].indexOf(state) >= 0; }
function reproStepTarget(step) { return (step.task || '.') + '#' + step.name; }
function reproTaskTarget(path) { return path || '.'; }
function reproShellWord(word) { return /^[A-Za-z0-9_.\/-]+$/.test(word) ? word : "'" + word.replace(/'/g, "'\\''") + "'"; }
function reproBuildCommand(target, mode) {
  return 'superra repro build ' + reproShellWord(target) + (mode === 'only' ? ' --only' : mode === 'force' ? ' --force' : '');
}
function reproIsRunning(name, entry) { return !!_reproBuild.steps[name] || !!(entry && entry.running); }
function reproNodeMeta(name, entry) {
  if (reproIsRunning(name, entry)) {
    var started = (_reproBuild.steps[name] || {}).started_at || (entry && entry.started_at);
    return ' · building' + (started ? ' ' + reproDuration(Math.max(0, Math.round(Date.now() / 1000 - started))) : '');
  }
  return entry && entry.duration != null ? ' · ' + reproDuration(entry.duration) : '';
}
function reproChipHTML(target, label, cls, name, style) {
  if (!reproActionsOn()) return '';
  var job = _reproBuild.job, building = _reproBuild.running && job && job.alive && job.target === target;
  return '<button type="button" class="rp-build-chip' + (cls ? ' ' + cls : '') + (building ? ' is-building' : '') + '" data-rp-action="build-menu" data-value="' + escapeAttr(target)
    + '" data-label="' + escapeAttr(label) + '" aria-haspopup="menu" aria-expanded="false" aria-label="Build options for ' + escapeAttr(name) + '" title="Build options"'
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

/* Place a floating panel in the graph stage, or the viewport when *stage* is
   null, below its anchor, or above when it would overflow, kept inside. */
function reproPlaceFloat(panel, anchor, stage) {
  var a = anchor.getBoundingClientRect(), s = stage ? stage.getBoundingClientRect() : { left: 0, top: 0, width: window.innerWidth, height: window.innerHeight };
  panel.style.maxHeight=Math.max(0,s.height-16)+'px';
  var left = Math.min(Math.max(8, a.left - s.left), Math.max(8, s.width - panel.offsetWidth - 8));
  var top = a.bottom - s.top + 5;
  if (top + panel.offsetHeight > s.height - 8 && a.top - s.top - panel.offsetHeight - 5 >= 8) top = a.top - s.top - panel.offsetHeight - 5;
  panel.style.left = left + 'px';
  panel.style.top = Math.max(8, Math.min(top,s.height-panel.offsetHeight-8)) + 'px';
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
  var target = chip.dataset.value, hash = target.indexOf('#'), busy = _reproBuild.running;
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
  }).join('') + (busy ? '<p class="repro-hint">A build is running in this worktree.</p>' : '');
  menu.onkeydown = function(e) {
    var items = Array.from(menu.querySelectorAll('button:not([disabled])')), at = items.indexOf(document.activeElement);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); if (items.length) items[(at + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length].focus(); }
    else if (e.key === 'Escape' && !stage) { e.stopPropagation(); reproCloseBuildMenu(true); }
  };
  /* Outside the graph (the reader's Freshness section) the menu floats over the page. */
  if (stage) stage.appendChild(menu); else { menu.onclick = onReproClick; document.body.appendChild(menu); }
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
  chip.forEach(function(c) { c.setAttribute('aria-expanded', 'false'); if (focusChip) c.focus({ preventScroll: true }); });
}

async function reproBuildRequest(url, body) {
  var response = await fetch(wtUrl(url), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  var payload = await response.json().catch(function() { return {}; });
  if (!response.ok) throw new Error(payload.detail || ('refused (' + response.status + ')'));
  return payload;
}
async function reproStartBuild(target, mode) {
  var wt = ACTIVE_WT;
  reproCloseBuildMenu(false);
  _reproBuild.error = '';
  try {
    var job = await reproBuildRequest('/api/repro/build', { target: target, only: mode === 'only', force: mode === 'force' });
    if (wt !== ACTIVE_WT) return;
    _reproBuild.job = Object.assign({ alive: true }, job);
    _reproBuild.running = true;
    _reproBuild.seen = true;
  } catch (e) { if (wt !== ACTIVE_WT) return; _reproBuild.error = 'Build not started: ' + e.message; }
  reproPaintBuild();
  if (_reproBuild.running) reproPollBuild();
}
async function reproStopBuild() {
  var wt = ACTIVE_WT;
  try { await reproBuildRequest('/api/repro/build/stop', {}); }
  catch (e) { if (wt !== ACTIVE_WT) return; _reproBuild.error = 'Could not stop the build: ' + e.message; reproPaintBuild(); }
  reproPollBuild();
}
async function reproPollBuild() {
  clearTimeout(_reproBuildTimer);
  _reproBuildTimer = null;
  if (!reproActionsOn()) return;
  var wt = ACTIVE_WT, was = _reproBuild.wt === wt && _reproBuild.running, state;
  try {
    var response = await fetch(wtUrl('/api/repro/build'));
    if (!response.ok) return;
    state = await response.json();
  } catch (e) { return; }
  if (wt !== ACTIVE_WT) return;
  _reproBuild.running = state.running;
  _reproBuild.job = state.job;
  _reproBuild.wt = wt;
  _reproBuild.steps = {};
  (state.steps || []).forEach(function(s) { _reproBuild.steps[s.name] = s; });
  if (state.running) { _reproBuild.seen = true; _reproBuildTimer = setTimeout(reproPollBuild, REPRO_BUILD_POLL_MS); }
  if (was && !state.running) onReproUpdated();
  else reproPaintBuild();
}

function reproBuildStatusHTML() {
  var build = _reproBuild, job = build.job;
  if (build.wt !== ACTIVE_WT && !build.error) return '';
  if (build.error) return '<span class="rp-build-error">' + escapeHtml(build.error) + '</span>';
  if (build.running) {
    var count = Object.keys(build.steps).length;
    return '<span class="rp-build-live">▶ Building ' + (job && job.alive ? '<code>' + escapeHtml(job.command) + '</code>' : 'from outside the dashboard')
      + (count ? ' · ' + count + ' running' : '') + '</span>' + (job && job.alive ? reproButton('Stop', 'build-stop') : '');
  }
  var recent = job && job.ended_at && (build.seen || Date.now() / 1000 - job.ended_at < REPRO_BUILD_RECENT_S);
  if (!recent || !job.summary) return '';
  return '<span class="rp-build-done' + (job.returncode ? ' is-failed' : '') + '">Last build: ' + escapeHtml(job.summary) + '</span>'
    + (job.detail && job.detail.length ? '<pre class="rp-build-detail">' + escapeHtml(job.detail.join('\n')) + '</pre>' : '')
    + (job.log_tail ? '<details class="rp-menu rp-build-log" data-rp-menu="build-log"><summary>Log</summary><div class="rp-menu-body"><p><code>' + escapeHtml(job.command)
      + '</code></p><pre class="repro-log">' + escapeHtml(job.log_tail) + '</pre></div></details>' : '');
}
/* Repaint build state in place, so polling never re-lays out the graph. */
function reproPaintBuild() {
  var host = document.getElementById('repro-build-status'), html = reproBuildStatusHTML();
  if (host && host.dataset.html !== html) { host.innerHTML = html; host.dataset.html = html; }
  var container = document.getElementById('view-reproduction');
  if (!container || !_reproData) return;
  var statuses = reproStatusIndex(_reproData), job = _reproBuild.job;
  container.querySelectorAll('.repro-node[data-step]').forEach(function(node) {
    var name = node.dataset.step, entry = statuses[name], state = node.querySelector('.repro-node-label');
    node.classList.toggle('is-running', reproIsRunning(name, entry));
    if (state) state.textContent = state.dataset.base + reproNodeMeta(name, entry);
  });
  document.querySelectorAll('.rp-build-chip').forEach(function(chip) {
    var building = _reproBuild.running && job && job.alive && job.target === chip.dataset.value;
    chip.classList.toggle('is-building', building);
    if (!chip.classList.contains('rp-build-chip-step')) chip.textContent = building ? 'Building…' : chip.dataset.label;
  });
}

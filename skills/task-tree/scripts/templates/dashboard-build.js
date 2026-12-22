/* ── Build, Accept and Stop, card timings, and the explain hover card ──
   A Build or Accept button opens a panel that says what will happen before
   anything does. The page shows what a build did from GET /api/repro/build, which
   it polls while one runs. Only an explicit request for details fetches
   /api/repro/explain, once per target until the next refresh. */
var _reproBuild = { steps: {}, wt: null }, _reproBuilds = new Map();
var _reproBuildTimer = null, _reproExplainCache = {}, _reproExplainTimer = null, _reproExplainPinned = false;
var REPRO_BUILD_POLL_MS = 1500, REPRO_EXPLAIN_DELAY_MS = 350, REPRO_BUILD_RECENT_S = 900;

function reproActionsOn() { return !!window.REPRO_ACTIONS && !window.STANDALONE; }
function reproExplainable(state) { return !reproSettled(state) && state !== 'unknown' || state === 'accepted'; }
function reproStepTarget(step) { return (step.task || '.') + '#' + step.name; }
function reproTaskTarget(path) { return path || '.'; }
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
/* The button that opens the Build panel. A check is run, not built. */
function reproChipHTML(target, label, cls, name, style, check) {
  if (!reproActionsOn()) return '';
  var job = _reproBuild.job, building = _reproBuild.running && job && job.alive && job.target === target;
  var verb = check ? 'Run check' : 'Build';
  if (check) label = label.replace('Build', verb);
  return '<button type="button" class="rp-build-chip' + (cls ? ' ' + cls : '') + (building ? ' is-building' : '') + '" data-rp-action="build-menu" data-value="' + escapeAttr(target)
    + '" data-label="' + escapeAttr(label) + '" aria-haspopup="dialog" aria-expanded="false" aria-label="' + verb + ' ' + escapeAttr(name) + '" title="' + (check ? 'Run this check' : 'Bring this up to date') + '"'
    + (style ? ' style="' + style + '"' : '') + '>' + escapeHtml(building && !cls ? 'Building…' : label) + '</button>';
}
/* What a reader offers for one step: Build, and beside it Accept when the step
   itself changed, or its cause when only an earlier step did. */
function reproStepActions(step, entry, ch) {
  if (!reproActionsOn()) return '';
  var beside = '';
  if (ch.state === 'stale' && !entry.incomplete) beside = '<button type="button" class="hc-btn reader-btn rp-accept-chip" data-rp-action="accept-menu" data-value="' + escapeAttr(reproStepTarget(step))
    + '" aria-haspopup="dialog" aria-expanded="false" title="Keep this result without running the step">Accept</button>';
  else if (ch.state === 'affected' && entry.origin) beside = readerButton('Go to its cause', 'open', entry.origin, 'Go to its cause, ' + reproStepTitle(entry.origin));
  return reproChipHTML(reproStepTarget(step), '▶ Build', 'reader-btn rp-build-chip-reader', reproStepTitle(step.name), '', ch.check) + beside;
}

/* ── What a build would do ── */
var REPRO_PLAN_CAP = 6;
function reproPlanList(title, rows, line) {
  if (!rows.length) return '';
  var items = rows.map(function(row) { return '<li>' + line(row) + '</li>'; });
  return '<h4>' + title + '</h4><ul>' + items.slice(0, REPRO_PLAN_CAP).join('') + '</ul>'
    + (items.length > REPRO_PLAN_CAP ? '<details><summary>' + (items.length - REPRO_PLAN_CAP) + ' more</summary><ul>' + items.slice(REPRO_PLAN_CAP).join('') + '</ul></details>' : '');
}
function reproNeeds(row) {
  var files = row.files || [], more = row.file_count - files.length;
  if (!files.length) return row.after ? ' waits for ' + reproStepLink(row.after) + '.' : ' needs a file that is not on this machine.';
  return ' needs ' + files.map(function(f) { return reproFileLink(f, null, null, null, {noTag:true}); }).join(', ') + (more ? ' and ' + more + ' more' : '')
    + (row.bytes != null ? ' (' + formatArtifactBytes(row.bytes) + ')' : '') + ', which ' + (row.file_count > 1 ? 'are' : 'is') + ' not on this machine.';
}
function reproPlanTime(rows) {
  var known = rows.filter(function(r) { return r.duration != null; }), unknown = rows.filter(function(r) { return r.duration == null; });
  var total = known.reduce(function(sum, r) { return sum + r.duration; }, 0), names = unknown.slice(0, REPRO_PLAN_CAP).map(function(r) { return reproStepLink(r.name); }).join(', ');
  if (unknown.length > REPRO_PLAN_CAP) names += ' and ' + (unknown.length - REPRO_PLAN_CAP) + ' more';
  return '<p class="rp-plan-time">' + (known.length ? 'At most about ' + reproDuration(total) + (unknown.length ? ', plus the steps with no recorded time' : '') + ', going by the last runs.' : '')
    + (unknown.length ? (known.length ? ' ' : '') + 'No recorded time for ' + names + '.' : '') + '</p>';
}
function reproPlanHTML(plan, check) {
  if (!plan) return '<p>The list of steps could not be worked out. You can still start the build.</p>';
  function name(row) { return reproStepLink(row.name) + (row.duration != null ? ' <span class="repro-hint rp-plan-each">' + reproDuration(row.duration) + '</span>' : ''); }
  var any = plan.run.length + plan.maybe.length;
  return (any ? '' : plan.cannot.length ? '<p>Nothing will run.</p>' : '<p>Nothing will run. ' + (check ? 'This check' : 'This result') + ' is already current.</p>')
    + reproPlanList('Will run', plan.run, name)
    + reproPlanList('May run, if the files they read change', plan.maybe, name)
    + reproPlanList(plan.refused ? 'Files needed first' : 'Cannot run here', plan.cannot, function(row) { return reproStepLink(row.name) + reproNeeds(row); })
    + (any ? reproPlanTime(plan.run.concat(plan.maybe)) : '');
}
/* The three plans come from the last complete status. Right after a change
   there is none yet, so ask for the status once and try again. */
async function reproLoadPlans(menu) {
  var wt = ACTIVE_WT, plans = {};
  async function read() {
    var response = await fetch(wtUrl('/api/repro/estimate?target=' + encodeURIComponent(menu.dataset.target)));
    if (response.ok) plans = await response.json();
  }
  try {
    await read();
    if (!plans['']) { await fetch(wtUrl('/api/repro/status')); await read(); }
  } catch (e) { /* The build still works without a plan. */ }
  if (!menu.isConnected || wt !== ACTIVE_WT) return;
  menu._plans = plans;
  reproPaintPlan(menu);
}
function reproPaintPlan(menu) {
  var mode = menu.dataset.mode, plans = menu._plans, plan = plans && plans[mode], check = menu.dataset.check === '1', start = menu.querySelector('[data-rp-action=build]');
  menu.querySelector('.rp-plan').innerHTML = plans ? reproPlanHTML(plan, check) : '<p>Working out which steps will run…</p>';
  menu.querySelectorAll('[data-rp-action=build-mode]').forEach(function(b) { b.setAttribute('aria-pressed', String(b.dataset.mode === mode)); });
  start.dataset.mode = mode;
  start.disabled = reproBuildBusy() || !plans || !!plan && !plan.run.length && !plan.maybe.length;
  reproPlacePanel(menu);
}
function reproPlacePanel(panel) { if (panel._anchor && panel._anchor.isConnected) reproPlaceFloat(panel, panel._anchor, panel._stage); }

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

/* One floating panel at a time, for Build or Accept, anchored to its button. */
function reproOpenPanel(chip, kind, title, body) {
  var open = document.getElementById('rp-build-menu');
  if (open && open.dataset.target === chip.dataset.value && open.dataset.kind === kind) { reproCloseBuildMenu(true); return null; }
  reproCloseFloats(false);
  var view = chip.closest('#view-reproduction'), stage = view && view.querySelector('.repro-stage'), panel = document.createElement('div');
  panel.id = 'rp-build-menu';
  panel.className = 'rp-menu-body rp-float rp-panel' + (stage ? '' : ' rp-float-fixed');
  panel.setAttribute('role', 'dialog');
  panel.setAttribute('aria-label', title);
  panel.tabIndex = -1;
  panel.dataset.target = chip.dataset.value;
  panel.dataset.kind = kind;
  panel.dataset.mode = '';
  panel._anchor = chip;
  panel._stage = stage;
  panel.innerHTML = '<p class="rp-float-head">' + escapeHtml(title) + '</p>' + body;
  /* Outside the graph the panel floats over the page. */
  if (stage) stage.appendChild(panel); else { panel.onclick = onReproClick; document.body.appendChild(panel); }
  trackFloat(panel, function(target) { return target.closest('.rp-build-chip,.rp-accept-chip'); }, reproCloseBuildMenu);
  chip.setAttribute('aria-expanded', 'true');
  reproPlaceFloat(panel, chip, stage);
  panel.focus({ preventScroll: true });
  return panel;
}
function reproOpenBuildMenu(chip) {
  if (!_reproData) return;
  var target = chip.dataset.value, hash = target.indexOf('#'), name = hash >= 0 ? target.slice(hash + 1) : '', busy = reproBuildBusy();
  var check = !!name && (workspaceStepIndex().byName[name] || {}).kind === 'check', noun = check ? 'check' : name ? 'step' : 'task';
  var title = (check ? 'Run check: ' : 'Build: ') + (name ? reproStepTitle(name) : reproTaskTitle(target === '.' ? '' : target));
  function choice(mode, label, note) {
    return '<button type="button" class="hc-btn rp-build-item" data-rp-action="build-mode" data-mode="' + mode + '" aria-pressed="false"><span class="rp-build-label">' + label + '</span><span class="rp-build-est">' + note + '</span></button>';
  }
  var menu = reproOpenPanel(chip, 'build', title, '<div class="rp-plan" aria-live="polite"></div><div class="rp-panel-actions">'
    + '<button type="button" class="reader-btn is-primary" data-rp-action="build" data-value="' + escapeAttr(target) + '" data-mode="">' + (check ? 'Run check' : 'Build') + '</button></div>'
    + '<p class="repro-hint"' + (busy ? '>' + escapeHtml(reproBuildMessage()) : ' hidden>') + '</p>'
    + '<details class="rp-build-more"><summary>More</summary>' + choice('only', 'Only this ' + noun, 'Earlier steps do not run. The files they wrote are used as they are.')
    + (check ? '' : choice('force', 'Run again anyway', name ? 'Runs this step even if its result is current.' : 'Runs every step of this task, even those already current.')) + '</details>');
  if (!menu) return;
  menu.dataset.check = check ? '1' : '';
  menu.querySelector('details').ontoggle = function() { reproPlacePanel(menu); };
  reproPaintPlan(menu);
  reproLoadPlans(menu);
}
function reproSetBuildMode(control) {
  var menu = control.closest('#rp-build-menu');
  menu.dataset.mode = menu.dataset.mode === control.dataset.mode ? '' : control.dataset.mode;
  reproPaintPlan(menu);
}
function reproCloseBuildMenu(focusChip) {
  var menu = document.getElementById('rp-build-menu');
  if (!menu) return;
  menu.remove();
  document.querySelectorAll(':is(.rp-build-chip,.rp-accept-chip)[aria-expanded="true"]').forEach(function(c) { c.setAttribute('aria-expanded', 'false'); if (focusChip) returnFocus(c); });
}

/* ── Accept ──
   The panel shows what changed since the result was last run or accepted. The
   server refuses the acceptance if a file changes after that, or with no reason. */
async function reproOpenAccept(chip) {
  if (!_reproData) return;
  var target = chip.dataset.value, name = target.slice(target.indexOf('#') + 1), wt = ACTIVE_WT;
  var panel = reproOpenPanel(chip, 'accept', 'Accept: ' + reproStepTitle(name),
    '<p>Keep this result without running the step. Do this only when the change below cannot alter the result.</p>'
    + '<h4>What changed</h4><div class="rp-accept-changes" aria-live="polite">' + reproCausesHTML(reproStatusIndex(_reproData)[name], true) + '<p class="repro-hint">Reading the files…</p></div>'
    + '<label>Why does the result still hold?<textarea rows="3" required placeholder="For example: I only reworded a comment."></textarea></label>'
    + '<p class="repro-hint">Your reason is saved with the project.</p><p class="rp-build-error" role="alert"></p>'
    + '<div class="rp-panel-actions"><button type="button" class="reader-btn is-primary" data-rp-action="accept" data-value="' + escapeAttr(target) + '" disabled>Accept</button>' + readerButton('Cancel', 'accept-cancel') + '</div>');
  if (!panel) return;
  var reason = panel.querySelector('textarea'), changes = panel.querySelector('.rp-accept-changes'), error = panel.querySelector('.rp-build-error');
  reason.oninput = function() { reproAcceptReady(panel); };
  try {
    var preview = await reproBuildRequest('/api/repro/accept/preview', {target: target});
    if (preview.refusal) throw new Error(preview.refusal);
    delete _reproExplainCache[target + '\n--diff'];
    var why = await reproExplainFetch(target, true);
    if (!panel.isConnected || wt !== ACTIVE_WT) return;
    changes.innerHTML = reproCausesHTML(reproStatusIndex(_reproData)[name], true) + reproAcceptDiffs(why.groups || [])
      + (preview.behind.length ? '<p>This step will still read affected, because an earlier step is not current: ' + preview.behind.slice(0, REPRO_PLAN_CAP).map(function(b) { return reproStepLink(b.name); }).join(', ') + '.</p>' : '');
    panel.dataset.seen = preview.seen;
    reproAcceptReady(panel);
  } catch (e) {
    if (!panel.isConnected) return;
    changes.querySelector('.repro-hint')?.remove();
    error.textContent = e.message;
  }
  reproPlacePanel(panel);
}
function reproAcceptDiffs(groups) {
  var rows = groups.flatMap(function(g) { return g.rows; }).filter(function(row) { return row.diff; });
  return rows.map(function(row) {
    var diff = row.diff.replace(/^@@ -\d+(?:,\d+)? \+(\d+).*$/gm, 'From line $1:');
    return '<details open><summary>' + escapeHtml(row.node) + '</summary><pre class="repro-log">' + escapeHtml(diff) + '</pre></details>';
  }).join('') + (rows.length ? '<p class="repro-hint">A line that starts with + was added. A line that starts with - was removed.</p>' : '');
}
function reproAcceptReady(panel) {
  panel.querySelector('[data-rp-action=accept]').disabled = !panel.dataset.seen || panel.dataset.sending === '1' || !panel.querySelector('textarea').value.trim();
}
async function reproAccept(control) {
  var panel = control.closest('#rp-build-menu'), error = panel.querySelector('.rp-build-error'), wt = ACTIVE_WT;
  panel.dataset.sending = '1';
  reproAcceptReady(panel);
  error.textContent = '';
  try {
    await reproBuildRequest('/api/repro/accept', {target: control.dataset.value, reason: panel.querySelector('textarea').value.trim(), seen: panel.dataset.seen});
    if (panel.isConnected) reproCloseBuildMenu(true);
    if (wt === ACTIVE_WT) onReproUpdated();
  } catch (e) {
    error.textContent = e.message;
    panel.dataset.sending = '';
    reproAcceptReady(panel);
    reproPlacePanel(panel);
  }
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

/* ── What the build did ── */
function reproCount(n, one, many) { return n + ' ' + (n === 1 ? one : many || one + 's'); }
function reproBuildOutcomeHTML(job) {
  var counts = job.counts, check = job.target?.includes('#') && workspaceStepIndex()?.byName[job.target.split('#')[1]]?.kind === 'check';
  if (!counts || !job.cannot) {  // it ended before it could say which steps it reached
    var word = job.interrupted ? 'Build stopped' : job.returncode ? 'Build failed' : job.returncode === 0 ? 'Build complete' : 'Last build';
    return '<div class="rp-build-done' + (job.returncode && !job.interrupted ? ' is-failed' : '') + '"><p class="rp-build-head">' + word + ' · ' + escapeHtml(job.summary) + '</p></div>';
  }
  function line(html) { return '<p>' + html + '</p>'; }
  function lines(rows, total, html) { return rows.slice(0, 3).map(function(row) { return line(html(row)); }).join('') + (total > 3 ? line('The log lists ' + (total - 3) + ' more.') : ''); }
  var ran = counts.executed || 0, current = counts.unchanged || 0, failed = job.failed, stopped = job.stopped, later = counts.skipped || 0, head, rest = '';
  var cannot = lines(job.cannot, job.cannot.length, function(row) { return reproStepLink(row.name) + ' did not run. It' + reproNeeds(row); });
  if (job.interrupted) {
    head = 'Build stopped.' + (ran ? ' ' + reproCount(ran, 'step') + ' had finished and kept ' + (ran === 1 ? 'its result.' : 'their results.') : '');
    rest = lines(stopped, counts.stopped || 0, function(row) {
      return reproStepLink(row.name) + (row.changed ? ' had started to change its files, so it stays out of date until you build it again.' : ' had not changed any of its files, so it is as it was before.');
    });
  } else if (counts.failed) {
    var first = failed[0], kind = workspaceStepIndex()?.byName[first.name]?.kind;
    head = kind === 'check' ? 'Check failed: ' + reproStepLink(first.name) + '.' : 'Build failed at ' + reproStepLink(first.name) + '.';
    head += (failed.length > 1 ? ' Also failed: ' + failed.slice(1, 4).map(function(row) { return reproStepLink(row.name); }).join(', ') + (counts.failed > 4 ? ' and ' + (counts.failed - 4) + ' more' : '') + '.' : '')
      + (later ? ' ' + reproCount(later, 'later step') + ' did not run.' : '');
    rest = '<pre class="repro-log rp-build-end" tabindex="0" aria-label="End of the output of ' + escapeAttr(first.name) + '">' + escapeHtml(first.log || first.error || 'It printed nothing.') + '</pre>' + cannot;
  } else if (!ran) {
    head = 'Nothing ran.' + (job.cannot.length ? '' : ' Every step was already current.');
    rest = cannot;
  } else {
    head = check && ran === 1 ? 'Check passed.' : 'Build complete. ' + reproCount(ran, 'step') + ' ran' + (current ? ', and ' + current + (current === 1 ? ' was' : ' were') + ' already current.' : '.');
    rest = cannot;
  }
  return '<div class="rp-build-done' + (counts.failed && !job.interrupted ? ' is-failed' : '') + '"><p class="rp-build-head">' + head + '</p>' + rest + '</div>';
}
function reproBuildStatusHTML() {
  var build = _reproBuild, job = build.job, done = false;
  if (build.wt !== ACTIVE_WT) return '';
  var html = build.error ? '<span class="rp-build-error">' + escapeHtml(build.error) + '</span>' : '';
  if (build.pending || build.unknown || build.stopping) {
    html += '<span class="rp-build-live">' + reproBuildMessage() + '</span>';
  } else if (build.running) {
    var running = Object.keys(build.steps), target = job?.target || '';
    var step = target.includes('#') ? target.slice(target.indexOf('#') + 1) : '';
    var title = step ? (_reproData ? reproStepTitle(step) : step) : reproTaskTitle(target === '.' ? '' : target);
    var label = job?.alive ? 'Building · ' + escapeHtml(title) : 'Building outside the dashboard';
    var progress = running.length && (running.length > 1 || running[0] !== step) ? ' · running ' + running.slice(0, 2).map(function(n) { return _reproData ? reproStepLink(n) : escapeHtml(n); }).join(', ') + (running.length > 2 ? ' and ' + (running.length - 2) + ' more' : '') : '';
    html += '<span class="rp-build-live">▶ ' + label + progress + '</span>'
      + (job?.alive ? readerButton('Stop', 'build-stop', job.id) : '');
  } else if (job && job.summary && job.id !== build.dismissed && !reproFailureSettled(job) && (!job.ended_at || Date.now()/1000 - job.ended_at < REPRO_BUILD_RECENT_S)) {
    html += reproBuildOutcomeHTML(job);
    done = true;
  } else return html;
  if (job && (job.command || job.log_tail || job.detail?.length)) {
    html += '<details class="rp-menu rp-build-log"><summary class="reader-btn">Log</summary><div class="rp-menu-body">'
      + (job.command ? '<p><code>' + escapeHtml(job.command) + '</code></p>' : '')
      + (job.detail?.length ? '<pre class="rp-build-detail">' + escapeHtml(job.detail.join('\n')) + '</pre>' : '')
      + (job.log_tail ? '<pre class="repro-log">' + escapeHtml(job.log_tail) + '</pre>' : '') + '</div></details>';
  }
  return html + (done ? readerButton('Dismiss', 'build-dismiss', job.id) : '');
}
/* A failure is no longer news once its step ran again or its files are back as they were. */
function reproFailureSettled(job) {
  var entry = job.failed && job.failed[0] && _reproData && reproStatusIndex(_reproData)[job.failed[0].name];
  return !!entry && (entry.last_run > job.ended_at || reproChannels(entry).own === 'fresh');
}
function reproDismissBuild(id) { _reproBuild.dismissed = id; reproPaintBuild(); }
/* Repaint build state in place, so polling never re-lays out the graph. */
function reproPaintBuild() {
  var host = document.getElementById('repro-build-status'), html = reproBuildStatusHTML();
  if (host && host._html !== html) {
    var log = host.querySelector('details[open] .rp-menu-body');
    var scroll = log && log.scrollTop;
    var focus = host.contains(document.activeElement) && document.activeElement, tail = host.querySelector('.rp-build-end')?.scrollTop ?? null;
    host.innerHTML = html;
    host._html = html;
    var details = host.querySelector('details');
    if (log && details) {
      details.open = true;
      details.lastElementChild.scrollTop = scroll;
    }
    var end = host.querySelector('.rp-build-end');
    if (end) end.scrollTop = tail === null ? end.scrollHeight : tail;
    if (focus) host.querySelector(focus.tagName)?.focus({preventScroll:true});
  }
  var menu = document.getElementById('rp-build-menu');
  if (menu && menu.dataset.kind === 'build') {
    var busy = reproBuildBusy(), hint = menu.querySelector('.rp-panel-actions + .repro-hint');
    reproPaintPlan(menu);
    hint.hidden = !busy;
    hint.textContent = busy ? reproBuildMessage() : '';
  }
  var container = document.getElementById('view-reproduction');
  if (!container || !_reproData) return;
  var statuses = reproStatusIndex(_reproData), job = _reproBuild.job, detail = document.getElementById('repro-detail'), open = detail && detail.dataset.step;
  /* The open step's page follows its run. */
  if (open && open === _reproSelected && detail.dataset.running !== String(reproIsRunning(open, statuses[open]))) renderReproDetail(open);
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
  container.addEventListener('wheel', function(e) { if (e.target.closest('#rp-build-menu')) return; reproCloseBuildMenu(false); if (!_reproExplainPinned) reproCloseExplain(false); }, { passive: true });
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

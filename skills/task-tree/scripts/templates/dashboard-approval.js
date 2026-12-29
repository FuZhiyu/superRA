/* A task's status on its own page: the badge, who checked an approved task, and
   the Approve and Undo buttons. Status and checker come from the sidebar row. */

var CHECKED_BY = { researcher: 'checked by the researcher', reviewer: 'checked by a separate reviewer', agent: 'checked by the agent only' };

function taskStatusHTML(path) {
  var row = document.getElementById(navNodeId(path)), status = navRowStatus(path), by = row && CHECKED_BY[row.dataset.approvedBy];
  if (!status || window.DOC_MODE) return '';
  return '<span class="badge badge-' + status + '">' + status + '</span>' + (by ? '<span class="reader-count">' + by + '</span>' : '') + taskCountsHTML(path);
}
/* A task with subtasks gets no button, because its status follows from them. */
function approvalButtonsHTML(path) {
  var row = document.getElementById(navNodeId(path)), status = navRowStatus(path);
  if (!row || row.querySelector(':scope > .task-children')) return '';
  var approve = status === 'implemented' || status === 'approved' && row.dataset.approvedBy !== 'researcher';
  return (approve ? '<button type="button" class="hc-btn reader-btn rp-accept-chip" data-rp-action="approve-menu" data-value="' + escapeAttr(path)
    + '" aria-haspopup="dialog" aria-expanded="false">✓ Approve</button>' : '')
    + (status === 'approved' ? readerButton('Undo approval', 'approve-undo', path) : '');
}
/* Bring the open page's head and buttons in line with the sidebar row. The text
   below them stays, so a comment being written is not lost. */
function paintTaskStatus(path) {
  var card = document.querySelector('#active-node .active-node-body');
  if (!card || card.dataset.path !== path) return;
  [['.task-state', taskStatusHTML], ['.task-approval', approvalButtonsHTML]].forEach(function(part) {
    var box = document.querySelector('#active-node ' + part[0]), html = box && part[1](path);
    if (box && box._html !== html) { box.innerHTML = html; box._html = html; }
  });
  var chip = document.querySelector('#active-node .task-approval .rp-accept-chip'), panel = document.getElementById('rp-build-menu');
  if (chip && panel && panel.dataset.kind === 'approve' && panel.dataset.target === path && panel._anchor !== chip) {
    panel._anchor = chip;
    chip.setAttribute('aria-expanded', 'true');
    reproPlacePanel(panel);
  }
}
/* Show a change this page made before the live update brings the new row. */
function approvalShow(path, now) {
  var row = document.getElementById(navNodeId(path)), badge = row && row.querySelector(':scope > .task-row .badge:not(.badge-error)');
  if (row) {
    row.dataset.status = now.status;
    if (now.approved_by) row.dataset.approvedBy = now.approved_by; else delete row.dataset.approvedBy;
    if (badge) { badge.className = 'badge badge-' + now.status; badge.textContent = now.status; }
  }
  paintTaskStatus(path);
  var card = document.querySelector('#active-node .active-node-body');
  if (card && card.dataset.path === path) Object.assign(card, { _status: now.status, _by: now.approved_by });
  // Not to the button that takes this change back: one Enter too many would press it.
  var line = document.querySelector('#active-node .reader-meta');
  if (line) line.tabIndex = -1;
  returnFocus(line);
}
function approvalURL(path) { return '/api/task/' + path.split('/').map(encodeURIComponent).join('/') + '/approval'; }

/* ── The Approve panel ──
   It reads the task file when it opens. The server approves only that version of
   the file, so after a change the panel says so and reads the file again. */
async function approvalOpen(chip) {
  var panel = reproOpenPanel(chip, 'approve', 'Approve: ' + reproTaskTitle(chip.dataset.value), '<div class="rp-approval" tabindex="-1" aria-live="polite"></div>');
  if (panel) await approvalLoad(panel, '');
}
async function approvalLoad(panel, problem) {
  var path = panel.dataset.target, box = panel.querySelector('.rp-approval'), wt = ACTIVE_WT, state = null, data = null;
  delete panel.dataset.seen;
  if (!problem) box.innerHTML = '<p class="repro-hint">Reading the task…</p>';
  try {
    var response = await fetch(wtUrl(approvalURL(path)));
    var body = await response.json().catch(function() { return {}; });
    if (!response.ok) throw new Error(body.detail || 'Request failed (' + response.status + ')');
    state = body;
    data = await loadReproData(false).catch(function() { return null; });
  } catch (e) { problem = problem || e.message; }
  if (!panel.isConnected || wt !== ACTIVE_WT) return;
  if (state) panel.dataset.seen = state.seen;
  box.innerHTML = (problem && !(state && state.refusal === problem) ? '<p class="rp-build-error" role="alert">' + escapeHtml(problem) + '</p>' : '')
    + (state ? approvalHTML(path, state, data) : '<div class="rp-panel-actions">' + readerButton('Close', 'accept-cancel') + '</div>');
  reproPlacePanel(panel);
  if (!panel.contains(document.activeElement) || document.activeElement === document.body) box.focus({ preventScroll: true });
}
function approvalHTML(path, state, data) {
  if (state.refusal) return '<p class="rp-build-error">' + escapeHtml(state.refusal) + '</p>'
    + reproPlanList(state.findings.length === 1 ? 'Open finding' : 'Open findings', state.findings, escapeHtml)
    + (state.findings.length ? '<p>Ask the agent to correct it and have it checked again.</p>' : '')
    + '<div class="rp-panel-actions">' + (state.findings.length ? readerButton('Go to the review notes', 'approve-notes', path) : '') + readerButton('Close', 'accept-cancel') + '</div>';
  return (state.status === 'approved' ? '<p>' + (CHECKED_BY[state.approved_by] ? 'So far, this task was ' + CHECKED_BY[state.approved_by] + '.'
      : 'This task is already approved, but who checked it is not recorded.') + '</p>' : '')
    + approvalResultsHTML(path, data)
    + '<p class="repro-hint">This records that the researcher checked the task. You can undo it. The agent is told with your next message.</p>'
    + '<div class="rp-panel-actions"><button type="button" class="reader-btn is-primary" data-rp-action="approve" data-value="' + escapeAttr(path) + '">Approve</button>'
    + readerButton('Cancel', 'accept-cancel') + '</div>';
}
/* Results that are not current do not prevent an approval, but they are named. */
function approvalResultsHTML(path, data) {
  if (!data || (data.graph.findings || []).some(function(f) { return f.severity === 'error' && f.task_path === path; })) return '<p>Whether the results of this task are current could not be read. Approve it if you have checked them.</p>';
  var steps = (data.graph.steps || []).filter(function(s) { return reproWithin(s.task, path); }), statuses = reproStatusIndex(data);
  if (!steps.length) return '<p>Approve this task if you have checked it.</p>';
  var late = steps.map(function(s) { return { name: s.name, ch: reproChannels(statuses[s.name], s.kind === 'check') }; }).filter(function(s) { return !reproSettled(s.ch.state); });
  if (!late.length) return '<p>All results of this task are current. Approve it if you have checked them.</p>';
  return '<p>You can approve this task, but ' + (late.length === 1 ? 'one of its results is' : late.length + ' of its results are') + ' not current.</p>'
    + reproPlanList('Not current', late, function(s) { return reproStepLink(s.name) + ' <span class="repro-hint">' + escapeHtml(s.ch.label) + '</span>'; });
}
async function approvalGive(button) {
  var panel = button.closest('#rp-build-menu'), path = panel.dataset.target, wt = ACTIVE_WT;
  button.disabled = true;
  try {
    var now = await reproBuildRequest(approvalURL(path), { action: 'approve', seen: panel.dataset.seen });
    if (panel.isConnected) reproCloseBuildMenu(false);
    if (wt === ACTIVE_WT) approvalShow(path, now);
  } catch (e) {
    if (panel.isConnected && wt === ACTIVE_WT) await approvalLoad(panel, e.message);
  }
}
async function approvalUndo(button) {
  var path = button.dataset.value, wt = ACTIVE_WT;
  reproCloseBuildMenu(false);
  button.disabled = true;
  try {
    var now = await reproBuildRequest(approvalURL(path), { action: 'undo' });
    if (wt === ACTIVE_WT) approvalShow(path, now);
  } catch (e) {
    button.disabled = false;
    if (wt === ACTIVE_WT) showOpenError(e.message);
  }
}
function approvalShowNotes(path) {
  reproCloseBuildMenu(false);
  var section = document.querySelector('#active-node .active-node-body > [data-section="Review Notes"]');
  if (!section) return;
  revealCardSection(section, path);
  section.scrollIntoView({ block: 'start' });
  var heading = section.querySelector('.section-toggle');
  heading.tabIndex = -1;
  heading.focus({ preventScroll: true });
}

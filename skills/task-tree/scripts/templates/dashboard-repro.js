/* What the reproduction graph says: step states and causes, files, lineage, and
   the selection the URL carries. Drawing lives in dashboard-graph.js. */

/* ════════════════════════════════════════════════════════════════════════
   Reproduction view — reviewing the build graph the task tree declares
   ──────────────────────────────────────────────────────────────────────
   Two payloads back this view: /api/repro/graph (what the tasks declare)
   and /api/repro/status (what the committed lock says each
   step's freshness is, plus its log tail). Both are fetched once and cached
   here; the node detail panel and the task-page step cards read the same cached
   pair, so opening a task costs no request, and the standalone export embeds
   one snapshot of each.

   Nodes come from the graph and take their state from the status payload, so
   the graph still renders when the runner cannot read the lock (Python < 3.11
   has no tomllib) — every step then reads `unknown` under a banner.
   ════════════════════════════════════════════════════════════════════════ */

var REPRO_SECTION = 'Reproduction';

/* The text variation selector keeps the cloud a text glyph, not an emoji. It is the one online-only mark. */
var REPRO_CLOUD = '\u2601\uFE0E', REPRO_CLOUD_HTML = '<span class="repro-cloud" aria-hidden="true">' + REPRO_CLOUD + '</span>';

/* ── State words and marks ──
   One word per state, everywhere: graph, tree, chips, readers, filters, counts
   and the Status key. A step's mark is a ring and a check's a box, and what is
   inside says the state, so neither rides on colour alone. `_repro_render.py`
   gives `superra repro status` the same words. */
var REPRO_RING = '<circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" stroke-width="1.6"/>';
var REPRO_BOX = '<rect x="1.5" y="1.5" width="11" height="11" rx="2" fill="none" stroke="currentColor" stroke-width="1.6"/>';
function reproMarkLine(d, width) { return '<path d="' + d + '" fill="none" stroke="currentColor" stroke-width="' + width + '" stroke-linecap="round" stroke-linejoin="round"/>'; }
function reproMarkFill(d) { return '<path d="' + d + '" fill="currentColor"/>'; }
var REPRO_STATES = [
  { key: 'fresh',      step: '<circle cx="7" cy="7" r="5.5" fill="currentColor"/>' },
  { key: 'passed',     check: REPRO_BOX + reproMarkLine('M4 7.2l2.2 2.2L10.4 4.6', 1.8) },
  { key: 'stale',      step: REPRO_RING + reproMarkFill('M7 2a5 5 0 0 0 0 10z'), check: REPRO_BOX + reproMarkFill('M7 1.5H3.5a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2H7z') },
  { key: 'affected',   step: REPRO_RING, check: REPRO_BOX },
  { key: 'failed',     step: reproMarkLine('M3 3l8 8M11 3l-8 8', 2), check: REPRO_BOX + reproMarkLine('M4.5 4.5l5 5M9.5 4.5l-5 5', 1.6) },
  { key: 'accepted',   mark: reproMarkLine('M4.6 7h4.8', 1.8) },
  { key: 'missing',    mark: reproMarkLine('M4.4 9.6l5.2-5.2', 1.6) },
  { key: 'never-run',  mark: '<circle cx="7" cy="7" r="1.7" fill="currentColor"/>' },
  { key: 'unverified', mark: reproMarkLine('M5.6 5.7a1.5 1.5 0 1 1 2.2 1.3c-.5.3-.8.5-.8 1', 1.3) + '<circle cx="7" cy="9.8" r=".8" fill="currentColor"/>' },
  { key: 'running',    mark: reproMarkFill('M5.6 4.5v5L9.9 7z') },
  { key: 'unknown',    mark: reproMarkLine('M4.6 7h.01M7 7h.01M9.4 7h.01', 1.6) }
];
var REPRO_STATE_BY_KEY = new Map(REPRO_STATES.map(function(s) { return [s.key, s]; }));
/* Nothing to do: a successful run or a review covers the current files. */
var REPRO_SETTLED = ['fresh', 'passed', 'accepted'];
/* The order a count names the rest: what to fix first, then what follows from it. */
var REPRO_OPEN_STATES = ['failed', 'stale', 'missing', 'never-run', 'affected', 'running', 'unverified', 'unknown'];
function reproSettled(state) { return REPRO_SETTLED.indexOf(state) >= 0; }
function reproStateWord(state) { return state.replace('-', ' '); }
function reproStateMark(state, check, cls) {
  var def = REPRO_STATE_BY_KEY.get(state) || REPRO_STATE_BY_KEY.get('unknown');
  var body = def.mark ? (check ? REPRO_BOX : REPRO_RING) + def.mark : check ? def.check || def.step : def.step || def.check;
  return '<span class="rp-mark' + (cls ? ' ' + cls : '') + '" data-state="' + def.key + '" aria-hidden="true"><svg viewBox="0 0 14 14">' + body + '</svg></span>';
}
/* The state a step or check shows. `local_status` is its own evidence and
   `status` adds upstream trouble. Its own failure, missing output or change comes
   first; it is `affected` only when the trouble is all upstream. A status this
   page does not know reads `unknown`. */
function reproDisplayState(entry, check) {
  if (!entry) return 'unknown';
  if (entry.settled) return entry.settled;
  if (entry.running) return 'running';
  var own = entry.local_status || entry.status, lifted = entry.status;
  if (own === 'failed' || own === 'stale') return own;
  if (own === 'missing') return entry.changes && entry.changes.length ? 'missing' : 'never-run';
  if (own !== 'fresh' && own !== 'unverified') return 'unknown';
  if (lifted === 'stale' || lifted === 'missing' || lifted === 'failed') return 'affected';
  if (own === 'unverified' || lifted === 'unverified') return 'unverified';
  if (lifted !== 'fresh') return 'unknown';
  return entry.acceptance ? 'accepted' : check ? 'passed' : 'fresh';
}
/* What a card shows for one entry. Mark, edge and word all carry `state`; the
   fill follows it too, and stays white when the entry is only affected. `own` is
   the entry's evidence without its upstream, and `cloud` marks files that are
   online-only here. */
function reproChannels(entry, check) {
  if (check === undefined) check = !!entry && entry.kind === 'check';
  var state = reproDisplayState(entry, check), own = entry && (entry.local_status || entry.status) || 'unknown';
  var why = own === 'unverified' ? reproUnverifiedCause(entry) : '';
  return { state: state, own: own, check: check, cls: 'rp-' + state, mark: reproStateMark(state, check),
    label: reproStateWord(state) + (own === 'unverified' && (state === 'unverified' || state === 'affected') ? why ? ' · ' + why : state === 'affected' ? ' · unverified' : '' : ''), cloud: why === 'online-only' };
}
/* How many steps and checks *steps* holds: "3 steps, 2 checks". */
function reproCountWords(steps) {
  var checks = steps.filter(function(s) { return s.kind === 'check'; }).length, n = steps.length - checks;
  return [n && n + (n === 1 ? ' step' : ' steps'), checks && checks + (checks === 1 ? ' check' : ' checks')].filter(Boolean).join(', ') || 'no steps';
}
/* A task's steps and checks counted by state, in words. `html` and `text` name only what is
   not settled, "1 stale, 4 affected"; `all` and `allHTML` name every state. */
function reproRollup(steps, statuses) {
  var counts = {}, checks = {};
  steps.forEach(function(s) {
    if (typeof s === 'string') s = workspaceStepIndex().byName[s];
    var check = s.kind === 'check', state = reproDisplayState(statuses[s.name], check);
    counts[state] = (counts[state] || 0) + 1;
    if (check) checks[state] = (checks[state] || 0) + 1;
  });
  function parts(states) {
    var out = [];
    states.forEach(function(state) {
      var n = counts[state] || 0, c = checks[state] || 0;
      if (state === 'failed' && c) {
        if (n > c) out.push({ state: state, text: (n - c) + ' failed' });
        out.push({ state: state, check: true, text: c + (c === 1 ? ' check failed' : ' checks failed') });
      } else if (n) out.push({ state: state, check: n === c, text: n + ' ' + reproStateWord(state) });
    });
    return out;
  }
  var open = parts(REPRO_OPEN_STATES), words = function(list) { return list.map(function(p) { return p.text; }).join(', '); };
  function html(list) { return list.map(function(p) { return '<span class="rp-count" data-state="' + p.state + '">' + reproStateMark(p.state, p.check) + p.text + '</span>'; }).join(', '); }
  /* `verdicts` counts a list of checks, where one check needs no number. */
  var every = open.concat(parts(REPRO_SETTLED));
  var verdicts = every.map(function(p) { return { state: p.state, check: true, text: steps.length === 1 ? reproStateWord(p.state) : counts[p.state] + ' ' + reproStateWord(p.state) }; });
  return { counts: counts, text: words(open), all: words(every), verdicts: html(verdicts),
    html: html(open), allHTML: html(every) };
}
/* What is out of date in a task's subtree, to follow its workflow status:
   "· 1 stale, 4 affected". Empty when nothing is, so the status stands alone. */
function taskCountsHTML(path) {
  return '<span class="task-counts" data-task-counts="' + escapeAttr(path) + '">' + taskCountsBody(path) + '</span>';
}
function taskCountsBody(path) {
  var index = workspaceStepIndex(), names = index && index.under.get(path);
  var open = names ? reproRollup(names, reproStatusIndex(_reproData)).html : '';
  return open && '<span aria-hidden="true">· </span>' + open;
}
/* The header counts the project: tasks approved, then what is out of date. A task
   with subtasks is not counted beside them, nor one archived or postponed. */
function syncTaskCounts() {
  document.querySelectorAll('[data-task-counts]').forEach(function(el) {
    var html = taskCountsBody(el.dataset.taskCounts);
    if (el._html !== html) { el.innerHTML = html; el._html = html; }
  });
  var host = document.getElementById('header-count');
  if (!host || window.DOC_MODE) return;
  var tasks = workspaceTasks(), groups = new Set();
  tasks.forEach(function(t) { if (t.path) groups.add(parentPath(t.path)); });
  var states = tasks.filter(function(t) { return !groups.has(t.path); }).map(function(t) { return reproTaskStatus(t.path); })
    .filter(function(s) { return s && s !== 'archived' && s !== 'postponed'; });
  var done = states.filter(function(s) { return s === 'approved'; }).length;
  var html = states.length ? '<span>' + done + '/' + states.length + (states.length === 1 ? ' task' : ' tasks') + ' approved</span> ' + taskCountsHTML('') : '';
  if (host._html !== html) { host.innerHTML = html; host._html = html; }
}
/* Only name a cause when the comparison identifies it. */
function reproUnverifiedCause(entry) {
  var rows = (entry && entry.files || []).filter(function(r) { return r.outcome === 'unknown'; });
  if (!rows.length) return '';
  if (rows.some(function(r) { return r.online_only; })) return 'online-only';
  return rows.some(function(r) { return reproAbsentExternal(r.node); }) ? 'not on disk' : 'unreadable';
}
function reproAbsentExternal(node) {
  return !!_reproData && (_reproData.graph.external_inputs || []).some(function(e) { return e.logical === node && !e.exists; });
}

/* ── Why a step is not fresh, as linked sentences ──
   Composed from a status entry's structured fields (`origin`, `changes`,
   `files`, `acceptance`). The step reader, the step cards, the explain card,
   and the file page's Steps and checks all render through reproCausesHTML. */
var REPRO_CAUSE_CAP = 4, REPRO_CHANGE_TAGS = { changed: 'changed', missing: 'missing', added: 'new input', unbaselined: 'no saved version' };
/* ── One inline reference for steps, files and tasks ──
   The shape of the record's card, in the line: a mark, the kind, then the name.
   A step or check leads with its state mark, a task with a folder, and a file
   with its type icon in its state's ink. A file needs no word for its kind.
   Hover and keyboard focus open its preview, and screen readers hear the owning
   task and the state (recordNoteName). Record lists use the same markers
   (reproStepMark, reproFileTypeTag, reproTaskMark). */
var REPRO_KIND_WORDS = { task: 'Task', step: 'Step', check: 'Check' };
/* The mark, the kind and the first word never part: Chrome breaks between an icon and a no-break space. */
function reproRefLead(mark, kind) { return '<span class="ref-lead">' + mark + '&nbsp;' + (kind ? reproRefKind(kind) : '') + '</span>'; }
function reproRefKind(kind) { return '<span class="ref-kind">' + REPRO_KIND_WORDS[kind] + ':</span>&nbsp;'; }
/* What a reference's title says: its kind and task, its state in words, then
   any name or ID that *shown*, the visible text, leaves out. */
function reproNote(parts, shown) {
  return parts.filter(function(p, i) { return p && p !== shown && parts.indexOf(p) === i; }).join(' · ');
}
/* A preview shows these words, so a reference that opens one keeps them for
   screen readers alone. Without a preview they are its tooltip. */
function recordNoteName(kind, key) { return recordPeeks(kind, key) ? 'aria-description' : 'title'; }
function setRecordNote(el, kind, key, note) {
  var name = recordNoteName(kind, key);
  el.removeAttribute(name === 'title' ? 'aria-description' : 'title');
  el.setAttribute(name, note);
}
function reproInTask(path) { return ' in ' + (path ? path.split('/').pop() : 'the project root'); }
function reproStepNote(name, shown) {
  var index = workspaceStepIndex(), step = index && index.byName[name];
  if (!step) return name;
  return reproNote([(step.kind === 'check' ? 'Check' : 'Step') + reproInTask(step.task), reproStateWord(index.state[name]), step.title, name], shown);
}
function reproTaskNote(path, shown) {
  var index = workspaceStepIndex(), names = index && index.under && index.under.get(path);
  return reproNote([path ? 'Task ' + path.split('/').pop() : 'Project root', reproTaskStatus(path),
    names ? reproRollup(names, reproStatusIndex(_reproData)).text : '', workspaceTaskTitle(path)], shown);
}
/* A file no step writes is external only when it comes from outside the
   project's own code: a script, a config or a text file is a source file. */
function reproSourceWord(f) {
  return ['data', 'figure', 'folder'].includes(f.type) || /^(\/|\.\.\/)/.test(f.resolved || f.logical) ? 'external input' : 'source file';
}
function reproSourceName(path) {
  var f = (reproFiles() || {})[path], word = f ? reproSourceWord(f) : 'external input';
  return word.charAt(0).toUpperCase() + word.slice(1);
}
function reproFileNote(f, s) {
  var writer = f.producers.length && workspaceStepIndex().byName[f.producers[0]];
  return reproNote(['File' + (writer ? reproInTask(writer.task) : ''), s.state === 'none' ? reproSourceWord(f) : reproFileStateLabel(f, s), s.tag, s.cloud ? 'online-only' : '', f.logical]);
}
function reproRef(kind, action, value, mark, name, o) {
  o = o || {};
  var face = 'ref ref-' + kind, nameHTML = reproRefLead(mark, kind === 'file' ? '' : o.check ? 'check' : kind) + '<span class="ref-name">' + escapeHtml(name) + '</span>' + (o.tail || '');
  var cls = face + (o.check ? ' is-check' : '') + (o.cls ? ' ' + o.cls : '');
  /* Not a <button>, which cannot break across lines. activateRef gives it the keys. */
  return '<span role="button" tabindex="0" class="' + cls + '" data-rp-action="' + action + '" data-value="' + escapeAttr(value || '') + '"'
    + (o.state ? ' data-state="' + o.state + '"' : '') + (o.status != null ? ' data-status="' + escapeAttr(o.status) + '"' : '')
    + (o.label ? ' aria-label="' + escapeAttr(o.label) + '"' : '') + (o.noTooltip ? '' : ' ' + (kind === 'file' ? 'title' : recordNoteName(kind, value)) + '="' + escapeAttr(o.title || name) + '"') + (o.attrs || '') + '>'
    + nameHTML + '</span>';
}
function activateRef(e) {
  if ((e.key !== 'Enter' && e.key !== ' ') || !e.target.matches || !e.target.matches('.ref[role=button]')) return;
  e.preventDefault();
  e.target.click();
}
document.addEventListener('keydown', activateRef);
function reproStepMark(state, check) { return reproStateMark(state, check, 'ref-mark ref-glyph'); }
/* A task folder. Only its status word carries the workflow state. */
function reproTaskMark() { return '<span class="ref-mark rp-task-mark" aria-hidden="true"><svg viewBox="0 0 14 14"><path d="M1.5 3.5h4l1.2 1.5h5.8v6.5h-11z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/></svg></span>'; }
/* A step reference; *action* and *value* default to opening the step. */
function reproStepLink(name, action, value, o) {
  var index = workspaceStepIndex();
  if (!index || !Object.prototype.hasOwnProperty.call(index.state, name)) return '<code>' + escapeHtml(name) + '</code>';
  var state = index.state[name], title = index.byName[name].title, check = index.byName[name].kind === 'check', label = workspaceStepLabel(name);
  return reproRef('step', action || 'related', value != null ? value : name, reproStepMark(state, check), label,
    Object.assign({ state: state, check: check, title: reproStepNote(name, label), cls: title ? 'has-title' : '' }, o));
}
/* A declared file's state. An output takes its writer's state while a build may
   rewrite it, so one whose writer is only affected reads `affected`, and
   `accepted` when a review rather than a run covers it, and `unverified` when its
   writer is or no status entry can read it here; otherwise `fresh`. An input no
   step writes stays neutral ('none') unless a status entry names it changed or
   it is missing. *tag* is the change tag, *cloud* an online-only file row. */
var _reproFileStateMemo = null, REPRO_REWRITES = ['failed', 'missing', 'never-run', 'stale', 'affected', 'running'], REPRO_TAG_RANK = ['missing', 'file or record missing', 'not written', 'verification differs', 'accepted version differs', 'changed', 'new input', 'no saved version'];
function reproFileState(path) {
  if (!_reproFileStateMemo || _reproFileStateMemo.data !== _reproData) {
    var tags = {}, cloud = {}, unread = {};
    (_reproData.status.steps || []).forEach(function(e) {
      var marks = reproChangedFiles(e);
      Object.keys(marks).forEach(function(p) { if (!tags[p] || REPRO_TAG_RANK.indexOf(marks[p]) < REPRO_TAG_RANK.indexOf(tags[p])) tags[p] = marks[p]; });
      (e.files || []).forEach(function(r) { if (r.online_only) cloud[r.node] = r; if (r.outcome === 'unknown') unread[r.node] = true; });
    });
    (_reproData.graph.external_inputs || []).forEach(function(x) { if (!x.exists && !cloud[x.logical]) tags[x.logical] = 'missing'; });
    _reproFileStateMemo = { data: _reproData, tags: tags, cloud: cloud, unread: unread };
  }
  var memo = _reproFileStateMemo, f = reproFiles()[path], states = workspaceStepIndex().state;
  var key=f?.record || path, tag=memo.tags[key] || '', state='none';
  if (f && f.producers.length) {
    var writers = f.producers.map(function(n) { return states[n] || 'unknown'; });
    state = REPRO_REWRITES.find(function(s) { return writers.indexOf(s) >= 0; })
      || (writers.indexOf('unknown') >= 0 ? 'unknown' : memo.unread[key] || writers.indexOf('unverified') >= 0 ? 'unverified' : writers.indexOf('accepted') >= 0 ? 'accepted' : 'fresh');
    if (state === 'never-run') state = 'missing';
  } else if (tag) state = tag === 'missing' ? 'missing' : 'stale';
  return { state: state, tag: tag, cloud: memo.cloud[key], unavailable: !!(memo.unread[key] || memo.cloud[key]) };
}
/* A file's icon says its type, so its state rests on color. A small state mark
   says it again, unless a tag already does; a current file needs none. */
function reproFileCue(s, tagged) {
  return tagged || s.state === 'none' || s.state === 'fresh' ? '' : '<span class="ref-lead">&nbsp;' + reproStateMark(s.state, false, 'ref-state') + '</span>';
}
function reproFileTags(s, noTag) {
  return reproFileCue(s, !!s.tag) + (s.tag && !noTag ? ' <span class="ref-tag" data-tag="' + escapeAttr(s.tag) + '">' + escapeHtml(s.tag) + '</span>' : '')
    + (s.cloud ? ' ' + REPRO_CLOUD_HTML : '');
}
/* A file reference: the leaf name, the full path in its title and accessible name.
   *o.noTag* drops the change tag where the sentence's verb already states the change,
   and *o.folder* tells two files with one name apart. */
function reproFileLink(path, action, value, label, o) {
  var files = reproFiles();
  if (!files || !files[path]) return '<code>' + escapeHtml(path) + '</code>';
  var s = reproFileState(path);
  o = o || {};
  return reproRef('file', action || 'file-open', value != null ? value : path, reproFileTypeTag(files[path].type, s.state, 'ref-mark', s.cloud), (o.folder || '') + (reproLeaf(path) || path), {
    state: s.state, label: label || 'Show ' + path, title: reproFileNote(files[path], s), cls: o.cls,
    noTooltip:o.rowEvidence && !!filePeekAttrs(files[path]),
    attrs: filePeekAttrs(files[path]) + (o.current ? ' aria-current="true"' : ''),
    tail: (o.rowEvidence ? reproFileCue(s, o.tagged) : '') + (o.tail ? ' ' + o.tail : '') + (o.rowEvidence ? '' : reproFileTags(s, o.noTag)) });
}
/* The graph refreshes even when the linked task's sidebar branch is closed. */
function reproTaskStatus(path) {
  return navRowStatus(path) || workspaceTaskIndex().byPath[path]?.status || '';
}
function reproTaskLink(path, name) {
  var status = reproTaskStatus(path), title = workspaceTaskTitle(path);
  return reproRef('task', 'task', path, reproTaskMark(), name || title,
    { status: status, title: reproTaskNote(path, name || title), attrs: name ? ' data-ref-label="' + escapeAttr(name) + '"' : '' });
}
/* A comparison says which versions differ, not which is newer. Keep link
   targets separate from text so cards and readers use the same evidence. */
function reproDeclaredPath(entry, node, role) {
  if (role!=='dependency') return node;
  var files=reproFiles();
  var dep=(entry.deps||[]).find(d=>(files?.[d.logical]?.record || d.logical)===node);
  return dep ? dep.logical : node;
}
function reproChangeParts(change, entry, upstream) {
  var review=entry.review_changed && change.kind!=='boundary';
  if (change.kind === 'spec') {
    var what=change.change==='cleaners' ? 'The output cleaning rules differ' :
      change.change==='resolved' ? 'The command differs' : 'The step definition differs';
    return [what + (review ? ' from the accepted version.' : ' from the saved run.')];
  }
  var node=reproChangeNode(change), files=reproFiles(), sidecar=files?.[node]?.sidecar;
  var out=change.kind==='output', role=out?'output':'dependency';
  var file={file:reproDeclaredPath(entry,node,role)};
  var row=(entry.files||[]).find(r=>r.node===node && r.role===role);
  if (change.change==='missing') {
    if (sidecar) return [file, ' or its verification file is missing here.'];
    return [out ? 'Output ' : change.kind === 'boundary' ? 'Saved input ' : 'Input ', file, ' is missing here.'];
  }
  if (change.change==='added') return [file, ' isn’t listed among the saved ' + (out ? 'outputs.' : 'inputs.')];
  if (change.change==='removed') return [file, ' is no longer ' + (out ? 'written' : 'read') + ' by this step.'];
  if (change.change==='unbaselined') return ['There’s no saved version of ', file, ' to compare.'];
  if (change.change!=='changed') return [file,' could not be compared with the saved record.'];
  if (sidecar) return [file,review ? ' differs from its accepted record.' : ' has a different verification record.'];
  if (review) return [file, row?.outcome==='matches'
    ? ' matches the saved run but differs from the accepted version.' : ' differs from the accepted version.'];
  if (row?.outcome!=='changed') return [file,' differs from the recorded comparison.'];
  if (upstream) return [file, out ? ' differs from the output that step recorded.' : ' differs from the version that step used.'];
  return [file, out ? ' differs from the output this step recorded.' : ' differs from the version used for this step.'];
}
/* The runner's sentence on why a run that ended normally failed, with its files as links. */
function reproFailureParts(failure) {
  return failure.files.reduce(function(parts, file) {
    var text = parts.pop(), at = text.indexOf(file);
    return at < 0 ? parts.concat(text) : parts.concat(text.slice(0, at), {file:file}, text.slice(at + file.length));
  }, [failure.text]);
}
/* The outputs a run that ended without an error left as they were. */
function reproUnwrittenParts(entry) {
  return entry.unwritten.reduce(function(parts, file, i) { return parts.concat(i ? ', ' : [], {file:file}); },
    ['The last run ' + (entry.last_outcome === 'stopped' ? 'that finished ' : '') + 'did not write ']).concat('.');
}
/* An affected entry names the step that changed, then what changed there. */
function reproReasonParts(entry, statuses) {
  if (!entry) return [['No status is available for this step.']];
  if (entry.settled) return [['The files of this step are being checked.']];
  var own = reproChannels(entry).own, check = entry.kind === 'check', changes = entry.changes || [], reasons = [];
  if (entry.running) reasons.push(['Running now.']);
  if (entry.origin) {
    var upstream = statuses[entry.origin], lead = ['Affected by ', {step: entry.origin}];
    var state = reproChannels(upstream).own;
    var change = upstream && (upstream.changes || []).find(c => c.kind !== 'spec' && c.change === 'changed');
    if (state === 'failed') reasons.push(lead.concat([', whose last run failed.']));
    else if (state === 'missing') reasons.push(lead.concat([', which has no current result.']));
    else if (change) reasons.push(lead.concat([': '], reproChangeParts(change, upstream, true)));
    else if (upstream?.unwritten?.length) reasons.push(lead.concat([', whose last run did not write ', {file: upstream.unwritten[0]}, '.']));
    else reasons.push(lead.concat([state === 'stale' ? ', which is out of date.' : ', whose results need checking.']));
  }
  if (entry.incomplete) reasons.push(['The last run was stopped after it had started to change an output.']);
  if (entry.unwritten?.length) reasons.push(reproUnwrittenParts(entry));
  if (own === 'failed') reasons.push(entry.failure ? reproFailureParts(entry.failure) : [check ? 'The check did not hold, or its script stopped with an error.' : 'The last run failed.']);
  if (own === 'missing' && check) reasons.push(['There’s no saved result for this check.']);
  else if (own === 'missing' && !changes.length) reasons.push(['There’s no saved run for this step.']);
  else changes.forEach(c => reasons.push(reproChangeParts(c,entry)));
  if (own === 'unverified') {
    var before = reasons.length;
    (entry.files || []).forEach(function(row) {
      if (row.outcome !== 'unknown') return;
      var file = {file:reproDeclaredPath(entry,row.node,row.role)};
      if (row.online_only && reproFiles()?.[row.node]?.sidecar) reasons.push([file, ' or its verification file is online-only here.']);
      else if (row.online_only) reasons.push([file, ' is online-only here' + (row.size != null ? ' (' + formatArtifactBytes(row.size) + ')' : '') + '.']);
      else if (reproAbsentExternal(row.node)) reasons.push(['Input ', file, ' is missing here.']);
      else reasons.push(['This computer can’t verify ', file, '.']);
    });
    if (reasons.length === before) reasons.push(['This computer can’t verify all the files for this step.']);
  }
  if (entry.acceptance) reasons.push(['Accepted: not run on the current files.' + (entry.acceptance.reason ? ' Reason given: “' + entry.acceptance.reason + '”' : '')]);
  if (!reasons.length) reasons.push([own === 'stale' ? 'The saved run is out of date.' : own !== 'fresh' ? 'No comparison is available.'
    : !check ? 'The outputs match the current code and data.'
    : /not run here$/.test(entry.reason || '') ? 'Passed on these files on another computer, not run here.' : 'Passed on the current files.']);
  return reasons;
}

function reproCauses(entry, statuses) {
  return reproReasonParts(entry, statuses || reproStatusIndex(_reproData)).map(reproPartsHTML);
}
function reproPartsHTML(parts) {
  return parts.map(function(part) {
    if (typeof part === 'string') return escapeHtml(part);
    return part.step ? reproStepLink(part.step) : reproFileLink(part.file, null, null, null, {noTag:true});
  }).join('');
}
/* The causes as a list: the first REPRO_CAUSE_CAP, then the rest behind a disclosure unless *all*. */
function reproCausesHTML(entry, all, statuses) {
  return reproFoldedList(reproCauses(entry, statuses), all);
}
function reproFoldedList(rows, all) {
  var items = rows.map(function(s) { return '<li>' + s + '</li>'; }), cap = all ? items.length : REPRO_CAUSE_CAP;
  return '<ul class="rp-causes">' + items.slice(0, cap).join('') + '</ul>'
    + (items.length > cap ? '<details class="rp-causes-more"><summary>' + (items.length - cap) + ' more</summary><ul class="rp-causes">' + items.slice(cap).join('') + '</ul></details>' : '');
}
/* An entry's changed declared files, by node: a recorded change, or an output that is missing or that the last run did not write. */
function reproChangedFiles(entry, role) {
  var marks = Object.create(null);
  function mark(node, tag) {
    if (reproFiles()?.[node]?.sidecar) {
      if (tag==='missing') tag='file or record missing';
      if (tag==='changed') tag='verification differs';
    }
    marks[node]=tag;
  }
  (entry?.changes||[]).forEach(function(c) {
    if (c.kind==='spec' || (role && role!==(c.kind==='output'?'output':'dependency'))) return;
    var reviewed=entry.review_changed && c.kind!=='boundary' && c.change==='changed';
    mark(reproChangeNode(c),reviewed ? 'accepted version differs' : REPRO_CHANGE_TAGS[c.change]||c.change);
  });
  (entry?.files||[]).forEach(function(r) {
    if ((!role || role===r.role) && r.outcome==='absent' && !marks[r.node]) mark(r.node,'missing');
  });
  if (role!=='dependency') (entry?.unwritten||[]).forEach(function(node) { marks[node] = 'not written'; });
  return marks;
}

function reproChangeNode(c) {
  if (c.kind === 'output' && c.node?.endsWith('::product')) {
    var base = c.node.slice(0, -'::product'.length);
    if (reproFiles()?.[base]?.sidecar) return base;
  }
  return c.node;
}

var _reproData = null, _reproPending = null, _reproLoadSeq = 0;
var _reproSelected = '', _reproLinkOwner = null;
var _projectMap=false; /* a project-map selection can coexist with older file chips */
var _fileOverview=null; /* local return point, carried across browser history entries */
var _reproFile = ''; /* the file the details pane shows in place of the step */
var _reproNav = { selected: '', expanded: [] };
var _reproEntered = false, _reproReaderClosed = false, _reproReveal = false;
var _reproNotice = '', _reproLayoutCache = null;
var _reproViewport = { x: 0, y: 0, zoom: 1 }, _reproWorktrees = {};
/* 'open' centers the selection, 'fit' shows the graph, 'restore' uses saved coordinates,
   and '' keeps the current anchor in place when the layout changes. */
var _reproInspectorClosed = false, _reproViewNext = 'open';

/* ── Files in the graph ──
   A file's type comes from its extension alone; a name without one is a folder. */
var REPRO_FILE_TYPES=[
  {key:'data',label:'Data',ext:['parquet','pkl','csv','json','npz','dta','feather','arrow','arrows','jld2'],
    icon:'M3 2.5h12a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1v-11a1 1 0 0 1 1-1Z',detail:'M2 7h14M2 11h14M7 7v8.5'},
  {key:'figure',label:'Figure',ext:['pdf','png','svg','jpg'],
    icon:'M4 2.5h10a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2Z',detail:'M2.5 13l4-4 3 3 3.5-4 3 3M10 6a.8.8 0 1 0 1.6 0A.8.8 0 1 0 10 6Z'},
  {key:'text',label:'Text',ext:['tex','md','txt','html'],
    icon:'M2.5 3.5h13M2.5 7.2h9M2.5 10.9h13M2.5 14.6h7'},
  {key:'code',label:'Code',ext:['py','jl','r','ipynb','do','sh'],
    icon:'M5 5 1.5 9 5 13M13 5l3.5 4-3.5 4M10.5 2.5l-3 13'},
  {key:'folder',label:'Folder',ext:[],
    icon:'M2 2h5v3.5H2ZM10.5 7h5.5v3.5h-5.5ZM10.5 12.7h5.5v3.3h-5.5Z',detail:'M4.5 5.5v8.9h6M4.5 8.8h6'},
  {key:'other',label:'Other',ext:[],
    icon:'M4 2h6l4.5 4.5V16H4Z',detail:'M10 2v5h4.5'}
];
var REPRO_TYPE_OF={},REPRO_TYPE_LABEL={},REPRO_TYPE_RANK={};
REPRO_FILE_TYPES.forEach(function(t,i){REPRO_TYPE_LABEL[t.key]=t.label;REPRO_TYPE_RANK[t.key]=i;t.ext.forEach(function(e){REPRO_TYPE_OF[e]=t.key;});});
function reproLeaf(path){return path.slice(path.lastIndexOf('/')+1);}
function reproFileType(path){
  var leaf=reproLeaf(path),dot=leaf.lastIndexOf('.');
  return dot<0?'folder':REPRO_TYPE_OF[leaf.slice(dot+1).toLowerCase()]||'other';
}
/* Group one role at a time. Keep every row in declaration order, including
   exceptions shown past the normal limit, even after the list expands. */
function reproFileGroups(items, pathOf, limit, keep) {
  var byType = new Map();
  items.forEach(function(item) {
    var path = pathOf(item), type = reproFileType(path);
    if (!byType.has(type)) byType.set(type, {type:type, rows:[], hidden:0});
    var group = byType.get(type);
    var extra = !!limit && group.rows.length >= limit && !(keep && keep(item, path));
    group.rows.push({item:item, path:path, extra:extra});
    if (extra) group.hidden++;
  });
  return Array.from(byType.values()).sort((a,b) => REPRO_TYPE_RANK[a.type] - REPRO_TYPE_RANK[b.type]);
}

function reproKeepFile(path, info) {
  var state = reproFileState(path);
  return path === _reproFile || path === _fileOverview?.focus || state.unavailable || state.tag==='missing' ||
    (info ? info.selected || info.change || info.online : state.tag);
}

/* File keys retain declaration spelling. The graph matches resolved aliases,
   directories and globs to the individual outputs that supply them. */
var _reproFilesMemo=null;
function reproFiles(){
  if(!_reproData)return null;
  if(_reproFilesMemo&&_reproFilesMemo.data===_reproData)return _reproFilesMemo.files;
  var files=Object.create(null);
  function file(ref){var k=ref.logical;return files[k]||(files[k]={logical:k,resolved:ref.resolved||k,type:reproFileType(k),producers:[],readers:[],matches:[],members:[]});}
  function add(list,name){if(list.indexOf(name)<0)list.push(name);}
  var products = new Map();
  (_reproData.graph.steps||[]).forEach(function(s){
    (s.outs||[]).forEach(function(o){
      var f=file(o.path);
      add(f.producers,s.name);
      products.set(f.resolved, products.has(f.resolved) ? null : o);
    });
    (s.deps||[]).forEach(function(d){add(file(d).readers,s.name);});
  });
  var matches=_reproData.graph.file_matches||{};
  (_reproData.graph.step_edges||[]).forEach(function(e){
    var dep=file({logical:e.via});
    add(dep.producers,e.from);
    add(dep.readers,e.to);
    if(!Object.hasOwn(matches,e.via))return;
    var outputs=matches[e.via];
    if(!dep.matches.length){
      dep.matches=Object.keys(outputs).sort();
      dep.members=dep.matches.filter(function(path){return outputs[path];});
    }
    dep.matches.forEach(function(path){
      if(files[path].producers.includes(e.from))add(files[path].readers,e.to);
    });
  });
  var resolved = new Map();
  Object.values(files).forEach(function(f) {
    // The runner keys a dependency by its exact producer, even if it is
    // declared under another name. A folder or glob is a separate record.
    var path = f.resolved, product = products.get(path);
    if (product) {
      f.record = product.path.logical;
      f.sidecar = product.sidecar;
    }
    resolved.set(path, resolved.has(path) ? null : f);
  });
  _reproFilesMemo={data:_reproData,files:files,resolved:resolved};
  return files;
}
/* A file edge carries *path* when it names it, or names a folder around it and
   starts at one of its writers. */
function reproEdgeCarries(e,path){
  if(e.via===path)return true;
  var files=reproFiles(),declaration=files[e.via],f=files[path];
  return !!(f&&declaration&&declaration.matches.includes(path)&&f.producers.includes(e.from));
}
function reproFileTypeTag(type, state, cls, online) {
  var def = REPRO_FILE_TYPES[REPRO_TYPE_RANK[type]];
  return '<span class="' + (cls ? cls + ' ' : '') + 'rp-ft rp-ft-' + type + '"'
    + (state ? ' data-state="' + state + '"' : '') + (online ? ' data-online-only' : '')
    + ' title="' + def.label + (online ? ' · online-only' : '') + '" aria-hidden="true">'
    + '<svg viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="' + def.icon + '"/>'
    + (def.detail ? '<path d="' + def.detail + '"/>' : '') + '</svg></span>';
}
/* The graph without the file edges whose type is unticked in the Files menu. */
var _reproHiddenTypes=[];
/* A file edge's types: a folder edge takes the types of the declared members its writer puts there, and stays Folder without any. */
function reproEdgeTypes(e){
  var type=reproFileType(e.via),f=type==='folder'&&(reproFiles()||{})[e.via],types=[];
  (f?f.members:[]).forEach(function(p){if(reproEdgeCarries(e,p)&&types.indexOf(reproFileType(p))<0)types.push(reproFileType(p));});
  return types.length?types:[type];
}
function reproTypeFilter(graph){
  if(!_reproHiddenTypes.length)return graph;
  return Object.assign({},graph,{step_edges:(graph.step_edges||[]).filter(function(e){return reproEdgeTypes(e).some(function(t){return _reproHiddenTypes.indexOf(t)<0;});})});
}
function reproWithin(path, root) { return root === '' || path === root || path.indexOf(root + '/') === 0; }
/* Step lookup plus each step's incoming and outgoing edges. */
function reproProject(graph) {
  var byName = {}, incoming = {}, outgoing = {}, edges = [];
  (graph.steps || []).forEach(function(s) { byName[s.name] = s; incoming[s.name] = []; outgoing[s.name] = []; });
  (graph.step_edges || []).forEach(function(e) {
    if (byName[e.from] && byName[e.to]) { outgoing[e.from].push(e); incoming[e.to].push(e); edges.push(e); }
  });
  return { steps: graph.steps || [], edges: edges, incoming: incoming, outgoing: outgoing, byName: byName };
}
/* Upstream and downstream of each anchor ({step} or {task}) on the full graph.
   A step anchor follows step file edges only. A task anchor starts from its
   subtree and also follows `depends_on`: an edge declared on a task covers its
   subtree, and a task it reaches joins with its subtree. `edges` keys every
   followed edge as reproLineageKey does. */
function reproLineageKey(e) { return (e.kind === 'logical' ? 'l' : 'f') + '\n' + e.from + '\n' + e.to; }
function reproLineage(graph, anchors, direction) {
  var steps = graph.steps || [], owner = {}, next = { up: {}, down: {} }, logical = graph.dependencies && graph.dependencies.logical || [];
  steps.forEach(function(s) { owner[s.name] = s.task; next.up[s.name] = []; next.down[s.name] = []; });
  (graph.step_edges || []).forEach(function(e) {
    if (owner[e.from] !== undefined && owner[e.to] !== undefined) { next.down[e.from].push(e); next.up[e.to].push(e); }
  });
  var paths = new Set(reproTasks(graph));
  steps.forEach(function(s) { paths.add(s.task); });
  function walk(anchor, up) {
    var found = { steps: new Set(), tasks: new Set() }, queue = [], followed = new Set(), joined = new Set(), byTask = typeof anchor.task === 'string';
    function addStep(name) { if (found.steps.has(name)) return; found.steps.add(name); found.tasks.add(owner[name]); queue.push(name); }
    function follow(path) {
      if (followed.has(path)) return;
      followed.add(path);
      logical.forEach(function(e) { if (reproWithin(path, up ? e.to : e.from)) { edges.add(reproLineageKey(e)); join(up ? e.from : e.to); } });
    }
    function join(root) {
      if (joined.has(root)) return;
      joined.add(root);
      paths.forEach(function(p) { if (reproWithin(p, root)) { found.tasks.add(p); follow(p); } });
      steps.forEach(function(s) { if (reproWithin(s.task, root)) addStep(s.name); });
    }
    if (byTask) join(anchor.task); else if (owner[anchor.step] !== undefined) addStep(anchor.step);
    while (queue.length) {
      var name = queue.shift();
      if (byTask) follow(owner[name]);
      next[up ? 'up' : 'down'][name].forEach(function(e) { edges.add(reproLineageKey(e)); addStep(up ? e.from : e.to); });
    }
    return found;
  }
  var edges = new Set(), result = { steps: new Set(), tasks: new Set(), edges: edges, up: { steps: new Set(), tasks: new Set() }, down: { steps: new Set(), tasks: new Set() } };
  (anchors || []).forEach(function(anchor) {
    ['up', 'down'].forEach(function(side) {
      if (direction && direction !== 'both' && direction !== side) return;
      var found = walk(anchor, side === 'up');
      found.steps.forEach(function(n) { result[side].steps.add(n); result.steps.add(n); });
      found.tasks.forEach(function(p) { result[side].tasks.add(p); result.tasks.add(p); });
    });
  });
  return result;
}
function reproHash() {
  var state={expanded:_reproNav.expanded||[],selected:_reproSelected||'',layout:currentView==='reproduction'?'graph':'tree',filters:workspaceFiltersForHash(_workspaceFilters)};
  if(_reproHiddenTypes.length)state.types=_reproHiddenTypes;
  if(_reproFile)state.file=_reproFile;
  else if(_fileOverview&&_fileOverview.focus&&_reproSelected)state.fromFile=_fileOverview.focus;
  if(_fileOverview&&(_fileOverview.originStep||_fileOverview.originTask))state.fileOrigin={
    step:_fileOverview.originStep||undefined,task:_fileOverview.originTask||undefined,
    side:_fileOverview.originSide,reader:_fileOverview.routeReader||undefined};
  if(_projectMap&&_workspaceFilters.lineage.some(function(a){return a.file;}))state.projectMap=true;
  /* Default tree state stays out of the URL; reproReadHash reads its absence as that default. */
  var plain=state.layout==='tree'&&!state.expanded.length&&!state.selected&&!state.filters&&!state.types&&!state.file;
  var query=(activeArtifactPath?[activeArtifactPath.charAt(0)==='/'?'file='+encodeURIComponent(activeArtifactPath.slice(1)):'attachment='+encodeURIComponent(activeArtifactPath)]:[]).concat(plain?[]:['repro='+encodeURIComponent(JSON.stringify(state))]);
  if (activeArtifactAnchor) query.push('anchor=' + encodeURIComponent(activeArtifactAnchor));
  return '#/'+activePath+(query.length?'?'+query.join('&'):'');
}
function reproPushHash(readerBack){
  var hash=reproHash();
  if(!restoring&&location.hash!==hash){
    var entry={wt:ACTIVE_WT,fileOverview:_fileOverview};
    if(readerBack)entry.readerBack=readerBack;
    if((_reproFile||_fileOverview)&&history.state)entry.neighborhood=history.state.neighborhood;
    if(currentView==='reproduction')entry.rpViewport=Object.assign({},_reproViewport);
    history.pushState(entry,'',hash);
  }
}
/* A page load applies the URL's layout. A history step keeps the current one,
   unless it reaches a hash link that names its layout, and then rewrites the
   URL to name the layout shown, so a reload keeps it. */
function reproReadHash(fromHistory) {
  var shown=reproReadState(fromHistory);
  _linkEntry=false;
  if(fromHistory&&location.hash!==reproHash()){
    history.replaceState(history.state,'',reproHash());
    if(_readerReturn)_readerReturn.url=location.href;
  }
  return shown;
}
function reproReadState(fromHistory) {
  var params=new URLSearchParams((location.hash||'').split('?').slice(1).join('?'));
  var raw=params.get('repro'), step=params.get('step');
  _projectMap=false;
  _fileOverview=history.state&&history.state.fileOverview||null;
  if(!raw&&!step){_workspaceFilters=emptyWorkspaceFilters();_reproHiddenTypes=[];_reproSelected='';_reproNav.selected='';_reproFile='';var previous=restoring;restoring=true;showView(fromHistory?currentView:'workspace');restoring=previous;applyWorkspaceFilters(false);return false;}
  try {
    var n=raw?JSON.parse(raw):{};
    _projectMap=n.projectMap===true;
    _workspaceFilters=normalizeWorkspaceFilters(n.filters);
    _reproHiddenTypes=workspaceStrings(n.types,REPRO_FILE_TYPES.map(function(t){return t.key;}));
    _reproNav={expanded:Array.isArray(n.expanded)?n.expanded.filter(function(p){return typeof p==='string';}):[],
      selected:step||(typeof n.selected==='string'?n.selected:'')};
    _reproSelected=_reproNav.selected;_reproNotice='';_reproFile=typeof n.file==='string'?n.file:'';
    var anchor=fileFocusAnchor();
    if(anchor&&!_reproSelected&&!_reproFile)_reproFile=anchor.file;
    var context=_reproFile||(typeof n.fromFile==='string'?n.fromFile:'');
    if(context&&!_fileOverview)rememberFileOverview(context,!!anchor&&anchor.file===context);
    if(context&&n.fileOrigin&&['in','out'].includes(n.fileOrigin.side)){
      _fileOverview.originTask=typeof n.fileOrigin.task==='string'?n.fileOrigin.task:'';
      _fileOverview.originStep=typeof n.fileOrigin.step==='string'?n.fileOrigin.step:'';_fileOverview.originSide=n.fileOrigin.side;
      _fileOverview.routeReader=typeof n.fileOrigin.reader==='string'?n.fileOrigin.reader:'';
    }
    if(n.layout!=='tree'){
      _reproPhoneReader=!!(_reproFile||_reproSelected);
      if(_reproFile&&!reproPhone.matches)_reproReaderPreference=true;
    }
    _reproLinkOwner=step?parseHash():null;
    _reproInspectorClosed=false;_reproEntered=true;
    _reproReveal=!!step||!Array.isArray(n.expanded);
    _reproViewNext=history.state&&history.state.rpViewport?'restore':'open';
    if(_reproViewNext==='restore')_reproViewport=Object.assign({},history.state.rpViewport);
    var view=fromHistory&&!(_linkEntry&&n.layout)?currentView:n.layout==='tree'?'workspace':'reproduction';
    var previous=restoring;restoring=true;showView(view);restoring=previous;
    applyWorkspaceFilters(false);
    if(view==='workspace')loadReproData(false).then(function(){renderReproDetail(_reproSelected);});
    return true;
  } catch(e){return false;}
}
function reproNavigate(patch, overview) {
  if(patch.expanded)_reproNav.expanded=patch.expanded;
  if(typeof patch.selected==='string')_reproNav.selected=patch.selected;
  _reproSelected=_reproNav.selected;_reproNotice='';
  if(overview)_reproViewNext='fit';
  reproPushHash();
  if(currentView==='reproduction')drawReproView(document.getElementById('view-reproduction'),_reproData);
}

/* Coalesce the graph and status requests and ignore superseded loads. */
/* A read with no answer after this long is dropped and the next one starts. */
var REPRO_READ_LIMIT_MS = 20000;
async function loadReproData(force) {
  if (_reproPending && !force) return _reproPending;
  if (_reproData && !force) return _reproData;
  var seq = ++_reproLoadSeq;
  var pending = (async function() {
    var limit = {signal:AbortSignal.timeout(REPRO_READ_LIMIT_MS)}, wt = ACTIVE_WT;
    var both = await Promise.all([fetch(wtUrl('/api/repro/graph'), limit), fetch(wtUrl('/api/repro/status'), limit)]);
    var g = both[0], s = both[1];
    if (!g.ok || !s.ok) throw new Error('reproduction data unavailable');
    var loaded = { graph: await g.json(), status: await s.json() };
    reproTakeKnown(wt, loaded.status.known);
    if (seq === _reproLoadSeq) {
      _reproData = loaded = reproSettle(loaded);
      if (reproActionsOn() && _reproBuild.wt!==ACTIVE_WT) reproPollBuild();
      reproPaintStates();
    } else reproResettle();
    return loaded;
  })();
  _reproPending = pending;
  try { return await pending; } catch (e) {
    if (e.name === 'TimeoutError' && seq === _reproLoadSeq) setTimeout(onReproUpdated);
    throw e;
  } finally { if (_reproPending === pending) _reproPending = null; }
}

/* The page shows the newest thing known about each step. A status read holds for the
   moment it began. With each answer about builds comes what the saved hashes tell at
   that moment (`known`), without waiting for files to be read; a step whose files have
   to be read first is unknown there. It is shown once a run started or ended after the
   read on show began, and from then on no older read replaces it. */
var _reproKnown = null;
function reproTakeKnown(wt, known) {
  if (wt !== ACTIVE_WT) return;  // a late answer from the worktree the page left
  var last = _reproKnown?.wt === wt ? _reproKnown : null;
  if (known && !(last?.at >= known.at)) _reproKnown = Object.assign({}, known, {wt:wt, shown:last?.shown});
}
function reproOvertaken(read) {
  var known = _reproKnown, at = read.status.read_at || 0;  // 0: the first read is still under way
  return known?.wt === ACTIVE_WT && at < known.at && (known.shown || at <= known.moved || read.status.build !== known.build);
}
function reproSettle(read) {
  if (!reproOvertaken(read)) return read;
  var known = _reproKnown, changed = false;
  known.shown = true;
  var steps = (read.status.steps || []).map(function(e) {
    var state = (known.states[e.name] || 'unknown').replace(' ', '-');
    if (state === reproDisplayState(e, e.kind === 'check')) return e;
    changed = true;
    return state === 'running' ? Object.assign({}, e, {running:true, started_at:known.started[e.name]}) : {name: e.name, kind: e.kind, settled: state};
  });
  return changed ? {graph: read.graph, status: Object.assign({}, read.status, {steps: steps}), read: read, known: known} : read;
}
/* Everything outside the graph and the reader that shows a step's state. */
function reproPaintStates() {
  reproPaintBuild();
  refreshReproCards();
  refreshProseRefs();
  syncTreeRollups();
  syncTaskCounts();
  applyWorkspaceFilters(false);
}
/* The build check answered: show the last read as that leaves it. */
function reproResettle() {
  var shown = _reproData && (_reproData.known === _reproKnown && _reproData.known ? _reproData : reproSettle(_reproData.read || _reproData));
  if (!shown || shown === _reproData) { reproPaintBuild(); return; }
  _reproData = shown;
  reproPaintStates();
  if (currentView === 'reproduction') drawReproView(document.getElementById('view-reproduction'), shown);
  else { renderReproDetail(_reproSelected); reproReaderControls(); }
}

/* step name -> its status entry, for the states the graph's nodes wear. */
function reproStatusIndex(data) {
  if (reproStatusIndex.data !== data) {
    var byName = Object.create(null);
    (data.status.steps || []).forEach(function(e) { byName[e.name] = e; });
    reproStatusIndex.data = data;
    reproStatusIndex.byName = byName;
  }
  return reproStatusIndex.byName;
}

function reproTaskTitle(path) {
  if (path === '') return pathTitles[''] || 'Root';
  return pathTitles[path] || path.split('/').pop();
}

function renderReproView(force) {
  var container = document.getElementById('view-reproduction');
  if (!container) return;
  if (!_reproData && !container.firstChild) container.innerHTML = '<div class="repro-empty">Loading the reproduction graph…</div>';
  var wt = ACTIVE_WT;
  loadReproData(force).then(function(data) {
    if (wt === ACTIVE_WT && data === _reproData) {
      var selected=workspaceStepIndex().byName[_reproSelected];
      var reveal=!!selected&&_reproReveal;
      if(_reproLinkOwner!==null&&(!selected||selected.task!==_reproLinkOwner)){
        _reproNotice='Step '+_reproSelected+' is not declared in '+reproTaskTitle(_reproLinkOwner)+'.';
        _reproSelected='';_reproNav.selected='';selected=null;reveal=false;
      }
      _reproLinkOwner=null;
      if(reveal){
        reproRevealOwner(selected.task);
        if(_reproViewNext!=='restore')_reproViewNext='step';
      }
      _reproReveal=false;
      if(selected&&selected.task!==activePath){var was=restoring;restoring=true;setActive(selected.task);restoring=was;}
      drawReproView(container, data);
    }
  }).catch(function(e) {
    if (wt === ACTIVE_WT) container.innerHTML = '<div class="repro-empty">Could not load the reproduction graph: '
      + escapeHtml(e.message) + '</div>';
  });
}

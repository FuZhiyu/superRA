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

/* Every state ships its glyph and its word beside the colour: the palette's
   own comment names the pairs a red-green reader cannot separate by hue.
   U+FE0E keeps the cloud a text glyph, not an emoji. */
var REPRO_CLOUD = '\u2601\uFE0E', REPRO_CLOUD_HTML = '<span class="repro-cloud" aria-hidden="true">' + REPRO_CLOUD + '</span>';
var REPRO_STATES = [
  { key: 'fresh',      glyph: '●' },
  { key: 'stale',      glyph: '◐' },
  { key: 'missing',    glyph: '○' },
  { key: 'failed',     glyph: '✕' },
  { key: 'unverified', glyph: REPRO_CLOUD },
  { key: 'unknown',    glyph: '?' }
];
var REPRO_GLYPHS = {};
REPRO_STATES.forEach(function(s) { REPRO_GLYPHS[s.key] = s.glyph; });

/* A card's two channels. Border, glyph and label carry the reported state; the
   fill carries the step's own: its tint when the two agree, empty when the
   staleness is inherited from upstream, hatched when its files are online-only.
   `cloud` marks an own-unverified step whose label names another state. */
/* A task's steps counted per reported state, in REPRO_STATES order; hatched
   when every step's own state is `unverified`. */
function reproRollup(steps, statuses) {
  var counts = {}, unverified = 0;
  steps.forEach(function(s) { var ch = reproChannels(statuses[typeof s === 'string' ? s : s.name]); counts[ch.state] = (counts[ch.state] || 0) + 1; if (ch.cls.indexOf('rp-hatched') >= 0) unverified++; });
  var present = REPRO_STATES.filter(function(s) { return counts[s.key]; });
  return { counts: counts, hatched: steps.length > 0 && unverified === steps.length,
    text: present.map(function(s) { return s.glyph + ' ' + s.key + (steps.length===1?'':' ' + counts[s.key]); }).join(' · '),
    html: present.map(function(s) { return '<span class="rp-' + s.key + '"><span class="repro-glyph">' + s.glyph + '</span> ' + s.key + (steps.length===1?'':' ' + counts[s.key]) + '</span>'; }).join(' · '),
    compact: present.map(function(s) { return '<span class="rp-' + s.key + '"><span class="repro-glyph">' + s.glyph + '</span>' + counts[s.key] + '</span>'; }).join(' ') };
}
function reproChannels(entry) {
  var state = reproStateOf(entry), own = (entry && entry.local_status) || state;
  var why = own === 'unverified' ? reproUnverifiedCause(entry) : '';
  var fill = why === 'online-only' ? ' rp-hatched' : own !== state ? ' rp-inherited' : '';
  var label = state === 'unverified' && why ? 'unverified · ' + why : own !== state ? state + ' · upstream' : state;
  return { state: state, own: own, cls: 'rp-' + state + fill, glyph: REPRO_GLYPHS[state] || '?', label: label,
    cloud: why === 'online-only' && state !== 'unverified' };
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
   and the file page's Freshness section all render through reproCausesHTML. */
var REPRO_CAUSE_CAP = 4, REPRO_CHANGE_TAGS = { changed: 'changed', missing: 'missing', added: 'new input', unbaselined: 'needs baseline' };
/* ── One inline reference for steps, files and tasks ──
   A soft token that opens its record: a kind marker, then the name. A step
   leads with its state glyph, a file with its type icon in its state's ink,
   a task with a status bar in the status ink. Record lists lead their rows
   with the same markers (reproStepMark, reproFileTypeTag, reproTaskMark). */
function reproRef(kind, action, value, mark, name, o) {
  o = o || {};
  var face = 'ref ref-' + kind, nameHTML = mark + ' <span class="ref-name">' + escapeHtml(name) + '</span>' + (o.tail || '');
  var cls = face + (o.cls ? ' ' + o.cls : '');
  return '<button type="button" class="' + cls + '" data-rp-action="' + action + '" data-value="' + escapeAttr(value || '') + '"'
    + (o.state ? ' data-state="' + o.state + '"' : '') + (o.status != null ? ' data-status="' + escapeAttr(o.status) + '"' : '')
    + (o.label ? ' aria-label="' + escapeAttr(o.label) + '"' : '') + (o.noTooltip ? '' : ' title="' + escapeAttr(o.title || name) + '"') + (o.attrs || '') + '>'
    + nameHTML + '</button>';
}
function reproStepMark(state) { return '<span class="ref-mark ref-glyph" data-state="' + state + '" aria-hidden="true">' + (REPRO_GLYPHS[state] || '?') + '</span>'; }
function reproTaskMark(status) { return '<span class="ref-mark ref-status" data-status="' + escapeAttr(status) + '" aria-hidden="true"></span>'; }
/* A step reference; *action* and *value* default to opening the step. */
function reproStepLink(name, action, value, o) {
  var index = workspaceStepIndex();
  if (!index || !Object.prototype.hasOwnProperty.call(index.state, name)) return '<code>' + escapeHtml(name) + '</code>';
  var state = index.state[name], title = index.byName[name].title;
  return reproRef('step', action || 'related', value != null ? value : name, reproStepMark(state), workspaceStepLabel(name),
    Object.assign({ state: state, title: name + ' · ' + state, cls: title ? 'has-title' : '' }, o));
}
/* A declared file's state: whether a build would redo it. An output takes its
   writer's state when that state rewrites it (`stale`, `missing`, `failed`);
   otherwise its own check: `unverified` when no status entry can read it here,
   else `fresh`. An external input stays neutral ('none') unless a status entry
   names it changed or it is missing. *tag* is the change tag, *cloud* an
   online-only file row. */
var _reproFileStateMemo = null, REPRO_REWRITES = ['failed', 'missing', 'stale'], REPRO_TAG_RANK = ['missing', 'file or record missing', 'verification differs', 'review differs', 'changed', 'new input', 'needs baseline'];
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
    state = writers.find(function(s) { return REPRO_REWRITES.indexOf(s) >= 0; })
      || (writers.indexOf('unknown') >= 0 ? 'unknown' : memo.unread[key] ? 'unverified' : 'fresh');
  } else if (tag) state = tag === 'missing' ? 'missing' : 'stale';
  return { state: state, tag: tag, cloud: memo.cloud[key], unavailable: !!(memo.unread[key] || memo.cloud[key]) };
}
function reproFileTags(s, noTag) {
  return (s.tag && !noTag ? ' <span class="ref-tag" data-tag="' + escapeAttr(s.tag) + '">' + escapeHtml(s.tag) + '</span>' : '')
    + (s.cloud ? ' ' + REPRO_CLOUD_HTML : '');
}
/* A file reference: the leaf name, the full path in its title and accessible name.
   *o.noTag* drops the change tag where the sentence's verb already states the change. */
function reproFileLink(path, action, value, label, o) {
  var files = reproFiles();
  if (!files || !files[path]) return '<code>' + escapeHtml(path) + '</code>';
  var s = reproFileState(path);
  o = o || {};
  return reproRef('file', action || 'file-open', value != null ? value : path, reproFileTypeTag(files[path].type, s.state, 'ref-mark', s.cloud), reproLeaf(path) || path, {
    state: s.state, label: label || 'Show ' + path, title: path, cls: o.cls,
    noTooltip:o.rowEvidence && !!filePeekAttrs(files[path]),
    attrs: filePeekAttrs(files[path]) + (o.current ? ' aria-current="true"' : ''),
    tail: (o.tail ? ' ' + o.tail : '') + (o.rowEvidence ? '' : reproFileTags(s, o.noTag)) });
}
/* The graph refreshes even when the linked task's sidebar branch is closed. */
function reproTaskStatus(path) {
  return navRowStatus(path) || workspaceTaskIndex().byPath[path]?.status || '';
}
function reproTaskLink(path) {
  var status = reproTaskStatus(path), title = workspaceTaskTitle(path);
  return reproRef('task', 'task', path, reproTaskMark(status), title,
    { status: status, title: title + (status ? ' · ' + status : '') });
}
/* A comparison says which versions differ, not which is newer. Keep link
   targets separate from text so cards and readers use the same evidence. */
function reproDeclaredPath(entry, node, role) {
  if (role!=='dependency') return node;
  var files=reproFiles();
  var dep=(entry.deps||[]).find(d=>(files?.[d.logical]?.record || d.logical)===node);
  return dep ? dep.logical : node;
}
function reproChangeParts(change, entry, origin) {
  var review=entry.review_changed && change.kind!=='boundary';
  if (change.kind === 'spec') {
    var what=change.change==='cleaners' ? 'The output cleaning rules differ' :
      change.change==='resolved' ? 'The command differs' : 'The step definition differs';
    return [what + (review ? ' from the reviewed version.' : ' from the saved run.')];
  }
  var node=reproChangeNode(change), files=reproFiles(), sidecar=files?.[node]?.sidecar;
  var out=change.kind==='output', role=out?'output':'dependency';
  var file={file:reproDeclaredPath(entry,node,role)};
  var row=(entry.files||[]).find(r=>r.node===node && r.role===role);
  if (change.change==='missing') {
    if (sidecar) return [file, ' or its verification file is missing here.'];
    return [out ? 'Output ' : change.kind === 'boundary' ? 'Saved input ' : 'Input ', file, ' is missing here.'];
  }
  if (change.change==='added') return [file, ' isn’t listed among the saved inputs.'];
  if (change.change==='unbaselined') return ['There’s no saved version of ', file, ' to compare.'];
  var prefix=origin ? ['For ',origin,', '] : [];
  if (change.change!=='changed') return prefix.concat([file,' could not be compared with the saved record.']);
  if (sidecar) return prefix.concat([file,review ? ' differs from its reviewed record.' : ' has a different verification record.']);
  if (review) return prefix.concat([file, row?.outcome==='matches'
    ? ' matches the saved run but differs from the reviewed version.' : ' differs from the reviewed version.']);
  if (row?.outcome!=='changed') return prefix.concat([file,' differs from the recorded comparison.']);
  if (origin) return [file, out ? ' differs from the output recorded by ' : ' differs from the version used by ',origin,'.'];
  return [file, out ? ' differs from the output this step recorded.' : ' differs from the version used for this step.'];
}
function reproReasonParts(entry, statuses) {
  if (!entry) return [['No status is available for this step.']];
  var own = reproChannels(entry).own, changes = entry.changes || [], reasons = [];
  if (entry.running) reasons.push(['Building now.']);
  if (entry.origin) {
    var upstream = statuses[entry.origin], ref = {step: entry.origin};
    var state = reproChannels(upstream).own;
    var change = upstream && (upstream.changes || []).find(c => c.kind !== 'spec' && c.change === 'changed');
    if (state === 'failed') reasons.push(['The last run of ', ref, ' failed.']);
    else if (state === 'missing') reasons.push(['The required step ', ref, ' has no current result.']);
    else if (change) reasons.push(reproChangeParts(change, upstream, ref));
    else reasons.push(['This step depends on ', ref, state === 'stale' ? ', which is out of date.' : ', whose results need checking.']);
  }
  if (own === 'failed') reasons.push(['The last run failed.']);
  if (own === 'missing' && entry.kind === 'check') reasons.push(['There’s no saved confirmation for this check.']);
  else if (own === 'missing' && !changes.length) reasons.push(['There’s no saved run for this step.']);
  else changes.forEach(c => reasons.push(reproChangeParts(c,entry)));
  if (own === 'unverified') {
    var before = reasons.length;
    (entry.files || []).forEach(function(row) {
      if (row.outcome !== 'unknown') return;
      var file = {file:reproDeclaredPath(entry,row.node,row.role)};
      if (row.online_only && reproFiles()?.[row.node]?.sidecar) reasons.push([file, ' or its verification file is online-only here.']);
      else if (row.online_only) reasons.push([file, ' is online-only here' + (row.size != null ? ' (' + formatArtifactBytes(row.size) + ')' : '') + '.']);
      else if (reproAbsentExternal(row.node)) reasons.push(['External input ', file, ' is missing here.']);
      else reasons.push(['This computer can’t verify ', file, '.']);
    });
    if (reasons.length === before) reasons.push(['This computer can’t verify all the files for this step.']);
  }
  if (entry.acceptance) reasons.push(['The existing result was accepted after review without rerunning this step.']);
  if (!reasons.length) reasons.push([own === 'fresh' ? 'Up to date.' : own === 'stale' ? 'The saved run is out of date.' : 'No comparison is available.']);
  return reasons;
}

function reproCauses(entry, statuses) {
  return reproReasonParts(entry, statuses || reproStatusIndex(_reproData)).map(function(parts) {
    return parts.map(function(part) {
      if (typeof part === 'string') return escapeHtml(part);
      return part.step ? reproStepLink(part.step) : reproFileLink(part.file, null, null, null, {noTag:true});
    }).join('');
  });
}
/* The causes as a list: the first REPRO_CAUSE_CAP, then the rest behind a disclosure unless *all*. */
function reproCausesHTML(entry, all, statuses) {
  var items = reproCauses(entry, statuses).map(function(s) { return '<li>' + s + '</li>'; }), cap = all ? items.length : REPRO_CAUSE_CAP;
  return '<ul class="rp-causes">' + items.slice(0, cap).join('') + '</ul>'
    + (items.length > cap ? '<details class="rp-causes-more"><summary>' + (items.length - cap) + ' more</summary><ul class="rp-causes">' + items.slice(cap).join('') + '</ul></details>' : '');
}
/* An entry's changed declared files, by node: a recorded change, or an output never written. */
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
    mark(reproChangeNode(c),reviewed ? 'review differs' : REPRO_CHANGE_TAGS[c.change]||c.change);
  });
  (entry?.files||[]).forEach(function(r) {
    if ((!role || role===r.role) && r.outcome==='absent' && !marks[r.node]) mark(r.node,'missing');
  });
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
var _reproEntered = false, _reproReaderClosed = false, _reproLegacyReveal = false;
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
    icon:'M1.5 5a1.5 1.5 0 0 1 1.5-1.5h4l2 2h6A1.5 1.5 0 0 1 16.5 7v6.5A1.5 1.5 0 0 1 15 15H3a1.5 1.5 0 0 1-1.5-1.5Z',detail:'M2 8h14'},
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
    _reproLegacyReveal=!!step||!!(n.roots||n.mode||n.tier)||!Array.isArray(n.expanded);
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
async function loadReproData(force) {
  if (_reproData && !force) return _reproData;
  if (_reproPending && !force) return _reproPending;
  var seq = ++_reproLoadSeq;
  var pending = (async function() {
    var both = await Promise.all([fetch(wtUrl('/api/repro/graph')), fetch(wtUrl('/api/repro/status'))]);
    var g = both[0], s = both[1];
    if (!g.ok || !s.ok) throw new Error('reproduction data unavailable');
    var loaded = { graph: await g.json(), status: await s.json() };
    if (seq === _reproLoadSeq) {
      _reproData = loaded;
      if (reproActionsOn() && _reproBuild.wt!==ACTIVE_WT) reproPollBuild();
      else if (_reproBuild.running) reproPaintBuild();
      refreshReproCards();
      refreshProseRefs();
      syncTreeRollups();
      applyWorkspaceFilters(false);
    }
    return loaded;
  })();
  _reproPending = pending;
  try { return await pending; } finally { if (_reproPending === pending) _reproPending = null; }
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

function reproStateOf(entry) { return entry ? entry.status : 'unknown'; }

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
      var reveal=!!selected&&_reproLegacyReveal;
      if(_reproLinkOwner!==null&&(!selected||selected.task!==_reproLinkOwner)){
        _reproNotice='Step '+_reproSelected+' is not declared in '+reproTaskTitle(_reproLinkOwner)+'.';
        _reproSelected='';_reproNav.selected='';selected=null;reveal=false;
      }
      _reproLinkOwner=null;
      if(reveal){
        reproRevealOwner(selected.task);
        if(_reproViewNext!=='restore')_reproViewNext='step';
      }
      _reproLegacyReveal=false;
      if(selected&&selected.task!==activePath){var was=restoring;restoring=true;setActive(selected.task);restoring=was;}
      drawReproView(container, data);
    }
  }).catch(function(e) {
    if (wt === ACTIVE_WT) container.innerHTML = '<div class="repro-empty">Could not load the reproduction graph: '
      + escapeHtml(e.message) + '</div>';
  });
}

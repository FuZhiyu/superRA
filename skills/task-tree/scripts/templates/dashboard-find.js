/* Finding work: the filters shared by the tree and the graph, their popover, the
   row menu, and the search palette. */

/* Shared navigation state: layout changes do not change what is selected or filtered.
   Facets AND together, values within a facet OR, and dependency anchors union,
   each walking its own direction. */
var WORKSPACE_STATUSES=['not-started','in-progress','implemented','revise','approved','archived','postponed'];
var WORKSPACE_STATUS_GROUPS=[['Open',['not-started','in-progress','revise']],['In review',['implemented']],['Done',['approved']],['Shelved',['postponed','archived']]];
var WORKSPACE_STEP_GROUPS=[['Needs a rebuild',['stale','missing','failed','never-run']],['Affected by one of those',['affected']],['Up to date',['fresh','passed','accepted']],['Other',['running','unverified','unknown']]];
var WORKSPACE_QUICK_FILTERS=[
  {label:'Active work',desc:'not-started, in-progress, revise',apply:function(f){f.status={neg:false,values:['in-progress','not-started','revise']};}},
  {label:'Awaiting review',desc:'implemented',apply:function(f){f.status={neg:false,values:['implemented']};}},
  {label:'Needs a rebuild',desc:'steps stale, missing, failed or never run, and those they affect',apply:function(f){f.steps=['affected','failed','missing','never-run','stale'];}},
  {label:'Hide shelved',desc:'status is not postponed or archived',apply:function(f){f.status={neg:true,values:['archived','postponed']};}}
];
var LINEAGE_DIRECTIONS={both:'What this needs and affects',up:'What this needs',down:'What this affects'};
var LINEAGE_ARROWS={up:'⇡',down:'⇣',both:'⇅'};
function emptyWorkspaceFilters() { return {status:{neg:false,values:[]},steps:[],scope:{in:[],out:[]},lineage:[]}; }
var _workspaceFilters=emptyWorkspaceFilters();
var _workspaceLineageMemo=null;
var _workspaceStepMemo=null;
var _treeSidebarHidden=false;
function workspaceStrings(list, allowed) {
  return Array.isArray(list)?Array.from(new Set(list.filter(function(v){return typeof v==='string'&&(!allowed||allowed.includes(v));}))).sort():[];
}
/* The fewest subtree roots that cover `paths`. */
function workspaceScopeRoots(paths) {
  return paths.filter(function(p){return !paths.some(function(r){return r!==p&&reproWithin(p,r);});});
}
/* A `tasks` selection from a v0.5 link becomes the one-list subtree filter (`In` or `Not in`) that
   matches the same tasks, or the fewest others: an unselected parent of a
   selected child cannot be expressed and shows as context. */
function workspaceScopeFromSelection(selected) {
  var all=workspaceTasks().map(function(t){return t.path;}),chosen=new Set(selected);
  function form(neg) {
    var whole=new Set(all.filter(function(p){return all.every(function(q){return !reproWithin(q,p)||chosen.has(q)!==neg;});}));
    var paths=all.filter(function(p){if(!whole.has(p))return false;for(var a=parentPath(p);a!==null;a=parentPath(a))if(whole.has(a))return false;return true;});
    var misses=all.filter(function(p){return (!paths.length||paths.some(function(r){return reproWithin(p,r);})!==neg)!==chosen.has(p);}).length;
    return {neg:neg,paths:paths,misses:misses};
  }
  var a=form(false),b=form(true),best=b.misses<a.misses||(b.misses===a.misses&&b.paths.length<a.paths.length)?b:a;
  return best.neg?{in:[],out:best.paths}:{in:best.paths,out:[]};
}
/* A `steps` list from an older link names statuses that counted upstream trouble as
   `stale` and every pass or review as `fresh`; it keeps matching the same steps. */
var WORKSPACE_LINK_STATES={fresh:['fresh','passed','accepted'],stale:['stale','affected'],missing:['missing','never-run']};
function workspaceStatesFromLink(list) {
  return Array.isArray(list)?list.reduce(function(out,s){return out.concat(Object.hasOwn(WORKSPACE_LINK_STATES,s)?WORKSPACE_LINK_STATES[s]:[s]);},[]):[];
}
/* Accepts the current hash shape and what older links carry: `statuses`, a `tasks`
   selection, and `steps`. */
function normalizeWorkspaceFilters(value) {
  value=value&&typeof value==='object'?value:{};
  var out=emptyWorkspaceFilters(),status=value.status&&typeof value.status==='object'?value.status:{values:value.statuses},scope=value.scope&&typeof value.scope==='object'?value.scope:null;
  out.status={neg:status.neg===true,values:workspaceStrings(status.values,WORKSPACE_STATUSES)};
  out.steps=workspaceStrings(Array.isArray(value.states)?value.states:workspaceStatesFromLink(value.steps),REPRO_STATES.map(function(s){return s.key;}));
  if(scope)out.scope={in:workspaceScopeRoots(workspaceStrings(scope.in)),out:workspaceScopeRoots(workspaceStrings(scope.out))};
  else if(Array.isArray(value.tasks))out.scope=workspaceScopeFromSelection(workspaceStrings(value.tasks));
  if(!out.status.values.length)out.status.neg=false;
  out.lineage=normalizeLineageFilter(value.lineage);
  return out;
}
function workspaceAnchorKey(a) { return a.file?'file:'+a.file:a.step?'step:'+a.step:'task:'+a.task; }
/* Dependency anchors, each {task}, {step}, or {file} with its direction. A file
   anchor covers the step that writes it (up) and the steps that read it (down). A v0.5 link's
   {anchors, direction} object gives every anchor the shared direction. */
function normalizeLineageFilter(value) {
  var legacy=!!value&&!Array.isArray(value)&&Array.isArray(value.anchors),shared=legacy&&['up','down'].includes(value.direction)?value.direction:'both';
  var seen=new Set();
  return (Array.isArray(value)?value:legacy?value.anchors:[]).map(function(a){
    if(!a)return null;
    var direction=legacy?shared:['up','down'].includes(a.direction)?a.direction:'both';
    return typeof a.file==='string'&&a.file?{file:a.file,direction:direction}:typeof a.step==='string'&&a.step?{step:a.step,direction:direction}:typeof a.task==='string'&&a.task?{task:a.task,direction:direction}:null;
  }).filter(function(a){if(!a||seen.has(workspaceAnchorKey(a)))return false;seen.add(workspaceAnchorKey(a));return true;});
}
function workspaceFilterCount(f) {
  f=f||_workspaceFilters;
  return (f.status.values.length?1:0)+(f.steps.length?1:0)+(f.scope.in.length?1:0)+(f.scope.out.length?1:0)+f.lineage.length;
}
/* Only active facets enter the hash: {status:{neg,values}, states, scope:{in,out}, lineage:[{task|step|file, direction}]}. */
function workspaceFiltersForHash(f) {
  if(!workspaceFilterCount(f))return undefined;
  var out={};
  if(f.status.values.length)out.status={neg:f.status.neg,values:f.status.values};
  if(f.steps.length)out.states=f.steps;
  if(f.scope.in.length||f.scope.out.length)out.scope={in:f.scope.in,out:f.scope.out};
  if(f.lineage.length)out.lineage=f.lineage;
  return out;
}
/* The dependency filter's set on the full graph: the union of every anchor's
   walk in its own direction. Null when no anchor is set or the graph has not
   loaded; anchors the graph no longer has are dropped. */
function workspaceLineage() {
  var anchors=_workspaceFilters.lineage;
  if(!anchors.length||!_reproData)return null;
  var key=JSON.stringify(anchors),memo=_workspaceLineageMemo;
  if(!memo||memo.data!==_reproData||memo.key!==key){
    var graph=_reproData.graph,steps=new Set((graph.steps||[]).map(function(s){return s.name;})),tasks=new Set(workspaceTasks().map(function(t){return t.path;}));
    var files=reproFiles();
    var kept=anchors.filter(function(a){return a.file?!!files[a.file]:a.step?steps.has(a.step):tasks.has(a.task);});
    if(kept.length!==anchors.length)_workspaceFilters.lineage=kept;
    if(!kept.length)return null;
    /* A file anchor walks up from its writers and down from its readers. */
    var set={steps:new Set(),tasks:new Set()},groups={up:[],down:[],both:[]};
    kept.forEach(function(a){
      if(!a.file){groups[a.direction].push(a);return;}
      var f=files[a.file];
      if(a.direction!=='down')f.producers.forEach(function(n){groups.up.push({step:n});});
      if(a.direction!=='up')f.readers.forEach(function(n){groups.down.push({step:n});});
    });
    ['up','down','both'].forEach(function(direction){
      var group=groups[direction];
      if(!group.length)return;
      var found=reproLineage(graph,group,direction);
      found.steps.forEach(function(n){set.steps.add(n);});found.tasks.forEach(function(p){set.tasks.add(p);});
    });
    memo=_workspaceLineageMemo={data:_reproData,key:JSON.stringify(kept),set:set};
  }
  return memo.set;
}
/* Filters, tree badges and readers share one index per graph/status pair. */
function workspaceStepIndex() {
  if (!_reproData) return null;
  if (!_workspaceStepMemo || _workspaceStepMemo.data !== _reproData) {
    var statuses = reproStatusIndex(_reproData);
    var state = Object.create(null), byTask = Object.create(null), byName = Object.create(null), under = new Map();
    (_reproData.graph.steps || []).forEach(function(step) {
      byName[step.name] = step;
      state[step.name] = reproDisplayState(statuses[step.name], step.kind === 'check');
      (byTask[step.task] || (byTask[step.task] = [])).push(step.name);
      for (var path = step.task; ; path = parentPath(path)) {
        if (under.has(path)) under.get(path).push(step.name); else under.set(path, [step.name]);
        if (!path) break;
      }
    });
    _workspaceStepMemo = {data: _reproData, state: state, byTask: byTask, byName: byName, under: under};
  }
  return _workspaceStepMemo;
}
function workspaceStepLabel(name) { return workspaceStepIndex()?.byName[name]?.title || name; }
function lineageAnchorLabel(anchor) { return anchor.file?reproLeaf(anchor.file):anchor.step?workspaceStepLabel(anchor.step):workspaceTaskTitle(anchor.task); }
/* The filter chip's label: "What Build the panel needs". */
function lineageAnchorText(anchor) { return LINEAGE_DIRECTIONS[anchor.direction].replace('this', lineageAnchorLabel(anchor)); }
function workspaceTaskTitle(path) {
  // A live sidebar edit can arrive before the graph or search index refreshes.
  if (pathTitles[path] && navRowStatus(path)) return pathTitles[path];
  return workspaceTaskIndex().byPath[path]?.title || reproTaskTitle(path);
}
/* Adds an anchor, or sets the direction of one already present. */
function addLineageAnchor(anchor, direction) {
  var next=normalizeLineageFilter([Object.assign({},anchor,{direction:direction||(anchor.file?'both':'down')})])[0];
  if(!next)return;
  if(next.file)beginFileInspection(next.file,true);
  var current=_workspaceFilters.lineage.find(function(a){return workspaceAnchorKey(a)===workspaceAnchorKey(next);});
  if(current)_workspaceFilters.lineage.splice(_workspaceFilters.lineage.indexOf(current),1);
  _workspaceFilters.lineage.push(next);
  applyWorkspaceFilters(true);
}
/* Adds a subtree root to the `in` or `out` list; the other list is kept. */
function workspaceScopeAdd(path, list) {
  var scope=_workspaceFilters.scope;
  scope[list]=workspaceScopeRoots(workspaceStrings(scope[list].concat([path])));
}
function workspaceTaskIndex() {
  var memo = workspaceTaskIndex.memo;
  if (!memo || memo.search !== SEARCH_INDEX || memo.data !== _reproData) {
    var searchByPath = Object.create(null);
    (SEARCH_INDEX || []).forEach(function(t) { searchByPath[t.path] = t; });
    var tasks = Object.assign(Object.create(null), searchByPath);
    var deps = _reproData && _reproData.graph.dependencies;
    (deps && deps.tasks || []).forEach(function(t) {
      tasks[t.path] = Object.assign({}, tasks[t.path], t);
    });
    memo = workspaceTaskIndex.memo = {
      search: SEARCH_INDEX, data: _reproData, byPath: tasks, searchByPath: searchByPath,
      ordered: Object.values(tasks).sort(function(a,b) { return a.path.localeCompare(b.path); })
    };
  }
  return memo;
}
function workspaceTasks() { return workspaceTaskIndex().ordered; }
/* A step passes the step-state and dependency filters; `skip` leaves one facet
   out, for faceted counts. Step states wait for the graph. */
function workspaceStepMatches(name, skip, lineage) {
  var states=_workspaceFilters.steps,index=states.length&&skip!=='steps'?workspaceStepIndex():null;
  if(index&&!states.includes(index.state[name]))return false;
  return !lineage||lineage.steps.has(name);
}
/* A task passes every facet but `skip`: under some `In` root (or none is set)
   and no `Not in` root; in the dependency set, where the root counts only if it
   owns a member step; and, with a step-state filter, owning a step in a
   selected state that also passes the dependency filter. */
function workspaceTaskMatches(path, task, skip) {
  var f=_workspaceFilters,within=function(r){return reproWithin(path,r);};
  if(skip!=='scope-in'&&f.scope.in.length&&!f.scope.in.some(within))return false;
  if(skip!=='scope-out'&&f.scope.out.some(within))return false;
  var lineage=skip==='lineage'?null:workspaceLineage();
  if(lineage&&!lineage.tasks.has(path))return false;
  var index=f.steps.length&&skip!=='steps'?workspaceStepIndex():null;
  if(index&&!(index.byTask[path]||[]).some(function(n){return workspaceStepMatches(n,null,lineage);}))return false;
  if(skip==='status'||!f.status.values.length)return true;
  task=task||workspaceTaskIndex().byPath[path];
  return !!task&&f.status.values.includes(task.status)!==f.status.neg;
}
function workspaceVisibility() {
  var tasks=workspaceTasks(),matches=new Set(),visible=new Set();
  tasks.forEach(function(t){if(workspaceTaskMatches(t.path,t)){matches.add(t.path);visible.add(t.path);var p=t.path;while(p){p=parentPath(p);visible.add(p);}}});
  return {matches:matches,visible:visible};
}
/* Per value of `facet`, what toggling it would match under every other active
   facet: tasks per status, tasks under each subtree (`scope-in` or
   `scope-out`), steps per state (null before the graph loads). */
function workspaceFacetCounts(facet) {
  var counts={},index=workspaceStepIndex(),lineage=workspaceLineage();
  function add(key){counts[key]=(counts[key]||0)+1;}
  if(facet==='steps'&&!index)return null;
  workspaceTasks().forEach(function(t){
    if(!workspaceTaskMatches(t.path,t,facet))return;
    if(facet==='status')add(t.status);
    else if(facet!=='steps')for(var p=t.path;p!==null;p=parentPath(p))add(p);
    else (index.byTask[t.path]||[]).forEach(function(n){if(workspaceStepMatches(n,'steps',lineage))add(index.state[n]);});
  });
  return counts;
}
/* `41 of 235 tasks · 88 of 310 steps`; steps once the graph has loaded. */
function workspaceResultCount(visibility) {
  var html=(_workspaceFilters.lineage.some(function(a){return a.file;})?'Full lineage · ':'')+'<b>'+visibility.matches.size+'</b> of '+workspaceTasks().length+' tasks';
  if(!_reproData)return html;
  var steps=_reproData.graph.steps||[],lineage=workspaceLineage();
  return html+' · <b>'+steps.filter(function(s){return visibility.matches.has(s.task)&&workspaceStepMatches(s.name,null,lineage);}).length+'</b> of '+steps.length+' steps';
}
function workspaceGraph(graph) {
  var archived=graph.dependencies&&graph.dependencies.archived_tasks||[];
  if(archived.length){var catalog=workspaceTasks(),known=new Set(graph.dependencies.tasks.map(function(t){return t.path;})),extra=catalog.filter(function(t){return archived.includes(t.path)&&!known.has(t.path);});graph=Object.assign({},graph,{dependencies:Object.assign({},graph.dependencies,{tasks:graph.dependencies.tasks.concat(extra)})});}
  if(!workspaceFilterCount())return graph;
  var lineage=workspaceLineage(),visibility=workspaceVisibility(),steps=(graph.steps||[]).filter(function(s){return visibility.matches.has(s.task)&&workspaceStepMatches(s.name,null,lineage);}),names=new Set(steps.map(function(s){return s.name;}));
  var dependencies=Object.assign({},graph.dependencies);
  dependencies.tasks=(dependencies.tasks||[]).filter(function(t){return visibility.visible.has(t.path);});
  dependencies.logical=(dependencies.logical||[]).filter(function(e){return visibility.visible.has(e.from)&&visibility.visible.has(e.to);});
  return Object.assign({},graph,{dependencies:dependencies,tasks:(graph.tasks||[]).filter(function(t){return visibility.visible.has(t.path);}),steps:steps,step_edges:(graph.step_edges||[]).filter(function(e){return names.has(e.from)&&names.has(e.to);})});
}
function workspaceWriteHistory() {
  if(restoring)return;
  reproPushHash();
}
function applyWorkspaceFilters(changed) {
  var returned=false, origin=_fileOverview;
  if(changed && origin && origin.filtered && !_workspaceFilters.lineage.some(function(a){return a.file===origin.focus;})){
    restoreFileOverview();
    returned=true;
  }
  var visibility=workspaceVisibility();
  document.querySelectorAll('#nav-tree .task-node').forEach(function(node){
    node.style.display=visibility.visible.has(node.dataset.path)?'':'none';
    node.classList.toggle('filter-context',visibility.visible.has(node.dataset.path)&&!visibility.matches.has(node.dataset.path));
  });
  var nav=document.getElementById('nav-tree'),empty=document.getElementById('navigation-empty');
  if(nav){if(!empty){empty=document.createElement('p');empty.id='navigation-empty';empty.className='repro-hint';nav.prepend(empty);}empty.hidden=visibility.visible.size>0;empty.textContent='No tasks match these filters.';}
  renderWorkspaceFilterBar(visibility);refreshRovingTabindex();
  if(changed){
    var opened;
    if(workspaceFilterCount()&&!fileFocusAnchor()&&!returned){var ancestors=Array.from(visibility.visible).filter(function(p){return !visibility.matches.has(p);});opened=restoreExpandedNavPaths(ancestors);ancestors.forEach(function(p){if(!_reproNav.expanded.includes(p))_reproNav.expanded.push(p);});}
    Promise.resolve(opened).then(revealActiveRow);
    workspaceWriteHistory();
    if(currentView==='reproduction'&&_reproData)drawReproView(document.getElementById('view-reproduction'),_reproData);
    if(returned&&currentView==='reproduction'){_reproViewport=Object.assign({},origin.viewport);reproTransform();}
    renderReproDetail(_reproSelected);
    workspacePopRender();
  }
}
function workspaceSummarize(list, max) { return list.length<=max?list.join(', '):list.slice(0,max).join(', ')+' +'+(list.length-max); }
function workspaceGlyphHTML(state, check) { return '<span class="wf-glyph">' + reproStepMark(state, check) + '</span>'; }
function workspaceStepGlyphHTML(name) { var index = workspaceStepIndex(); return workspaceGlyphHTML(index && index.state[name] || 'unknown', index && index.byName[name] && index.byName[name].kind === 'check'); }
function workspaceStateHTML(state) { return workspaceGlyphHTML(state)+reproStateWord(state); }
function workspaceChipHTML(key, inner, label) {
  return '<span class="wf-chip"><button type="button" class="wf-chip-edit" data-wf-edit="'+key+'" data-wf-key="edit:'+key+'" aria-haspopup="dialog" aria-label="Edit '+escapeAttr(label)+'">'+inner+'</button>'
    +'<button type="button" class="wf-chip-x" data-wf-remove="'+key+'" data-wf-key="remove:'+key+'" aria-label="Remove '+escapeAttr(label)+'">×</button></span>';
}
/* Active filters, the result count, and Clear; shown
   only while a filter is active. */
function renderWorkspaceFilterBar(visibility) {
  var host=document.getElementById('workspace-filter-bar');if(!host)return;
  var f=_workspaceFilters,count=workspaceFilterCount(),focus=host.contains(document.activeElement)?document.activeElement.dataset.wfKey:null,chips='';
  if(f.status.values.length){var op=f.status.neg?'is not':f.status.values.length>1?'is any of':'is',values=workspaceSummarize(f.status.values,3);
    chips+=workspaceChipHTML('status','<span class="wf-k">Status</span><span class="wf-op">'+op+'</span><span class="wf-v">'+escapeHtml(values)+'</span>','Status '+op+' '+values);}
  if(f.steps.length){var states=REPRO_OPEN_STATES.concat(REPRO_SETTLED).filter(function(s){return f.steps.includes(s);});
    chips+=workspaceChipHTML('steps','<span class="wf-k">Steps</span><span class="wf-op">are</span><span class="wf-v">'+states.map(workspaceStateHTML).join(' ')+'</span>','Steps are '+states.map(reproStateWord).join(', '));}
  [['in','In'],['out','Not in']].forEach(function(list){
    if(!f.scope[list[0]].length)return;
    var titles=workspaceSummarize(f.scope[list[0]].map(workspaceTaskTitle),2);
    chips+=workspaceChipHTML('scope-'+list[0],'<span class="wf-k">'+list[1]+'</span><span class="wf-v">'+escapeHtml(titles)+'</span>',list[1]+' '+titles);
  });
  f.lineage.forEach(function(a,i){
    var label=lineageAnchorText(a),glyph=a.file?reproFileTypeTag(reproFileType(a.file)):a.step?workspaceStepGlyphHTML(a.step):reproTaskMark()+' ';
    var directions=[['up','Needs'],['both','Both'],['down','Affects']].map(function(option){
      return '<button type="button" data-wf-dir="'+option[0]+'" data-wf-key="dir:'+i+':'+option[0]+'" aria-pressed="'+(a.direction===option[0])+'">'+option[1]+'</button>';
    }).join('');
    chips+='<span class="wf-chip is-lineage" role="group" aria-label="'+escapeAttr(label)+'" data-lineage-index="'+i+'"><span class="wf-chip-label wf-v'+(a.step||a.file?' is-step':'')+'" title="'+escapeAttr(a.file||a.step||workspaceTaskTitle(a.task))+'">'+glyph+escapeHtml(lineageAnchorLabel(a))+'</span>'
      +'<span class="wf-chip-directions">'+directions+'</span><button type="button" class="wf-chip-x" data-wf-remove="lineage:'+i+'" data-wf-key="remove:lineage:'+i+'" aria-label="Remove '+escapeAttr(label)+'">×</button></span>';
  });
  host.hidden=!count;
  host.innerHTML=chips+'<span class="wf-count" role="status">'+(count?workspaceResultCount(visibility||workspaceVisibility()):'')
    +((f.lineage.length||f.steps.length)&&!_reproData?' · graph unavailable':'')+'</span>'
    +'<button type="button" class="wf-clear" data-wf-clear data-wf-key="clear">Clear</button>';
  if(focus){var again=host.querySelector('[data-wf-key="'+focus+'"]')||document.getElementById('filter-trigger');if(again)again.focus({preventScroll:true});}
  var trigger=document.getElementById('filter-trigger');if(trigger){trigger.textContent=count?'Filter · '+count:'Filter';trigger.classList.toggle('active',!!count);}
  var notice=document.getElementById('selection-filter-notice');if(notice){notice.hidden=workspaceTaskMatches(activePath);notice.textContent='Hidden by filters. Clear the filter bar to show this task in navigation.';}
  if(typeof reproSizeWorkspace==='function')reproSizeWorkspace();
}
function openWorkspaceFilter(anchor) { workspacePopOpen('add',anchor||document.getElementById('filter-trigger')); }
function clearWorkspaceFilters() { _workspaceFilters=emptyWorkspaceFilters();workspacePopClose(false);applyWorkspaceFilters(true); }

/* ── Floating panels ──
   Every panel is placed by placeFloat. A panel that takes focus (the filter
   popover, the row menu, the Build menu) is also tracked: a press outside it
   closes it, and Escape closes it and returns focus to the control that opened
   it. The hover cards are untracked: the pointer leaving closes them, and
   reproCloseExplain dismisses an explain card the reader has pinned. */
/* Place *panel* at at.left and at.below, inside *box* less an 8px margin. A panel
   that would overflow the bottom moves above at.above, when given and it fits. */
function placeFloat(panel, at, box) {
  var y=box.top||0,bottom=y+box.height-8,h=panel.offsetHeight,top=at.below;
  if(at.above!==undefined&&top+h>bottom&&at.above-h>=y+8)top=at.above-h;
  panel.style.left=Math.max(8,Math.min(at.left,box.width-panel.offsetWidth-8))+'px';
  panel.style.top=Math.max(y+8,Math.min(top,bottom-h))+'px';
}
function windowBox() { return {width:window.innerWidth,height:window.innerHeight}; }
var _floats=[];
function openFloats() { return (_floats=_floats.filter(function(f){return f.el.isConnected;})); }
/* *keeps* names the pressed elements whose own click handler decides instead;
   *close* takes whether to return focus. */
function trackFloat(el, keeps, close) { openFloats().push({el:el,keeps:keeps,close:close}); }
function returnFocus(control) { if(control&&control.isConnected)control.focus({preventScroll:true}); }
document.addEventListener('pointerdown',function(e){
  openFloats().forEach(function(f){if(!f.el.contains(e.target)&&!f.keeps(e.target))f.close(false);});
},true);
document.addEventListener('keydown',function(e){
  var open=e.key==='Escape'&&openFloats().pop();
  if(open){e.preventDefault();open.close(true);}
});

/* ── Filter popover: + Filter, the facet editors, and the dependency picker ──
   One element re-anchored under the control that opened it. A refresh rewrites
   the head and body but keeps the search box, so typing survives filtering. */
var _wfPop=null;
var _wfDepDirection='down';
var _wfScopeList='in';
function workspacePopOpen(kind, anchor) {
  if(_wfPop&&_wfPop.kind===kind&&_wfPop.anchor===anchor){workspacePopClose(true);return;}
  workspacePopClose(false);
  var el=document.createElement('div');el.className='wf-pop';el.id='wf-pop';el.setAttribute('role','dialog');
  document.body.appendChild(el);
  _wfPop={kind:kind,anchor:anchor,el:el,items:[],hl:0};
  trackFloat(el,function(target){return _wfPop.anchor&&_wfPop.anchor.contains(target);},workspacePopClose);
  el.addEventListener('click',onWorkspacePopClick);el.addEventListener('change',onWorkspacePopChange);
  el.addEventListener('input',function(e){if(e.target.classList.contains('wf-pop-search')){_wfPop.hl=0;workspacePopRender();}});el.addEventListener('keydown',onWorkspacePopKeydown);
  workspacePopShow(kind);
  loadReproData(false).then(function(){if(_wfPop&&_wfPop.el===el)workspacePopRender();}).catch(function(){});
}
/* Switch the open popover to another kind in place. */
function workspacePopShow(kind) {
  var pop=_wfPop;if(!pop)return;
  pop.kind=kind;pop.hl=0;
  if(kind==='files'||kind==='deps')_wfDepDirection=kind==='files'?'both':'down';
  var search={add:'Filter by status, step state, task, step, or file…',scope:'Find a task…',deps:'Find a task or step…',files:'Find a file…'}[kind];
  pop.el.innerHTML='<div class="wf-pop-head"></div>'+(search?'<input type="search" class="wf-pop-search" autocomplete="off" spellcheck="false" placeholder="'+search+'" aria-label="'+search.replace('…','')+'"'+(kind==='add'?' role="combobox" aria-expanded="true" aria-controls="wf-pop-body"':'')+'>':'')
    +'<div class="wf-pop-body" id="wf-pop-body"'+(kind==='add'?' role="listbox" aria-label="Filters"':'')+'></div><div class="wf-pop-foot"></div>';
  workspacePopRender();
  var first=pop.el.querySelector('.wf-pop-search')||pop.el.querySelector('input,button');if(first)first.focus({preventScroll:true});
}
function workspacePopClose(refocus) {
  var pop=_wfPop;if(!pop)return;
  _wfPop=null;pop.el.remove();
  if(refocus)returnFocus(pop.anchor&&pop.anchor.isConnected&&pop.anchor.offsetParent?pop.anchor:workspacePopAnchor(''));
}
/* Return to the chip being edited, or the header Filter button. */
function workspacePopAnchor(kind) {
  var bar=document.getElementById('workspace-filter-bar');
  if(kind==='scope')kind='scope-'+_wfScopeList;
  return (bar&&!bar.hidden&&(bar.querySelector('[data-wf-edit="'+kind+'"]')))||document.getElementById('filter-trigger');
}
function workspacePopPosition() {
  var pop=_wfPop;if(!pop)return;
  if(!pop.anchor||!pop.anchor.isConnected||!pop.anchor.offsetParent)pop.anchor=workspacePopAnchor(pop.kind);
  var r=pop.anchor.getBoundingClientRect(),el=pop.el,view=window.visualViewport;
  var y=view?view.offsetTop:0, bottom=y+(view?view.height:window.innerHeight)-8;
  var top=Math.max(y+8,Math.min(r.bottom+6,bottom-220));
  el.style.maxHeight=Math.min(520,bottom-top)+'px';
  placeFloat(el,{left:r.left,below:top},{top:y,width:window.innerWidth,height:bottom+8-y});
}
function workspacePopRender() {
  var pop=_wfPop;if(!pop)return;
  var el=pop.el,active=document.activeElement,key=el.contains(active)&&active.dataset.wfKey,input=el.querySelector('.wf-pop-search'),q=input?input.value.trim().toLowerCase():'';
  var view=pop.kind==='add'?workspaceAddView(q):pop.kind==='status'?workspaceStatusView():pop.kind==='steps'?workspaceStepsView():pop.kind==='scope'?workspaceScopeView(q):pop.kind==='deps'?workspaceDepsView(q):workspaceFilesView(q);
  if(!view){workspacePopClose(true);return;}
  el.setAttribute('aria-label',view.label);
  var head=el.querySelector('.wf-pop-head'),body=el.querySelector('.wf-pop-body'),foot=el.querySelector('.wf-pop-foot');
  head.innerHTML=view.head||'';head.hidden=!view.head;body.innerHTML=view.body;foot.innerHTML=view.foot||'';foot.hidden=!view.foot;
  if(pop.kind==='add')workspacePopHighlight();
  if(key){var again=el.querySelector('[data-wf-key="'+key+'"]');if(again)again.focus({preventScroll:true});}
  workspacePopPosition();
}
function workspaceSegHTML(attr, options, current) {
  return '<span class="wf-seg" role="group">'+options.map(function(o){return '<button type="button" '+attr+'="'+o[0]+'" data-wf-key="'+attr+':'+o[0]+'" aria-pressed="'+(String(current)===o[0])+'">'+o[1]+'</button>';}).join('')+'</span>';
}
function workspaceActsHTML(kind, id, withIn) {
  return '<span class="wf-acts">'+(withIn?'<button type="button" class="wf-act is-text" data-wf-in="'+escapeAttr(id)+'" data-wf-key="in:'+escapeAttr(id)+'" title="Show only this subtree" aria-label="Show only this subtree">in</button>':'')
    +(kind==='task'&&!id?'':['up','down','both'].map(function(d){return '<button type="button" class="wf-act" data-wf-anchor="'+kind+'|'+escapeAttr(id)+'|'+d+'" data-wf-key="'+kind+'|'+escapeAttr(id)+'|'+d+'" title="'+LINEAGE_DIRECTIONS[d]+'" aria-label="'+LINEAGE_DIRECTIONS[d]+'">'+LINEAGE_ARROWS[d]+'</button>';}).join(''))+'</span>';
}
/* A checkbox row with an `only` link and its faceted count; zero counts dim. */
function workspaceValueRowHTML(facet, value, checked, inner, count) {
  return '<div class="wf-row'+(count===0?' is-zero':'')+'"><label class="wf-grow"><input type="checkbox" data-wf-value="'+facet+'|'+value+'" data-wf-key="value:'+value+'"'+(checked?' checked':'')+'>'+inner+'</label>'
    +'<button type="button" class="wf-link wf-only" data-wf-only="'+facet+'|'+value+'" data-wf-key="only:'+value+'">only</button><span class="wf-cnt">'+(count===null?'…':count)+'</span></div>';
}
function workspaceGroupHTML(facet, title, values, selected, toggle) {
  var all=values.every(function(v){return selected.includes(v);});
  return '<div class="wf-sec"><span>'+title+'</span>'+(toggle?'<button type="button" class="wf-link" data-wf-group="'+facet+'|'+values.join(',')+'" data-wf-key="group:'+values.join(',')+'">'+(all?'none':'all')+'</button>':'')+'</div>';
}
function workspaceStatusView() {
  var s=_workspaceFilters.status,counts=workspaceFacetCounts('status');
  return {label:'Task status',head:'<strong>Task status</strong>'+workspaceSegHTML('data-wf-neg',[['false','is'],['true','is not']],s.neg),
    body:WORKSPACE_STATUS_GROUPS.map(function(g){return workspaceGroupHTML('status',g[0],g[1],s.values,true)+g[1].map(function(v){return workspaceValueRowHTML('status',v,s.values.includes(v),'<span class="badge badge-'+v+'">'+v+'</span>',counts[v]||0);}).join('');}).join(''),
    foot:'Counts apply your other filters.'};
}
function workspaceStepsView() {
  var selected=_workspaceFilters.steps,counts=workspaceFacetCounts('steps');
  if(!counts)return {label:'Step state',head:'<strong>Step state</strong>',body:'<p class="wf-empty">'+(_reproData?'':'Loading step states…')+'</p>'};
  return {label:'Step state',head:'<strong>Step state</strong>',
    body:WORKSPACE_STEP_GROUPS.map(function(g){return workspaceGroupHTML('steps',g[0],g[1],selected,g[0]==='Needs a rebuild')+g[1].map(function(v){return workspaceValueRowHTML('steps',v,selected.includes(v),workspaceStateHTML(v),counts[v]||0);}).join('');}).join(''),
    foot:'A step or check matches the word on its card.'};
}
/* Tasks in tree order with their depth. */
function workspaceTaskOrder() {
  var tasks=workspaceTasks(),byPath={},children={},out=[];
  tasks.forEach(function(t){byPath[t.path]=t;children[t.path]=[];});
  tasks.forEach(function(t){var p=parentPath(t.path);if(p!==null&&children[p])children[p].push(t);});
  function walk(t,depth){out.push({task:t,depth:depth});children[t.path].forEach(function(c){walk(c,depth+1);});}
  tasks.filter(function(t){return parentPath(t.path)===null||!byPath[parentPath(t.path)];}).forEach(function(t){walk(t,0);});
  return out;
}
function workspaceTaskText(t) { return ((t.title||'')+' '+(t.path||'project root')).toLowerCase(); }
/* The under / not under switch picks which list the checkboxes edit. */
function workspaceScopeView(q) {
  var list=_wfScopeList,paths=_workspaceFilters.scope[list],counts=workspaceFacetCounts('scope-'+list),rows=workspaceTaskOrder().filter(function(r){return !q||workspaceTaskText(r.task).includes(q);});
  return {label:'Task subtree',head:'<strong>Task subtree</strong>'+workspaceSegHTML('data-wf-scope-list',[['in','under'],['out','not under']],list),
    body:rows.map(function(r){var p=r.task.path,covered=paths.some(function(root){return root!==p&&reproWithin(p,root);});
      return '<div class="wf-row'+(counts[p]?'':' is-zero')+'" style="--wf-depth:'+(q?0:r.depth)+'"><label class="wf-grow"><input type="checkbox" data-wf-scope="'+escapeAttr(p)+'" data-wf-key="scope:'+escapeAttr(p)+'"'+(covered||paths.includes(p)?' checked':'')+(covered?' disabled':'')+'><span class="wf-label">'+reproTaskMark()+' '+escapeHtml(r.task.title||p||'Project root')+'<small>'+escapeHtml(p||'Project root')+'</small></span></label>'
        +workspaceActsHTML('task',p,false)+'<span class="wf-cnt">'+(counts[p]||0)+'</span></div>';}).join('')||'<p class="wf-empty">No tasks match.</p>',
    foot:'Check a task to '+(list==='out'?'exclude':'include')+' its whole subtree.'};
}
function workspaceDepsView(q) {
  var anchors=new Set(_workspaceFilters.lineage.map(workspaceAnchorKey)),index=workspaceStepIndex(),out='';
  workspaceTaskOrder().forEach(function(r){
    var t=r.task,hit=!q||workspaceTaskText(t).includes(q),steps=(index&&index.byTask[t.path]||[]).filter(function(n){return hit||scoreSearchRecord(stepSearchRecord(index.byName[n]),q)>0;}),depth=q?0:r.depth;
    if(!hit&&!steps.length)return;
    if(t.path)out+='<button type="button" class="wf-row wf-pick" style="--wf-depth:'+depth+'" data-wf-pick="task|'+escapeAttr(t.path)+'" data-wf-key="pick:task|'+escapeAttr(t.path)+'"><span class="wf-label">'+(anchors.has('task:'+t.path)?'✓ ':'')+reproTaskMark()+' '+escapeHtml(workspaceTaskTitle(t.path))+'<small>'+escapeHtml(t.path)+'</small></span></button>';
    steps.forEach(function(n){out+='<button type="button" class="wf-row wf-pick is-step" style="--wf-depth:'+(depth+(t.path?1:0))+'" data-wf-pick="step|'+escapeAttr(n)+'" data-wf-key="pick:step|'+escapeAttr(n)+'">'+workspaceStepGlyphHTML(n)+'<span class="wf-label">'+(anchors.has('step:'+n)?'✓ ':'')+escapeHtml(workspaceStepLabel(n))+(index.byName[n].title?'<small>'+escapeHtml(n)+'</small>':'')+'</span></button>';});
  });
  return {label:'Dependencies of a task or step',head:'<strong>Dependencies of…</strong>'+workspaceSegHTML('data-wf-depdir',[['up','⇡ Needs'],['down','⇣ Affects'],['both','⇅ Both']],_wfDepDirection),
    body:out||'<p class="wf-empty">'+(index||q?'Nothing matches.':'Loading steps…')+'</p>',foot:'Pick a task (its whole subtree) or a single step.'};
}
/* Declared files, code last, that match *q* on their path; best match first when typed. */
var WORKSPACE_FILE_ROWS=60;
function workspaceFileMatches(q) {
  var files=Object.values(reproFiles());
  if(q)return files.map(function(f){return {f:f,score:scoreSearchRecord({title:reproLeaf(f.logical),slug:f.logical},q)};}).filter(function(x){return x.score>0;}).sort(function(a,b){return b.score-a.score;}).map(function(x){return x.f;});
  return files.sort(function(a,b){return REPRO_TYPE_RANK[a.type]-REPRO_TYPE_RANK[b.type]||reproLeaf(a.logical).localeCompare(reproLeaf(b.logical));});
}
function workspaceFileRowHTML(f, anchors) {
  var leaf=reproLeaf(f.logical),dir=f.logical.slice(0,f.logical.length-leaf.length);
  return reproFileTypeTag(f.type, '', '', reproFileState(f.logical).cloud)+'<span class="wf-grow wf-label">'+(anchors&&anchors.has('file:'+f.logical)?'✓ ':'')+escapeHtml(leaf)+'<small>'+escapeHtml(dir||'project root')+'</small></span><span class="wf-cnt" title="Steps that read it">'+f.readers.length+'</span>';
}
function workspaceFilesView(q) {
  var head='<strong>Dependencies of…</strong>'+workspaceSegHTML('data-wf-depdir',[['up','⇡ Needs'],['down','⇣ Affects'],['both','⇅ Both']],_wfDepDirection);
  if(!_reproData)return {label:'Dependencies of a file',head:head,body:'<p class="wf-empty">Loading files…</p>'};
  var anchors=new Set(_workspaceFilters.lineage.map(workspaceAnchorKey)),files=workspaceFileMatches(q),shown=files.slice(0,WORKSPACE_FILE_ROWS);
  return {label:'Dependencies of a file',head:head,
    body:shown.map(function(f){return '<button type="button" class="wf-row wf-pick" data-wf-pick="file|'+escapeAttr(f.logical)+'" data-wf-key="pick:file|'+escapeAttr(f.logical)+'">'+workspaceFileRowHTML(f,anchors)+'</button>';}).join('')
      +(files.length>shown.length?'<p class="wf-empty">'+(files.length-shown.length)+' more. Type to narrow.</p>':'')||'<p class="wf-empty">'+(q?'Nothing matches.':'No step declares a file.')+'</p>',
    foot:'Pick a file to keep the steps it comes from or feeds.'};
}
/* + Filter: the facets and quick filters, or what a typed query matches. */
function workspaceAddView(q) {
  var pop=_wfPop,items=pop.items=[],sections=[],current=null;
  function add(section,html,primary,secondary){if(section!==current){sections.push('<div class="wf-sec" role="presentation"><span>'+section+'</span></div>');current=section;}
    sections.push('<div class="wf-row wf-option" role="option" id="wf-opt-'+items.length+'" data-wf-item="'+items.length+'">'+html+'</div>');items.push({primary:primary,secondary:secondary});}
  function done(){workspacePopClose(true);applyWorkspaceFilters(true);}
  if(!q){
    [['status','Task status'],['steps','Step state'],['scope','Task subtree'],['deps','Dependencies of a task or step…'],['files','Dependencies of a file…']].forEach(function(f){add('Filter by','<span class="wf-grow">'+f[1]+'</span><span class="wf-arrow" aria-hidden="true">›</span>',function(){if(f[0]==='scope')_wfScopeList='in';workspacePopShow(f[0]);});});
    WORKSPACE_QUICK_FILTERS.forEach(function(p){add('Quick filters','<span class="wf-grow wf-label">'+p.label+'<small>'+p.desc+'</small></span>',function(){p.apply(_workspaceFilters);done();});});
  } else {
    var statusCounts=workspaceFacetCounts('status'),stepCounts=workspaceFacetCounts('steps'),index=workspaceStepIndex();
    WORKSPACE_STATUSES.filter(function(v){return v.includes(q);}).forEach(function(v){add('Task status','<span class="wf-grow">Status is <span class="badge badge-'+v+'">'+v+'</span></span><span class="wf-cnt">'+(statusCounts[v]||0)+'</span>',function(){var s=_workspaceFilters.status;_workspaceFilters.status=s.neg?{neg:false,values:[v]}:{neg:false,values:workspaceStrings(s.values.concat([v]))};done();});});
    REPRO_STATES.filter(function(s){return reproStateWord(s.key).includes(q);}).forEach(function(s){add('Step state','<span class="wf-grow">Steps are '+workspaceStateHTML(s.key)+'</span><span class="wf-cnt">'+(stepCounts?stepCounts[s.key]||0:'…')+'</span>',function(){_workspaceFilters.steps=workspaceStrings(_workspaceFilters.steps.concat([s.key]));done();});});
    workspaceTasks().map(function(t){return {t:t,score:scoreSearchRecord({title:t.title||'',slug:t.path},q)};}).filter(function(x){return x.score>0;}).sort(function(a,b){return b.score-a.score;}).slice(0,6).forEach(function(x){var p=x.t.path;
      add('Tasks',reproTaskMark()+'<span class="wf-grow wf-label">'+escapeHtml(x.t.title||p||'Project root')+'<small>'+escapeHtml(p||'Project root')+'</small></span>'+workspaceActsHTML('task',p,true),function(){workspaceScopeAdd(p,'in');done();},p?function(){workspacePopClose(true);addLineageAnchor({task:p});}:null);});
    if(index)(_reproData.graph.steps||[]).map(function(s){return {s:s,score:scoreSearchRecord(stepSearchRecord(s),q)};}).filter(function(x){return x.score>0;}).sort(function(a,b){return b.score-a.score;}).slice(0,6).forEach(function(x){var n=x.s.name;
      add('Steps',workspaceStepGlyphHTML(n)+'<span class="wf-grow wf-label is-step">'+escapeHtml(workspaceStepLabel(n))+'<small>'+escapeHtml((x.s.title?n+' · ':'')+workspaceTaskTitle(x.s.task))+'</small></span>'+workspaceActsHTML('step',n,false),function(){workspacePopClose(true);addLineageAnchor({step:n});});});
    if(index)workspaceFileMatches(q).slice(0,6).forEach(function(f){add('Files',workspaceFileRowHTML(f),function(){workspacePopClose(true);addLineageAnchor({file:f.logical});});});
    if(!items.length)sections.push('<p class="wf-empty">Nothing matches “'+escapeHtml(q)+'”.</p>');
  }
  return {label:'Add a filter',body:sections.join(''),
    foot:'<span class="wf-kbd">↑↓</span> move <span class="wf-kbd">↵</span> apply <span class="wf-kbd">⇧↵</span> dependencies <span class="wf-kbd">esc</span> close'};
}
function workspacePopHighlight() {
  var pop=_wfPop,input=pop.el.querySelector('.wf-pop-search');
  pop.hl=Math.max(0,Math.min(pop.hl,pop.items.length-1));
  pop.el.querySelectorAll('[data-wf-item]').forEach(function(row){var on=Number(row.dataset.wfItem)===pop.hl;row.classList.toggle('is-hl',on);row.setAttribute('aria-selected',String(on));if(on)row.scrollIntoView({block:'nearest'});});
  if(input){if(pop.items.length)input.setAttribute('aria-activedescendant','wf-opt-'+pop.hl);else input.removeAttribute('aria-activedescendant');}
}
function onWorkspacePopKeydown(e) {
  var pop=_wfPop;if(!pop)return;
  if(pop.kind!=='add'||!e.target.classList.contains('wf-pop-search'))return;
  if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();pop.hl+=e.key==='ArrowDown'?1:-1;workspacePopHighlight();}
  else if(e.key==='Enter'){var item=pop.items[pop.hl];if(!item)return;e.preventDefault();(e.shiftKey&&item.secondary||item.primary)();}
}
function workspaceToggle(list, value, on) { return workspaceStrings(on?list.concat([value]):list.filter(function(v){return v!==value;})); }
function workspaceValues(facet) { return facet==='status'?_workspaceFilters.status.values:_workspaceFilters.steps; }
function workspaceSetValues(facet, values) { if(facet==='status')_workspaceFilters.status.values=values;else _workspaceFilters.steps=values; }
function onWorkspacePopClick(e) {
  var pop=_wfPop,el;if(!pop)return;
  if((el=e.target.closest('[data-wf-anchor]'))){var a=el.dataset.wfAnchor.split('|'),dir=a.pop(),kind=a.shift(),id=a.join('|');workspacePopClose(true);addLineageAnchor(kind==='step'?{step:id}:{task:id},dir);}
  else if((el=e.target.closest('[data-wf-in]'))){workspaceScopeAdd(el.dataset.wfIn,'in');workspacePopClose(true);applyWorkspaceFilters(true);}
  else if((el=e.target.closest('[data-wf-only]'))){var o=el.dataset.wfOnly.split('|');workspaceSetValues(o[0],[o[1]]);applyWorkspaceFilters(true);}
  else if((el=e.target.closest('[data-wf-group]'))){var g=el.dataset.wfGroup.split('|'),vals=g[1].split(','),list=workspaceValues(g[0]),all=vals.every(function(v){return list.includes(v);});
    workspaceSetValues(g[0],workspaceStrings(all?list.filter(function(v){return !vals.includes(v);}):list.concat(vals)));applyWorkspaceFilters(true);}
  else if((el=e.target.closest('[data-wf-neg]'))){_workspaceFilters.status.neg=el.dataset.wfNeg==='true';applyWorkspaceFilters(true);}
  else if((el=e.target.closest('[data-wf-scope-list]'))){_wfScopeList=el.dataset.wfScopeList;workspacePopRender();}
  else if((el=e.target.closest('[data-wf-depdir]'))){_wfDepDirection=el.dataset.wfDepdir;workspacePopRender();}
  else if((el=e.target.closest('[data-wf-pick]'))){var p=el.dataset.wfPick,pick={};pick[p.slice(0,4)]=p.slice(5);workspacePopClose(true);addLineageAnchor(pick,_wfDepDirection);}
  else if((el=e.target.closest('[data-wf-item]'))){pop.hl=Number(el.dataset.wfItem);pop.items[pop.hl].primary();}
}
function onWorkspacePopChange(e) {
  var input=e.target;
  if(input.dataset.wfValue){var v=input.dataset.wfValue.split('|'),list=workspaceValues(v[0]);workspaceSetValues(v[0],workspaceToggle(list,v[1],input.checked));}
  else if(input.dataset.wfScope!==undefined){var path=input.dataset.wfScope,scope=_workspaceFilters.scope;if(input.checked)workspaceScopeAdd(path,_wfScopeList);else scope[_wfScopeList]=scope[_wfScopeList].filter(function(p){return p!==path;});}
  else return;
  applyWorkspaceFilters(true);
}
function onWorkspaceFilterBarClick(e) {
  var el;
  if((el=e.target.closest('[data-wf-remove]'))){var key=el.dataset.wfRemove;workspacePopClose(false);
    if(key==='status')_workspaceFilters.status={neg:false,values:[]};else if(key==='steps')_workspaceFilters.steps=[];else if(key==='scope-in'||key==='scope-out')_workspaceFilters.scope[key.slice(6)]=[];else _workspaceFilters.lineage.splice(Number(key.split(':')[1]),1);
    applyWorkspaceFilters(true);}
  else if((el=e.target.closest('[data-wf-dir]'))){var a=_workspaceFilters.lineage[Number(el.closest('[data-lineage-index]').dataset.lineageIndex)];if(a&&a.direction!==el.dataset.wfDir){a.direction=el.dataset.wfDir;applyWorkspaceFilters(true);}}
  else if((el=e.target.closest('[data-wf-edit]'))){var kind=el.dataset.wfEdit;if(kind.indexOf('scope-')===0){_wfScopeList=kind.slice(6);kind='scope';}workspacePopOpen(kind,el);}
  else if(e.target.closest('[data-wf-clear]')){clearWorkspaceFilters();document.getElementById('filter-trigger').focus({preventScroll:true});}
}

/* ── Tree-row filter menu ──
   Right-click, the row's ⋯, Shift+F10 or the Menu key, or a 500 ms long-press.
   The input that opened it picks the form: touch gets a bottom sheet. */
var _rowMenu=null;
var _rowPress=null;
var _rowPressDone=false;
var _rowPointer='mouse';
function openRowMenu(path, owner, at) {
  closeRowMenu(false);
  var sheet=!!at.sheet,title=workspaceTaskTitle(path),el=document.createElement('div'),backdrop=null;
  var items=[['in','⊂','Show only this subtree'],['out','⊄','Hide this subtree']];
  if(path)items.push(null,['up','⇡',LINEAGE_DIRECTIONS.up],['down','⇣',LINEAGE_DIRECTIONS.down],['both','⇅',LINEAGE_DIRECTIONS.both]);
  items.push(null,['open','↗','View task']);
  el.className='row-menu'+(sheet?' is-sheet':'');el.id='row-menu';el.setAttribute('role','menu');el.setAttribute('aria-label','Filter options for '+title);
  el.innerHTML=(sheet?'<div class="row-menu-grab" aria-hidden="true"></div>':'')+'<div class="row-menu-title" aria-hidden="true">'+escapeHtml(title)+'</div>'+(sheet?'<div class="row-menu-path" aria-hidden="true">'+escapeHtml(path||'Project root')+'</div>':'')
    +items.map(function(it){return it?'<button type="button" role="menuitem" tabindex="-1" data-row-action="'+it[0]+'"><span class="row-menu-ic" aria-hidden="true">'+it[1]+'</span>'+it[2]+'</button>':'<hr role="separator">';}).join('')
    +(sheet?'<button type="button" role="menuitem" tabindex="-1" class="row-menu-cancel" data-row-action="cancel">Cancel</button>':'');
  if(sheet){backdrop=document.createElement('div');backdrop.className='row-menu-backdrop';backdrop.addEventListener('click',function(){if(!_rowPressDone)closeRowMenu(true);});document.body.appendChild(backdrop);}
  document.body.appendChild(el);
  _rowMenu={el:el,backdrop:backdrop,owner:owner};
  trackFloat(el,function(target){return sheet||target.closest('.task-row-more');},closeRowMenu);
  if(owner.classList.contains('task-row-more'))owner.setAttribute('aria-expanded','true');
  if(sheet){
    requestAnimationFrame(function(){el.classList.add('is-open');if(backdrop)backdrop.classList.add('is-open');});
    var startY=null;
    el.addEventListener('pointerdown',function(e){
      if(!e.target.closest('.row-menu-grab,.row-menu-title,.row-menu-path'))return;
      startY=e.clientY;el.setPointerCapture(e.pointerId);
    });
    el.addEventListener('pointermove',function(e){if(startY!==null&&e.clientY>startY)el.style.transform='translateY('+(e.clientY-startY)+'px)';});
    el.addEventListener('pointerup',function(e){var moved=startY===null?0:e.clientY-startY;startY=null;el.style.transform='';if(moved>70)closeRowMenu(true);});
    el.addEventListener('pointercancel',function(){startY=null;el.style.transform='';});
  } else {
    var x=at.x,y=at.y;
    if(x===undefined){var r=owner.getBoundingClientRect();x=r.right-el.offsetWidth;y=r.bottom+4;}
    placeFloat(el,{left:x,below:y},windowBox());
  }
  var buttons=Array.from(el.querySelectorAll('[role=menuitem]'));buttons[0].focus({preventScroll:true});
  el.addEventListener('keydown',function(e){
    var i=buttons.indexOf(document.activeElement);
    if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();buttons[(i+(e.key==='ArrowDown'?1:buttons.length-1))%buttons.length].focus();}
    else if(e.key==='Home'||e.key==='End'){e.preventDefault();buttons[e.key==='Home'?0:buttons.length-1].focus();}
    else if(e.key==='Tab'){e.preventDefault();closeRowMenu(true);}
  });
  el.addEventListener('click',function(e){
    var b=e.target.closest('[data-row-action]');if(!b||_rowPressDone)return;
    var action=b.dataset.rowAction;closeRowMenu(true);
    if(action==='in'||action==='out'){workspaceScopeAdd(path,action);applyWorkspaceFilters(true);}
    else if(action==='open')reproFollowTask(path);
    else if(action!=='cancel')addLineageAnchor({task:path},action);
  });
}
function closeRowMenu(refocus) {
  var menu=_rowMenu;if(!menu)return;
  _rowMenu=null;
  if(menu.el.classList.contains('is-sheet')&&!window.matchMedia('(prefers-reduced-motion: reduce)').matches){menu.el.classList.remove('is-open');if(menu.backdrop)menu.backdrop.classList.remove('is-open');setTimeout(function(){menu.el.remove();if(menu.backdrop)menu.backdrop.remove();},220);}
  else {menu.el.remove();if(menu.backdrop)menu.backdrop.remove();}
  if(menu.owner.classList.contains('task-row-more'))menu.owner.setAttribute('aria-expanded','false');
  if(refocus)returnFocus(menu.owner);
}
function rowMenuPath(row) { var node=row.closest('.task-node');return node?node.dataset.path:null; }
function cancelRowPress() { if(_rowPress){clearTimeout(_rowPress.timer);_rowPress.row.classList.remove('is-pressing');_rowPress=null;} }
function initRowMenu() {
  var nav=document.getElementById('nav-tree');if(!nav||window.DOC_MODE)return;
  nav.addEventListener('pointerdown',function(e){
    cancelRowPress();
    var row=e.target.closest('.task-row');
    if(!row||_rowPointer==='mouse'||e.target.closest('.task-row-more'))return;
    _rowPress={x:e.clientX,y:e.clientY,row:row,timer:setTimeout(function(){
      _rowPress=null;row.classList.remove('is-pressing');_rowPressDone=true;
      if(navigator.vibrate)try{navigator.vibrate(10);}catch(err){}
      openRowMenu(rowMenuPath(row),row,{sheet:true});
    },500)};
    row.classList.add('is-pressing');
  });
  nav.addEventListener('pointermove',function(e){if(_rowPress&&Math.hypot(e.clientX-_rowPress.x,e.clientY-_rowPress.y)>10)cancelRowPress();});
  ['pointerup','pointercancel','pointerleave'].forEach(function(type){nav.addEventListener(type,cancelRowPress);});
  document.addEventListener('scroll',cancelRowPress,{capture:true,passive:true});
  /* Capture: runs before the row's open-task click. */
  nav.addEventListener('click',function(e){
    if(_rowPressDone){_rowPressDone=false;e.preventDefault();e.stopPropagation();return;}
    var more=e.target.closest('.task-row-more');if(!more)return;
    e.preventDefault();e.stopPropagation();
    if(_rowMenu&&_rowMenu.owner===more){closeRowMenu(true);return;}
    openRowMenu(rowMenuPath(more),more,{sheet:e.detail!==0&&_rowPointer!=='mouse'});
  },true);
  /* Android fires contextmenu on long-press too; the press timer owns touch. */
  nav.addEventListener('contextmenu',function(e){
    var row=e.target.closest('.task-row');if(!row)return;
    e.preventDefault();
    if(_rowPress||_rowPressDone||_rowMenu||_rowPointer!=='mouse')return;
    openRowMenu(rowMenuPath(row),row,{x:e.clientX,y:e.clientY});
  });
  nav.addEventListener('keydown',function(e){
    var row=e.target.closest('.task-row');
    if(!row||!((e.shiftKey&&e.key==='F10')||e.key==='ContextMenu'))return;
    e.preventDefault();var r=row.getBoundingClientRect();openRowMenu(rowMenuPath(row),row,{x:r.left+40,y:r.bottom});
  });
  document.addEventListener('pointerdown',function(e){
    _rowPointer=e.pointerType||'mouse';_rowPressDone=false;
  },true);
}
function stepSearchRecord(s) {
  return {kind:s.kind==='check'?'Check':'Step',step:s.name,path:s.task,title:workspaceStepLabel(s.name),slug:s.name,text:s.description||''};
}
function workspaceSearchRecords() {
  var records=(SEARCH_INDEX||[]).slice();
  if(!_reproData)return records;
  var owner={},files=reproFiles();
  (_reproData.graph.steps||[]).forEach(function(s){owner[s.name]=s.task;var rec=stepSearchRecord(s);rec.text+=' '+reproTaskTitle(s.task);records.push(rec);});
  /* Index external inputs as well as outputs; file selection opens its direct neighborhood. */
  Object.keys(files).forEach(function(k){
    var f=files[k],step=f.producers[0]||f.readers[0];
    records.push({kind:'File',step:step,file:k,path:owner[step],title:k,slug:k,text:(f.producers.length?f.producers.join(' '):reproSourceWord(f))+' '+f.readers.join(' ')+' '+reproTaskTitle(owner[step])});
  });
  return records;
}
/* ════════════════════════════════════════════════════════════════════════
   Full-text search-and-navigate (command palette)
   ──────────────────────────────────────────────────────────────────────
   Searches node titles AND flattened body text over SEARCH_INDEX, ranks
   matches, and on selection navigates exactly as a sidebar click via
   setActive() (same hash-routing, active highlight, scroll). No network at
   query time — the index is embedded; in server mode it is refreshed on a
   structural full-reload (refreshSearchIndex). Keyboard: '/' or Ctrl/Cmd-K
   opens; ↑/↓ move the active result, Enter opens it, Esc dismisses.
   ════════════════════════════════════════════════════════════════════════ */
var _searchResults = [];      /* current result records, in ranked order */
var _searchActiveIdx = -1;    /* index of the aria-selected result */
var SEARCH_MAX_RESULTS = 20;

/* Score one record against a lowercased query. Title hits outrank body hits;
   an earlier match position and a word-start match rank higher. Returns a
   positive score on a match, 0 on no match. */
function scoreSearchRecord(rec, q) {
  var title = (rec.title || '').toLowerCase();
  var slug = (rec.slug || '').toLowerCase();
  var text = (rec.text || '').toLowerCase();
  var score = 0;
  var ti = title.indexOf(q);
  if (ti !== -1) {
    score += 1000 - Math.min(ti, 100);
    if (ti === 0 || /\s/.test(title.charAt(ti - 1))) score += 200;  /* word start */
  }
  if (slug.indexOf(q) !== -1) score += 300;
  var bi = text.indexOf(q);
  if (bi !== -1) score += 100 - Math.min(Math.floor(bi / 10), 90);
  return score;
}

/* A short body snippet centered on the first query hit, with the match wrapped
   in <mark>. HTML-escaped so body text can't inject markup. */
function searchSnippet(rec, q) {
  var text = rec.text || '';
  var lower = text.toLowerCase();
  var i = lower.indexOf(q);
  if (i === -1) return '';
  var start = Math.max(0, i - 30);
  var slice = text.slice(start, i + q.length + 50);
  var pre = start > 0 ? '…' : '';
  var matchStart = i - start;
  var before = escapeHtml(slice.slice(0, matchStart));
  var hit = escapeHtml(slice.slice(matchStart, matchStart + q.length));
  var after = escapeHtml(slice.slice(matchStart + q.length));
  return pre + before + '<mark>' + hit + '</mark>' + after + '…';
}

function runSearch(query) {
  var q = (query || '').trim().toLowerCase();
  if (!q) return [];
  var scored = [], records=workspaceSearchRecords();
  for (var i = 0; i < records.length; i++) {
    var s = scoreSearchRecord(records[i], q);
    if (s > 0) scored.push({ rec: records[i], score: s });
  }
  scored.sort(function(a, b) { return b.score - a.score; });
  return scored.slice(0, SEARCH_MAX_RESULTS).map(function(x) { return x.rec; });
}

/* The same mark the record wears elsewhere, before its title. */
function searchResultMark(rec) {
  if (rec.file) return reproFileTypeTag(reproFileType(rec.file), _reproData && reproFileState(rec.file).state, 'ref-mark');
  if (rec.step) return workspaceStepGlyphHTML(rec.step);
  return reproTaskMark();
}

function renderSearchResults(query) {
  var list = document.getElementById('search-palette-results');
  var input = document.getElementById('search-palette-input');
  if (!list) return;
  _searchResults = runSearch(query);
  _searchActiveIdx = _searchResults.length ? 0 : -1;
  if (!query.trim()) {
    list.innerHTML = '';
    input.setAttribute('aria-expanded', 'false');
    return;
  }
  if (!_searchResults.length) {
    list.innerHTML = '<li class="search-palette-empty">No matches.</li>';
    input.setAttribute('aria-expanded', 'false');
    return;
  }
  var q = query.trim().toLowerCase();
  list.innerHTML = _searchResults.map(function(rec, idx) {
    var snippet = searchSnippet(rec, q);
    var pathLabel = (rec.kind||'Task')+' · '+((rec.kind==='Step'||rec.kind==='Check')&&rec.step!==rec.title?rec.step+' · ':'')+(rec.path||'root')+(workspaceTaskMatches(rec.path||'')?'':' · Hidden by filters');
    return '<li class="search-result" role="option" data-idx="' + idx + '"'
      + (idx === 0 ? ' aria-selected="true"' : '')
      + ' onmousedown="onSearchResultClick(event, ' + idx + ')">'
      + '<span class="search-result-title">' + searchResultMark(rec) + escapeHtml(rec.title || pathLabel) + '</span>'
      + '<span class="search-result-path">' + escapeHtml(pathLabel) + '</span>'
      + (snippet ? '<span class="search-result-snippet">' + snippet + '</span>' : '')
      + '</li>';
  }).join('');
  input.setAttribute('aria-expanded', 'true');
}

function highlightSearchResult(idx) {
  var list = document.getElementById('search-palette-results');
  if (!list) return;
  var items = list.querySelectorAll('.search-result');
  items.forEach(function(el, i) {
    if (i === idx) {
      el.setAttribute('aria-selected', 'true');
      el.scrollIntoView({ block: 'nearest' });
    } else {
      el.removeAttribute('aria-selected');
    }
  });
  _searchActiveIdx = idx;
}

function chooseSearchResult(idx) {
  var rec = _searchResults[idx];
  if (!rec) return;
  var query = document.getElementById('search-palette-input').value.trim().toLowerCase();
  closeSearchPalette();
  if(rec.file)inspectFile(rec.file,true);
  else if(rec.step)revealReproStep(rec.step);
  else {
    var loaded = reproFollowTask(rec.path || ''), token = loadActiveNode._token;
    if (taskOutline && ![rec.title, rec.slug].some(s => (s || '').toLowerCase().includes(query)))
      loaded.then(() => { if (token === loadActiveNode._token) taskOutline.find(query); });
  }
}

function onSearchResultClick(event, idx) {
  /* mousedown (not click) so the choice fires before the input's blur tears the
     palette down. */
  event.preventDefault();
  chooseSearchResult(idx);
}

function onSearchPaletteInput() {
  renderSearchResults(document.getElementById('search-palette-input').value);
}

function onSearchPaletteKeydown(event) {
  if (event.key === 'Escape') {
    event.preventDefault();
    closeSearchPalette();
  } else if (event.key === 'ArrowDown') {
    event.preventDefault();
    if (_searchResults.length) highlightSearchResult((_searchActiveIdx + 1) % _searchResults.length);
  } else if (event.key === 'ArrowUp') {
    event.preventDefault();
    if (_searchResults.length) highlightSearchResult((_searchActiveIdx - 1 + _searchResults.length) % _searchResults.length);
  } else if (event.key === 'Enter') {
    event.preventDefault();
    if (_searchActiveIdx < 0) return;
    chooseSearchResult(_searchActiveIdx);
  }
}

/* A software keyboard can shrink and pan the visible area without resizing the layout. */
function positionDialogs() {
  workspacePopPosition();
  var palette=document.getElementById('search-palette'),view=window.visualViewport;
  if(!view||!palette.classList.contains('open'))return;
  var inset=Math.min(0.12*view.height,Math.max(8,view.height-480));
  palette.style.top=view.offsetTop+inset+'px';
  palette.style.maxHeight=view.height-inset-12+'px';
}
function openSearchPalette() {
  var backdrop = document.getElementById('search-palette-backdrop');
  var palette = document.getElementById('search-palette');
  var input = document.getElementById('search-palette-input');
  if (!palette || !input) return;
  backdrop.classList.add('open');
  palette.classList.add('open');
  input.value = '';
  if (searchNeedsRefresh) refreshSearchIndex();
  renderSearchResults('');
  positionDialogs();
  input.focus({preventScroll:true});
  loadReproData(false).then(function(){if(palette.classList.contains('open'))renderSearchResults(input.value);}).catch(function(){});
}

function closeSearchPalette() {
  var backdrop = document.getElementById('search-palette-backdrop');
  var palette = document.getElementById('search-palette');
  if (backdrop) backdrop.classList.remove('open');
  if (palette) palette.classList.remove('open');
}

/* Refresh after a tree change. For individual edits defer the full index
   transfer until someone is searching. */
var searchNeedsRefresh = false;
async function refreshSearchIndex() {
  if (window.STANDALONE) return;
  var seq = refreshSearchIndex.seq = (refreshSearchIndex.seq || 0) + 1;
  searchNeedsRefresh = false;
  try {
    var wt = ACTIVE_WT, resp = await fetch(wtUrl('/api/search-index'));
    if (!resp.ok) throw new Error('Search unavailable');
    var entries = await resp.json();
    if (wt !== ACTIVE_WT || seq !== refreshSearchIndex.seq) return;
    SEARCH_INDEX = entries;
    refreshTaskReferences();
    if (document.getElementById('search-palette').classList.contains('open')) onSearchPaletteInput();
  } catch (e) {
    if (seq === refreshSearchIndex.seq) searchNeedsRefresh = true;
  }
}

/* Global key shortcut: '/' or Ctrl/Cmd-K opens the palette (unless the user is
   already typing in a field). */
document.addEventListener('keydown', function(event) {
  var inField = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement && document.activeElement.tagName);
  if ((event.key === 'k' || event.key === 'K') && (event.metaKey || event.ctrlKey)) {
    event.preventDefault();
    openSearchPalette();
  } else if (event.key === '/' && !inField) {
    event.preventDefault();
    openSearchPalette();
  }
});

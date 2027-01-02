/* The reading pane beside the graph, and the step cards on a task page: record
   headers, file and step details, connections, and the pane's size. */

function reproButton(label, action, value, accessibleLabel, cls) {
  return '<button type="button" class="hc-btn'+(cls?' '+cls:'')+'"'+(accessibleLabel?' aria-label="'+escapeAttr(accessibleLabel)+'"':'')+' data-rp-action="' + action + '" data-value="'
    + escapeAttr(value || '') + '">' + escapeHtml(label) + '</button>';
}
/* ── One reader anatomy ──
   Every reader, and the hover preview, opens with the same header: a kind label,
   the title, the slug or path in mono, then the record's state. One action row
   follows, every command in one button style (.reader-btn); each reader section
   heads with .reader-section-title and an optional .reader-count. */
function readerButton(label, action, value, accessibleLabel) { return reproButton(label, action, value, accessibleLabel, 'reader-btn'); }
/* The same two buttons on a task, a step and a file. Each filters Tree and Graph
   to that side of the dependencies. *shown* is the side a filter already shows. */
function readerDependencyButtons(action, value, shown) {
  return ['up', 'down'].map(function(direction) {
    return shown === direction || shown === 'both' ? '' : readerButton(LINEAGE_DIRECTIONS[direction], action, value).replace(' data-rp-action', ' data-direction="' + direction + '" data-rp-action');
  }).join('');
}
function readerHeadHTML(kind, title, slug, state, o) {
  o = o || {};
  var tag = o.card ? 'p' : 'h2';
  return '<header class="reader-head' + (o.cls ? ' ' + o.cls : '') + '">' + (kind ? '<p class="reader-kind"><b>' + escapeHtml(kind) + '</b>' + (o.task ? ' in ' + reproTaskLink(o.task, o.task.split('/').pop()) : '') + '</p>' : '')
    + '<' + tag + ' class="reader-title' + (o.titleCls ? ' ' + o.titleCls : '') + '"' + (o.card ? '' : ' tabindex="-1"') + '>' + (o.file?escapeHtml(title).replaceAll('_','_<wbr>'):escapeHtml(title)) + '</' + tag + '>'
    + (slug || state ? '<p class="reader-meta">' + (slug ? '<code class="reader-slug' + (o.slugCls ? ' ' + o.slugCls : '') + '">' + escapeHtml(slug) + '</code>' : '') + (state || '') + '</p>' : '')
    + (o.after || '') + '</header>';
}
function readerStepState(ch) {
  return '<span class="repro-step-state reader-state ' + ch.cls + '">' + ch.mark + escapeHtml(ch.label) + '</span>';
}
/* A file's state as the reference chips read it (reproFileState), or an external input's change. */
/* A file can exist before its producer has a saved run. Only a comparison
   that names the file can tell us it is absent. */
function reproFileStateLabel(f, s) {
  if (s.state !== 'missing' || !f.producers.length || s.tag === 'missing') return reproStateWord(s.state);
  if (s.tag === 'file or record missing') return s.tag;
  var statuses = reproStatusIndex(_reproData);
  var source = statuses[f.producers.find(name => statuses[name]?.status === 'missing')];
  if (source?.origin) return 'an earlier result is missing';
  if (source?.kind === 'check') return 'no saved confirmation';
  return source && !source.changes?.length ? 'no saved run' : 'source incomplete';
}
function readerFileState(f) {
  var s = reproFileState(f.logical), words = [f.producers.length ? reproFileStateLabel(f, s) : reproSourceWord(f)];
  if (s.tag && s.tag !== words[0]) words.push(s.tag);
  if (s.cloud) words.push(f.sidecar ? 'file or record online-only' : 'online-only');
  return '<span class="reader-state rp-' + s.state + '">' + reproFileTypeTag(f.type, s.state, 'ref-mark', s.cloud) + ' ' + escapeHtml(words.join(' · ')) + (s.cloud ? ' ' + REPRO_CLOUD_HTML : '') + '</span>';
}
function reproStepTitle(name) {
  var step = workspaceStepIndex().byName[name];
  if (step && step.title) return step.title;
  var title = name.replace(/[-_]+/g, ' ');
  return title.charAt(0).toUpperCase() + title.slice(1);
}
function stepDescription(step) {
  return step && step.description ? '<p class="step-description">' + escapeHtml(step.description) + '</p>' : '';
}
/* What a task is and where it stands: the top of its preview. */
function taskBriefHTML(path) {
  var status = reproTaskStatus(path), index = workspaceStepIndex();
  var steps = index && !window.DOC_MODE && (index.under.get(path) || []).map(function(name) { return index.byName[name]; });
  return readerHeadHTML('Task', workspaceTaskTitle(path), path, status && !window.DOC_MODE ? '<span class="badge badge-' + escapeAttr(status) + '">' + escapeHtml(status) + '</span>' : '', { card: true, cls: 'reader-head-card',
    after: steps && steps.length ? '<p class="brief-steps">' + reproCountWords(steps) + ' · ' + reproRollup(steps, reproStatusIndex(_reproData)).allHTML + '</p>' : '' });
}
/* What a step is, why it is not fresh, and its files: its preview. */
function stepBriefHTML(name) {
  var statuses = reproStatusIndex(_reproData), entry = statuses[name], step = workspaceStepIndex().byName[name], check = !!step && step.kind === 'check';
  return readerHeadHTML(check ? 'Check' : 'Step', reproStepTitle(name), name, readerStepState(reproChannels(entry, check)), { card: true, task: step && step.task, cls: 'reader-head-card', after: stepDescription(step) })
    + (stepUnchanged(entry) ? '' : '<div class="brief-reason">' + reproCausesHTML(entry, false, statuses) + '</div>')
    + (step ? '<div class="brief-files">' + stepBriefFiles(step, entry) + '</div>' : '');
}
/* The first few files of each type, in the rows of the step's own page, which holds the full lists. */
var STEP_BRIEF_CAP = 3;
function stepBriefFiles(step, entry) {
  function path(item) { return (item.path || item).logical; }
  var sides = [['Inputs', step.deps || [], 'dependency'], ['Outputs', step.outs || [], 'output']];
  var folders = reproFileFolders(sides[0][1].concat(sides[1][1]).map(path));
  return sides.map(function([label, items, role]) {
    var info = reproRowInfo(entry, role);
    return items.length ? '<div class="step-files"><div class="step-files-label">' + label + '</div>' + reproFileGroups(items, path, STEP_BRIEF_CAP).map(function(group) {
      return '<div class="step-group"><div class="file-type-label">' + REPRO_TYPE_LABEL[group.type] + '</div><div class="step-items">'
        + group.rows.filter(function(row) { return !row.extra; }).map(function(row) { return readerFileButton(reproFiles()[row.path], info(row.item), true, folders); }).join('')
        + (group.hidden ? '<span class="brief-more">+' + group.hidden + ' more</span>' : '') + '</div></div>';
    }).join('') + '</div>' : '';
  }).join('');
}
/* An unchanged step has no reason to give, unless it was accepted or ran elsewhere. */
function stepUnchanged(entry) { return !!entry && ['fresh', 'passed'].includes(reproDisplayState(entry, entry.kind === 'check')) && entry.reason === 'nothing changed'; }
/* The last dependency choice drives inspection. Earlier chips still participate
   in the shared filter, including when the user switches back to Tree. */
function fileFocusAnchor() {
  var anchors=_workspaceFilters.lineage, last=anchors[anchors.length-1];
  return !_projectMap && last && last.file ? last : null;
}

/* The reader's file and the graph's filters are independent. A snapshot holds
   the project selection, folds and viewport for the return from a direct step. */
function fileMapPosition(){
  return {path:activePath,selected:_reproSelected,expanded:_reproNav.expanded.slice(),viewport:Object.assign({},_reproViewport),reader:readerPosition()};
}
function rememberFileOverview(path, filtered){
  _fileOverview=Object.assign(fileMapPosition(),{artifact:activeArtifactPath,
    readerPref:reproReaderChoice(),focus:path,filtered:filtered});
}
function beginFileInspection(path, filtered, originSide){
  if(!_fileOverview)rememberFileOverview(path,filtered);
  if(!filtered||path!==_fileOverview.focus){
    _fileOverview.originStep=originSide?_reproSelected:'';
    _fileOverview.originTask=originSide&&!_reproSelected?activePath:'';
    _fileOverview.originSide=originSide||'';_fileOverview.routeReader='';
    delete _fileOverview.beforeStep;
  }
  _fileOverview.focus=path;_fileOverview.filtered=filtered;
  _projectMap=!filtered;
  _reproFile=path;_reproInspectorClosed=false;reproReaderChoice(true);
  activeArtifactPath='';filePeekClose();reproCloseGraphDetail(false);
  reproSizeWorkspace();
}
function inspectFile(path, follow, originSide, route){
  var fromInspection=!!_fileOverview;
  beginFileInspection(path,false,originSide);
  if(route&&route.dataset.writer&&route.dataset.reader){
    _fileOverview.originTask='';_fileOverview.originStep=route.dataset.writer;_fileOverview.originSide='out';_fileOverview.routeReader=route.dataset.reader;
  }
  reproPushHash(fromInspection?'file-close':'');
  reproApplySelection();renderReproDetail(_reproSelected);
  if(follow)reproBringSelectionIntoView();
  var title=document.querySelector('#repro-detail .repro-detail-title');
  if(title){document.getElementById('task-preview').scrollTop=0;title.focus({preventScroll:true});}
}
function reproFollowFileStep(name){
  var step=workspaceStepIndex().byName[name];
  if(!step)return;
  _fileOverview.beforeStep=fileMapPosition();
  reproRevealOwner(step.task);selectReproStep(name,true);
  if(currentView==='reproduction'){drawReproView(document.getElementById('view-reproduction'),_reproData);reproBringSelectionIntoView();}
}
function restoreFileOverview(){
  var origin=_fileOverview;
  _fileOverview=null;_projectMap=false;_reproFile='';
  if(!origin)return;
  _reproNav.expanded=origin.expanded.slice();_reproSelected=_reproNav.selected=origin.selected;
  _reproViewport=Object.assign({},origin.viewport);_reproViewNext='restore';
  reproReaderChoice(origin.readerPref);
  var was=restoring;restoring=true;setActive(origin.path,origin.artifact);restoring=was;
  var prior=fileFocusAnchor();
  if(prior){_reproFile=prior.file;rememberFileOverview(prior.file,true);reproReaderChoice(true);}
}
function leaveFileNeighborhood(removeFilter) {
  var anchor=fileFocusAnchor();
  if(!_fileOverview&&!_reproFile&&!anchor)return false;
  if(removeFilter&&anchor&&(!_fileOverview||_fileOverview.filtered))_workspaceFilters.lineage.splice(_workspaceFilters.lineage.indexOf(anchor),1);
  _reproFile='';_fileOverview=null;_projectMap=true;
  applyWorkspaceFilters(false);
  return true;
}

/* Each history entry remembers its reading position. File search and group state
   live with the file list; restore those before measuring the reader's scroll. */
function readerSectionKey(section){
  return section.dataset.readerSection || section.dataset.detailSection || section.id;
}
function readerPosition(){
  var pane=document.getElementById('task-preview'), sections={};
  pane.querySelectorAll('details[data-reader-section],details[data-detail-section]').forEach(function(section){
    if(section.getClientRects().length || section.querySelector(':scope > summary')?.getClientRects().length)sections[readerSectionKey(section)]=section.open;
  });
  return {top:pane.scrollTop,sections:sections};
}
function rememberReaderPosition(){
  if(_readerReturn)return;
  var position=readerPosition(), entry=history.state||{};
  if(JSON.stringify(entry.rpReader)!==JSON.stringify(position))history.replaceState(Object.assign({},entry,{rpReader:position}),'',location.href);
}
var _readerReturn=null;
function restoreReaderPosition(){
  if(!_readerReturn)return;
  if(location.href!==_readerReturn.url){_readerReturn=null;return;}
  var pane=document.getElementById('task-preview'), saved=_readerReturn.position;
  var detail=document.getElementById('repro-detail');
  if(_reproFile && detail.dataset.file!==_reproFile)return;
  if(!_reproFile && _reproSelected && detail.dataset.step!==_reproSelected)return;
  if(!_reproFile && !_reproSelected){
    if(activeArtifactPath){
      if(pane.querySelector('.attachment-active-body')?._path!==activeArtifactPath)return;
    }else if(pane.querySelector('.active-node-body')?.dataset.path!==activePath)return;
  }
  pane.querySelectorAll('details[data-reader-section],details[data-detail-section]').forEach(function(section){
    var key=readerSectionKey(section);
    if(Object.hasOwn(saved.sections,key)&&section.open!==saved.sections[key])section.open=saved.sections[key];
  });
  pane.scrollTop=saved.top;
}
function queueReaderReturn(position){
  _readerReturn=position?{url:location.href,position:position}:null;
  if(_readerReturn)requestAnimationFrame(restoreReaderPosition);
}
function initReaderHistory(){
  var pane=document.getElementById('task-preview');
  pane.addEventListener('scrollend',rememberReaderPosition);
  /* Save before a click can replace the document under the reader. */
  document.addEventListener('click',function(e){
    if(_readerReturn && e.isTrusted)_readerReturn=null;
    if(e.target.closest('a,button,summary,[data-rp-action]'))rememberReaderPosition();
  },true);
  pane.addEventListener('toggle',function(e){
    if(e.target.matches('details[data-reader-section],details[data-detail-section]')&&e.target.isConnected)rememberReaderPosition();
  },true);
  /* Late task and preview renders can shorten the pane temporarily. Keep the
     restored position through those renders until the reader interacts. */
  new MutationObserver(function(){if(_readerReturn)restoreReaderPosition();}).observe(pane,{childList:true,subtree:true});
  ['wheel','pointerdown','keydown'].forEach(function(type){
    pane.addEventListener(type,function(){_readerReturn=null;},{capture:true,passive:true});
  });
}

var FILE_NEIGHBOR_CAP=6;
function fileNeighborhoodSide(names, steps, query, side, state, evidence, statuses, exceptions) {
  if(!names.length)return '';
  var title={in:'Output of',check:'Checks that read this file',out:'Used by'}[side], groups=new Map(), shown=0;
  var matches=names.filter(function(name){
    if(!steps.has(name))return false;
    shown++;
    var path=steps.get(name).task;
    return !query || [name,steps.get(name).title,path,workspaceTaskTitle(path)].join(' ').toLowerCase().includes(query);
  });
  // Give exceptional uses their own rows before the ordinary task groups.
  // A single difference should never require expanding a long task.
  var grouped=side!=='check'&&shown>FILE_NEIGHBOR_CAP, priority=new Set();
  if (grouped && !query && exceptions) exceptions.forEach(function(name) {
    if (steps.has(name) && priority.size<FILE_NEIGHBOR_CAP) priority.add(name);
  });
  matches.forEach(function(name){
    if (priority.has(name)) return;
    var path=steps.get(name).task;
    if(!groups.has(path))groups.set(path,[]);
    groups.get(path).push(name);
  });
  var paths=Array.from(groups.keys()).sort(function(a,b){
    return workspaceTaskTitle(a).localeCompare(workspaceTaskTitle(b))||a.localeCompare(b);
  });
  paths.forEach(function(path){groups.get(path).sort(function(a,b){return a.localeCompare(b);});});
  var context=_fileOverview||{};
  var origin=side==='in'?(context.originSide==='out'&&context.originStep):((context.originSide==='in'&&context.originStep)||context.routeReader);
  var taskSide=context.originTask&&context.originSide===(side==='in'?'out':'in');
  /* Each step once, with its state and, when not fresh, what to do about it; the writer also says why. */
  function row(name){
    var inOrigin=name===origin||(taskSide&&reproWithin(steps.get(name).task,context.originTask));
    var ch=reproChannels(statuses[name],steps.get(name).kind==='check');
    return '<div class="fn-row">'+stepCardButton(steps.get(name), ch, {grouped:true, selected:!!inOrigin})
      +(side!=='in'&&evidence[name]?' <span class="fn-evidence">'+escapeHtml(evidence[name])+'</span>':'')
      +(reproSettled(ch.state)?'':reproStepActions(steps.get(name),statuses[name],ch))
      +(side==='in'&&(!reproSettled(ch.state)||ch.state==='accepted')?'<div class="fn-causes">'+reproCausesHTML(statuses[name],false,statuses)+'</div>':'')+'</div>';
  }
  function taskCard(path, items, fold) {
    var rows = items.map(row).join('');
    if (fold) {
      var key = side + '|' + path, count = reproCountWords(items.map(name => steps.get(name)));
      rows = '<details class="fn-group" data-group="' + escapeAttr(key) + '"' + (query || state.open.includes(key) ? ' open' : '') + '>'
        + '<summary class="reader-disclosure" aria-label="' + escapeAttr(count + ' in ' + workspaceTaskTitle(path)) + '">' + count + '</summary>'
        + rows + '</details>';
    }
    return '<div class="record-card record-group">' + taskCardButton(path, true) + rows + '</div>';
  }
  var body=Array.from(priority, name=>taskCard(steps.get(name).task,[name])).join('');
  if(!matches.length&&shown&&query)body='<p class="repro-hint">No matching steps.</p>';
  else if(!grouped){
    paths.forEach(function(path){body+=taskCard(path,groups.get(path));});
  }else{
    var limit=state.all[side]?paths.length:FILE_NEIGHBOR_CAP;
    paths.slice(0,limit).forEach(function(path){
      body += taskCard(path, groups.get(path), true);
    });
    if(paths.length>limit)body+='<button type="button" class="hc-btn reader-btn" data-fn-all="'+side+'">View all '+paths.length+' tasks</button>';
  }
  if(shown<names.length)body+='<p class="repro-hint">'+(names.length-shown)+' hidden by filters. '+readerButton('Clear filters and reveal','reveal-filtered')+'</p>';
  if(side==='check')title+='</h4><p class="fn-count">'+reproCountWords(names.map(name=>steps.get(name)))+': '+reproRollup(names,statuses).verdicts+'</p>'; else title+='</h4>';
  return '<div class="fn-'+side+'"><h4>'+title+body+'</div>';
}

function renderFileConnections(container, file, direction, groups, statuses){
  var hasReaders=direction!=='up',hasWriters=direction!=='down';
  /* A check is listed whatever the filters hide: its verdict belongs to the file's own state. */
  var all=new Map(_reproData.graph.steps.map(s=>[s.name,s])), checks=file.readers.filter(name=>all.get(name)?.kind==='check');
  var readers=file.readers.filter(name=>!checks.includes(name));
  var steps=new Map(), visibility=workspaceVisibility(),lineage=workspaceLineage();
  _reproData.graph.steps.forEach(function(s){
    if(visibility.matches.has(s.task)&&workspaceStepMatches(s.name,null,lineage))steps.set(s.name,s);
  });
  var saved=history.state&&history.state.neighborhood;
  var state=saved&&saved.file===file.logical?saved:{file:file.logical,query:'',open:[],all:{}};
  function remember(){history.replaceState(Object.assign({},history.state,{neighborhood:state}),'',location.href);}
  var searchable=Math.max(hasReaders?readers.length:0,hasWriters?file.producers.length:0)>FILE_NEIGHBOR_CAP;
  container.innerHTML=(searchable?'<input type="search" class="wf-pop-search fn-search" aria-label="Find a connected step or task" placeholder="Find a step or task…" value="'+escapeAttr(state.query)+'">':'')+'<div class="file-relationships"></div>';
  var map=container.querySelector('.file-relationships');
  var exceptions=new Set(), evidence=reproFileRowEvidence(groups,file.readers.length,exceptions);
  function render(){
    var query=state.query.trim().toLowerCase();
    map.innerHTML=(hasWriters?fileNeighborhoodSide(file.producers,steps,query,'in',state,evidence,statuses):'')
      +fileNeighborhoodSide(checks,all,'','check',state,evidence,statuses)
      +(hasReaders?fileNeighborhoodSide(readers,steps,query,'out',state,evidence,statuses,exceptions):'');
    map.querySelectorAll('.fn-group').forEach(function(group){
      group.ontoggle=function(){
        if(!group.isConnected||query)return;
        var key=group.dataset.group,index=state.open.indexOf(key);
        if(group.open&&index<0)state.open.push(key);
        else if(!group.open&&index>=0)state.open.splice(index,1);
        remember();
      };
    });
  }
  render();
  var search=container.querySelector('.fn-search');
  if(search)search.oninput=function(){state.query=search.value;remember();render();};
  container.onclick=function(e){
    var more=e.target.closest('[data-fn-all]');
    if(more){state.all[more.dataset.fnAll]=true;remember();render();return;}
  };
}

/* Keep each connecting file once per step pair, with paths to distinguish equal filenames. */
function reproDependencyEvidence(edge, folders){
  var routes=new Map(),paths=new Set(),declarations=[];
  edge.evidence.forEach(function(e){
    if(e.kind==='logical'){declarations.push(e.declaration);return;}
    if(!e.via)return;
    var from=e.producer||e.from,to=e.consumer||e.to,key=JSON.stringify([from,to]);
    if(!routes.has(key))routes.set(key,{from:from,to:to,files:new Set()});
    routes.get(key).files.add(e.via);
    paths.add(e.via);
  });
  var count=[];
  if(paths.size)count.push(paths.size+(paths.size===1?' file':' files'));
  if(declarations.length)count.push(declarations.length===1?'Link between tasks, no file':declarations.length+' links between tasks');
  var body='';
  routes.forEach(function(route){
    body+='<div class="rp-dep-route" data-writer="'+escapeAttr(route.from)+'" data-reader="'+escapeAttr(route.to)+'"><p>'+reproStepLink(route.from)+' → '+reproStepLink(route.to)+'</p>'+reproFileList(Array.from(route.files),p=>p,function(path){
      var folder=folders.get(path);
      return reproFileLink(path,'file-open',path,'Inspect '+path,{cls:'rp-dep-file',tail:folder?'<small>'+escapeHtml(folder)+'</small>':''});
    })+'</div>';
  });
  body+=declarations.map(function(d){return '<p class="rp-dep-declaration">'+escapeHtml(d)+'</p>';}).join('');
  return count.length?'<details class="rp-dep-evidence" data-reader-section="'+escapeAttr(JSON.stringify([edge.from,edge.to]))+'"><summary>'+count.join(' · ')+'</summary>'+body+'</details>':'';
}
/* A wire's files as rows, each with its writer; a folder a wire names shows
   the declared files its writer puts there. `depends_on` evidence stays text. */
function reproEdgeFilesHTML(evidence){
  var files=reproFiles(),seen={},list=[],logical='';
  evidence.forEach(function(r){
    if(r.kind==='logical'){logical+='<li>'+escapeHtml('Link between tasks, no file · '+r.declaration)+'</li>';return;}
    var f=files[r.via];if(!f)return;
    var carried=f.matches.filter(function(p){return files[p].producers.indexOf(r.from)>=0;});
    (carried.length?carried:[r.via]).forEach(function(p){if(!seen[p]){seen[p]=true;list.push(files[p]);}});
  });
  var folders = reproFileFolders(list.map(f => f.logical));
  return (list.length?'<p class="repro-hint">'+list.length+' file'+(list.length===1?'':'s')+'</p><div class="rp-edge-files">'+reproFileList(list,f=>f.logical,f=>reproPortHTML(f,'in',true,null,folders))+'</div>':'')
    +(logical?'<ul>'+logical+'</ul>':'');
}
var reproTaskRelations=document.getElementById('dag-task-relations');
/* The step's or file's way back, in the reader bar so it stays in view while the record scrolls. */
var _readerBack='';
function reproReaderBack(html){
  var host=document.getElementById('reader-back');if(!host)return;
  if(typeof html==='string')_readerBack=html;
  html=_readerBack||'<button type="button" class="hc-btn reader-btn" data-rp-action="history-back" aria-label="Back to the previous view"'+(_historyDepth?'':' disabled')+'>← Back</button>';
  if(host._html!==html){host.innerHTML=html;host._html=html;}
}
function reproUpdateReaderTitle(){
  var pane=document.getElementById('task-preview');
  if(!pane)return;
  var heading=pane.querySelector('#active-node .active-node-title'),bar=pane.querySelector('.reader-topline');
  var show=heading&&heading.offsetWidth&&pane.scrollTop>0&&heading.getBoundingClientRect().top<bar.getBoundingClientRect().bottom;
  pane.classList.toggle('reader-past-title',!!show);
}
document.getElementById('task-preview').addEventListener('scroll',reproUpdateReaderTitle,{passive:true});
function reproReaderControls(){
  updateNavigationToggle();
  var host=document.getElementById('dag-reader-controls');if(!host)return;
  var controls=_reproReaderCompact?readerButton('Back to graph','full-reader'):readerButton('Locate in graph','show-selected',activePath)+readerButton('Open in Tree','full-reader');
  if(host._controls!==controls){host.innerHTML=controls;host._controls=controls;}
  reproUpdateLocate();reproUpdateReaderTitle();
  host.closest('#task-preview').style.setProperty('--dag-reader-offset',(host.parentElement.offsetHeight-8)+'px');
  reproReaderBack();reproDrawConnections(reproPortsSync());
}
/* The active task's connections in one disclosure: upstream, then downstream.
   Each side lists the sibling tasks it depends on or feeds with the files that
   pass between them, then the files that reach no sibling task. */
function reproDrawConnections(owner){
  var host=reproTaskRelations,body=host&&host.lastElementChild;
  if(!host||!_reproData)return;
  var task=owner&&!_reproSelected&&!_reproFile?owner:null;
  var graph=_reproData.graph,cache=host._edges;
  if(!cache||cache.graph!==graph||cache.path!==activePath)cache=host._edges={graph:graph,path:activePath,edges:reproTaskDependencies(graph,activePath)};
  var edges=cache.edges,moved=host.dataset.owner!==activePath;
  if(moved){host.open=false;host.dataset.owner=activePath;}
  host.hidden=!edges.length && !(task && (task.ins.length || task.outs.length));
  var count = edges.length + (edges.length === 1 ? ' task' : ' tasks');
  host.querySelector('summary').innerHTML='Dependencies'+(edges.length?' <span class="reader-count">'+count+'</span>':'');
  var files=reproFiles(),html=host.hidden?'':['in','out'].map(function(side){
    var group=edges.filter(function(e){return (e.to===activePath)===(side==='in');}),list=task?(side==='in'?task.ins:task.outs):[];
    if(!group.length&&!list.length)return '';
    var connected = new Set();
    group.forEach(function(edge) {
      edge.evidence.forEach(function(record) {
        var path = record.via;
        if (!path || connected.has(path)) return;
        connected.add(path);
        if (files[path]) files[path].matches.forEach(function(member) { connected.add(member); });
      });
    });
    var rest = list.filter(function(path) { return !connected.has(path); });
    var folders = reproFileFolders(list.concat(Array.from(connected)));
    var label=LINEAGE_DIRECTIONS[side==='in'?'up':'down'],other=side==='in'?'Inputs':'Outputs';
    return '<section class="rp-dep-group" data-side="'+side+'"><h3>'+label+'</h3>'
      +group.map(function(e){var end=side==='in'?e.from:e.to;return '<div class="rp-dep-task">'+reproTaskLink(end)+reproDependencyEvidence(e,folders)+'</div>';}).join('')
      +(rest.length?'<details class="rp-dep-evidence rp-dep-rest" data-reader-section="rest-'+side+'"'+(group.length?'':' open')+'><summary>'+(group.length?'Other '+other.toLowerCase():other)+' · '+rest.length+'</summary>'+reproPortsHTML({name:owner.name,ins:rest,outs:rest},side,null,folders)+'</details>':'')
      +'</section>';
  }).join('');
  if(body._html===html)return;
  var opened=moved?[]:Array.from(body.querySelectorAll('details[open]')).map(readerSectionKey);
  body.innerHTML=html;body._html=html;
  body.querySelectorAll('details').forEach(function(d){if(opened.indexOf(readerSectionKey(d))>=0)d.open=true;});
}
function reproUpdateLocate(){
  var button=document.querySelector('#dag-reader-controls [data-rp-action=show-selected]');
  if(!button)return;
  var canvas=document.querySelector('#view-reproduction .repro-canvas'),nodes=canvas?reproSelectionCards(canvas):[];
  var area=canvas&&canvas.getBoundingClientRect();
  button.hidden=!nodes.length||nodes.some(function(node){
    var r=reproCardBounds(node);
    return r.right>area.left&&r.left<area.right&&r.bottom>area.top&&r.top<area.bottom;
  });
}
/* The active task's connections to its siblings: each sibling's `depends_on`
   edges and the step edges between the two subtrees, grouped per sibling. */
function reproTaskDependencies(graph,path) {
  if(!path)return [];
  var parent=parentPath(path),owner={},grouped={},edges=[];
  (graph.steps||[]).forEach(function(s){owner[s.name]=s.task;});
  function sibling(task){
    if(task===parent||!reproWithin(task,parent))return null;
    var tail=parent?task.slice(parent.length+1):task;
    return (parent?parent+'/':'')+tail.split('/')[0];
  }
  function add(from,to,evidence){
    var a=sibling(from),b=sibling(to);
    if(!a||!b||a===b||(a!==path&&b!==path))return;
    var key=a+'\n'+b;
    if(!grouped[key]){grouped[key]={from:a,to:b,evidence:[]};edges.push(grouped[key]);}
    grouped[key].evidence.push(evidence);
  }
  (graph.dependencies&&graph.dependencies.logical||[]).forEach(function(e){add(e.from,e.to,e);});
  (graph.step_edges||[]).forEach(function(e){if(owner[e.from]!==undefined&&owner[e.to]!==undefined)add(owner[e.from],owner[e.to],e);});
  return edges;
}
async function reproOpenDeclaration() {
  var selected=_reproSelected;
  _reproSelected='';_reproNav.selected='';renderReproDetail('');reproApplySelection();
  if(currentView==='reproduction'){var was=restoring;restoring=true;showView('workspace');restoring=was;}
  if(location.hash!==reproHash())history.pushState({wt:ACTIVE_WT},'',reproHash());
  var path=activePath;
  await loadActiveNode(path);
  if(activePath!==path)return;
  var step=workspaceStepIndex().byName[selected], owner=document.querySelector('#active-node .active-node-body');
  var section=owner&&step&&stepSection(owner,step);
  if(!section)return;
  var card=document.getElementById('step-'+selected);
  var source=card?card.parentElement.nextElementSibling:section.querySelector('.repro-source');
  taskOutline.reveal(source || section.querySelector('.section-toggle'));
  if(source)source.open=true;
  if(card)card.classList.add('is-selected');
  (source||section).scrollIntoView({block:'start'});
}
function reproRevealOwner(path){
  var expanded=new Set(_reproNav.expanded||[]);var p=path;expanded.add(p);while(p){p=parentPath(p);expanded.add(p);}_reproNav.expanded=Array.from(expanded);
}
function reproFollowTask(path, anchor){
  if(currentView!=='reproduction')return setActive(path, '', anchor);
  reproRevealOwner(parentPath(path)||'');
  var loading=reproSelectTask(path, anchor);
  drawReproView(document.getElementById('view-reproduction'),_reproData);
  reproBringSelectionIntoView();
  return loading;
}
function reproSelectTask(path, anchor){
  var leaving=leaveFileNeighborhood();
  if(leaving){
    reproRevealOwner(parentPath(path)||'');
    if(currentView==='reproduction'&&_reproReaderClosed)reproSetReader(true);
  }
  _reproNav.selected='';_reproSelected='';_reproFile='';_reproInspectorClosed=false;
  var loading=setActive(path, '', anchor);renderReproDetail('');reproReaderControls();
  if(leaving&&currentView==='reproduction')drawReproView(document.getElementById('view-reproduction'),_reproData);
  _reproNotice='';
  document.querySelectorAll('#view-reproduction .rp-task').forEach(function(n){
    n.classList.toggle('is-selected',n.dataset.task===path);
    n.querySelector('.rp-selected-inside').hidden=true;
  });
  reproApplySelection();
  return loading;
}

var reproPhone=window.matchMedia('(max-width:620px), (pointer:coarse) and (max-height:620px) and (max-width:1099px)'), _reproPhoneReader=false;
function reproReaderChoice(value) {
  if (arguments.length) {
    if (reproPhone.matches) _reproPhoneReader=!!value;
    else _reproReaderPreference=value;
  }
  return reproPhone.matches?_reproPhoneReader:_reproReaderPreference;
}
var _reproPhoneShare=null, _reproReaderPreference=null, _reproReaderSizes={side:420,bottom:300}, _reproReaderPlacement='side', _reproReaderCompact=false;
function reproPaneBounds(){
  var ws=document.getElementById('workspace'),width=ws.clientWidth,height=ws.clientHeight,side=width>=1100;
  var phone=width<=620 && window.matchMedia('(orientation: portrait)').matches;
  var split=side?height>=320:height>=(phone?500:width<=620?620:570);
  var fileSplit=!side && (split || window.matchMedia('(orientation: portrait)').matches) && !!(_reproFile || _fileOverview?.focus);
  if (phone && (split || fileSplit)) {
    var view=document.getElementById('view-reproduction'), stage=view.querySelector('.repro-stage');
    var grip=document.getElementById('dag-preview-resizer');
    var usable=height-(grip.offsetHeight || parseFloat(getComputedStyle(grip).flexBasis) || 20);
    var tools=stage && stage.offsetHeight ? Math.round(stage.getBoundingClientRect().top - view.getBoundingClientRect().top + view.scrollTop + parseFloat(getComputedStyle(view).paddingBottom)) : 120;
    // The normal opening leaves room for the file rows. Manual resizing
    // needs only the controls and a usable portion of the pannable canvas.
    var low=fileSplit?Math.min(210,Math.max(120,Math.round(usable/3))):120;
    var high=usable-tools-Math.min(100,Math.max(72,Math.round(usable/4)));
    var initial=height>=620?Math.min(300,height-400):Math.round(usable*.5);
    return {placement:'bottom',split:split && high>=low,fileSplit:fileSplit && high>=low,automatic:false,
      min:low,max:Math.max(low,high),phone:usable,size:_reproPhoneShare==null?initial:Math.round(usable*_reproPhoneShare)};
  }
  var min=side?300:Math.min(220,Math.max(160,height*.3));
  var mapMin=width<=620?390:340;
  var boxes=_reproLayoutCache?.layout.railBoxes;
  if(!side && split && boxes){
    var graph=document.getElementById('view-reproduction'),canvas=graph.querySelector('.repro-canvas');
    if(canvas && canvas.clientHeight){
      var controls=graph.clientHeight-canvas.offsetHeight;
      mapMin=Math.max(mapMin,controls+Math.ceil(boxes.height*REPRO_OPEN_ZOOM)+16);
      min=Math.min(min,Math.max(160,height-mapMin-10));
    }
  }
  var max=side?width-530:height-mapMin-10;
  // On short phones a file shares the height with the map in portrait.
  // In landscape it uses the same full reader as task and step details.
  if (fileSplit) max=split?Math.min(max,height*.55):height*.55;
  return {placement:side?'side':'bottom',split:split,fileSplit:fileSplit,automatic:side?height>=420:height>=650,
    min:Math.round(min),max:Math.round(Math.max(min,max))};
}
function reproPersistReader(){try{localStorage.setItem('dashboard-dag-preview',JSON.stringify({visible:_reproReaderPreference,side:_reproReaderSizes.side,bottom:_reproReaderSizes.bottom,phoneShare:_reproPhoneShare}));}catch(e){}}
function reproSizeWorkspace() {
  var workspace=document.getElementById('workspace');
  if(currentView!=='reproduction'||!workspace)return;
  var bounds=reproPaneBounds();_reproReaderPlacement=bounds.placement;
  var visible=reproReaderChoice(),wasCompact=_reproReaderCompact;
  _reproReaderClosed=visible===null?!bounds.automatic&&!_reproFile:!visible;
  _reproReaderCompact=!_reproReaderClosed&&!bounds.split&&!bounds.fileSplit;
  workspace.classList.toggle('dag-full-reader',_reproReaderCompact);
  workspace.classList.toggle('dag-reader-bottom',bounds.placement==='bottom');
  workspace.classList.toggle('dag-reader-closed',_reproReaderClosed);
  var size=Math.max(bounds.min,Math.min(bounds.max,bounds.size ?? _reproReaderSizes[bounds.placement]));
  workspace.style.setProperty('--dag-preview-size',size+'px');
  var divider=document.getElementById('dag-preview-resizer');
  if(divider){divider.setAttribute('aria-orientation',bounds.placement==='side'?'vertical':'horizontal');divider.setAttribute('aria-label',bounds.placement==='side'?'Resize task preview width':'Resize task preview height');divider.setAttribute('aria-valuemin',String(bounds.min));divider.setAttribute('aria-valuemax',String(bounds.max));divider.setAttribute('aria-valuenow',String(Math.round(size)));}
  reproReaderControls();
  if(wasCompact && !_reproReaderCompact && (_reproViewNext==='open'||_reproViewNext==='step'))reproOpen();
}
function initReproReader(){
  try{var saved=JSON.parse(localStorage.getItem('dashboard-dag-preview'));if(saved){if(Number.isFinite(saved.phoneShare) && saved.phoneShare>0 && saved.phoneShare<1)_reproPhoneShare=saved.phoneShare;if(typeof saved.visible==='boolean')_reproReaderPreference=saved.visible;['side','bottom'].forEach(function(key){if(Number.isFinite(saved[key])&&saved[key]>=120)_reproReaderSizes[key]=saved[key];});}}catch(e){}
  var divider=document.getElementById('dag-preview-resizer'),ws=document.getElementById('workspace'),drag=null;
  if(!divider)return;
  function visibleSelection(){
    if(!reproPhone.matches)return;
    var canvas=ws.querySelector('#view-reproduction .repro-canvas');
    if(!canvas || !canvas.clientHeight)return;
    var area=canvas.getBoundingClientRect();
    var active=_reproFile?Array.from(canvas.querySelectorAll('.rp-map-ports [data-rp-action=file-open]')).filter(b=>b.dataset.value===_reproFile):[];
    return active.concat(reproSelectionCards(canvas).map(node=>node.querySelector('.rp-task-title,.repro-node-name')||node)).find(function(node){
      var r=node.getBoundingClientRect();
      return r.top>=area.top-1 && r.bottom<=area.bottom+1 && r.right>area.left && r.left<area.right;
    });
  }
  function keepVisible(node){
    if(!node?.isConnected)return;
    var canvas=node.closest('.repro-canvas');
    if(!canvas || !canvas.clientHeight)return;
    var area=canvas.getBoundingClientRect(),r=node.getBoundingClientRect();
    var dy=Math.min(0,area.bottom-8-r.bottom);
    if(dy<0){_reproViewport.y+=Math.max(dy,area.top+6-r.top);reproTransform();}
  }
  function update(value){
    var bounds=reproPaneBounds(),size=Math.max(bounds.min,Math.min(bounds.max,Math.round(value)));
    var keep=(!drag && bounds.phone) ? visibleSelection() : null;
    if(bounds.phone) _reproPhoneShare=size/bounds.phone;
    else _reproReaderSizes[bounds.placement]=size;
    reproSizeWorkspace();
    keepVisible(keep);
  }
  function move(e){if(!drag||e.pointerId!==drag.id)return;if(reproPaneBounds().placement!==drag.placement){finish(e);return;}update(drag.size+(drag.placement==='side'?drag.x-e.clientX:drag.y-e.clientY));}
  function finish(e){if(!drag||e.pointerId!==drag.id)return;var keep=drag.keep;drag=null;ws.classList.remove('dag-resizing');keepVisible(keep);try{divider.releasePointerCapture(e.pointerId);}catch(error){}window.removeEventListener('pointermove',move);window.removeEventListener('pointerup',finish);window.removeEventListener('pointercancel',finish);reproPersistReader();}
  divider.addEventListener('pointerdown',function(e){if(e.button!==0)return;e.preventDefault();if(e.pointerType!=='touch')divider.focus({preventScroll:true});drag={id:e.pointerId,x:e.clientX,y:e.clientY,keep:visibleSelection(),size:Number(divider.getAttribute('aria-valuenow')),placement:_reproReaderPlacement};ws.classList.add('dag-resizing');try{divider.setPointerCapture(e.pointerId);}catch(error){}window.addEventListener('pointermove',move);window.addEventListener('pointerup',finish);window.addEventListener('pointercancel',finish);});
  divider.addEventListener('keydown',function(e){var bounds=reproPaneBounds(),step=e.shiftKey?48:16,value=Number(divider.getAttribute('aria-valuenow')),increase=bounds.placement==='side'?'ArrowLeft':'ArrowUp',decrease=bounds.placement==='side'?'ArrowRight':'ArrowDown';if(e.key===increase)value+=step;else if(e.key===decrease)value-=step;else if(e.key==='Home')value=bounds.min;else if(e.key==='End')value=bounds.max;else return;e.preventDefault();update(value);reproPersistReader();});
}
new ResizeObserver(reproSizeWorkspace).observe(document.getElementById('workspace'));
window.matchMedia('(max-width:759px)').addEventListener('change',function(){
  if(currentView==='reproduction'&&_reproData)drawReproView(document.getElementById('view-reproduction'),_reproData);
});
document.addEventListener('pointerdown',function(e){
  var log=document.querySelector('#repro-build-status details[open]');
  if(log&&!log.contains(e.target))log.open=false;
  if(currentView!=='reproduction')return;
  document.querySelectorAll('#view-reproduction .rp-menu[open]').forEach(function(menu){if(!menu.contains(e.target))menu.open=false;});
});
function reproSetReader(open) {
  reproReaderChoice(!!open);_reproReaderClosed=!open;
  if(!reproPhone.matches)reproPersistReader();
  var workspace=document.getElementById('workspace');
  workspace.classList.toggle('dag-reader-closed',!open);
  reproSizeWorkspace();
  if(!open){var toggle=document.getElementById('navigation-toggle');if(toggle)toggle.focus({preventScroll:true});}
}
// A key opened by pointer hover may not have keyboard focus.
document.addEventListener('keydown',function(e){
  if(e.key!=='Escape')return;
  var menu=document.querySelector('#repro-build-status details[open], #view-reproduction:not(.hidden) .rp-legend-menu[open]');
  if(menu){
    menu.open=false;
    if(menu.contains(document.activeElement))menu.querySelector('summary').focus({preventScroll:true});
    e.stopPropagation();
  }
},true);
/* Leads a file list holding online-only files: their count and known size, then where to read before downloading. */
function reproOnlineSummary(files) {
  var online = files.filter(function(f) { return f.online; });
  if (!online.length) return '';
  var sizes = online.filter(function(f) { return f.online.size != null; }), total = 0;
  sizes.forEach(function(f) { total += f.online.size; });
  return '<p class="repro-online-summary">' + REPRO_CLOUD_HTML + ' ' + online.length + ' file' + (online.length === 1 ? '' : 's') + ' online-only here'
    + (sizes.length ? ' (' + formatArtifactBytes(total) + (sizes.length < online.length ? ' known' : '') + ')' : '')
    + '.</p>';
}
/* Where a declared file's link leads: the repository, the local application, or the
   dashboard's file page. Empty when an export has none of these for the file; one
   outside the project starts with `/`, `…` or a `${VAR}` there. */
function reproFileLinkAttrs(resolved, task, explicitOpen) {
  var native = explicitOpen && window.LOCAL_OPEN;
  if (window.STANDALONE && (!REPO_FILE_BASE || /^(?:[\/…]|\$\{)/.test(resolved))) return '';
  return REPO_FILE_BASE?' href="'+escapeAttr(repoFileHref(resolved))+'" target="_blank"'
    :native?' href="'+escapeAttr(vscodeFileUri(resolved.startsWith('/')?resolved:PROJECT_ROOT+'/'+resolved))+'" target="_blank" data-open-path="'+escapeAttr(resolved)+'"'
    :projectFileLinkAttrs(task||'',resolved);
}
/* The details pane on one file: its path, a preview, the steps that write and read it. */
function renderReproFile(host) {
  var f=reproFiles()[_reproFile],step=workspaceStepIndex().byName[_reproSelected];
  var anchor=_workspaceFilters.lineage.find(function(a){return a.file===f.logical;});
  document.getElementById('task-preview').classList.add('step-reading');
  var statuses=reproStatusIndex(_reproData),groups=reproFileReaderGroups(f,statuses);
  var pdf = window.STANDALONE && exportedFilePdf(f.resolved);
  var old = host.querySelector('.repro-file-preview');
  var focus = old && old.contains(document.activeElement) && document.activeElement;
  // Removing a scrollable element from the document resets both offsets.
  var sample = old && old.querySelector('.file-peek-text, .data-preview-scroll');
  var offsets = sample && [sample.scrollLeft, sample.scrollTop];
  var detailsOpen=host.dataset.file===f.logical&&host.querySelector('[data-detail-section="file-evidence"]')?.open;
  host.dataset.step='';host.dataset.file=f.logical;
  reproReaderBack(readerButton('← Back','file-close',null,'Back from file inspection'));
  var origin=reproFileOriginSteps(f,_fileOverview).length&&(_fileOverview.originStep||reproTaskTitle(_fileOverview.originTask));
  var role=_fileOverview&&_fileOverview.originSide==='out'?'Output of':'Used by';
  var reader=_fileOverview&&_fileOverview.routeReader;
  var open=reproFileLinkAttrs(f.resolved,step?step.task:activePath,true);
  var route=(origin?role+' '+(_fileOverview.originStep?reproStepLink(origin):reproTaskLink(_fileOverview.originTask)):'')
    +(reader&&reader!==origin?(origin?' · ':'')+'Used by '+reproStepLink(reader):'');
  host.innerHTML='<article class="repro-detail repro-file-detail">'
    +readerHeadHTML('File',reproLeaf(f.logical)||f.logical,f.logical,readerFileState(f),{file:f,cls:'repro-detail-head',titleCls:'repro-detail-title',slugCls:'repro-detail-name',after:route?'<p class="rp-file-context">'+route+'</p>':''})
    +'<div class="reader-actions repro-detail-actions">'+readerDependencyButtons('file-filter',f.logical,anchor&&anchor.direction)+(open?'<a class="hc-btn reader-btn"'+open+'>Open file</a>':'')+'</div>'
    +readerPreviewHTML(f, pdf)
    +reproFileFreshnessHTML(f,groups,detailsOpen)
    +(f.members.length?'<section class="repro-detail-section"><h3 class="reader-section-title">Declared files inside <span class="reader-count">'+f.members.length+'</span></h3>'+reproFileList(f.members, p=>p, p=>'<div class="repro-related">'+reproFileLink(p)+'</div>')+'</section>':'')+'</article>';
  mountReaderPreview(host, f, old, pdf);
  if (focus && focus.isConnected) focus.focus({preventScroll:true});
  if (sample && sample.isConnected) sample.scrollTo(offsets[0], offsets[1]);
  renderFileConnections(host.querySelector('.repro-file-connections'),f,anchor?anchor.direction:'both',groups,statuses);
  // A single, visible connection already names both records. Preserve
  // the route when it distinguishes a specific reader, parent or filter.
  if (origin && !reader) {
    var output=_fileOverview.originSide==='out', endpoints=output?f.producers:f.readers;
    var section=host.querySelector(output?'.fn-in':'.fn-out,.fn-check');
    var target=section?.querySelector(_fileOverview.originStep?'.fn-step':'.fn-task');
    if (endpoints.length===1 && target && target.dataset.value===(_fileOverview.originStep||_fileOverview.originTask)) {
      host.querySelector('.rp-file-context')?.remove();
    }
  }
  if(window.STANDALONE)return;
  var details=host.querySelector('[data-detail-section="file-evidence"]');
  function showEvidence(){
    if(!details.open||!details.isConnected)return;
    details.ontoggle=null;
    reproFileEvidence(host,f);
  }
  details.ontoggle=showEvidence;
  showEvidence();
}
var READER_TABLE_TYPES = {csv:'CSV', parquet:'Parquet', arrow:'Arrow', arrows:'Arrow stream', feather:'Feather', dta:'Stata'};
function readerTableType(path) {
  var ext = path.slice(path.lastIndexOf('.') + 1).toLowerCase();
  return path.includes('.') && Object.prototype.hasOwnProperty.call(READER_TABLE_TYPES, ext) ? READER_TABLE_TYPES[ext] : '';
}
/* A declared file can also be a bundled task attachment. Use only its
   exported bytes, including in a subtree whose task paths were rebased. */
function exportedFilePdf(path) {
  if (!/\.pdf$/i.test(path)) return '';
  var full = path.startsWith('/') ? path : PROJECT_ROOT + '/' + path;
  if (!full.startsWith(RESOLVED_ROOT + '/')) return '';
  var parts = full.slice(RESOLVED_ROOT.length + 1).split('/');
  var index = parts.indexOf('attachments');
  if (index < 0) return '';
  var task = parts.slice(0, index).join('/');
  var entry = artifactManifestEntry(task, parts.slice(index).join('/'));
  return entry?.kind === 'pdf' && entry.previewable && standaloneArtifactDataUrl(task, entry);
}
function readerPreviewHTML(f, pdf) {
  var rows=[], key=f.record||f.logical;
  (_reproData.status.steps||[]).forEach(function(e){(e.files||[]).forEach(function(r){if(r.node===key)rows.push(r);});});
  var sized=rows.find(function(r){return r.size!=null;}),online=rows.find(function(r){return r.online_only;});
  // A missing verification file also yields "absent". Let the preview check the output.
  var absent=!online&&!f.sidecar&&(rows.some(function(r){return r.outcome==='absent';})||reproAbsentExternal(f.logical));
  var meta=REPRO_TYPE_LABEL[f.type]+(sized&&!online?' · '+formatArtifactBytes(sized.size):'');
  var reason=window.STANDALONE?(pdf?'':'No preview is available in the offline export.')
    :online&&!f.sidecar?onlineOnlyNote({size:online.size})
    :absent?'Not on disk here.':'';
  return '<section class="repro-detail-section reader-preview repro-file-preview"'+(reason?'':' data-auto-preview')+'>'
    +'<div class="reader-preview-head"><h3 class="reader-section-title">Preview</h3><span class="reader-preview-meta">'+escapeHtml(meta)+'</span></div>'
    +'<div class="file-peek-body">'+(reason?'<p class="repro-hint">'+escapeHtml(reason)+'</p>':'')+'</div></section>';
}
function readerPeek(path, signal){
  return fetch(wtUrl('/api/file-peek?path='+encodeURIComponent(path)), {signal:signal}).then(function(resp){
    if(!resp.ok)throw new Error(resp.status===403?'Outside the project — no preview.':'Preview unavailable ('+resp.status+').');
    return resp.json();
  });
}
function readerPeekStamp(peek){return [peek.exists,peek.online_only,peek.size,peek.mtime_ns].join(':');}
/* Measure from the top of the document so scrolling never resizes a figure.
   In a short split pane leave enough room to read it by scrolling the header away. */
function fitReaderPreview(slot, file) {
  var pane = document.getElementById('task-preview'), body = slot.lastChild;
  var inline = slot.localName === 'inline-pdf', topline = pane.querySelector('.reader-topline');
  function fit() {
    if (!slot.isConnected || !pane.clientHeight) return;
    var shallow = pane.clientHeight < 480 || !!pane.closest('.dag-reader-bottom:not(.dag-full-reader)');
    if (file) slot.parentElement.classList.toggle('compact-figure', shallow && file.type === 'figure');
    // An inline figure may sit several screens down. Only the sticky bar and
    // its own page controls reduce the usable space once it scrolls into view.
    var top = inline ? (topline?.offsetHeight || 0) + slot.firstChild.offsetHeight + 12
      : body.getBoundingClientRect().top - pane.getBoundingClientRect().top + pane.scrollTop;
    var room = Math.max(pane.clientHeight / 3, pane.clientHeight - top - 12);
    if (inline) room = Math.min(room, pane.clientHeight * .75);
    slot.style.setProperty('--preview-room', Math.floor(room) + 'px');
  }
  fit();
  var observer = slot._fitObserver = new ResizeObserver(fit);
  [pane, topline, slot.parentElement.querySelector('.reader-head'),
    slot.parentElement.querySelector('.reader-title'), slot.previousElementSibling,
    slot.firstChild, slot.closest('.active-node')?.querySelector('.attachment-active-head')].forEach(function(el) { if (el) observer.observe(el); });
}

function releaseReaderPreview(slot) {
  if (!slot) return;
  if (slot._fitObserver) slot._fitObserver.disconnect();
  if (slot._abort) slot._abort.abort();
}

/* Keep a pending request, table scroll and keyboard focus through a redraw of
   the same selection. A changed file, path or worktree gets a new preview. */
function mountReaderPreview(host, file, old, pdf) {
  var slot = host.querySelector('.repro-file-preview');
  if (slot.hasAttribute('data-auto-preview') && old && old.dataset.path === file.resolved
      && old.dataset.wt === ACTIVE_WT && old.dataset.logical === file.logical) {
    old._fitObserver.disconnect();
    slot.replaceWith(old);
    slot = old;
  } else {
    releaseReaderPreview(old);
    if (!slot.hasAttribute('data-auto-preview')) return;
    slot.dataset.logical = file.logical;
    slot.dataset.path = file.resolved;
    slot.dataset.wt = ACTIVE_WT;
  }
  if (pdf) {
    if (!slot._abort) {
      slot._abort = new AbortController();
      filePeekPdf(slot, slot.lastChild, pdf);
    }
  } else readerLoadPreview(slot);
  fitReaderPreview(slot, file);
}

function readerLoadPreview(slot) {
  if (!slot || slot.dataset.pending) return;
  var path = slot.dataset.path, body = slot.lastChild;
  if (!slot.dataset.stamp) {
    body.innerHTML = '<p class="repro-hint preview-loading" role="status">Loading…</p>';
  }
  slot.dataset.pending = 'true';
  var controller = slot._abort || (slot._abort = new AbortController());
  function live() { return slot.isConnected && !controller.signal.aborted && slot.dataset.wt === ACTIVE_WT; }
  readerPeek(path, controller.signal).then(function(peek) {
    if (!live()) return;
    delete slot.dataset.pending;
    var stamp = readerPeekStamp(peek);
    if (slot.dataset.stamp === stamp) return;
    if (slot.dataset.stamp) {
      controller.abort();
      slot._abort = new AbortController();
      slot.querySelector('.pdf-pages')?.remove();
    }
    slot.dataset.stamp = stamp;
    filePeekRender(slot, path, peek);
  }).catch(function(error) {
    if (!live()) return;
    delete slot.dataset.pending;
    delete slot.dataset.stamp;
    controller.abort();
    slot._abort = null;
    slot.querySelector('.pdf-pages')?.remove();
    body.innerHTML = '<p class="repro-hint" role="status"></p>' + readerButton('Retry','file-preview',slot.dataset.logical);
    body.firstChild.textContent = error.message;
  });
}
/* The steps that read or write *f*, grouped by what each one's status entry says
   about the file: its own `files` row (`outcome`) and `changes`. A step that did
   not compare the file (never run, or stopped at a missing output) says nothing
   about its bytes. `unknown` also takes the writer, and keeps one row for its size. */
function reproFileReaderGroups(f, statuses) {
  var groups={}, node=f.record||f.logical;
  Object.keys(REPRO_FILE_EVIDENCE).forEach(key=>groups[key]=[]);
  f.producers.concat(f.readers).forEach(function(name,i){
    var entry=statuses[name];if(!entry)return;
    var writer=i<f.producers.length;
    var row=(entry.files||[]).find(r=>r.node===node && r.role===(writer?'output':'dependency'));
    var outcome=row?.outcome;
    if(outcome==='unknown')groups.unknown.row=row;
    if(writer)return;
    var change=(entry.changes||[]).find(c=>c.node===node && c.kind!=='output' && c.kind!=='spec');
    var own=entry.local_status||entry.status, key;
    if(outcome==='unknown') key='unknown';
    else if(own==='missing' && !entry.changes?.length) key='never';
    else if(change?.change==='added') key='added';
    else if(change?.change==='unbaselined') key='unbaselined';
    else if(outcome==='absent'||change?.change==='missing') key=f.sidecar?'verificationMissing':'missing';
    else if(f.sidecar && (outcome==='changed'||change?.change==='changed')) key='verification';
    else if(change?.change==='changed' && entry.review_changed && change.kind!=='boundary')
      key=outcome==='matches'?'reviewMatch':'reviewDiff';
    else if(outcome==='changed' && entry.review_changed && !change) key='reviewSame';
    else if(outcome==='changed') key=entry.acceptance?'accepted':'changed';
    else if(change?.change==='changed') key='different';
    else if(outcome==='matches') key=f.sidecar?'verified':'unchanged';
    else if(entry.acceptance) key='reviewed';
    else {
      var absent=entry.changes?.find(c=>c.kind==='output' && c.change==='missing');
      if(absent) key=reproFiles()?.[reproChangeNode(absent)]?.sidecar?'incomplete':'blocked';
    }
    if(key)groups[key].push(name);
  });
  return groups;
}
/* Describe each use separately. An agreed match needs no repeated note
   unless another reader used a different version. */
var REPRO_FILE_EVIDENCE = {
  changed: 'used a different version',
  accepted: 'used a different version; the result was accepted without a run',
  reviewed: 'result accepted without a new run',
  reviewMatch: 'matches the saved run but differs from the accepted version',
  reviewDiff: 'differs from the accepted version',
  reviewSame: 'differs from the saved run but matches the accepted version',
  different: 'differs from the recorded comparison',
  verification: 'has a different verification record',
  verificationMissing: 'file or verification record missing',
  verified: 'verification record matches',
  missing: 'file missing here',
  added: 'has no record of this input in the saved run',
  unbaselined: 'has no saved version to compare',
  incomplete: 'could not compare this input because an output check is incomplete',
  blocked: 'could not compare this input because an output is missing',
  never: 'has no saved comparison',
  unchanged: 'used this version',
  unknown: 'could not verify this file here'
};
function reproFileRowEvidence(groups, readerCount, exceptions) {
  var out = Object.create(null);
  Object.keys(REPRO_FILE_EVIDENCE).sort((a,b)=>groups[a].length-groups[b].length).forEach(function(key) {
    var all=groups[key].length===readerCount;
    if (all && (key==='unchanged' || key==='verified' || (key==='changed' && readerCount>1))) return;
    groups[key].forEach(function(name) {
      out[name]=REPRO_FILE_EVIDENCE[key];
      if (exceptions && !all && !['unchanged','verified','never'].includes(key)) exceptions.add(name);
    });
  });
  return out;
}
/* The file page's Steps and checks section, from the status payload: what each reader's
   evidence says about the file, then the writer and every reader with its state
   and a Build menu (renderFileConnections fills .repro-file-connections). The
   recorded and current evidence comes from explain on a live server
   (reproFileEvidence). */
function reproFileFreshnessHTML(f,groups,detailsOpen) {
  var row = groups.unknown.row;
  var note = row && !row.online_only && !reproAbsentExternal(f.logical) ? 'This computer can’t verify this file.' : '';
  if (groups.changed.length>1 && groups.changed.length===f.readers.length) note='This file differs from the version used by each step.';
  return '<section class="repro-detail-section repro-freshness"><h3 class="reader-section-title">Steps and checks</h3>'+(note?'<p class="repro-hint">'+note+'</p>':'')
    +'<div class="repro-file-connections"></div>'+(window.STANDALONE?'':reproDisclosure('file-evidence','Technical details','<div class="rp-fresh-evidence">Loading…</div>',detailsOpen,true))+'</section>';
}
/* Escaped *text* with each declared step name in it as a step link: explain's
   source labels name lock entries by step. */
function reproLinkStepNames(text){
  var names=workspaceStepIndex().state;
  return String(text||'').split(/([A-Za-z0-9_.-]+)/).map(function(part,i){return i%2&&Object.prototype.hasOwnProperty.call(names,part)?reproStepLink(part):escapeHtml(part);}).join('');
}
/* Explain's answer for a task, step or file, once per target until the next refresh. Only an open section asks. */
var _reproExplainCache = {};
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
/* ── What changed ──
   A folded section on the page of a step, and of a task for all steps inside it:
   each changed file or definition once, where its two versions come from, and its
   lines. A missing file has no second version, so alone it opens no section. *old*
   is the section already on the page. A refresh keeps it, with what it shows, until
   a new answer differs. */
function recordChanges(key, target, steps, old) {
  var statuses = reproStatusIndex(_reproData);
  function changed(step) {
    var entry = statuses[step.name];
    return entry && entry.status !== 'fresh' && (entry.changes || []).some(function(change) { return change.change !== 'missing'; });
  }
  if (!reproActionsOn() || !steps.some(changed)) return null;
  if (old && old._target === target) { if (old.open) fillRecordChanges(old); return old; }
  var holder = document.createElement('div');
  holder.innerHTML = reproDisclosure(key, 'What changed', '<p class="repro-hint" role="status">Loading…</p>');
  var section = holder.firstChild;
  section.classList.add('record-changes');
  section._target = target;
  section.ontoggle = function() { if (section.open) fillRecordChanges(section); };
  section.addEventListener('scroll', function(e) { e.target._top = e.target.scrollTop; }, true);
  return section;
}
/* A box of lines loses its scroll position when the section moves. */
function placeRecordChanges(section, anchor) {
  anchor.after(section);
  section.querySelectorAll('.repro-log').forEach(function(lines) { lines.scrollTop = lines._top || 0; });
}
function fillRecordChanges(section) {
  var ask = section._ask = reproExplainFetch(section._target, true);
  ask.then(recordChangesHTML, function(e) { return '<p class="repro-hint">' + escapeHtml(e.message) + '</p>'; }).then(function(html) {
    if (section._ask !== ask || section._html === html) return;
    section._html = html;
    section.lastElementChild.innerHTML = html;
  });
}
function recordChangesHTML(result) {
  var statuses = reproStatusIndex(_reproData), whole = result.kind === 'task';
  function part(title, rows) { return rows.length ? '<section><h4>' + escapeHtml(title) + '</h4><ul>' + rows.join('') + '</ul></section>' : ''; }
  var groups = (result.groups || []).map(function(group) {
    /* Steps that read the same two versions of a file share its row. */
    var files = new Map();
    group.rows.forEach(function(row) {
      var key = JSON.stringify([row.node, row.kind, row.recorded, row.current, row.evidence]);
      if (files.has(key)) files.get(key).steps.push(row.step); else files.set(key, { row: row, steps: [row.step] });
    });
    return { title: group.hint || group.cause, files: Array.from(files.values()) };
  });
  var only = groups.reduce(function(sum, group) { return sum + group.files.length; }, 0) === 1;
  var html = groups.map(function(group) { return part(group.title, group.files.map(function(file) {
    var row = file.row, role = { dependency: 'input', boundary: 'saved input', spec: '' }[row.kind] ?? row.kind;
    return '<li>' + (row.kind === 'spec' ? 'Step definition' : reproFileLink(row.node))
      + (role || whole ? ' <span class="repro-hint">' + escapeHtml([role, whole ? 'of' : ''].filter(Boolean).join(' ')) + '</span>' : '')
      + (whole ? ' ' + file.steps.map(function(name) { return reproStepLink(name); }).join(' ') : '')
      + (row.evidence ? '<div class="version-evidence">' + reproLinkStepNames(row.evidence) + '</div>' : '')
      + (row.diff ? '<details' + (only ? ' open' : '') + '><summary class="reader-disclosure">Changed lines</summary><pre class="repro-log">' + escapeHtml(row.diff) + '</pre></details>' : '') + '</li>';
  })); }).join('');
  if (whole) html += part('Steps that are not fresh for another reason', (result.steps || []).filter(function(step) {
    return step.status !== 'fresh' && (!step.rows.length || step.status === 'failed' || step.unwritten?.length);
  }).map(function(step) { return '<li>' + reproStepLink(step.name) + reproCausesHTML(statuses[step.name] || step, false, statuses) + '</li>'; }))
    + part('Errors in the steps', (result.errors || []).map(function(finding) { return '<li>' + escapeHtml(finding.message) + '</li>'; }));
  return html || '<p class="repro-hint">No file differences to show.</p>';
}
/* A hash as the CLI prints it: the digest's first eight characters. */
function reproShortHash(value){return value==null?'—':String(value).replace(/^(saved-input|dir):/,'').split(':')[0].slice(0,8);}
/* Fill the Steps and checks section's evidence from explain: the current bytes and
   their source, and each recorded hash that differs from them. */
function reproFileEvidence(host, f) {
  var box=host.querySelector('.rp-fresh-evidence');
  reproExplainFetch(f.logical,false).then(function(result){
    if(!box.isConnected||host.dataset.file!==f.logical)return;
    var what=f.sidecar?'Verification file':'Current bytes';
    var now=result.here?what+' unavailable here ('+escapeHtml(result.here)+').'
      :result.current==null?(f.sidecar?'Verification file missing here.':'Not on disk here.')
      :what+' <code>'+escapeHtml(reproShortHash(result.current))+'</code> · '+reproLinkStepNames(result.current_evidence);
    var rows=(result.rows||[]).map(function(row){
      return '<li>'+reproStepLink(row.step)+' recorded <code>'+escapeHtml(reproShortHash(row.recorded))+'</code> as its '+escapeHtml({dependency:'input'}[row.kind]||row.kind)+'<div class="version-evidence">'+reproLinkStepNames(row.evidence)+'</div></li>';
    }).join('');
    box.innerHTML='<p>'+now+'</p>'+(rows?'<ul class="rp-fresh-recorded">'+rows+'</ul>':result.current!=null?'<p class="repro-hint">No differing hashes recorded.</p>':'');
  }).catch(function(e){if(box.isConnected)box.innerHTML='<p class="repro-hint">'+escapeHtml(e.message)+'</p>';});
}
function savedInputsHTML(files, task) {
  return '<ul class="repro-files">' + files.map(function(file) {
    var logical=file.logical, resolved=file.resolved||logical;
    var slash=logical.lastIndexOf('/'), leaf=logical.slice(slash+1), dir=logical.slice(0,slash+1);
    var attrs=reproFileLinkAttrs(resolved,task);
    var name=escapeHtml(leaf||logical);
    var link=attrs?'<a'+attrs+(!window.STANDALONE?' data-peek="'+escapeAttr(resolved)+'"':'')+'>'+name+'</a>':name;
    return '<li><div class="repro-file-name">'+link+'</div>'+(dir?'<div class="repro-file-dir">'+escapeHtml(dir)+'</div>':'')
      +'<div class="repro-file-note">'+escapeHtml(file.provenance+' · '+file.producer)+'</div></li>';
  }).join('')+'</ul>';
}
/* A collapsible reader section, or with *sub* a disclosure inside one. */
function reproDisclosure(key, label, content, open, sub) {
  return '<details class="repro-disclosure" data-detail-section="'+key+'"'+(open?' open':'')+'><summary class="'+(sub?'reader-disclosure':'reader-section-title')+'">'+label+'</summary><div class="repro-disclosure-body">'+content+'</div></details>';
}
function reproRowInfo(entry,role) {
  var changes=reproChangedFiles(entry,role), online=Object.create(null);
  (entry?.files||[]).forEach(function(row){
    if (row.role===role && row.online_only) online[row.node]=row;
  });
  return function(item) {
    var path=role==='output'?item.path:item, f=reproFiles()[path.logical];
    var node=f?.record||path.logical;
    return {path:path, change:changes[node], online:online[node],
      note:item.sidecar?'State checked through '+item.sidecar.logical:''};
  };
}
/* A refresh keeps the focus where it was in the open step, or on the step's name when that control is gone. */
function renderReproDetail(name) {
  var host=document.getElementById('repro-detail'),held=host&&host.dataset.step&&host.contains(document.activeElement)&&document.activeElement;
  var step=held&&host.dataset.step,again=function(el){return el.dataset.rpAction&&host.querySelector('[data-rp-action="'+el.dataset.rpAction+'"]'+(el.dataset.value!=null?'[data-value="'+CSS.escape(el.dataset.value)+'"]':''));};
  drawReproDetail(name);
  if(held&&document.activeElement!==held&&host.dataset.step===step)(held.isConnected?held:again(held)||host.querySelector('.reader-title'))?.focus({preventScroll:true});
  var panel=host&&document.getElementById('rp-build-menu'),chip=panel&&!panel._anchor.isConnected&&again(panel._anchor);
  if(chip){panel._anchor=chip;chip.setAttribute('aria-expanded','true');reproPlacePanel(panel);}
  reproPaintBanner();
}
function drawReproDetail(name) {
  var host=document.getElementById('repro-detail');
  if(!host)return;
  var files=_reproFile&&reproFiles();
  if(files&&!files[_reproFile]){_reproFile='';_fileOverview=null;history.replaceState(history.state,'',reproHash());}
  else if(files&&!_reproInspectorClosed){renderReproFile(host);return;}
  if (host.dataset.file) releaseReaderPreview(host.querySelector('.repro-file-preview'));
  host.removeAttribute('data-file');
  var step=_reproData&&workspaceStepIndex().byName[name];
  var visible=!!step&&!_reproInspectorClosed;
  document.getElementById('task-preview').classList.toggle('step-reading',visible);
  var crumb=!activeArtifactPath&&document.querySelector('#crumbs .crumb.active');if(crumb)crumb.disabled=!visible;
  if(!visible){host.innerHTML='';host.removeAttribute('data-step');reproReaderBack('');return;}
  var same=host.dataset.step===name, opened=new Set(Array.from(host.querySelectorAll('details[open]')).map(function(el){return el.dataset.detailSection;}));
  var entry=reproStatusIndex(_reproData)[name];
  var ch=reproChannels(entry,step.kind==='check');
  var external={};(_reproData.graph.external_inputs||[]).filter(function(e){return (e.consumers||[]).indexOf(name)!==-1;}).forEach(function(e){external[e.logical]=e;});
  var inputs=(step.deps||[]).map(reproRowInfo(entry,'dependency'));
  inputs.forEach(function(info){
    var d=info.path;
    var origins=(step.dependency_origins&&step.dependency_origins[d.logical]||[]).map(function(o){return typeof o==='string'?o:({declared:'Declared input',script:'Script',include:'Included source',environment:'Environment'}[o.kind]||o.kind)+(o.via?' via '+o.via:'');});
    if(external[d.logical])origins.push(reproSourceName(d.logical)+(info.online?'':external[d.logical].exists?' · available':' · missing'));
    info.note=origins.join(' · ');
  });
  var outs=(step.outs||[]).map(reproRowInfo(entry,'output'));
  var focused=_fileOverview&&_fileOverview.focus;
  if(focused&&!reproFiles()[focused])focused='';
  if(focused){
    var focusFile=reproFiles()[focused];
    var relatedFile=function(path){return path===focused||focusFile.matches.includes(path)||reproFiles()[path].matches.includes(focused);};
    inputs.concat(outs).forEach(i => { i.selected=relatedFile(i.path.logical); });
  }
  var index=reproFiles();
  function rows(list,side) {
    return '<div class="repro-file-rows">'+reproFileList(list, i=>i.path.logical,
      i=>reproPortHTML(index[i.path.logical],side,false,i),
      {limit:side==='out'?3:0, section:'outputs', opened:opened, keep:(i,path)=>reproKeepFile(path,i)})+'</div>';
  }
  var evidence='',own='';
  var files=inputs.concat(outs),origins=files.filter(i=>i.note);
  if(files.some(i=>i.online))evidence+='<p>Before downloading, read <code>references/online-only-files.md</code> in the superRA:reproducibility skill.</p>';
  if(origins.length)evidence+='<h4>File sources</h4><ul>'+origins.map(i=>'<li>'+reproFileLink(i.path.logical)+' · '+escapeHtml(i.note)+'</li>').join('')+'</ul>';
  /* The runner's own words, unless the state, the causes or the acceptance already say it. */
  var why=(entry&&(entry.local_reason||entry.reason)||'').replace('reviewed baseline','accepted');
  if(why&&['nothing changed','accepted','never built'].indexOf(why)<0)evidence+='<h4>Run status</h4><pre class="repro-log">'+escapeHtml(why)+'</pre>';
  if(ch.state==='affected'&&ch.own==='fresh')own='<p class="repro-own-line">Nothing here has changed.</p>';
  if(entry?.unwritten?.length)own='<p class="repro-own-line">'+(entry.unwritten.length===1?'The file':'These files')+' may come from an earlier version of the code or data. There are four ways out:</p><ul class="rp-causes" data-unwritten-exits>'
    +'<li>Correct the script so that it writes the file.</li><li>Take the file off the outputs of this step, if the script no longer makes it.</li>'
    +'<li>Accept the result with a reason, if the file is right as it is.</li><li>Add <code>may_skip: true</code> to that output, if the program skips an unchanged file on purpose.</li></ul>';
  if(entry&&entry.boundary_inputs&&entry.boundary_inputs.length)evidence+='<h4>Saved inputs</h4>'+savedInputsHTML(entry.boundary_inputs,step.task);
  if(entry&&entry.acceptance)evidence+='<h4>Accepted</h4><p>'+escapeHtml(entry.acceptance.reason||'Kept without a run')+'</p>';
  /* The recorded time is of the last run that finished, which a failed or stopped run is not. */
  var ended=entry&&{failed:'failed',stopped:'stopped'}[entry.last_outcome];
  if(entry&&entry.last_run)evidence+='<p>Last run: '+escapeHtml(new Date(entry.last_run*1000).toLocaleString())+(ended?' · '+ended:entry.duration!=null?' · '+reproDuration(entry.duration):'')+'</p>';
  if(entry&&entry.duration!=null&&(ended||!entry.last_run))evidence+='<p>Time of the last run that finished: '+reproDuration(entry.duration)+'</p>';
  var log=entry&&entry.log_tail?'<pre class="repro-log">'+escapeHtml(entry.log_tail)+'</pre>':'', failed=log&&ch.own==='failed';
  if(log&&!failed)evidence+='<h4>Run log</h4>'+log;
  var command=step.cmd||step.cmd_logical||'', declared=step.cmd_logical||command;
  var code=escapeHtml(command);if(window.hljs&&hljs.getLanguage('bash'))code=hljs.highlight(command,{language:'bash',ignoreIllegals:true}).value;
  host.dataset.step=name;host.dataset.state=ch.state;
  reproReaderBack(focused?readerButton('← Back to file','back-to-file'):readerButton('← Back to task','task',step.task));
  var changes=recordChanges('changes',reproStepTarget(step),[step],host.querySelector('.record-changes'));
  host.innerHTML='<article class="repro-detail">'
    +readerHeadHTML(step.kind==='check'?'Check':'Step',reproStepTitle(name),name,readerStepState(ch),{task:step.task,cls:'repro-detail-head',titleCls:'repro-detail-title',slugCls:'repro-detail-name',
      after:stepDescription(step)+(focused?'<p class="rp-file-context">'+(focusFile.producers.includes(name)?'Output:':'Input:')+' '+reproFileLink(focused,'back-to-file','',focused)+'</p>':'')+'<div class="repro-status-line">'+reproCausesHTML(entry)+'</div>'+own})
    +'<div class="reader-actions repro-detail-actions">'+readerButton('View declaration','declaration')+readerDependencyButtons(focused?'file-downstream':'lineage-step',name)
    +readerButton('Copy command','copy-command')+reproStepActions(step,entry,ch)+'<span class="repro-copy-status" role="status"></span></div>'
    +(failed?'<section class="repro-detail-section" data-run-log><h3 class="reader-section-title">Run log</h3>'+log+'</section>':'')
    +'<section class="repro-detail-section"><h3 class="reader-section-title">Command</h3><p class="repro-hint">Run from the project directory.</p><pre class="repro-command"><code class="hljs language-bash">'+code+'</code></pre>'
    +(declared!==command?reproDisclosure('declared','Declared command','<pre class="repro-command"><code>'+escapeHtml(declared)+'</code></pre>',opened.has('declared'),true):'')+'</section>'
    +'<section class="repro-detail-section" data-outputs><h3 class="reader-section-title" tabindex="-1">Outputs <span class="reader-count">'+outs.length+'</span></h3>'+reproOnlineSummary(outs)+(outs.length?rows(outs,'out'):'<p class="repro-hint">No files declared.</p>')+'</section>'
    +(step.unlisted?'<section class="repro-detail-section" data-unlisted><h3 class="reader-section-title">Code this step does not list <span class="reader-count">'+step.unlisted.length+'</span></h3>'
      +'<p class="repro-hint">superRA does not notice a change in '+(step.unlisted.length===1?'this file. Add the line':'these files. Add each line')+' to the step’s <code>deps</code>, or to <code>ignored_deps</code> if the file cannot change the result.</p>'
      +reproFoldedList(step.unlisted.map(f=>'<code>- '+escapeHtml(f.path)+'</code> '+(f.loaded_by?'loaded by <code>'+escapeHtml(f.loaded_by)+'</code>':'run by the command')))+'</section>':'')
    +reproDisclosure('inputs','Inputs <span class="reader-count">'+inputs.length+'</span>'+(inputs.some(function(i){return i.online;})?' <span class="repro-cloud-tag">'+REPRO_CLOUD_HTML+' online-only</span>':''),reproOnlineSummary(inputs)+(inputs.length?rows(inputs,'in'):'<p class="repro-hint">No files declared.</p>'),opened.has('inputs')||(!same&&inputs.some(i=>reproKeepFile(i.path.logical,i))))
    +(Object.keys(step.params||{}).length?reproDisclosure('params','Parameters','<dl class="repro-params">'+Object.keys(step.params).map(function(key){return reproDetailRow(escapeHtml(key),'<code>'+escapeHtml(JSON.stringify(step.params[key]))+'</code>');}).join('')+'</dl>',opened.has('params')):'')
    +(evidence?reproDisclosure('evidence','Run & evidence',evidence,same&&opened.has('evidence')):'')+'</article>';
  if(changes)placeRecordChanges(changes,host.querySelector('.reader-actions'));
  if(failed){var end=host.querySelector('[data-run-log] pre');end.scrollTop=end.scrollHeight;}  // the error is at the end
}
async function reproCopyCommand(button) {
  var step=_reproData&&workspaceStepIndex().byName[_reproSelected];if(!step)return;
  var message=document.querySelector('#repro-detail .repro-copy-status');
  try{await navigator.clipboard.writeText(step.cmd||step.cmd_logical||'');button.textContent='Copied';if(message)message.textContent='Command copied.';}
  catch(e){if(message)message.textContent='Could not copy. Select the command text to copy it.';}
}

function reproDetailRow(label, valueHtml) {
  return '<dt>' + label + '</dt><dd>' + valueHtml + '</dd>';
}

/* Open the Reproduction view on one step — the target of a task-page step row.
   A step the current scope hides widens the scope rather than landing on
   a canvas the step is not on. */
function revealReproStep(name, owner) {
  var wt=ACTIVE_WT;
  return loadReproData(false).then(function(data){
    if(wt!==ACTIVE_WT||data!==_reproData)return;
    var step=workspaceStepIndex().byName[name];
    if(!step||(owner!==undefined&&step.task!==owner)){
      _reproNotice='Step '+name+' is not declared'+(owner!==undefined?' in '+reproTaskTitle(owner):' in this project')+'.';
      if(currentView!=='reproduction')showView('reproduction');
      drawReproView(document.getElementById('view-reproduction'),data);return;
    }
    if(leaveFileNeighborhood()&&currentView==='reproduction'&&_reproReaderClosed)reproSetReader(true);
    _reproInspectorClosed=false;reproRevealOwner(step.task);
    selectReproStep(name);
    if(currentView==='reproduction'){drawReproView(document.getElementById('view-reproduction'),data);reproBringSelectionIntoView();}
  });
}

/* A step's file list is local to its declaration, unlike task Connections
   which counts only files crossing the subtree boundary. */
function stepCardFiles(step, side, entry, folders) {
  var inputs = side === 'inputs', list = (inputs ? step.deps : step.outs) || [];
  if (!list.length) return '';
  function path(item) { return (inputs ? item : item.path).logical; }
  var info = reproRowInfo(entry, inputs ? 'dependency' : 'output');
  return '<div class="step-files"><div class="step-files-label">' + (inputs ? 'Inputs' : 'Outputs')
    + '</div><div class="step-list">'
    + reproFileList(list, path, item => readerFileButton(reproFiles()[path(item)], info(item), true, folders),
      {limit:3, section:step.name+'-'+side, keep:(item,p) => reproKeepFile(p,info(item)),
       group: (type,label,html) => '<div class="step-group"><div class="file-type-label">'+label+'</div><div class="step-items">'+html+'</div></div>'})
    + '</div></div>';
}
/* Compact cards share the same two rows, whether alone or grouped.
   Record identifiers stay on the action. Only the label is for display. */
function taskCardButton(path, grouped = false) {
  var status = reproTaskStatus(path), title = workspaceTaskTitle(path);
  var cls = grouped ? 'fn-task' : 'rp-subtask record-card';
  return '<button type="button" class="record-row record-task ' + cls + '" data-rp-action="task" data-value="' + escapeAttr(path) + '" data-status="' + escapeAttr(status) + '">'
    + '<span class="record-kind">Task</span>' + reproTaskMark()
    + '<span class="record-title">' + escapeHtml(title) + '</span>'
    + (status ? '<span class="record-state"><span class="badge badge-' + escapeAttr(status) + '">' + escapeHtml(status) + '</span>' + taskCountsHTML(path) + '</span>' : '') + '</button>';
}
function stepCardButton(step, ch, {grouped = false, selected = false, time = null} = {}) {
  var name = escapeAttr(step.name), check = step.kind === 'check';
  var label = step.title ? '<span class="record-title step-title">' + escapeHtml(step.title) + '</span>'
    : '<code class="record-title ref-name">' + escapeHtml(step.name) + '</code>';
  return '<button type="button" class="record-row record-step repro-step-name ref-step' + (grouped ? ' fn-step' : '') + '"'
    + (grouped ? ' data-rp-action="file-step" aria-pressed="' + selected + '"' : ' data-rp-action="related" data-step="' + name + '"')
    + ' data-value="' + name + '" data-state="' + ch.state + '" ' + (grouped ? recordNoteName('step', step.name) : 'title') + '="' + name + ' · ' + escapeAttr(ch.label) + '">'
    + '<span class="record-kind">' + (check ? 'Check' : 'Step') + '</span>' + reproStepMark(ch.state, check) + label
    + '<span class="repro-step-state ' + ch.cls + '">' + escapeHtml(ch.label) + reproTimeHTML(time) + '</span></button>';
}
function stepCardHTML(step, statuses) {
  var entry = statuses[step.name], check = step.kind === 'check', ch = reproChannels(entry, check);
  var name = escapeAttr(step.name), command = step.cmd_logical || step.cmd;
  var inputs = (step.deps || []).length, outputs = (step.outs || []).length;
  var room = inputs > outputs * 1.5 ? 'inputs' : outputs > inputs * 1.5 ? 'outputs' : 'even';
  var folders = reproFileFolders((step.deps || []).map(f => f.logical).concat((step.outs || []).map(f => f.path.logical)));
  var files = stepCardFiles(step, 'inputs', entry, folders) + stepCardFiles(step, 'outputs', entry, folders);
  return '<article class="record-card step-card ' + ch.cls + (check ? ' is-check' : '') + '" id="step-' + name + '">'
    + '<div class="step-lead">' + stepCardButton(step, ch, {time: entry && ch.state !== 'running' ? entry.duration : null})
    + (command ? '<details class="step-run" data-reader-section="command-' + name + '"><summary class="reader-btn">Command</summary>'
        + '<pre class="step-command"><code>' + escapeHtml(command) + '</code></pre></details>' : '')
    + readerButton('Show in graph', 'locate-step', step.name, 'Show ' + workspaceStepLabel(step.name) + ' in task graph') + '</div>'
    + '<div class="step-card-body">' + stepDescription(step)
    + (stepUnchanged(entry) ? '' : reproCausesHTML(entry, false, statuses))
    + (files ? '<div class="step-io" data-room="' + room + '">' + files + '</div>' : '') + '</div></article>';
}
/* The reader owns a single graph. Restrict the projection before grouping or
   laying anything out, keeping the original file index for boundary evidence. */
function taskProjection(data, path) {
  var graph = data.graph, deps = graph.dependencies || {}, index = workspaceStepIndex();
  var steps = (graph.steps || []).filter(function(s) { return reproWithin(s.task, path); });
  var inside = new Set(steps.map(function(s) { return s.name; }));
  function child(p) { return p !== path && reproWithin(p, path) && index.under.has(p); }
  return {
    steps: steps,
    step_edges: (graph.step_edges || []).filter(function(e) { return inside.has(e.from) && inside.has(e.to); }),
    dependencies: {
      tasks: (deps.tasks || []).filter(function(t) { return child(t.path); }),
      logical: (deps.logical || []).filter(function(e) { return child(e.from) && child(e.to); })
    },
    findings: (graph.findings || []).filter(function(f) { return f.task_path === path || child(f.task_path); })
  };
}

/* *before* is the same task on the page before a save. Its graph and its changes move to the new one, as the reader left them. */
function renderTaskGraph(owner, data, before) {
  if (!owner || !owner.isConnected || owner._wt !== ACTIVE_WT || window.DOC_MODE) return;
  var path = owner.dataset.path, count = data && workspaceStepIndex().under.get(path)?.length;
  var legacy = owner.querySelector(':scope > [data-section="Reproduction"] > .section-toggle .section-label');
  if (legacy) legacy.textContent = count ? 'Step declarations' : REPRO_SECTION;
  function held(part) { return owner.querySelector(':scope > ' + part) || before?.querySelector(':scope > ' + part); }
  var details = held('.task-graph'), old = held('.record-changes');
  if (!count) { details?.remove(); old?.remove(); return; }
  if (!details) {
    details = document.createElement('details');
    details.className = 'task-graph';
    details.dataset.readerSection = 'task-graph';
    details.innerHTML = '<summary class="reader-section-title">Reproduction <span class="reader-count"></span></summary>'
      + '<task-graph-view></task-graph-view>';
    var key = 'task-graph:' + JSON.stringify([location.pathname, ACTIVE_WT, path]), saved;
    try { saved = localStorage.getItem(key); } catch (_) {}
    details.open = saved == null ? count > 1 && count <= 6 : saved === 'open';
    var view = details.lastElementChild;
    details.ontoggle = function() {
      if (details.isConnected && details.open !== view.initialOpen) {
        try { localStorage.setItem(key, details.open ? 'open' : 'closed'); } catch (_) {}
        view.initialOpen = details.open;
      }
    };
    view.initialOpen = details.open;
    details.locate = async function(name) {
      // A live refresh can leave the previous card on screen until both
      // payloads arrive. Never focus a step that moved or disappeared.
      if (_reproPending) await _reproPending.catch(() => {});
      if (!details.isConnected || view.data !== _reproData ||
          workspaceStepIndex()?.byName[name]?.task !== path) return;
      details.open = true;
      view.mount();
      view.select(name, true);
      view.querySelector('.repro-stage').scrollIntoView({block:'center'});
    };
  }
  if (details.parentNode !== owner) {
    var objective = owner.querySelector(':scope > [data-section="Objective"]');
    if (objective) objective.after(details); else owner.prepend(details);
  }
  var steps = taskProjection(data, path).steps;
  details.querySelector('.reader-count').textContent = reproCountWords(steps);
  var changes = recordChanges('task-changes', reproTaskTarget(path), steps, old);
  if (old !== changes) old?.remove();
  if (changes && details.nextSibling !== changes) { changes.onclick = onReproClick; placeRecordChanges(changes, details); }
  var scene = details.lastElementChild;
  scene.path = path;
  scene.data = data;
  if (details.open && scene.canvas) scene.draw();
  else if (details.open && scene.inView) scene.mount();
}

customElements.define('task-graph-view', class extends HTMLElement {
  expanded = new Set();
  selected = '';
  connectedCallback() {
    this.visible = new IntersectionObserver(entries => {
      this.inView = entries[entries.length - 1].isIntersecting;
      if (this.isConnected && this.inView && this.parentElement.open) this.mount();
    });
    this.visible.observe(this);
    if (!this.canvas) return;
    this.resize.observe(this.canvas);
    // Out of the page, an open dialog is no longer modal.
    if (this.dialog.open) { this.dialog.open = false; this.dialog.showModal(); }
  }
  disconnectedCallback() {
    this.visible.disconnect();
    if (this.resize) this.resize.disconnect();
    var peek = document.getElementById('file-peek');
    if (peek && this.contains(peek._anchor)) filePeekClose();
  }
  mount() {
    if (!this.data || this.data !== _reproData) return;
    if (this.canvas) { if (this.rendered !== this.data) this.draw(); return; }
    this.innerHTML = '<dialog aria-label="Enlarged task graph"></dialog><div class="task-scene">'
      + '<div class="task-graph-controls">' + readerButton('−','zoom-out',null,'Zoom out')
      + '<span class="task-zoom"></span>' + readerButton('+','zoom-in',null,'Zoom in')
      + readerButton('Fit','fit',null,'Fit task graph') + readerButton('Enlarge','enlarge') + '</div>'
      + '<div class="repro-stage"><div class="repro-canvas" tabindex="0" role="group" aria-label="Task graph. Drag or use arrow keys to pan. Pinch, Ctrl-scroll or use plus and minus to zoom. Zero fits.">'
      + '<div class="repro-plot"></div></div></div><div id="local-step-files" class="task-evidence" aria-live="polite"></div></div>';
    var dialog = this.querySelector('dialog'), scene = this.querySelector('.task-scene');
    this.dialog = dialog;
    this.canvas = scene.querySelector('.repro-canvas');
    this.plot = scene.querySelector('.repro-plot');
    this.evidence = scene.querySelector('.task-evidence');
    this.viewport = {x:0, y:0, zoom:1};
    dialog.onclose = () => {
      if (!this.isConnected) return;
      this.append(scene);
      scene.querySelector('[data-rp-action=enlarge]').textContent = 'Enlarge';
      if (document.activeElement === document.body) scene.querySelector('[data-rp-action=enlarge]').focus({preventScroll:true});
    };
    this.onclick = e => this.activate(e);
    this.onkeydown = e => {
      if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('.rp-wire')) this.activate(e);
      if (e.key === 'Escape' && !dialog.open && (this.selected || this.edge)) {
        this.select('');
        this.canvas.focus({preventScroll:true});
      }
    };
    this.canvas.onfocusin = e => {
      var wire = e.target.closest('.rp-wire');
      reproHighlightEdge(this.canvas, wire);
      var node = e.target.closest('[data-node-id]');
      if (node && e.target.matches(':focus-visible')) this.center(node.dataset.nodeId);
    };
    this.canvas.onfocusout = () => reproHighlightEdge(this.canvas, null);
    this.canvas.onpointerover = e => reproHighlightEdge(this.canvas, e.target.closest('.rp-wire'));
    this.canvas.onpointerout = () => reproHighlightEdge(this.canvas, this.canvas.querySelector('.rp-wire:focus'));
    reproBindViewport(this, this);
    this.draw();
    this.resize = new ResizeObserver(() => {
      if (!this.isConnected || this.data !== _reproData || !this.canvas.clientWidth) return;
      if (this.rendered !== this.data || this.layout.model.vertical !== (this.canvas.clientWidth < 590)) this.draw();
      var size = [this.canvas.clientWidth, this.canvas.clientHeight].join('/');
      if (this.size !== size) { this.size = size; this.fit(true); }
    });
    this.resize.observe(this.canvas);
  }
  draw() {
    var graph = this.rendered === this.data ? this.graph : taskProjection(this.data, this.path);
    var project = reproProject(graph);
    var model = reproHierarchy(graph, {root:this.path, expanded:this.expanded}, project);
    model.local = true;
    model.vertical = this.canvas.clientWidth < 590;
    reproMeasureCards(model, reproStatusIndex(this.data), this);
    this.plot.classList.toggle('is-vertical', model.vertical);
    var signature = JSON.stringify([model.vertical, model.nodes.map(n => [n.id,n.parent,n.expanded,n.children.length ? n.html : n.need]), model.edges]);
    var changed = signature !== this.signature;
    if (changed) this.layout = reproLayoutCards(model);
    this.layout.model = model;
    this.signature = signature;
    this.rendered = this.data;
    this.graph = graph;
    var focused = this.contains(document.activeElement) && document.activeElement;
    this.style.setProperty('--scene-height', this.layout.height + 4 + 'px');
    this.plot.style.width = this.layout.width + 'px';
    this.plot.style.height = this.layout.height + 'px';
    if (model.reps[this.selected] !== this.selected) this.selected = '';
    this.plot.innerHTML = reproGraphHTML(this.layout, reproStatusIndex(this.data), this);
    this.select(this.selected, false,
      this.edge && this.plot.querySelector('#' + CSS.escape(this.edge)));
    if (changed) this.fit(true);
    if (focused && !focused.isConnected)
      this.control(focused.dataset.rpAction, focused.dataset.value, focused.id)?.focus({preventScroll:true});
  }
  transform() {
    var v = this.viewport;
    this.plot.style.transform = 'translate(' + v.x + 'px,' + v.y + 'px) scale(' + v.zoom + ')';
    this.plot.classList.toggle('is-zoomed-out', v.zoom < .55);
    this.querySelector('.task-zoom').textContent = Math.round(v.zoom * 100) + '%';
  }
  fit(opening) {
    var w = this.canvas.clientWidth, h = this.canvas.clientHeight, lay = this.layout;
    if (!w || !h) return;
    var z = Math.min(1, w / lay.width, h / lay.height);
    if (opening) z = Math.max(.71, z);
    this.viewport = {zoom:z, x:Math.max(0, (w - lay.width * z)/2), y:Math.max(0, (h - lay.height * z)/2)};
    if (opening && this.selected) this.center(); else this.transform();
  }
  center(id) {
    var p = this.layout.pos[id || this.selected];
    if (!p) { this.fit(); return; }
    var v = this.viewport;
    function axis(size, extent, middle) {
      var room = size - extent*v.zoom;
      return room >= 0 ? room/2 : Math.min(0, Math.max(room, size/2 - middle*v.zoom));
    }
    v.x = axis(this.canvas.clientWidth, this.layout.width, p.x + Math.min(p.width,260)/2);
    v.y = axis(this.canvas.clientHeight, this.layout.height, p.y + Math.min(p.height,108)/2);
    this.transform();
  }
  select(name, focus, wire) {
    this.selected = name;
    this.edge = wire && wire.id;
    this.plot.querySelectorAll('.rp-wire').forEach(w => w.setAttribute('aria-pressed', w === wire));
    reproHighlightEdge(this.canvas, wire);
    this.plot.querySelectorAll('.repro-node').forEach(n => {
      n.classList.toggle('is-selected', n.dataset.step === name);
      n.setAttribute('aria-pressed', n.dataset.step === name);
    });
    if (wire) {
      var edge = this.layout.edges[Number(wire.dataset.value)];
      this.evidence.innerHTML = '<strong>' + escapeHtml(reproEdgeLabel(this.layout,edge)) + '</strong>'
        + readerButton('Close','clear') + reproEdgeFilesHTML(edge.evidence);
      return;
    }
    var step = name && workspaceStepIndex().byName[name], files = reproFiles();
    var owner = step ? {ins:(step.deps || []).map(d => d.logical), outs:(step.outs || []).map(o => o.path.logical)}
      : reproBoundaryFiles(this.graph.steps, this.path);
    var heading = step ? reproStepLink(name) + readerButton('Show step card','show-card',name)
      + readerButton('Clear','clear') : '';
    this.evidence.innerHTML = heading + ['ins','outs'].map(side => {
      var list = owner[side];
      if (!list.length) return '';
      var label = side === 'ins' ? 'Inputs' : 'Outputs';
      return '<details><summary class="reader-disclosure">' + label + ' · ' + list.length + '</summary>'
        + reproFileList(list, p=>p, path=>readerFileButton(files[path], {}, true)) + '</details>';
    }).join('');
    if (focus) {
      this.viewport.zoom = Math.max(.85,this.viewport.zoom);
      this.center();
      this.plot.querySelector('.is-selected')?.focus({preventScroll:true});
    }
  }
  activate(e) {
    var button = e.target.closest('[data-rp-action]');
    if (!button) return;
    e.preventDefault();
    this.act(button.dataset.rpAction, button.dataset.value, button.id);
  }
  /* The same control in the current drawing. A connection's value is only its position, so its id comes first. */
  control(action, value, id) {
    if (id) return this.querySelector('#' + CSS.escape(id));
    var same = Array.from(this.querySelectorAll('[data-rp-action]'))
      .filter(b => b.dataset.rpAction === action && b.dataset.value === value);
    return same.find(b => b.tabIndex >= 0) || same[0];  // a task's title, not the header row around it
  }
  act(action, value, id) {
    var button = this.control(action, value, id), c = this.canvas;
    if (!button) return;
    if (action === 'select') this.select(value === this.selected ? '' : value);
    else if (action === 'edge') this.select('',false,button);
    else if (action === 'clear') { this.select(''); c.focus({preventScroll:true}); }
    else if (action === 'fold') {
      if (this.expanded.has(value)) this.expanded.delete(value); else this.expanded.add(value);
      this.draw();
      this.center('task:' + value);
      this.plot.querySelector('.rp-task-fold[data-value="' + CSS.escape(value) + '"]').focus({preventScroll:true});
    } else if (action === 'fit') this.fit();
    else if (action === 'zoom-in' || action === 'zoom-out')
      reproZoomAt(c, this.viewport.zoom * (action === 'zoom-in' ? 1.25 : .8), c.clientWidth/2, c.clientHeight/2, this);
    else if (action === 'enlarge') {
      if (this.dialog.open) { this.dialog.close(); return; }
      button.textContent = 'Close';
      this.dialog.append(this.querySelector('.task-scene'));
      this.dialog.showModal();
      button.focus();
    } else {
      if (this.dialog.open) this.dialog.close();
      if (action === 'show-card') showStepCard(workspaceStepIndex().byName[value]);
      else if (action === 'related') revealReproStep(value);
      else if (action === 'file-open') inspectFile(value, false);
      else if (action === 'task' || action === 'finding') reproFollowTask(value);
    }
  }
});

function stepSection(owner, step) {
  if (step.details_index == null) return owner.querySelector(':scope > [data-section="Reproduction"]');
  return Array.from(owner.querySelectorAll(':scope > [data-repro-start]')).reverse()
    .find(section => Number(section.dataset.reproStart) <= step.details_index);
}

async function showStepCard(step) {
  if (activePath !== step.task) {
    await reproFollowTask(step.task);
  }
  var owner = document.querySelector('#active-node .active-node-body');
  if (!owner || owner._wt !== ACTIVE_WT || owner.dataset.path !== step.task) return;
  var section = stepSection(owner, step);
  if (!section) return;
  var card = document.getElementById('step-' + step.name);
  taskOutline.reveal(card || section.querySelector('.section-toggle'));
  if (card) card.querySelector('.repro-step-name').focus({preventScroll:true});
  (card || section).scrollIntoView({block:'center'});
}

/* Move each original commentable block intact. An invalid declaration or
   missing graph always leaves the author's source readable. */
function renderReproCards(renderedMd, taskPath) {
  var section = renderedMd.closest('[data-section]'), legacy = section.dataset.section === REPRO_SECTION;
  var index = workspaceStepIndex(), steps = index ? (index.byTask[taskPath] || []).map(n => index.byName[n]) : [];
  var error = _reproData && (_reproData.graph.findings || []).some(f => f.severity === 'error' && f.task_path === taskPath);
  function paint(block, matches, key) {
    var source = block.closest('.repro-source');
    if (!matches.length) {
      if (source) {
        source.classList.remove('has-step-cards');
        source.open = true;
        if (source.previousElementSibling?.matches('.repro-steps')) source.previousElementSibling.remove();
      }
      return;
    }
    if (!source) {
      source = document.createElement('details');
      source.className = 'repro-source';
      source.dataset.readerSection = key;
      source.innerHTML = '<summary class="reader-disclosure">YAML declaration</summary>';
      block.before(source);
      source.append(block);
      source.open = !!block.querySelector('.comment-thread, .comment-form');
    }
    source.classList.toggle('has-step-cards', !error);
    if (error) source.open = true;
    var host = source.previousElementSibling;
    if (!host || !host.matches('.repro-steps')) {
      host = document.createElement('div');
      host.className = 'repro-steps';
      host.onclick = onReproClick;
      source.before(host);
    }
    var opened = Array.from(host.querySelectorAll('details[open][data-reader-section]')).map(readerSectionKey);
    var statuses = reproStatusIndex(_reproData);
    host.innerHTML = (legacy ? '<h3 class="reader-section-title">Steps <span class="reader-count">' + matches.length + '</span></h3>' : '')
      + matches.map(step => stepCardHTML(step, statuses)).join('');
    host.querySelectorAll('details[data-reader-section]').forEach(function(d) { d.open = opened.includes(readerSectionKey(d)); });
  }
  if (legacy) {
    var block = renderedMd.querySelector('.commentable-block:has(> pre)');
    if (block) paint(block, steps.filter(s => s.details_index == null), 'repro-source');
  } else {
    renderedMd.querySelectorAll('.commentable-block > pre > code[' + reproFenceAttr + ']').forEach(function(code) {
      var i = Number(section.dataset.reproStart) + Number(code.getAttribute(reproFenceAttr));
      paint(code.closest('.commentable-block'), steps.filter(s => s.details_index === i), 'repro-source-' + i);
    });
  }
}

function refreshReproCards() {
  var owner = document.querySelector('#active-node .active-node-body');
  if (!owner || owner._wt !== ACTIVE_WT) return;
  renderTaskGraph(owner, _reproData);
  owner.querySelectorAll(':scope > :is([data-section="Reproduction"],[data-repro-start]) .rendered-md[data-rendered]').forEach(function(el) {
    renderReproCards(el, owner.dataset.path);
  });
}

/* Runner state moved: read the graph and status again and repaint what shows them.
   One read runs at a time. Changes that arrive together, or during a read, share the next. */
var REPRO_GROUP_MS = 300, _reproNext = null;
function onReproUpdated(fromBuild) {
  if (!fromBuild && reproActionsOn()) reproPollBuild();
  reproRetryAccept();
  return _reproNext = _reproNext || reproRefresh();
}
async function reproRefresh() {
  await new Promise(function(done) { setTimeout(done, REPRO_GROUP_MS); });
  while (_reproPending) await _reproPending.catch(function() {});
  _reproNext = null;
  scheduleEmbedWatch();
  _reproExplainCache = {};
  if (currentView === 'reproduction') renderReproView(true);
  else loadReproData(true).then(function(data) {
    if (data !== _reproData) return;
    renderReproDetail(_reproSelected);
    reproReaderControls();
  }).catch(function() {});
  var loading = _reproPending;
  await loading?.catch(function() {  // a load that a newer one follows leaves the page alone
    if (_reproNext || _reproPending && _reproPending !== loading) return;
    _reproData = null;  // the states on the page may no longer hold
    refreshReproCards();
    reproPaintBanner();
  });
}

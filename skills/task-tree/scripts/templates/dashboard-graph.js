/* The graph drawing: layout, file ports and edges, viewport, legend, clicks and
   selection. */

function reproTasks(graph) {
  if (graph.dependencies) return (graph.dependencies.tasks || []).map(function(t) { return t.path; });
  var paths = new Set();
  (graph.tasks || []).forEach(function(t) { paths.add(t.path); });
  (graph.steps || []).forEach(function(s) { var p = s.task; paths.add(p); while (p) { p = parentPath(p); if (p) paths.add(p); } });
  return Array.from(paths).sort();
}

/* Strongly connected groups (Tarjan) over `ids`, with `next[id]` the targets
   of id's edges, in completion order. */
function reproStronglyConnected(ids, next) {
  var index = {}, low = {}, stack = [], onStack = new Set(), groups = [], serial = 0;
  function visit(id) {
    index[id] = low[id] = serial++;
    stack.push(id);
    onStack.add(id);
    next[id].forEach(function(to) {
      if (index[to] === undefined) { visit(to); low[id] = Math.min(low[id], low[to]); }
      else if (onStack.has(to)) low[id] = Math.min(low[id], index[to]);
    });
    if (low[id] !== index[id]) return;
    var group = [], member;
    do { member = stack.pop(); onStack.delete(member); group.push(member); } while (member !== id);
    groups.push(group);
  }
  ids.forEach(function(id) { if (index[id] === undefined) visit(id); });
  return groups;
}
/* Each node on a cycle of `edges`, mapped to a key its cycle's members share. */
function reproCycleMembers(edges) {
  var next = {}, member = {};
  edges.forEach(function(e) { (next[e.from] || (next[e.from] = [])).push(e.to); next[e.to] = next[e.to] || []; });
  reproStronglyConnected(Object.keys(next).sort(), next).forEach(function(group) {
    if (group.length > 1 || next[group[0]].indexOf(group[0]) >= 0) group.forEach(function(id) { member[id] = group[0]; });
  });
  return member;
}

/* Project real endpoints through the nearest folded ancestor. Logical edges
   terminate at task boundaries; file edges retain their exact step evidence.
   Only step cycles and depends_on cycles are marked: a loop that appears only
   once file edges are grouped by task is a view, not an error. *whole* is the
   graph before any filter. */
function reproHierarchy(graph, nav, project, whole) {
  var tasks = {}, children = {}, own = {}, nodes = [], edges = [], reps = {}, taskReps = {};
  var paths = reproTasks(graph), expanded = new Set(nav.expanded || []);
  var logical = graph.dependencies && graph.dependencies.logical || [];
  var stepCycle = reproCycleMembers(project.edges), taskCycle = reproCycleMembers(logical);
  var errors = (graph.findings || []).filter(function(f) { return f.severity === 'error' && typeof f.task_path === 'string'; });
  (graph.dependencies && graph.dependencies.tasks || []).forEach(function(t) { tasks[t.path] = t; });
  paths.forEach(function(p) { tasks[p] = tasks[p] || {path:p, title:reproTaskTitle(p), status:''}; children[p] = []; own[p] = []; });
  paths.forEach(function(p) { var parent = parentPath(p); if (p && children[parent]) children[parent].push(p); });
  project.steps.forEach(function(s) { (own[s.task] || (own[s.task] = [])).push(s); });
  function stepNode(s, parent) {
    var kind = stepCycle[s.name] !== undefined ? 'Step cycle' : '';
    var n = {id:s.name, type:'step', step:s, parent:parent, children:[], cycle:!!kind, cycleKind:kind};
    nodes.push(n); reps[s.name] = s.name;
    return n;
  }
  /* A folded task shows the cycles and declaration errors inside it. */
  function taskMarks(p, folded, descendants) {
    var kind = taskCycle[p] !== undefined ? 'depends_on cycle' : '';
    if (!kind && folded && descendants.some(function(s) { return stepCycle[s.name] !== undefined; })) kind = 'Step cycle';
    if (!kind && folded && paths.some(function(t) { return taskCycle[t] !== undefined && reproWithin(t, p); })) kind = 'depends_on cycle';
    var count = errors.filter(function(f) { return folded ? reproWithin(f.task_path, p) : f.task_path === p; }).length;
    return {cycle:!!kind, cycleKind:kind, errors:count};
  }
  function visit(p, parent) {
    var id = 'task:' + p, descendants = project.steps.filter(function(s) { return reproWithin(s.task,p); });
    var kids = children[p] || [], expandable = kids.length > 0 || (own[p] || []).length > 0;
    var node = Object.assign({id:id, task:p, type:'task', title:tasks[p].title, status:tasks[p].status,
      parent:parent, steps:descendants, expandable:expandable, expanded:expanded.has(p), children:[]},
      taskMarks(p, !(expanded.has(p) && expandable), descendants));
    nodes.push(node); taskReps[p] = id;
    if (node.expanded && node.expandable) {
      (own[p] || []).forEach(function(s) { node.children.push(stepNode(s, id)); });
      kids.forEach(function(c) { node.children.push(visit(c,id)); });
    } else {
      descendants.forEach(function(s) {reps[s.name] = id;});
      paths.forEach(function(c) {if (reproWithin(c,p)) taskReps[c] = id;});
    }
    return node;
  }
  var roots = paths.filter(function(p) { return p && (parentPath(p) === '' || !tasks[parentPath(p)]); }).sort();
  (own[nav.root || ''] || []).forEach(function(s) { stepNode(s, null); });
  if (!roots.length && tasks[''] && !(own[''] || []).length) roots.push('');
  roots.forEach(function(p) { visit(p,null); });
  var bundled = {};
  function edge(from,to,evidence) {
    if (!from || !to || from === to) return;
    var key = JSON.stringify([from,to]);
    if (!bundled[key]) { bundled[key] = {from:from,to:to,evidence:[]}; edges.push(bundled[key]); }
    bundled[key].evidence.push(evidence);
  }
  project.edges.forEach(function(e) { edge(reps[e.from],reps[e.to],e); });
  /* A dashed line is a link with no file behind it, so a declared link the files
     already draw between other cards gets no line of its own. */
  var owner = {}, fileEdges = (whole || graph).step_edges || [];
  ((whole || graph).steps || []).forEach(function(s) { owner[s.name] = s.task; });
  logical.forEach(function(e) {
    var from = taskReps[e.from], to = taskReps[e.to];
    var backed = taskCycle[e.from] === undefined && fileEdges.some(function(r) {
      return owner[r.from] !== undefined && owner[r.to] !== undefined && reproWithin(owner[r.from], e.from) && reproWithin(owner[r.to], e.to);
    });
    if (!backed || bundled[JSON.stringify([from,to])]) edge(from,to,e);
  });
  function onCycle(r) {
    var members = r.kind === 'logical' ? taskCycle : stepCycle;
    return members[r.from] !== undefined && members[r.from] === members[r.to];
  }
  edges.forEach(function(e) {
    e.cycleKind = e.evidence.some(function(r) { return r.kind !== 'logical' && onCycle(r); }) ? 'Step cycle'
      : e.evidence.some(function(r) { return r.kind === 'logical' && onCycle(r); }) ? 'depends_on cycle' : '';
    e.cycle = !!e.cycleKind;
  });
  return {nodes:nodes,edges:edges,reps:reps,taskReps:taskReps};
}

function reproCloseGraphDetail(refocus) {
  var host=document.getElementById('repro-edge-detail');if(!host||!host.firstChild)return;
  var wire=document.getElementById(host.dataset.wire);
  host.replaceChildren();delete host.dataset.wire;
  if(wire){
    wire.setAttribute('aria-pressed','false');
    if(refocus){
      if(_reproReaderCompact)reproSetReader(false);
      wire.focus({preventScroll:true});
    }
  }
}
/* A connection survives graph redraws by its visible endpoint pair. */
function reproShowWire(wire,focus){
  var host=document.getElementById('repro-edge-detail'),layout=_reproLayoutCache.layout;
  var edge=layout.edges[Number(wire.dataset.value)];
  reproCloseGraphDetail(false);
  host.dataset.wire=wire.id;
  wire.setAttribute('aria-pressed','true');
  host.innerHTML=reproButton('Close connection','close-edge')+'<h3 tabindex="-1">'+escapeHtml(reproEdgeLabel(layout,edge))+'</h3>'+reproEdgeFilesHTML(edge.evidence);
  if(focus){
    if(_reproReaderClosed)reproSetReader(true);
    host.querySelector('h3').focus();
  }
  host.onkeydown=function(e){if(e.key==='Escape'){e.preventDefault();reproCloseGraphDetail(true);}};
}
/* Lay out the folded hierarchy. Each expanded task lays out its own children:
   siblings are ranked left to right along their projected edges, grouped into
   bands of connected siblings, and sized bottom-up. Edges then route through
   the gutter beside each card and the track above each band. */
function reproHierarchyLayout(model) {
  /* On narrow readers, transpose rank coordinates after routing. Text
     stays upright, and each expanded group's header stays above its steps. */
  var vertical = model.vertical, pad = vertical ? 10 : 24;
  var HEAD = 108; /* a task header's or leaf card's height until it is measured */
  var pos = {}, byId = {}, nodeParent = {}, levels = {}, routes = [], ports = {};
  model.nodes.forEach(function(n) { byId[n.id] = n; nodeParent[n.id] = n.parent; });

  /* The ancestor of `id`, or `id` itself, that is a direct child of `parent`. */
  function direct(id, parent) {
    while (byId[id] && nodeParent[id] !== parent) id = nodeParent[id];
    return id;
  }
  /* `id` and its ancestors up to, not including, `common`. */
  function chain(id, common) {
    var result = [];
    while (id && id !== common) { result.push(id); id = nodeParent[id]; }
    return result;
  }

  /* Rank siblings left to right: groups in topological order, and a group's
     members on consecutive ranks, highest out-minus-in degree among those left first. */
  function rankSiblings(ids, next) {
    var groups = reproStronglyConnected(ids, next), groupOf = {}, rank = {};
    groups.forEach(function(group, i) { group.forEach(function(id) { groupOf[id] = i; }); });
    var incoming = groups.map(function() { return 0; });
    var out = groups.map(function() { return new Set(); });
    var base = groups.map(function() { return 0; });
    ids.forEach(function(id) {
      next[id].forEach(function(to) {
        var a = groupOf[id], b = groupOf[to];
        if (a !== b && !out[a].has(b)) { out[a].add(b); incoming[b]++; }
      });
    });
    var queue = groups.map(function(_, i) { return i; }).filter(function(i) { return !incoming[i]; });
    while (queue.length) {
      var gi = queue.shift(), remaining = groups[gi].slice(), ordered = [];
      while (remaining.length) {
        remaining.sort(function(a, b) {
          function score(id) {
            var outgoing = next[id].filter(function(to) { return remaining.indexOf(to) >= 0; }).length;
            var incomingLeft = remaining.filter(function(from) { return next[from].indexOf(id) >= 0; }).length;
            return outgoing - incomingLeft;
          }
          return score(b) - score(a) || a.localeCompare(b);
        });
        ordered.push(remaining.shift());
      }
      ordered.forEach(function(id, i) { rank[id] = base[gi] + i; });
      out[gi].forEach(function(to) {
        base[to] = Math.max(base[to], base[gi] + ordered.length);
        if (!--incoming[to]) queue.push(to);
      });
    }
    return rank;
  }

  /* One band per connected set of siblings, then one band for siblings with no
     edge at this level. Containment adds no edge. */
  function bandSiblings(ids, next, parent) {
    var neighbors = {}, incident = new Set(), visited = new Set(), bands = [], isolated = [];
    ids.forEach(function(id) { neighbors[id] = new Set(); });
    ids.forEach(function(id) {
      next[id].forEach(function(to) { neighbors[id].add(to); neighbors[to].add(id); });
    });
    model.edges.forEach(function(e) {
      [direct(e.from, parent), direct(e.to, parent)].forEach(function(id) {
        if (neighbors[id]) incident.add(id);
      });
    });
    ids.forEach(function(id) {
      if (visited.has(id)) return;
      var pending = [id], members = [];
      visited.add(id);
      while (pending.length) {
        var member = pending.shift();
        members.push(member);
        neighbors[member].forEach(function(to) {
          if (!visited.has(to)) { visited.add(to); pending.push(to); }
        });
      }
      members.sort();
      if (members.length === 1 && !incident.has(id)) isolated.push(id);
      else bands.push({ids: members, isolated: false});
    });
    if (isolated.length) bands.push({ids: isolated, isolated: true});
    var connected = bands.filter(function(b) { return !b.isolated; }).length;
    bands.forEach(function(band, i) {
      band.tracks = [];
      band.channels = {left: {}, right: {}};
      band.showLabel = !vertical && (bands.length > 1 || band.isolated);
      band.label = band.isolated ? 'No dependencies in this view'
        : connected > 1 ? 'Dependency group ' + (i + 1) : 'Connected dependencies';
    });
    return bands;
  }

  /* Rank and band one container's children, then recurse into expanded ones. */
  function level(items, parent) {
    var ids = items.map(function(n) { return n.id; }).sort(), next = {}, bandOf = {};
    ids.forEach(function(id) { next[id] = []; });
    model.edges.forEach(function(e) {
      var a = direct(e.from, parent), b = direct(e.to, parent);
      if (a && b && a !== b && next[a] && next[b] && next[a].indexOf(b) < 0) next[a].push(b);
    });
    ids.forEach(function(id) { next[id].sort(); });
    var rank = rankSiblings(ids, next), bands = bandSiblings(ids, next, parent);
    bands.forEach(function(band) { band.ids.forEach(function(id) { bandOf[id] = band; }); });
    levels[parent || ''] = {items: items, parent: parent, rank: rank, bands: bands, bandOf: bandOf,
      left: {}, right: {}};
    items.forEach(function(n) { if (n.children.length) level(n.children, n.id); });
  }
  level(model.nodes.filter(function(n) { return !n.parent; }), null);

  /* Reserve ports and gutter channels. An edge leaves its source's right side
     and enters its target's left side. Between adjacent ranks of one container
     it bends once in the source's gutter; otherwise it runs through the gutter
     and band track of every container it leaves or enters. */
  function port(id, side, i) {
    var key = id + '|' + side;
    (ports[key] || (ports[key] = [])).push(i);
  }
  model.edges.forEach(function(e, i) {
    var ancestors = chain(nodeParent[e.from], null), common = nodeParent[e.to];
    while (common && ancestors.indexOf(common) < 0) common = nodeParent[common];
    var source = chain(e.from, common), target = chain(e.to, common), boundary = levels[common || ''];
    var directRoute = source.length === 1 && target.length === 1
      && boundary.rank[e.to] === boundary.rank[e.from] + 1;
    routes.push({edge: e, index: i, source: source, target: target, direct: directRoute});
    port(e.from, 'right', i);
    port(e.to, 'left', i);
    source.forEach(function(id) {
      var list = levels[nodeParent[id] || ''].right;
      (list[id] || (list[id] = [])).push(i);
    });
    target.forEach(function(id) {
      var list = levels[nodeParent[id] || ''].left;
      (list[id] || (list[id] = [])).push(i);
    });
    if (!directRoute) source.concat(target).forEach(function(id) {
      var tracks = levels[nodeParent[id] || ''].bandOf[id].tracks;
      if (tracks.indexOf(i) < 0) tracks.push(i);
    });
  });

  var inspection=model.inspection,railOwner=inspection&&byId[inspection.id];
  var stacked=railOwner&&(inspection.compact||railOwner.children.length>0);
  var panelWidth=inspection&&inspection.compact?154:236, gap=10;
  /* The height a card's own text needs, or a task header's; *need* comes from reproMeasureCards. */
  function headOf(id) { return byId[id].need || HEAD; }
  /* Where the wires on one side start. Inputs start below the outputs, half a
     pixel off their rows, and move up when a short card has little room. */
  function portBase(id, side) {
    if (side === 'right') return 28;
    var room = vertical || !byId[id].need ? 0 : 80 + 7 * (ports[id + '|left'] || []).length - byId[id].need;
    return 61.5 - 7 * Math.min(5, Math.max(0, Math.ceil(room / 7)));
  }
  function portOffset(id, side, count) { return portBase(id, side) + 7 * count; }
  var panelTop=stacked?headOf(railOwner.id)+6:76;
  if(railOwner) ['left','right'].forEach(function(side){
    var count=(ports[railOwner.id+'|'+side]||[]).length;
    panelTop=Math.max(panelTop,Math.ceil(portOffset(railOwner.id,side,count))+6);
  });
  var left=railOwner&&!stacked&&inspection.ins?panelWidth+gap:0;
  var right=railOwner&&!stacked&&inspection.outs?panelWidth+gap:0;
  var railHeight=inspection?inspection.height:0;
  var inset=railOwner&&stacked?panelTop-headOf(railOwner.id)+railHeight+gap:0;
  function contentTop(id){return vertical ? 0 : headOf(id)+(railOwner&&id===railOwner.id?inset:0);}
  /* Isolated siblings: a grid of up to three columns. */
  function placeGrid(band, top, offset) {
    var columns = Math.min(vertical ? 6 : 3, band.ids.length), rowY = 0, x = pad;
    for (var start = 0; start < band.ids.length; start += columns) {
      var rowHeight = 0, rowX = pad;
      band.ids.slice(start, start + columns).forEach(function(id) {
        var n = byId[id];
        n.x = rowX+(n===railOwner?left:0);
        n.y = offset + top + rowY;
        n.routeLeft = n.x - 10;
        n.routeRight = n.x + n.width + 10;
        rowX += n.slotWidth + pad;
        rowHeight = Math.max(rowHeight, n.slotHeight);
      });
      x = Math.max(x, rowX);
      rowY += rowHeight + pad;
    }
    band.height = top + rowY;
    band.width = x;
  }
  /* Connected siblings: one column per rank, widened by its gutter channels. */
  function placeRanks(band, info, top, offset) {
    var widths = {}, heights = {}, xs = {}, x = pad;
    band.ids.forEach(function(id) {
      var r = info.rank[id];
      widths[r] = Math.max(widths[r] || 0, byId[id].slotWidth);
    });
    Object.keys(widths).map(Number).sort(function(a, b) { return a - b; }).forEach(function(r) {
      x += 12 + band.channels.left[r].length * 5;
      xs[r] = x;
      x += widths[r] + 12 + band.channels.right[r].length * 5 + pad;
    });
    band.ids.forEach(function(id) {
      var n = byId[id], r = info.rank[id];
      n.x = xs[r]+(n===railOwner?left:0);
      n.y = offset + top + (heights[r] || 0);
      n.routeRight = xs[r] + widths[r] + 10;
      n.routeLeft = xs[r] - 10;
      heights[r] = (heights[r] || 0) + n.slotHeight + (vertical ? 14 : 28);
    });
    band.height = top + Math.max(0, ...Object.values(heights)) + 12;
    band.width = x;
  }
  /* Size bottom-up: a leaf card grows with its ports; a container wraps its bands. */
  function size(parent) {
    var info = levels[parent || ''], offset = 0;
    info.width = vertical ? 120 : 320;
    info.items.forEach(function(n) {
      if (n.children.length) size(n.id);
      else if (vertical) { n.width = n.need || (n.type === 'task' ? HEAD : 96); n.height = 178; }
      else { n.width = model.local ? 226 : 260; n.height = headOf(n.id); }
      n.height = Math.max(n.height, 18.5 + portBase(n.id, 'left') + 7 * (ports[n.id + '|left'] || []).length,
        47 + 7 * (ports[n.id + '|right'] || []).length);
      n.slotWidth=n.width;
      n.slotHeight=n.height;
      if(n===railOwner){
        if(stacked&&!n.children.length)panelTop=n.height+6;
        var pairWidth=(inspection.ins&&inspection.outs?2:1)*panelWidth+gap;
        n.slotWidth=stacked?Math.max(n.width,pairWidth):n.width+left+right;
        n.slotHeight=Math.max(n.height,panelTop+railHeight+gap);
      }
    });
    info.bands.forEach(function(band) {
      var top = (band.showLabel ? 48 : pad) + band.tracks.length * 6;
      band.y = offset;
      band.trackTop = offset + (band.showLabel ? 36 : 12);
      ['left', 'right'].forEach(function(side) {
        band.ids.forEach(function(id) {
          var r = info.rank[id], channel = band.channels[side][r] || (band.channels[side][r] = []);
          (info[side][id] || []).forEach(function(i) { channel.push(id + '|' + i); });
        });
      });
      if (band.isolated) placeGrid(band, top, offset);
      else placeRanks(band, info, top, offset);
      info.width = Math.max(info.width, band.width);
      offset += band.height + (model.local ? 0 : 36);
    });
    info.height = Math.max(48, offset);
    if (parent) { byId[parent].width = info.width + (vertical ? headOf(parent) : 0); byId[parent].height = contentTop(parent) + info.height; }
  }
  size(null);
  function place(n, x, y) {
    pos[n.id] = {x: x + n.x, y: y + n.y, width: n.width, height: n.height, head: headOf(n.id),
      routeRight: x + n.routeRight, routeLeft: x + n.routeLeft};
    n.children.forEach(function(c) { place(c, x + n.x + (vertical ? headOf(n.id) : 0), y + n.y + contentTop(n.id)); });
  }
  model.nodes.filter(function(n) { return !n.parent; }).forEach(function(n) { place(n, 0, 0); });

  /* Route: port y on a card side, gutter x beside a card, track y above its band. */
  function portY(id, side, i) {
    return pos[id].y + portOffset(id, side, ports[id + '|' + side].indexOf(i) + 1);
  }
  function gutter(id, side, i) {
    var info = levels[nodeParent[id] || ''], channel = info.bandOf[id].channels[side][info.rank[id]];
    return pos[id][side === 'right' ? 'routeRight' : 'routeLeft']
      + (side === 'right' ? 1 : -1) * 5 * channel.indexOf(id + '|' + i);
  }
  function track(id, i) {
    var parent = nodeParent[id], band = levels[parent || ''].bandOf[id];
    return (parent ? pos[parent].y + contentTop(parent) : 0) + band.trackTop + band.tracks.indexOf(i) * 6;
  }
  /* Leave `ids[0]` on `side`, then for each container: out to its gutter, then to its track. */
  function climb(ids, side, i) {
    var box = pos[ids[0]];
    var points = [[side === 'right' ? box.x + box.width : box.x, portY(ids[0], side, i)]];
    ids.forEach(function(id) {
      var x = gutter(id, side, i);
      points.push([x, points[points.length - 1][1]]);
      points.push([x, track(id, i)]);
    });
    return points;
  }
  var edges = routes.map(function(route) {
    var e = route.edge, i = route.index, points;
    if (route.direct) {
      var x = gutter(e.from, 'right', i), fromY = portY(e.from, 'right', i), toY = portY(e.to, 'left', i);
      points = [[pos[e.from].x + pos[e.from].width, fromY], [x, fromY], [x, toY], [pos[e.to].x, toY]];
    } else {
      points = climb(route.source, 'right', i).concat(climb(route.target, 'left', i).reverse());
    }
    points = points.filter(function(p, j) {
      return !j || p[0] !== points[j - 1][0] || p[1] !== points[j - 1][1];
    });
    if (vertical) points = points.map(function(p) { return [p[1],p[0]]; });
    var d = points.map(function(p, j) { return (j ? 'L' : 'M') + p[0] + ',' + p[1]; }).join(' ');
    return Object.assign({}, e, {points: points, d: d});
  });
  var bands = [];
  Object.values(levels).forEach(function(info) {
    var x = info.parent ? pos[info.parent].x : 0, y = info.parent ? pos[info.parent].y + contentTop(info.parent) : 0;
    info.bands.forEach(function(band) {
      bands.push({parent: info.parent, ids: band.ids, isolated: band.isolated,
        label: band.showLabel ? band.label : '', x: x + 24, y: y + band.y,
        width: band.width - 48, height: band.height});
    });
  });
  if (vertical) {
    Object.values(pos).forEach(function(p) {
      [p.x,p.y,p.width,p.height] = [p.y,p.x,p.height,p.width];
    });
    var root = levels[''];
    [root.width,root.height] = [root.height,root.width];
  }
  var railBoxes=null;
  if(railOwner){
    var p=pos[railOwner.id],top=p.y+panelTop;
    railBoxes={owner:railOwner.id,height:panelTop+railHeight,
      in:{x:stacked?p.x:p.x-left,y:top,width:panelWidth},
      out:{x:stacked?p.x+(inspection.ins?panelWidth+gap:0):p.x+p.width+gap,y:top,width:panelWidth}};
  }
  return {pos: pos, bands: bands, edges: edges, railBoxes:railBoxes, width: levels[''].width, height: levels[''].height,
    model: model};
}
function reproEdgeLabel(lay,e){
  function name(id){var n=lay.model.nodes.find(function(n){return n.id===id;});return n&&n.type==='task'?(n.title||reproTaskTitle(n.task)):workspaceStepLabel(id);}
  return name(e.from)+' → '+name(e.to)+(reproLogicalOnly(e)?' · task link, no file':'')+(e.cycle?' · '+e.cycleKind:'');
}
function reproLogicalOnly(e){return e.evidence.every(function(r){return r.kind==='logical';});}
function reproHighlightEdge(container,wire){
  if(!wire)wire=container.querySelector('.rp-wire[aria-pressed=true]');
  container.querySelectorAll('.is-edge-endpoint,.is-edge-active').forEach(function(el){el.classList.remove('is-edge-endpoint','is-edge-active');});
  container.classList.toggle('has-edge-focus',!!wire);
  var label=container.querySelector('#repro-connection-label');if(label)label.textContent=wire?wire.getAttribute('aria-label'):'';
  if(!wire)return;wire.classList.add('is-edge-active');
  container.querySelectorAll('[data-node-id]').forEach(function(node){if(node.dataset.nodeId===wire.dataset.from||node.dataset.nodeId===wire.dataset.to)node.classList.add('is-edge-endpoint');});
}
/* A step's Code inputs, in declared order. */
function reproStepCode(step){return (step.deps||[]).filter(function(d){return reproFileType(d.logical)==='code';});}
/* Show at most five files on either side of a selection. The reader holds the full lists. */
var REPRO_PORT_CAP=5,_reproPortsOpen={step:''};
function filePeekAttrs(f) {
  return window.STANDALONE || f.type === 'folder' ? '' : ' data-peek="' + escapeAttr(f.resolved) + '"';
}
/* Reader cards share one file target. In a step's detail, change and
   availability describe that step's evidence, even when another reader disagrees. */
function reproFileList(items, pathOf, row, options) {
  var o=options||{}, groups=reproFileGroups(items, pathOf, o.limit, o.keep);
  return groups.map(function(group) {
    var html='', rows=group.rows;
    for (var i=0; i<rows.length;) {
      if (!rows[i].extra) { html += row(rows[i++].item); continue; }
      // A later exception ends the fold. Expanding keeps declaration order.
      var start=i, more='';
      while (i<rows.length && rows[i].extra) more+=row(rows[i++].item);
      var key=o.section+'-'+group.type+'-'+start;
      var attr=o.opened ? 'data-detail-section' : 'data-reader-section';
      html+='<details class="file-more" '+attr+'="'+escapeAttr(key)+'"'+(o.opened?.has(key)?' open':'')+'>'
        +'<summary class="reader-disclosure">Show '+(i-start)+' more</summary>'+more+'</details>';
    }
    if (groups.length === 1) return html;
    var label=REPRO_TYPE_LABEL[group.type];
    return o.group ? o.group(group.type,label,html) : '<div class="file-type-label">'+label+'</div>'+html;
  }).join('');
}
function readerFileButton(f, info, compact, folders) {
  var path = f.logical, state = reproFileState(path), peek = filePeekAttrs(f);
  var dir = path.slice(0, path.lastIndexOf('/') + 1);
  var note = [folders ? (folders.get(path) || '') : dir, !info.change && !info.online && reproAbsentExternal(path) ? 'Missing here' : ''].filter(Boolean).join(' · ');
  var cloud = info.online, tag = info.change;
  var tags = (tag ? '<span class="rp-change-tag">' + escapeHtml(tag) + '</span> ' : '')
    + (cloud ? '<span class="repro-cloud-tag">' + REPRO_CLOUD_HTML + ' online-only'
      + (cloud.size != null ? ' · ' + formatArtifactBytes(cloud.size) : '') + '</span> ' : '');
  var status = state.state !== 'none' && reproFileStateLabel(f, state);
  var label = [reproFileSummary(f), REPRO_TYPE_LABEL[f.type], status,
    tag !== status && tag, cloud && 'online-only', info.note].filter(Boolean).join(' · ');
  if (folders) return reproFileLink(path, 'file-open', path, label, {
    cls:'file-target', current:path === _reproFile, rowEvidence:true, tagged:!!tag,
    tail:note || tags ? '<span class="rp-port-note">' + tags + escapeHtml(note) + '</span>' : ''
  });
  return '<button type="button" class="file-target ' + (compact ? 'record-card' : 'rp-port')
    + '" data-rp-action="file-open" data-value="' + escapeAttr(path) + '" aria-label="' + escapeAttr(label) + '"'
    + (peek || ' title="' + escapeAttr(path) + '"')
    + (path === _reproFile ? ' aria-current="true"' : '') + '>'
    + reproFileTypeTag(f.type, state.state, '', cloud || state.cloud) + '<span class="file-identity"><span class="rp-port-name">' + escapeHtml(reproLeaf(path) || path) + reproFileCue(state, !!tag) + '</span>'
    + (note || tags ? '<span class="rp-port-note">' + tags + escapeHtml(note) + '</span>' : '') + '</span></button>';
}
/* Only colliding basenames need a folder. Compare the whole list before
   shortening it, so expanding a group never changes the names already shown. */
function reproFileFolders(paths) {
  var groups = new Map(), folders = new Map();
  new Set(paths).forEach(function(path) {
    var leaf = reproLeaf(path);
    if (!groups.has(leaf)) groups.set(leaf, []);
    groups.get(leaf).push(path);
  });
  groups.forEach(function(group, leaf) {
    if (group.length < 2) return;
    var parts = group.map(path => path.split('/')), depth = 1, names;
    do {
      depth++;
      names = parts.map(p => p.slice(-depth).join('/'));
    } while (new Set(names).size < group.length);
    group.forEach((path, i) => folders.set(path, names[i].slice(0, names[i].length - leaf.length)));
  });
  return folders;
}
function reproPortHTML(f,side,nested,info,folders){
  var open=!nested&&!!(_reproPortsOpen.folders||{})[f.logical],value=escapeAttr(f.logical);
  var meta=side==='in'?(f.producers.length>1?f.producers.length+' steps':f.producers.length?workspaceStepLabel(f.producers[0]):f.type==='code'?'script':reproSourceWord(f).split(' ')[0]):(f.readers.length?'→ '+f.readers.length:'final');
  if(info){
    /* The reader names the connected step as a link, the rest behind the file's Open. */
    var list=side==='in'?f.producers:f.readers,step=list.length&&workspaceStepIndex().byName[list[0]];
    meta=list.length?(side==='in'?'':'→ ')+reproStepLink(list[0])+(step&&!workspaceTaskMatches(step.task)?'<span class="repro-hint">Hidden from navigation</span>':'')
      +(list.length>1?' <button type="button" class="rp-port-more-steps" data-rp-action="file-open" data-value="'+value+'" title="'+escapeAttr(list.slice(1).map(workspaceStepLabel).join(', '))+'">+'+(list.length-1)+'</button>':''):escapeHtml(meta);
  }
  var peek=filePeekAttrs(f),state=reproFileState(f.logical);
  var name = (folders?.get(f.logical) || '') + reproLeaf(f.logical);
  var members = open && !info ? reproFileFolders(f.members) : null;
  var target=info ? readerFileButton(f,info,false)+'<span class="rp-port-meta">'+meta+'</span>'
    : '<button type="button" class="rp-port" data-rp-action="file-open" data-value="'+value+'"'+(f.logical===_reproFile?' aria-current="true"':'')+peek+' aria-label="'+escapeAttr(reproFileSummary(f)+(state.state==='none'?'':' · '+reproFileStateLabel(f,state)))+'">'
      +reproFileTypeTag(f.type,state.state,'',state.cloud)+'<span class="rp-port-name">'+escapeHtml(name)+'</span>'+reproFileCue(state)+'<span class="rp-port-meta">'+escapeHtml(meta)+'</span></button>';
  return '<div data-port-side="'+side+'" class="rp-port-row'+(info?' record-card':'')+(info&&info.selected?' is-context-file':'')+(info&&info.online?' is-online-only':'')+(info&&info.change?' is-changed':'')+'">'+target
    +(f.members.length&&!nested?'<button type="button" class="rp-port-fold" data-rp-action="port-fold" data-value="'+value+'" aria-expanded="'+open+'" aria-label="'+escapeAttr((open?'Hide the ':'Show the ')+f.members.length+' declared files in '+f.logical)+'" title="'+f.members.length+' declared files">'+(open?'▾':'▸')+'</button>':'')+'</div>'
    +(open?'<div class="rp-port-members">'+reproFileList(f.members, p=>p, p=>reproPortHTML(reproFiles()[p],side,true,info&&{},members))+'</div>':'');
}
function reproFileSummary(f){
  return f.logical+' · '+(f.producers.length>1?'output of '+f.producers.length+' steps':f.producers.length?'output of '+workspaceStepLabel(f.producers[0]):reproSourceWord(f))+' · '+(f.readers.length?'used by '+f.readers.length+' step'+(f.readers.length===1?'':'s'):'no step uses it');
}
/* The files the selection reads and writes. A step has its declared inputs
   and outputs. A task has its subtree's: an input is a file no step inside
   writes; an output is a file some step outside reads, or no step reads. */
function reproPortOwner(){
  var graph=_reproData&&_reproData.graph,steps=graph&&graph.steps||[];
  var step=graph&&_reproSelected&&workspaceStepIndex().byName[_reproSelected];
  if(step)return {id:step.name,name:step.name,ins:(step.deps||[]).map(function(d){return d.logical;}),outs:(step.outs||[]).map(function(o){return o.path.logical;})};
  if(_reproSelected||!activePath||!graph)return null;
  return reproBoundaryFiles(steps,activePath);
}
function reproBoundaryFiles(steps,path){
  var files=reproFiles(),inside=Object.create(null),ins=new Set(),outs=[];
  steps.forEach(function(s){if(reproWithin(s.task,path))inside[s.name]=true;});
  steps.forEach(function(s){
    if(!inside[s.name])return;
    (s.deps||[]).forEach(function(d){var f=files[d.logical];if(f&&!f.producers.some(function(n){return inside[n];}))ins.add(d.logical);});
    (s.outs||[]).forEach(function(o){var f=files[o.path.logical];if(f&&(!f.readers.length||f.readers.some(function(n){return !inside[n];})))outs.push(o.path.logical);});
  });
  return {id:'task:'+path,name:reproTaskTitle(path),ins:Array.from(ins),outs:outs};
}
/* Reserve the open card's space so folding or changing the highlighted file
   never moves a node. Match .rp-map-ports padding, headings, rows and footer. */
function reproPortHeight(paths) {
  if (!paths.length) return 0;
  var count=Math.min(REPRO_PORT_CAP,paths.length), types=new Set(paths.map(reproFileType)).size;
  var headings=1+(types>1?Math.min(types,count):0);
  return 12+24*headings+23*count+(paths.length>count?20:0);
}
function reproPortGroup(key, cls, label, body) {
  return '<details'+(_reproPortsOpen.closed[key]?'':' open')+'>'
    +'<summary id="rp-port-toggle-'+key+'" class="reader-disclosure '+cls+'" data-rp-action="port-group" data-value="'+key+'">'+label+'</summary>'+body+'</details>';
}
function reproPortsHTML(owner, side, box, folders) {
  var files=reproFiles(), list=(side==='in'?owner.ins:owner.outs).map(p=>files[p]).filter(Boolean);
  if (!list.length) return '';
  var open=!box&&!!_reproPortsOpen[side], path=f=>f.logical, port=f=>reproPortHTML(f,side,!!box,null,folders);
  var shown=list, moreLabel='View all '+list.length;
  if (!open && list.length>REPRO_PORT_CAP) {
    // The canvas has room for five rows. Reserve space for the selection and
    // exceptions, then one sample per type before filling from the start.
    var selected=_reproFile||_fileOverview?.focus;
    var priority = new Set(list.filter(f=>f.logical===selected));
    list.forEach(f=>{ if (reproKeepFile(f.logical)) priority.add(f); });
    reproFileGroups(list,path).forEach(g=>priority.add(g.rows[0].item));
    list.forEach(f=>priority.add(f));
    var chosen=new Set(Array.from(priority).slice(0,REPRO_PORT_CAP));
    shown=list.filter(f=>chosen.has(f)||(!box&&reproKeepFile(f.logical)));
    if (box) {
      var hidden = list.filter(f => !chosen.has(f) && reproKeepFile(f.logical));
      if (hidden.length) moreLabel = 'View all · +' + hidden.length
        + (hidden.every(f => reproFileState(f.logical).tag === 'missing') ? ' missing' : ' flagged');
    }
  }
  var body=reproFileList(shown,path,port,box && {
    group:(type,label,rows)=>reproPortGroup(side+'-'+type,'file-type-label',label,rows)
  });
  var unfolded=list.some(f=>_reproPortsOpen.folders?.[f.logical]);
  var position=box?' style="left:'+box.x+'px;top:'+box.y+'px;width:'+box.width+'px"':'';
  var more=list.length-shown.length;
  var rows='<div class="rp-ports-list">'+body+'</div>';
  if (more||open&&list.length>REPRO_PORT_CAP) {
    rows+='<button type="button" class="rp-port-more" data-rp-action="'+(box?'port-reader':'ports-more')+'" data-value="'+side+'"'+(box?'':' aria-expanded="'+open+'"')+'>'+(box?moreLabel:open?'Show fewer':'+'+more+' more')+'</button>';
  }
  if (box) rows=reproPortGroup(side,'rp-ports-head',(side==='in'?'Inputs ':'Outputs ')+list.length,rows);
  return '<div'+position+' class="rp-ports rp-ports-'+side+(box?' rp-map-ports':'')+(open||unfolded?' is-open':'')+'" role="group" aria-label="'+escapeAttr((side==='in'?'Inputs of ':'Outputs of ')+owner.name)+'">'+rows+'</div>';
}
function reproPortsSync(){
  var owner=reproPortOwner(),id=owner?owner.id:'';
  if(_reproPortsOpen.step!==id||_reproPortsOpen.wt!==ACTIVE_WT)
    _reproPortsOpen={step:id,wt:ACTIVE_WT,closed:{}};
  return owner;
}
function reproDrawPorts(container){
  var owner=reproPortsSync(),panel=document.getElementById('task-files');
  var layout=_reproLayoutCache&&_reproLayoutCache.layout,boxes=layout&&layout.railBoxes,plot=container.querySelector('.repro-plot');
  if(plot){
    plot.querySelectorAll('.rp-map-ports').forEach(function(el){el.remove();});
    if(owner&&boxes&&boxes.owner===owner.id){
      var node=plot.querySelector('[data-node-id="'+CSS.escape(owner.id)+'"]');
      var chip=node.nextElementSibling;
      var after=chip&&chip.classList.contains('rp-build-chip-step')?chip:node;
      var folders = reproFileFolders(owner.ins.concat(owner.outs));
      after.insertAdjacentHTML('afterend',reproPortsHTML(owner,'in',boxes.in,folders)+reproPortsHTML(owner,'out',boxes.out,folders));
    }
  }
  if(panel)reproDrawConnections(owner);
  reproHighlightFile(container,_reproFile||null);
}
/* A file reached from a step retains the side of that connection. A reader
   identifies its writers, while a writer has no preferred reader until one is chosen. */
function reproFileOriginSteps(file,context){
  if(!context||!context.originSide)return [];
  var endpoints=context.originSide==='in'?file.readers:file.producers;
  if(context.originStep)return endpoints.includes(context.originStep)?[context.originStep]:[];
  if(!context.originTask)return [];
  var names=new Set(endpoints);
  return _reproData.graph.steps.filter(function(s){return names.has(s.name)&&reproWithin(s.task,context.originTask);})
    .map(function(s){return s.name;});
}
function reproPrimaryFileSteps(file,context){
  var origin=reproFileOriginSteps(file,context);
  var writers=origin.length&&context.originSide==='out'?origin:[];
  var readers=origin.length&&context.originSide==='in'?origin:[];
  if(context&&file.readers.includes(context.routeReader))readers=[context.routeReader];
  if(context&&!_reproFile&&_reproSelected){
    if(file.producers.includes(_reproSelected))writers=[_reproSelected];
    if(file.readers.includes(_reproSelected))readers=[_reproSelected];
  }
  return {writers:new Set(writers.length?writers:file.producers),
    readers:new Set(readers.length||writers.length?readers:file.readers)};
}
function reproHighlightFile(container,previewPath){
  var plot=container.querySelector('.repro-plot'),lay=_reproLayoutCache&&_reproLayoutCache.layout;
  var context=_fileOverview,selectedPath=_reproFile||(context&&context.focus),path=selectedPath||previewPath;
  var f=path&&reproFiles()[path];
  if(!f&&(!plot||!plot.classList.contains('has-file-focus')))return;
  if(plot)plot.classList.toggle('has-file-focus',!!f);
  if(!lay)return;
  var ends=new Set(),strong=new Set(),containers=new Set();
  var primary=f&&reproPrimaryFileSteps(f,selectedPath?context:null);
  if(f){
    f.producers.concat(f.readers).forEach(function(name){
      var rep=lay.model.reps[name];if(!rep)return;
      ends.add(rep);
      if(primary.writers.has(name)||primary.readers.has(name))strong.add(rep);
    });
    lay.model.nodes.forEach(function(n){
      if(!ends.has(n.id))return;
      var path=n.type==='step'?n.step.task:parentPath(n.task);
      while(path){containers.add('task:'+path);path=parentPath(path);}
    });
  }
  container.querySelectorAll('.repro-edges .rp-wire').forEach(function(w){
    var edge=lay.edges[Number(w.dataset.value)],related=false,main=false;
    if(f)edge.evidence.forEach(function(r){
      if(r.kind==='logical'||!reproEdgeCarries(r,path))return;
      related=true;if(primary.writers.has(r.from)&&primary.readers.has(r.to))main=true;
    });
    w.classList.toggle('is-file-lit',related);
    w.classList.toggle('is-file-primary',main);
  });
  container.querySelectorAll('[data-node-id]').forEach(function(n){
    var id=n.dataset.nodeId;
    n.classList.toggle('is-file-end',ends.has(id));n.classList.toggle('is-file-primary',strong.has(id));
    n.classList.toggle('is-file-owner',containers.has(id));
  });
}
/* The Files menu: one checkbox per file type the visible wires carry. */
function reproTypeMenuHTML(graph){
  var counts={};(graph.step_edges||[]).forEach(function(e){reproEdgeTypes(e).forEach(function(t){counts[t]=(counts[t]||0)+1;});});
  return '<p>Dependencies by file type</p>'+REPRO_FILE_TYPES.filter(function(t){return counts[t.key]||_reproHiddenTypes.indexOf(t.key)>=0;}).map(function(t){
    return '<label class="rp-type-row"><input type="checkbox" id="rp-type-'+t.key+'" data-rp-type="'+t.key+'"'+(_reproHiddenTypes.indexOf(t.key)<0?' checked':'')+'>'+reproFileTypeTag(t.key)+'<span>'+t.label+'</span><b>'+(counts[t.key]||0)+'</b></label>';
  }).join('');
}
function reproBindEdges(container){
  container.onpointerover=function(e){var wire=e.target.closest('.rp-wire');if(wire)reproHighlightEdge(container,wire);var row=e.target.closest('.rp-port-row');if(row)reproHighlightFile(container,row.firstChild.dataset.value);};
  container.onpointerout=function(e){if(e.target.closest('.rp-wire'))reproHighlightEdge(container,container.querySelector('.rp-wire:focus'));var row=e.target.closest('.rp-port-row');if(row&&!(e.relatedTarget&&row.contains(e.relatedTarget)))reproHighlightFile(container,_reproFile||null);};
  container.onchange=function(e){
    var box=e.target.closest('[data-rp-type]');if(!box)return;
    _reproHiddenTypes=REPRO_FILE_TYPES.map(function(t){return t.key;}).filter(function(k){return k===box.dataset.rpType?!box.checked:_reproHiddenTypes.indexOf(k)>=0;});
    workspaceWriteHistory();drawReproView(container,_reproData);
  };
  ['focusin','focusout'].forEach(function(type){container.removeEventListener(type,reproEdgeFocus);container.addEventListener(type,reproEdgeFocus);});
}
function reproEdgeFocus(event){reproHighlightEdge(event.currentTarget,event.type==='focusin'?event.target.closest('.rp-wire'):null);var row=event.target.closest('.rp-port-row');if(row)reproHighlightFile(event.currentTarget,event.type==='focusin'?row.firstChild.dataset.value:_reproFile||null);}
/* Reader file rows highlight their graph evidence while they have pointer or keyboard focus. */
var reproReader=document.getElementById('task-preview');
['pointerover','pointerout','focusin','focusout'].forEach(function(type){
  reproReader.addEventListener(type,function(event){
    var row=event.target.closest('.rp-port-row, .step-io .file-target');
    if(currentView!=='reproduction'||!row||row.closest('.task-graph')||row.contains(event.relatedTarget))return;
    var entering=type==='pointerover'||type==='focusin';
    reproHighlightFile(document.getElementById('view-reproduction'),entering?(row.dataset.value || row.querySelector('.rp-port').dataset.value):_reproFile);
  });
});
function reproGraphHTML(lay,statuses,local) {
  var prefix=local?'local-':'';
  var html='<svg class="repro-edges" width="'+lay.width+'" height="'+lay.height+'"><defs><marker id="'+prefix+'rp-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerUnits="userSpaceOnUse" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="currentColor"/></marker><marker id="'+prefix+'rp-arrow-cycle" viewBox="0 0 10 10" refX="9" refY="5" markerUnits="userSpaceOnUse" markerWidth="6" markerHeight="6" orient="auto"><path d="M 0 0 L 10 5 L 0 10 z"/></marker><marker id="'+prefix+'rp-arrow-active" viewBox="0 0 10 10" refX="9" refY="5" markerUnits="userSpaceOnUse" markerWidth="6" markerHeight="6" orient="auto"><path d="M 0 0 L 10 5 L 0 10 z"/></marker></defs>';
  html+=lay.edges.map(function(e,i){return '<path class="rp-wire-halo" d="'+e.d+'"/><path class="rp-wire'+(reproLogicalOnly(e)?' is-logical':'')+(e.cycle?' is-cycle':'')+'" id="'+prefix+'rp-edge-'+escapeAttr(encodeURIComponent(JSON.stringify([e.from,e.to])))+'" tabindex="0" role="button" aria-label="'+escapeAttr(reproEdgeLabel(lay,e))+'" data-rp-action="edge" aria-pressed="false" data-value="'+i+'" data-from="'+escapeAttr(e.from)+'" data-to="'+escapeAttr(e.to)+'" d="'+e.d+'" marker-end="url(#'+prefix+'rp-arrow)"><title>'+escapeHtml(reproEdgeLabel(lay,e)+' · '+e.evidence.length+' connections')+'</title></path>';}).join('')+'</svg>';
  html+=lay.bands.filter(function(b){return b.label;}).map(function(b){return '<div class="rp-component-label" role="heading" aria-level="3" data-component-parent="'+escapeAttr(b.parent||'')+'" data-component-kind="'+(b.isolated?'isolated':'connected')+'" style="left:'+b.x+'px;top:'+b.y+'px;width:'+b.width+'px">'+escapeHtml(b.label)+'</div>';}).join('');
  html+=lay.model.nodes.map(function(n){return reproCardHTML(n,lay.pos[n.id],lay.pos[n.id].head,statuses,local);}).join('');return html;
}
/* Every card opens by naming its kind: TASK and its folder, STEP or CHECK and
   its script. A task looks like a container, a step like a card inside one, and a
   check is smaller with round ends, so the shape says the kind without colour.
   Without *box* the card takes its natural height, for reproMeasureCards. A box
   whose card opens on hover (recordPeeks) needs no tooltip. */
function reproKindHTML(kind,name,title) {
  return '<span class="rp-kind"'+(title?' title="'+escapeAttr(title)+'"':'')+'><b>'+kind+'</b>'+(name?' '+name:'')+'</span>';
}
function reproCardHTML(n,box,head,statuses,local) {
  var prefix=local?'local-':'', selected=local?local.selected:_reproSelected;
  var style=box?' style="left:'+box.x+'px;top:'+box.y+'px;width:'+box.width+'px;height:'+box.height+'px"':'';
  if(n.type==='step') {
    var step=n.step,entry=statuses[n.id],check=step.kind==='check',ch=reproChannels(entry,check),code=reproStepCode(step),base=ch.label+(n.cycle?' · '+n.cycleKind:''),target=reproStepTarget(step),peeks=recordPeeks('step',n.id);
    var script=code.length?escapeHtml(reproLeaf(code[0].logical))+(code.length>1?' +'+(code.length-1):'')+(reproFileState(code[0].logical).cloud?' '+REPRO_CLOUD_HTML:''):step.title?escapeHtml(n.id):'';
    return '<button class="repro-node '+ch.cls+(check?' is-check':'')+(n.cycle?' is-cycle':'')+(ch.state==='running'?' is-running':'')+'" data-rp-action="select" aria-controls="'+(local?'local-step-files':'task-preview')+'" data-value="'+escapeAttr(n.id)+'" data-node-id="'+escapeAttr(n.id)+'" data-step="'+escapeAttr(n.id)+'"'+(!local&&reproExplainable(ch.state)?' data-rp-explain="'+escapeAttr(target)+'"':'')+(box?' id="'+prefix+reproNodeId(n.id)+'"':'')+style+'>'
      +reproKindHTML(check?'Check':'Step',script,peeks?'':code.map(function(d){return d.logical;}).join('\n'))
      +'<span class="repro-node-name'+(step.title?' has-title':'')+'"'+(peeks?'':' title="'+escapeAttr([step.title,n.id,step.description].filter(Boolean).join(' · '))+'"')+'>'+escapeHtml(workspaceStepLabel(n.id))+(ch.cloud?'<span class="repro-cloud-tag"'+(peeks?'':' title="Online-only here"')+'>'+REPRO_CLOUD_HTML+' online-only</span>':'')+'</span>'
      +'<span class="repro-node-state">'+ch.mark+'<span class="repro-node-label" data-base="'+escapeAttr(base)+'">'+reproNodeLabelHTML(base,entry)+'</span></span></button>'
      +(local||!box?'':reproChipHTML(target,'▶','rp-build-chip-step',n.id,'left:'+(box.x+box.width-26-(check?6:0))+'px;top:'+(box.y+4)+'px',check));
  }
  var total=0,explain=false;n.steps.forEach(function(s){var e=statuses[s.name];if(e&&e.duration!=null)total+=e.duration;if(reproExplainable(reproDisplayState(e)))explain=true;});
  var containsSelected=!n.expanded&&n.steps.some(function(s){return s.name===selected;}),rollup=reproRollup(n.steps,statuses);
  var count=reproCountWords(n.steps),summary=count+(rollup.all?' · '+rollup.all:'')+(total?' · '+reproDuration(total):'');
  var errorLabel=n.errors+' error'+(n.errors===1?'':'s');
  var title=n.title||reproTaskTitle(n.task),taskAction=' data-rp-action="task" data-value="'+escapeAttr(n.task)+'"';
  var foldLabel=n.expanded?'Collapse':'Expand',open=n.expanded&&n.expandable;
  var disclosure=n.expandable?'<button type="button" class="rp-task-fold" data-rp-action="fold" data-value="'+escapeAttr(n.task)+'" aria-expanded="'+n.expanded+'" aria-label="'+foldLabel+' '+escapeAttr(title)+'" title="'+foldLabel+'"><svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M2.5 4.5 6 8l3.5-3.5"/></svg></button>':'';
  return '<section class="rp-task'+(n.cycle?' is-cycle':'')+(n.errors?' is-error':'')+(open?' rp-expanded':n.steps.length>1?' is-many':'')+(!local&&!selected&&n.task===activePath?' is-selected':'')+'" data-node-id="'+escapeAttr(n.id)+'" data-task="'+escapeAttr(n.task)+'"'+style+'>'
    +'<div class="rp-task-top"'+(box&&open&&head?' style="min-height:'+head+'px"':'')+'><div class="rp-task-head"'+taskAction+'>'+reproKindHTML('Task',escapeHtml(n.task.split('/').pop()),n.task)
    +'<span class="rp-task-actions">'+(!local&&n.steps.length?reproChipHTML(reproTaskTarget(n.task),'▶ Build','',title):'')+disclosure+'</span>'
    +'<button type="button" class="rp-task-title" aria-controls="task-preview"'+taskAction+(recordPeeks('task',n.task)?'':' title="'+escapeAttr(title)+'"')+' aria-label="View task '+escapeAttr(title)+'"><span class="rp-task-name">'+escapeHtml(title)+'</span></button></div>'
    +'<div class="rp-task-meta"'+taskAction+'>'+(n.status?'<span class="badge badge-'+escapeAttr(n.status)+'">'+escapeHtml(n.status)+'</span> ':'')
    +'<span class="rp-task-freshness" title="'+escapeAttr(summary)+'">'+(n.cycle?'<span class="rp-cycle-label" aria-label="'+escapeAttr(n.cycleKind)+'" title="'+escapeAttr(n.cycleKind)+'">↻ Cycle · </span>':'')+(n.errors?'<button class="rp-error-link" data-rp-action="finding" data-value="'+escapeAttr(n.task)+'" title="Show '+errorLabel+'">✕ '+errorLabel+'</button> · ':'')
    +'<span class="rp-task-summary"'+(!local&&explain?' tabindex="0" data-rp-explain="'+escapeAttr(reproTaskTarget(n.task))+'"':'')+'>'+escapeHtml(count)+(rollup.html?' · '+rollup.html:'')+'</span></span></div></div>'
    +'<span class="rp-selected-inside"'+(containsSelected?'':' hidden')+'>Contains selected step</span></section>';
}
/* Give each card the height its own text needs, so a long name, a long count or a
   wider fallback font makes the card taller and nothing is cut off. */
var _reproCardHeights=new Map();
var _reproHeadHeights=new Map();
function reproMeasureCards(model,statuses,local) {
  var width=model.vertical?178:local?226:260;
  if(_reproCardHeights.size>4000)_reproCardHeights.clear();
  model.nodes.forEach(function(n){n.html=reproCardHTML(n,null,0,statuses,local);});
  reproReadHeights(model,model.nodes.filter(function(n){return !n.children.length;}),function(){return width;});
}
/* An open task's header wraps at the width its contents give it, known only once
   they are laid out. Start from its last height; a different one needs a second
   layout. */
function reproLayoutCards(model) {
  var open=model.nodes.filter(function(n){return n.children.length;}),key=function(n){return (model.vertical?'v|':'h|')+(model.local?'l|':'')+n.id;};
  open.forEach(function(n){n.need=_reproHeadHeights.get(key(n));});
  var lay=reproHierarchyLayout(model),used=open.map(function(n){return lay.pos[n.id].head;});
  reproReadHeights(model,open,function(n){return Math.floor(lay.pos[n.id].width);});
  open.forEach(function(n){_reproHeadHeights.set(key(n),n.need);});
  return open.some(function(n,i){return n.need!==used[i];})?reproHierarchyLayout(model):lay;
}
function reproReadHeights(model,nodes,width) {
  var missing=[],keys=nodes.map(function(n){
    var w=width(n),key=w+'|'+n.html;
    if(!_reproCardHeights.has(key))missing.push({key:key,html:n.html,width:w});
    return key;
  });
  if(missing.length){
    var box=document.createElement('div');
    box.className='repro-plot repro-measure'+(model.vertical?' is-vertical':'');
    box.setAttribute('aria-hidden','true');box.inert=true;
    box.innerHTML=missing.map(function(m){return '<div style="width:'+m.width+'px">'+m.html+'</div>';}).join('');
    document.body.appendChild(box);
    missing.forEach(function(m,i){_reproCardHeights.set(m.key,Math.ceil(box.children[i].firstChild.getBoundingClientRect().height));});
    box.remove();
  }
  nodes.forEach(function(n,i){n.need=_reproCardHeights.get(keys[i]);});
}
function reproHeadHTML() {
  return '<div class="repro-head"><strong>Project graph</strong>'
    +'<div class="repro-viewport-controls" role="group" aria-label="Graph viewport">'
    +reproButton('−','zoom-out','','Zoom out')+'<span id="repro-zoom"></span>'
    +reproButton('+','zoom-in','','Zoom in')+reproButton('Fit','fit')+'</div>'
    +reproButton('Overview','overview','','Project overview')+'</div>';
}
function drawReproView(container,data) {
  if(!container||!data)return;
  (data.graph.dependencies && data.graph.dependencies.tasks || []).forEach(function(t){pathTitles[t.path]=t.title;});
  var focused=document.activeElement,focusId=focused&&focused.id;
  var openMenu=container.querySelector('.rp-menu[open]');
  var menuKey=openMenu&&openMenu.dataset.rpMenu;
  var filteredGraph=workspaceGraph(data.graph);
  if(_reproSelected&&!(data.graph.steps||[]).some(function(s){return s.name===_reproSelected;})){_reproNotice='The selected step was removed. Select another step.';_reproSelected='';_reproNav.selected='';}
  var visibleGraph=reproTypeFilter(filteredGraph),project=reproProject(visibleGraph),statuses=reproStatusIndex(data),paths=reproTasks(data.graph);
  var model=reproHierarchy(visibleGraph,_reproNav,project,data.graph);
  var owner=reproPortOwner();
  model.inspection=owner&&(owner.ins.length||owner.outs.length)?{
    id:owner.id,ins:owner.ins.length,outs:owner.outs.length,compact:window.innerWidth<760,
    height:Math.max(reproPortHeight(owner.ins),reproPortHeight(owner.outs))
  }:null;
  reproMeasureCards(model,statuses);
  var signature=JSON.stringify([model.inspection,model.nodes.map(function(n){return [n.id,n.parent,n.expanded,n.children.length?n.html:n.need];}),model.edges]);
  var oldCanvas=container.querySelector('.repro-canvas'),same=_reproLayoutCache&&_reproLayoutCache.signature===signature&&oldCanvas;
  if(oldCanvas){
    if(_reproViewNext!=='restore'){_reproViewport.x-=oldCanvas.scrollLeft;_reproViewport.y-=oldCanvas.scrollTop;}
    oldCanvas.scrollLeft=0;oldCanvas.scrollTop=0;
  }
  var oldLayout=_reproLayoutCache&&_reproLayoutCache.layout, lay=same?_reproLayoutCache.layout:reproLayoutCards(model);
  lay.model=model;
  var anchor=_reproPreserve||_reproSelected||'task:'+activePath;_reproPreserve='';
  if(!same&&oldLayout&&oldLayout.pos[anchor]&&lay.pos[anchor]&&!_reproViewNext){_reproViewport.x+=(oldLayout.pos[anchor].x-lay.pos[anchor].x)*_reproViewport.zoom;_reproViewport.y+=(oldLayout.pos[anchor].y-lay.pos[anchor].y)*_reproViewport.zoom;}
  _reproLayoutCache={signature:signature,layout:lay};
  var findings=data.graph.findings||[];
  var errors=findings.filter(function(f){return f.severity==='error';}).length;
  _reproDrawn={steps:project.steps,statuses:statuses,status:data.status,graph:visibleGraph};var scope=reproScopeHTML(_reproDrawn);
  var diagnosticLabel=(errors?errors+' error'+(errors===1?'':'s'):'')+(errors&&findings.length>errors?' · ':'')+(findings.length>errors?(findings.length-errors)+' warning'+(findings.length-errors===1?'':'s'):'');
  container.innerHTML=reproHeadHTML()
    +'<p class="repro-sentence">'+reproSentenceHTML(_reproDrawn)+'</p>'
    +'<div class="repro-summary"><span id="repro-step-count">'+scope.count+'</span><details class="rp-menu rp-legend-menu" data-rp-menu="legend"><summary>Status key</summary><div class="rp-menu-body">'+scope.legend+'</div></details>'
    +((filteredGraph.step_edges||[]).length?'<details class="rp-menu rp-files-menu" data-rp-menu="files"><summary title="Filter dependencies by file type">Files'+(_reproHiddenTypes.length?' · '+_reproHiddenTypes.length+' hidden':'')+'</summary><div class="rp-menu-body">'+reproTypeMenuHTML(filteredGraph)+'</div></details>':'')
    +(findings.length?'<details class="rp-menu rp-diagnostics" data-rp-menu="diagnostics"><summary>'+escapeHtml(diagnosticLabel)+'</summary><div class="rp-menu-body">'+reproFindingsHTML(findings)+'</div></details>':'')
    +(data.status.unavailable?'<span class="repro-hint">State unavailable</span>':'')+(data.status.refreshing?'<span class="repro-hint rp-refreshing" role="status">Checking changed files…</span>':'')+'</div>'
    +'<p id="repro-notice" role="status"></p>'
    +'<div class="repro-stage"><div class="repro-canvas" tabindex="0" aria-label="Dependency graph. Select a task or step to inspect its files. Expand a task to see its contents. Scroll or drag to pan; pinch to zoom. Arrow keys pan, plus and minus zoom, zero fits."><div class="repro-plot" style="width:'+lay.width+'px;height:'+lay.height+'px">'+(same?'':reproGraphHTML(lay,statuses))+'</div></div>'
    +(!model.nodes.length?'<p class="repro-empty">'+(workspaceFilterCount()?'No tasks match these filters. Clear the filter bar to restore all tasks.':paths.length?'No active tasks are available in the project graph.':'No active tasks in this tree.')+'</p>':'')
    +'<div id="repro-connection-label" role="status"></div></div>';


  if(same){var fresh=container.querySelector('.repro-canvas');oldCanvas.querySelector('.repro-plot').innerHTML=reproGraphHTML(lay,statuses);fresh.replaceWith(oldCanvas);}
  reproApplySelection();
  container.onclick=onReproClick;
  reproBindEdges(container);
  var evidence=document.getElementById('repro-edge-detail');
  if(evidence&&evidence.dataset.wire){
    var wire=document.getElementById(evidence.dataset.wire);
    if(wire)reproShowWire(wire,false);else reproCloseGraphDetail(false);
  }
  container.onkeydown=function(e){if(e.key==='Escape'){reproCloseFloats(true);container.querySelectorAll('.rp-menu[open]').forEach(function(menu){menu.open=false;menu.querySelector('summary').focus();});reproCloseGraphDetail(true);}if((e.key==='Enter'||e.key===' ')&&e.target.matches('.rp-wire')){e.preventDefault();onReproClick(e);}};
  reproBindHead(container);reproBindViewport(container);reproBindExplain(container);renderReproDetail(_reproSelected);reproReaderControls();reproSizeWorkspace();
  if(menuKey){var menu=container.querySelector('[data-rp-menu="'+menuKey+'"]');if(menu)menu.open=true;}
  if(_reproViewNext==='open'||_reproViewNext==='step')reproOpen();
  else {
    var fit=_reproViewNext==='fit';_reproViewNext='';
    if(fit)reproFit();else reproTransform();
  }
  if(focusId){var target=document.getElementById(focusId);if(target)target.focus({preventScroll:true});}
}
var _reproPreserve='', _reproDrawn=null;
function reproBindHead(container) {
  var key=container.querySelector('.rp-legend-menu'), trigger=key.querySelector('summary'), timer;
  key.onpointerenter=function(e){
    if(e.pointerType==='touch')return;
    clearTimeout(timer);
    key.open=true;
  };
  key.onpointerleave=function(e){
    if(e.pointerType!=='touch')timer=setTimeout(function(){
      if(!trigger.matches(':focus-visible'))key.open=false;
    },160);
  };
  trigger.onfocus=function(){if(trigger.matches(':focus-visible'))key.open=true;};
  trigger.onblur=function(){if(!key.matches(':hover'))key.open=false;};
  trigger.onclick=function(e){if(key.open && e.pointerType==='mouse')e.preventDefault();};
  container.querySelectorAll('.rp-menu').forEach(function(menu){menu.ontoggle=function(){if(menu.open)container.querySelectorAll('.rp-menu').forEach(function(other){if(other!==menu)other.open=false;});};});
}
function reproTransform() {
  var plot = document.querySelector('#view-reproduction .repro-plot');
  if (!plot) return;
  plot.style.transform = 'translate(' + _reproViewport.x + 'px,' + _reproViewport.y + 'px) scale(' + _reproViewport.zoom + ')';
  plot.classList.toggle('is-zoomed-out', _reproViewport.zoom < 0.55);
  reproUpdateLocate();
  if(currentView==='reproduction')history.replaceState(Object.assign({},history.state||{},{rpViewport:Object.assign({},_reproViewport)}),'',location.href);
  document.getElementById('repro-zoom').textContent = Math.round(_reproViewport.zoom * 100) + '%';
}
function reproFit() {
  var canvas = document.querySelector('#view-reproduction .repro-canvas');
  if (!canvas || !_reproLayoutCache) return;
  var lay = _reproLayoutCache.layout;
  _reproViewport = { x: 12, y: 12, zoom: Math.min(1, (canvas.clientWidth - 24) / lay.width, (canvas.clientHeight - 24) / lay.height) };
  reproTransform();
}
/* Open at a readable scale: the whole graph when it fits at 80% or more,
   otherwise 80% on the selected step or task (centered when it fits, else from
   its top-left corner), clamped to the graph's edges. */
var REPRO_OPEN_ZOOM = 0.8, REPRO_MIN_ZOOM = 0.05;
function reproOpen() {
  var canvas = document.querySelector('#view-reproduction .repro-canvas');
  if (!canvas || !_reproLayoutCache) return;
  var lay = _reproLayoutCache.layout, w = canvas.clientWidth, h = canvas.clientHeight;
  // A direct link can start in the full-screen reader. Consume its placement
  // only once the map is visible, so later returns keep a manual pan or zoom.
  if(!w||!h)return;
  var step=_reproViewNext==='step';_reproViewNext='';
  if(step){_reproViewport.zoom=1;reproCenter();reproRevealPortRows(true);return;}
  var fit = Math.min(1, (w - 24) / lay.width, (h - 24) / lay.height);
  if (fit >= REPRO_OPEN_ZOOM) { reproFit(); return; }
  var zoom = REPRO_OPEN_ZOOM, pos = lay.pos[(_reproSelected && lay.model.reps[_reproSelected]) || lay.model.taskReps[activePath]];
  var x = 12, y = 12;
  if (pos) {
    x = pos.width * zoom <= w - 48 ? w / 2 - (pos.x + pos.width / 2) * zoom : 24 - pos.x * zoom;
    y = pos.height * zoom <= h - 48 ? h / 2 - (pos.y + pos.height / 2) * zoom : 24 - pos.y * zoom;
  }
  _reproViewport = { x: Math.min(12, Math.max(w - 12 - lay.width * zoom, x)),
    y: Math.min(12, Math.max(h - 12 - lay.height * zoom, y)), zoom: zoom };
  reproTransform();
  if(lay.railBoxes)reproRevealPortRows(!!_reproSelected);
}
function reproCenter() {
  var canvas = document.querySelector('#view-reproduction .repro-canvas');
  var layout=_reproLayoutCache&&_reproLayoutCache.layout;
  var pos=layout&&layout.pos[(_reproSelected&&layout.model.reps[_reproSelected])||layout.model.taskReps[activePath]||'task:'+activePath];
  if (!canvas || !pos) return;
  _reproViewport.x = canvas.clientWidth / 2 - (pos.x + pos.width / 2) * _reproViewport.zoom;
  _reproViewport.y = canvas.clientHeight / 2 - (pos.y + Math.min(pos.height,108) / 2) * _reproViewport.zoom;
  reproTransform();
}
/* Reader links retain zoom. When all file endpoints are offscreen, prefer the
   originating step, then a writer, then a reader (including folded task cards). */
function reproSelectionCards(canvas){
  var layout=_reproLayoutCache&&_reproLayoutCache.layout;
  if(!layout)return [];
  if(_reproFile){
    var primary=canvas.querySelectorAll('.is-file-end.is-file-primary');
    return Array.from(primary.length?primary:canvas.querySelectorAll('.is-file-end'));
  }
  var id=_reproSelected?layout.model.reps[_reproSelected]:layout.model.taskReps[activePath];
  var node=id&&canvas.querySelector('[data-node-id="'+CSS.escape(id)+'"]');
  return node?[node]:[];
}
function reproCardBounds(node){return (node.querySelector('.rp-task-name')||node).getBoundingClientRect();}
function reproFileFallback(nodes){
  var file=reproFiles()[_reproFile],layout=_reproLayoutCache.layout;
  var cards=new Map(nodes.map(function(node){return [node.dataset.nodeId,node];}));
  var origin=_fileOverview&&cards.get(layout.model.reps[_fileOverview.originStep]);
  if(origin)return origin;
  var owners=new Map(_reproData.graph.steps.map(function(s){return [s.name,s.task];}));
  function first(names){
    var visible=names.filter(function(name){return cards.has(layout.model.reps[name]);});
    visible.sort(function(a,b){
      var x=owners.get(a),y=owners.get(b);
      return reproTaskTitle(x).localeCompare(reproTaskTitle(y))||x.localeCompare(y)||a.localeCompare(b);
    });
    return cards.get(layout.model.reps[visible[0]]);
  }
  return first(reproFileOriginSteps(file,_fileOverview))||first(file.producers)||first(file.readers)||nodes[0];
}
function reproBringSelectionIntoView(){
  var canvas=document.querySelector('#view-reproduction .repro-canvas');
  if(!canvas||!canvas.clientWidth)return;
  var nodes=reproSelectionCards(canvas);
  var area=canvas.getBoundingClientRect();
  if(!nodes.length||nodes.some(function(node){
    var r=reproCardBounds(node);return r.right>area.left&&r.left<area.right&&r.bottom>area.top&&r.top<area.bottom;
  }))return;
  function offset(start,end,low,high){
    if(end-start>high-low)return start<low&&end>high?0:low-start;
    return Math.max(0,low-start)+Math.min(0,high-end);
  }
  var rect=reproCardBounds(_reproFile?reproFileFallback(nodes):nodes[0]);
  _reproViewport.x+=offset(rect.left,rect.right,area.left+12,area.right-12);
  _reproViewport.y+=offset(rect.top,rect.bottom,area.top+12,area.bottom-12);
  reproTransform();
}
/* Only a fresh step link can change the scale. Keep the user's zoom on selection. */
function reproRevealPortRows(fitOnOpen){
  var canvas=document.querySelector('#view-reproduction .repro-canvas');
  if(!canvas||!canvas.clientWidth)return;
  var rails=canvas.querySelectorAll('.rp-map-ports');if(!rails.length)return;
  var card=canvas.querySelector('.repro-node.is-selected,.rp-task.is-selected .rp-task-head');
  if(!card)return;
  var rects=[card.getBoundingClientRect()].concat(Array.from(rails,function(el){return el.getBoundingClientRect();}));
  var area=canvas.getBoundingClientRect();
  function span(near,far){
    var start=Math.min(...rects.map(r=>r[near])),end=Math.max(...rects.map(r=>r[far]));
    var room=area[far]-area[near],extra=room-(end-start);
    var pad=Math.min(8,extra/2);
    var shift=extra<0 ? (near==='top'?area.top+4-start:0)
      : Math.max(0,area[near]+pad-start)+Math.min(0,area[far]-pad-end);
    return {fit:(room-16)/(end-start),shift:shift};
  }
  var x=span('left','right'),y=span('top','bottom'),fit=Math.min(x.fit,y.fit);
  if(fitOnOpen && fit<1){
    _reproViewport.zoom=Math.max(REPRO_MIN_ZOOM,_reproViewport.zoom*fit);
    reproCenter();
    return reproRevealPortRows();
  }
  _reproViewport.x+=x.shift;_reproViewport.y+=y.shift;reproTransform();
}
function reproZoomAt(canvas, zoom, x, y, camera) {
  var viewport = camera ? camera.viewport : _reproViewport;
  zoom=Math.max(REPRO_MIN_ZOOM,Math.min(3,zoom));
  var ratio=zoom/viewport.zoom;
  viewport.x=x-(x-viewport.x)*ratio;
  viewport.y=y-(y-viewport.y)*ratio;
  viewport.zoom=zoom;
  if(camera)camera.transform();else reproTransform();
}
function reproBindViewport(container,camera) {
  function view(){return camera?camera.viewport:_reproViewport;}
  function transform(){if(camera)camera.transform();else reproTransform();}
  function zoomAt(scale,x,y){reproZoomAt(canvas,scale,x,y,camera);}
  var canvas = container.querySelector('.repro-canvas');
  if (!canvas || canvas._rpBound) return;
  canvas._rpBound=true;
  var drag=null, gesture=null, touch=null;
  function point(e) {
    var rect=canvas.getBoundingClientRect();
    return {x:Number.isFinite(e.clientX)?e.clientX-rect.left:canvas.clientWidth/2,
      y:Number.isFinite(e.clientY)?e.clientY-rect.top:canvas.clientHeight/2};
  }
  canvas.addEventListener('wheel',function(e){
    if(camera&&!e.ctrlKey)return;
    e.preventDefault();
    if(gesture)return;
    var unit=e.deltaMode===1?16:e.deltaMode===2?canvas.clientHeight:1;
    if(e.ctrlKey){var at=point(e);zoomAt(view().zoom*Math.exp(-e.deltaY*unit*0.01),at.x,at.y);}
    else{view().x-=e.deltaX*unit;view().y-=e.deltaY*unit;transform();}
  },{passive:false});
  /* Use the contacts' midpoint for touch zoom and pan. Safari also emits
     gesture events for trackpads, which have no touch contacts. */
  function contacts(touches){
    if(!touches.length)return null;
    var a=point(touches[0]),b=touches[1]?point(touches[1]):a;
    return {x:(a.x+b.x)/2,y:(a.y+b.y)/2,distance:Math.hypot(a.x-b.x,a.y-b.y)};
  }
  function resetTouch(e){touch=contacts(e.touches);gesture=null;}
  canvas.addEventListener('touchstart',resetTouch,{passive:true});
  canvas.addEventListener('touchend',resetTouch);
  canvas.addEventListener('touchcancel',resetTouch);
  canvas.addEventListener('touchmove',function(e){
    var next=contacts(e.touches);
    if(!touch||!next||(camera&&e.touches.length===1))return;
    e.preventDefault();
    view().x+=next.x-touch.x;
    view().y+=next.y-touch.y;
    if(touch.distance&&next.distance)zoomAt(view().zoom*next.distance/touch.distance,next.x,next.y);
    else transform();
    touch=next;
  },{passive:false});
  canvas.addEventListener('gesturestart',function(e){
    e.preventDefault();if(touch)return;
    gesture={zoom:view().zoom,scale:e.scale||1};drag=null;
  },{passive:false});
  canvas.addEventListener('gesturechange',function(e){
    e.preventDefault();if(!gesture)return;
    var at=point(e);zoomAt(gesture.zoom*e.scale/gesture.scale,at.x,at.y);
  },{passive:false});
  canvas.addEventListener('gestureend',function(e){e.preventDefault();gesture=null;},{passive:false});
  canvas.onpointerdown = function(e) {
    if(e.pointerType==='touch'||e.button!==0||e.target.closest('button, [data-rp-action]'))return;
    drag={id:e.pointerId,x:e.clientX,y:e.clientY,panX:view().x,panY:view().y};
    canvas.setPointerCapture(e.pointerId);canvas.focus({preventScroll:true});canvas.classList.add('is-panning');
  };
  canvas.onpointermove=function(e){if(drag&&drag.id===e.pointerId){
    view().x=drag.panX+e.clientX-drag.x;view().y=drag.panY+e.clientY-drag.y;transform();
  }};
  canvas.onpointerup=canvas.onpointercancel=canvas.onlostpointercapture=function(){drag=null;canvas.classList.remove('is-panning');};
  canvas.onkeydown=function(e){
    if(e.target!==canvas)return;
    var offsets={ArrowLeft:[40,0],ArrowRight:[-40,0],ArrowUp:[0,40],ArrowDown:[0,-40]};
    if(offsets[e.key]){e.preventDefault();view().x+=offsets[e.key][0];view().y+=offsets[e.key][1];transform();}
    else if(['+','=','-'].indexOf(e.key)>=0){e.preventDefault();zoomAt(view().zoom*(e.key==='-'?0.8:1.25),canvas.clientWidth/2,canvas.clientHeight/2);}
    else if(e.key==='0'){e.preventDefault();if(camera)camera.fit();else reproFit();}
    else if(e.key.toLowerCase()==='c'){e.preventDefault();if(camera)camera.center();else reproCenter();}
  };
}

/* The Status key: what each word means and what to do about it. The states a
   healthy project never shows appear only when a step has one. */
var REPRO_KEY = [
  [['fresh'], 'The outputs match the current code and data.', 'Nothing'],
  [['passed'], 'The check held on the current files.', 'Nothing'],
  [['stale'], 'This step or check changed itself: its script, inputs, command or outputs. Or its last run did not write an output.', 'Build, or accept with a reason'],
  [['affected'], 'Nothing here changed, but an earlier step is out of date. This may turn out current.', 'Go to the step it names'],
  [['failed'], 'The script stopped with an error, or the check did not hold.', 'Read the log'],
  [['accepted'], 'Kept with a reason, not run on the current files.', 'Run it if in doubt'],
  [['missing', 'never-run'], 'An output is not here, or the step has no saved run.', 'Build'],
  [['unverified'], 'This computer cannot read one of its files.', 'Download or obtain the file'],
  [['running'], 'A build is running it now.', 'Wait'],
  [['unknown'], 'Its state could not be read.', 'Run <code>superra repro status</code>']
];
function reproLegendHTML(steps, byName, status, label) {
  var counts = {};
  steps.forEach(function(s) { var st = reproDisplayState(byName[s.name], s.kind === 'check'); counts[st] = (counts[st] || 0) + 1; });
  var rows = REPRO_KEY.map(function(row) {
    var n = row[0].reduce(function(sum, state) { return sum + (counts[state] || 0); }, 0);
    if (!n && ['running', 'unknown'].indexOf(row[0][0]) >= 0) return '';
    return '<tr class="repro-legend-item' + (n ? '' : ' is-off') + '" data-state="' + row[0][0] + '"><th scope="row">' + row[0].map(function(state) {
      var def = REPRO_STATE_BY_KEY.get(state);
      return '<span class="repro-key-word">' + (def.step || def.mark ? reproStateMark(state) : '') + (def.check || def.mark ? reproStateMark(state, true) : '') + reproStateWord(state) + '</span>';
    }).join('') + '</th><td>' + row[1] + '</td><td>' + row[2] + '</td><td class="repro-count">' + n + '</td></tr>';
  }).join('');
  var banner = status.unavailable
    ? '<div class="repro-findings">Runner state is unavailable, so every step reads <code>unknown</code>: '
      + escapeHtml(status.unavailable) + '</div>'
    : '';
  function wire(cls, text) { return '<span><svg class="repro-legend-wire' + cls + '" width="28" height="8" aria-hidden="true"><line x1="0" y1="4" x2="28" y2="4"/></svg> ' + text + '</span>'; }
  return '<table class="repro-legend"><caption>' + label + '. A round mark is a step, a box is a check.</caption>'
    + '<thead><tr><th scope="col">Shown as</th><th scope="col">Meaning</th><th scope="col">What you do</th><th scope="col">Count</th></tr></thead><tbody>' + rows + '</tbody></table>'
    + '<p class="repro-legend-wires">' + wire('', 'a file one step writes and another reads') + wire(' is-logical', 'a link between tasks with no file behind it')
    + '<span>' + REPRO_CLOUD_HTML + ' online-only here</span></p>' + banner;
}

function reproFindingsHTML(findings) {
  if (!findings || !findings.length) return '';
  var rows = findings.map(function(f) {
    return '<li tabindex="-1"' + (typeof f.task_path === 'string' ? ' data-finding-task="' + escapeAttr(f.task_path) + '"' : '')
      + '><span class="repro-sev' + (f.severity === 'warning' ? ' is-warning' : '') + '">['
      + escapeHtml(String(f.severity).toUpperCase()) + ']</span>'
      + (typeof f.task_path==='string' ? reproTaskLink(f.task_path) + ' ' : '')
      + escapeHtml(f.message) + '</li>';
  }).join('');
  var errors = findings.filter(function(f) { return f.severity === 'error'; }).length;
  var warnings = findings.length - errors;
  var parts = [];
  if (errors) parts.push(errors + ' error' + (errors === 1 ? '' : 's')
    + ' — builds of the steps they touch are blocked. Step cycles keep their parsed steps for inspection; a malformed declaration registers none of its steps');
  if (warnings) parts.push(warnings + ' warning' + (warnings === 1 ? '' : 's')
    + ' — valid active steps are drawn; inspect the dependency evidence below');
  return '<div class="repro-findings">' + escapeHtml(parts.join('; ')) + '.<ul>'
    + rows + '</ul></div>';
}

function reproNodeId(name) {
  return 'repro-node-' + encodeURIComponent(name);
}

function reproDuration(seconds) {
  if (seconds == null) return '';
  if (seconds < 1) return Math.round(seconds * 1000) + ' ms';
  if (seconds < 60) return seconds.toFixed(1) + ' s';
  return Math.floor(seconds / 60) + 'm ' + Math.round(seconds % 60) + 's';
}

function onReproClick(event) {
  var control = event.target.closest('[data-rp-action]');
  if (control) {
    event.preventDefault();
    var action = control.dataset.rpAction, value = control.dataset.value;
    var menu=control.closest('.rp-menu');if(menu)menu.open=false;
    if(control.closest('#rp-explain-card')&&action==='file-open')reproCloseExplain(true);
    if(action==='task'){
      reproCloseExplain(true);
      if(!control.closest('.repro-plot, #repro-step-count')){reproFollowTask(value);return;}
      reproSelectTask(value);
      if(currentView==='reproduction'&&_reproReaderClosed&&(reproPhone.matches||reproPaneBounds().split))reproSetReader(true);
      reproRevealPortRows();
      var title=document.querySelector('#view-reproduction .rp-task.is-selected .rp-task-title');if(title)title.focus({preventScroll:true});
    }
    else if(action==='overview'){_workspaceFilters=emptyWorkspaceFilters();workspacePopClose(false);applyWorkspaceFilters(false);reproNavigate({expanded:[]},true);}
    else if(action==='show-selected'){reproBringSelectionIntoView();var canvas=document.querySelector('#view-reproduction .repro-canvas');if(canvas)canvas.focus({preventScroll:true});}
    else if(action==='full-reader'){if(_reproReaderCompact)reproSetReader(false);else showView('workspace');}
    else if(action==='declaration')reproOpenDeclaration();
    else if(action==='locate-step'){
      var graph=control.closest('.active-node-body').querySelector(':scope > .task-graph');
      if(graph)graph.locate(value);
    }
    else if(action==='history-back')history.back();
    else if(action==='copy-command')reproCopyCommand(control);
    else if(action==='file-preview')readerLoadPreview(control.closest('.repro-file-preview'));
    else if(action==='build-menu')reproOpenBuildMenu(control);
    else if(action==='build')reproStartBuild(value,control.dataset.mode||'');
    else if(action==='build-mode')reproSetBuildMode(control);
    else if(action==='build-stop')reproStopBuild(value);
    else if(action==='build-dismiss')reproDismissBuild(value);
    else if(action==='accept-menu')reproOpenAccept(control);
    else if(action==='accept')reproAccept(control);
    else if(action==='accept-cancel')reproCloseBuildMenu(true);
    else if(action==='approve-menu')approvalOpen(control);
    else if(action==='approve')approvalGive(control);
    else if(action==='approve-undo')approvalUndo(control);
    else if(action==='approve-notes')approvalShowNotes(value);
    else if(action==='explain-pin')reproPinExplain();
    else if(action==='explain-close')reproCloseExplain(true);
    else if(action==='fold'){
      var expanded=new Set(_reproNav.expanded||[]);_reproPreserve='task:'+value;
      if(expanded.has(value))expanded.delete(value);else expanded.add(value);
      reproNavigate({expanded:Array.from(expanded)},false);
      var toggle=Array.from(document.querySelectorAll('#view-reproduction [data-rp-action=fold]')).find(function(b){return b.dataset.value===value;});if(toggle)toggle.focus({preventScroll:true});
    }
    else if(action==='edge')reproShowWire(control,true);
    else if(action==='close-edge')reproCloseGraphDetail(true);
    else if(action==='finding')reproShowFinding(value);
    else if(action==='related'&&control.closest('[data-port-side]')){
      var row=control.closest('[data-port-side]');
      beginFileInspection(row.querySelector('.rp-port').dataset.value,false,row.dataset.portSide);
      reproFollowFileStep(value);
    }
    else if(action==='open'||action==='related')revealReproStep(value);
    else if(action==='select'){
      selectReproStep(value);reproRevealPortRows();
      var selected=document.getElementById(reproNodeId(value));if(selected)selected.focus({preventScroll:true});
    }
    else if(action==='lineage-step')addLineageAnchor({step:value},control.dataset.direction);
    else if(action==='file-open'){
      var row=control.closest('[data-port-side]'),ownerRow=control.closest('#repro-detail[data-step],.rp-map-ports,#task-files');
      inspectFile(value,!!control.closest('#task-preview'),ownerRow&&row?row.dataset.portSide:'',control.closest('.rp-dep-route'));
    }
    else if(action==='reveal-filtered'){
      if(_fileOverview)_fileOverview.filtered=false;
      _projectMap=true;_workspaceFilters=emptyWorkspaceFilters();
      if(!_reproFile)reproRevealOwner(_reproSelected?activePath:(parentPath(activePath)||''));
      applyWorkspaceFilters(true);reproBringSelectionIntoView();
    }
    else if(action==='file-filter')addLineageAnchor({file:value},control.dataset.direction);
    else if(action==='lineage-task')addLineageAnchor({task:value},control.dataset.direction);
    else if((action==='back-to-file'||action==='file-close')&&history.state&&history.state.readerBack===action)history.back();
    else if(action==='back-to-file'&&_fileOverview){
      _reproFile=_fileOverview.focus;_reproInspectorClosed=false;reproReaderChoice(true);
      var previous=_fileOverview.beforeStep||_fileOverview;
      _reproNav.expanded=previous.expanded.slice();
      _reproSelected=_reproNav.selected=previous.selected;
      var was=restoring;restoring=true;setActive(previous.path);restoring=was;
      _reproViewport=Object.assign({},previous.viewport);_reproViewNext='restore';reproPushHash();
      if(currentView==='reproduction')drawReproView(document.getElementById('view-reproduction'),_reproData);
      else renderReproDetail(_reproSelected);
      queueReaderReturn(previous.reader);
    }
    else if(action==='file-step')reproFollowFileStep(value);
    else if(action==='file-downstream'){
      leaveFileNeighborhood(true);
      reproRevealOwner(activePath);_reproViewNext='open';addLineageAnchor({step:value},control.dataset.direction);
    }
    else if(action==='file-close'){
      var returnReader=_fileOverview&&_fileOverview.reader;
      var anchor=fileFocusAnchor();
      if(anchor&&anchor.file===_reproFile)_workspaceFilters.lineage.splice(_workspaceFilters.lineage.indexOf(anchor),1);
      restoreFileOverview();applyWorkspaceFilters(false);reproPushHash();
      if(currentView==='reproduction')drawReproView(document.getElementById('view-reproduction'),_reproData);
      else renderReproDetail(_reproSelected);
      queueReaderReturn(returnReader);
    }
    else if(action==='port-group'){
      // A redraw can arrive before the browser sends the deferred toggle event.
      var group=control.parentElement;
      _reproPortsOpen.closed[value]=group.open;
      group.open=!group.open;
    }
    else if(action==='port-fold'){
      reproPortsSync();
      var folds=_reproPortsOpen.folders||(_reproPortsOpen.folders={}),foldIn=control.closest('#repro-detail')||document;folds[value]=!folds[value];
      reproDrawPorts(document.getElementById('view-reproduction'));if(foldIn!==document)renderReproDetail(_reproSelected);
      var fold=Array.from(foldIn.querySelectorAll('.rp-port-fold')).find(function(b){return b.dataset.value===value;});if(fold)fold.focus({preventScroll:true});
    }
    else if(action==='port-reader'){
      if(_reproFile){
        if(_reproSelected)selectReproStep(_reproSelected);else reproSelectTask(activePath);
        reproPushHash();
      }
      if(_reproReaderClosed)reproSetReader(true);
      if(_reproSelected){
        var section=document.querySelector(value==='in'?'#repro-detail [data-detail-section="inputs"]':'#repro-detail [data-outputs]');
        if(section){
          if(value==='in')section.open=true;
          section.querySelectorAll('.file-more').forEach(d=>{d.open=true;});
          section.querySelector('.reader-section-title').focus();
        }
      } else {
        _reproPortsOpen[value]=true;reproTaskRelations.open=true;
        reproDrawPorts(document.getElementById('view-reproduction'));
        var side=reproTaskRelations.querySelector('[data-side="'+value+'"]');
        if(side){side.querySelectorAll('details').forEach(function(d){d.open=true;});reproTaskRelations.querySelector('summary').focus({preventScroll:true});side.scrollIntoView({block:'nearest'});}
      }
    }
    else if(action==='ports-more'){_reproPortsOpen[value]=!_reproPortsOpen[value];reproDrawPorts(document.getElementById('view-reproduction'));var more=document.querySelector('#task-files .rp-ports-'+value+' .rp-port-more');if(more)more.focus({preventScroll:true});}
    else if (action === 'fit') reproFit();
    else if (action === 'zoom-in' || action === 'zoom-out') {
      var canvas = document.querySelector('#view-reproduction .repro-canvas');
      if (canvas) {
        reproZoomAt(canvas,_reproViewport.zoom*(action==='zoom-in'?1.25:0.8),canvas.clientWidth/2,canvas.clientHeight/2);
      }
    } else if (action === 'close-detail') {
      _reproInspectorClosed = true;
      renderReproDetail('');
      var selected = document.getElementById(reproNodeId(_reproSelected));
      if (selected) selected.focus({ preventScroll: true });
    }
    return;
  }
  if (event.target.closest('#rp-explain-card')) { reproPinExplain(); return; }
  var node = event.target.closest('.repro-node');
  if (node && node.dataset.step) { selectReproStep(node.dataset.step); return; }
  var link = event.target.closest('.repro-task-link');
  if (link && link.dataset.path !== undefined) reproFollowTask(link.dataset.path);
}

/* Open the diagnostics and focus the first finding filed on *path*. */
function reproShowFinding(path) {
  var menu=document.querySelector('#view-reproduction .rp-diagnostics');if(!menu)return;
  menu.open=true;
  var row=Array.from(menu.querySelectorAll('li[data-finding-task]')).find(function(li){return li.dataset.findingTask===path;});
  if(row){row.scrollIntoView({block:'nearest'});row.focus({preventScroll:true});}
}
/* The selection describes one hop. The dependency filter separately traverses
   the full lineage. A logical task prerequisite has no specific step endpoint. */
function reproDirectContext(graph,anchor){
  var set={steps:new Set(),tasks:new Set(),edges:new Set()},owners=new Map(),inside=new Set();
  (graph.steps||[]).forEach(function(s){
    owners.set(s.name,s.task);
    if(anchor.step?s.name===anchor.step:reproWithin(s.task,anchor.task))inside.add(s.name);
  });
  function addStep(name){if(owners.has(name)){set.steps.add(name);set.tasks.add(owners.get(name));}}
  inside.forEach(addStep);
  (graph.step_edges||[]).forEach(function(e){
    if(!inside.has(e.from)&&!inside.has(e.to))return;
    set.edges.add(reproLineageKey(e));addStep(e.from);addStep(e.to);
  });
  if(anchor.task!==undefined){
    var tasks=reproTasks(graph);
    tasks.forEach(function(p){if(reproWithin(p,anchor.task))set.tasks.add(p);});
    (graph.dependencies&&graph.dependencies.logical||[]).forEach(function(e){
      if(!reproWithin(e.from,anchor.task)&&!reproWithin(e.to,anchor.task))return;
      set.edges.add(reproLineageKey(e));set.tasks.add(e.from);set.tasks.add(e.to);
    });
  }
  return set;
}
function reproSelectionNotice(container,model){
  var blocked=false,message='';
  if(workspaceFilterCount()){
    if(_reproFile){
      var file=reproFiles()[_reproFile];
      blocked=!!file&&!file.producers.concat(file.readers).some(function(name){return model.reps[name];});
      message='Filters hide the steps around this file.';
    }else if(_reproSelected){
      blocked=!model.reps[_reproSelected];message='Filters hide this step on the graph.';
    }else if(activePath){
      blocked=!workspaceTaskMatches(activePath);message='Filters hide this task on the graph.';
    }
  }
  var notice=container.querySelector('#repro-notice');
  if(notice)notice.innerHTML=blocked?message+' '+reproButton('Clear filters and reveal','reveal-filtered')
    :escapeHtml(_reproNotice||(!model.taskReps[activePath]&&activePath&&!_reproFile?'This task is not in the active project graph.':''));
}
/* Restyle the selected neighborhood without laying out the graph again. */
function reproApplySelection() {
  var container=document.getElementById('view-reproduction'),drawn=_reproDrawn;
  if(!container||!drawn||!_reproData)return;
  var boxes=_reproLayoutCache.layout.railBoxes,owner=reproPortOwner();
  var id=owner&&(owner.ins.length||owner.outs.length)&&_reproLayoutCache.layout.pos[owner.id]?owner.id:null;
  if((boxes?boxes.owner:null)!==id){
    drawReproView(container,_reproData);
    return;
  }
  var filePath=_reproFile||(_fileOverview&&_fileOverview.focus),file=filePath&&reproFiles()[filePath];
  var anchor=_reproSelected?{step:_reproSelected}:activePath?{task:activePath}:null;
  var set=!file&&anchor?reproDirectContext(drawn.graph,anchor):null,lit=new Set(),plot=container.querySelector('.repro-plot');
  var scope=file?reproScopeHTML(drawn,null,{steps:new Set(file.producers.concat(file.readers)),file:file})
    :reproScopeHTML(drawn,anchor,set);
  if(set)set.tasks.forEach(function(p){lit.add(p);while(p){p=parentPath(p);lit.add(p);}});
  if(plot)plot.classList.toggle('has-lineage',!!set);
  container.querySelectorAll('.repro-node').forEach(function(n){n.classList.toggle('is-selected',n.dataset.step===_reproSelected);n.classList.toggle('in-lineage',!!set&&set.steps.has(n.dataset.step));});
  container.querySelectorAll('.rp-task').forEach(function(n){n.classList.toggle('in-lineage',!!set&&lit.has(n.dataset.task));});
  var edges=_reproLayoutCache&&_reproLayoutCache.layout.edges||[];
  container.querySelectorAll('.repro-edges .rp-wire').forEach(function(w){var e=edges[Number(w.dataset.value)]||{evidence:[]};
    w.classList.toggle('is-lit',!!_reproSelected&&e.evidence.some(function(r){return (r.from||r.producer)===_reproSelected||(r.to||r.consumer)===_reproSelected;}));
    w.classList.toggle('in-lineage',!!set&&e.evidence.some(function(r){return set.edges.has(reproLineageKey(r));}));});
  var count=document.getElementById('repro-step-count'),legend=container.querySelector('.rp-legend-menu .rp-menu-body');
  if(count)count.innerHTML=scope.count;if(legend)legend.innerHTML=scope.legend;
  reproDrawPorts(container);reproSelectionNotice(container,_reproLayoutCache.layout.model);
}
/* The summary count and Status key body over the visible steps in *set*, or over every visible step without one. */
function reproScopeHTML(drawn,anchor,set) {
  var members=set?drawn.steps.filter(s=>set.steps.has(s.name)):drawn.steps;
  var n=members.length, total=drawn.steps.length, file=set&&set.file;
  var words=reproCountWords(members), name='';
  if (file) {
    var peek = filePeekAttrs(file);
    var attrs = peek ? peek + ' tabindex="0" data-ref-file="' + escapeAttr(file.logical) + '" aria-description="' + escapeAttr(file.logical) + '"'
      : ' title="' + escapeAttr(file.logical) + '"';
    name = '<b class="repro-scope-name"' + attrs + '>' + escapeHtml(reproLeaf(file.logical) || file.logical) + '</b>';
  } else if (set && anchor) {
    name = anchor.step ? reproStepLink(anchor.step) : reproTaskLink(anchor.task);
  }
  var subset=name&&n<total?' · '+n+' of '+total+' steps'+(drawn.steps.some(s=>s.kind==='check')?' and checks':''):'';
  return {legend:reproLegendHTML(members,drawn.statuses,drawn.status,words.charAt(0).toUpperCase()+words.slice(1)+(set?' highlighted':' in view')),
    count:name+subset};
}
/* The line above the graph: what tasks, steps and checks are, in this project's own
   counts. A group's subtasks are counted, not the group. */
function reproSentenceHTML(drawn) {
  var paths=reproTasks(drawn.graph), parents=new Set(paths.filter(Boolean).map(parentPath));
  var tasks=paths.filter(function(p){return !parents.has(p);}).length;
  var checks=drawn.steps.filter(function(s){return s.kind==='check';}).length, steps=drawn.steps.length-checks;
  function b(n,word){return '<b>'+n+' '+word+(n===1?'':'s')+'</b>';}
  return (tasks===1?b(1,'task')+' holds the research question and its results.':b(tasks,'task')+' hold the research questions and results.')
    +(steps?' '+b(steps,'step')+(steps===1?' runs the script that produces them.':' run the scripts that produce them.'):'')
    +(checks?' '+b(checks,'check')+(checks===1?' tests them.':' test them.'):'');
}
function selectReproStep(name, fromFile) {
  var step=workspaceStepIndex().byName[name];if(!step)return;
  if(!fromFile)leaveFileNeighborhood();
  _reproFile='';
  _reproSelected = name;
  _reproNav.selected = name;
  var oldRestoring=restoring;restoring=true;setActive(step.task);restoring=oldRestoring;reproReaderControls();
  _reproInspectorClosed = false;
  reproCloseExplain(true);
  if(currentView==='reproduction'&&_reproReaderClosed&&(reproPhone.matches||reproPaneBounds().split))reproSetReader(true);
  reproPushHash(fromFile?'back-to-file':'');
  var container = document.getElementById('view-reproduction');
  if (!container) return;
  container.querySelectorAll('.rp-task').forEach(function(node){
    node.classList.remove('is-selected');
    var contains=!node.classList.contains('rp-expanded')&&reproWithin(step.task,node.dataset.task);
    node.querySelector('.rp-selected-inside').hidden=!contains;
  });
  reproApplySelection();
  renderReproDetail(name);
  var reader=document.getElementById('task-preview');if(reader)reader.scrollTop=0;
  var heading=document.querySelector('.repro-detail-title');if(heading)heading.focus({preventScroll:true});

}

/* Showing and opening files: hover previews of files, tasks, steps and equations,
   project files, task attachments, figures and tables embedded in prose, and notebooks. */

/* ── The file hover preview ──
   One card at a time: /api/file-peek answers kind, size, and a text head; an
   image or PDF loads from /files/ only under the server's preview limit, and
   pdf.js loads only on the first PDF preview. */
var FILE_PEEK_DELAY_MS = 300, FILE_PEEK_PDF_BUDGET_MS = 3000, FILE_PEEK_WIDTH = 320;
/* Extension -> highlight.js language for a text preview; anything else stays plain. */
var FILE_PEEK_LANGUAGES = { py: 'python', jl: 'julia', r: 'r', sh: 'bash', json: 'json', ipynb: 'json', md: 'markdown',
  yaml: 'yaml', yml: 'yaml', toml: 'ini', html: 'xml', xml: 'xml', sql: 'sql', js: 'javascript', css: 'css' };
var _filePeekTimer = null, _filePeekThumbs = new Map(), _pdfjs = null;
/* Cache only the small table response. Recheck availability and the file
   stamp before using it, including on a hit in another view of this worktree. */
var _peekTables = new Map(), _peekBytes = 0;
function peekKey(path) { return JSON.stringify([ACTIVE_WT, path]); }
function forgetPeek(key) {
  var old = _peekTables.get(key);
  if (old) { _peekBytes -= old.bytes.length; _peekTables.delete(key); }
}
function rememberPeek(key, stamp, sample) {
  var bytes = new TextEncoder().encode(JSON.stringify(sample));
  forgetPeek(key);
  _peekTables.set(key, {stamp:stamp, bytes:bytes});
  _peekBytes += bytes.length;
  while (_peekTables.size > 20 || _peekBytes > 5 * 1024 * 1024) forgetPeek(_peekTables.keys().next().value);
}
async function peekTable(path, peek, signal) {
  var key = peekKey(path), stamp = readerPeekStamp(peek), hit = _peekTables.get(key);
  if (hit && hit.stamp === stamp) {
    _peekTables.delete(key);
    _peekTables.set(key, hit);
    return JSON.parse(new TextDecoder().decode(hit.bytes));
  }
  forgetPeek(key);
  var sample = await fetchDataPreview(path, signal, true);
  if (!signal.aborted) rememberPeek(key, stamp, sample);
  return sample;
}
/* What opens a preview: a file or an equation (data-peek), and a reference, compact card or graph box that names a task or step. */
var PEEK_ANCHORS = '[data-peek],a[data-ref-step],a[data-ref-task],.ref-step[role=button],.ref-task[role=button],'
  + '.fn-step,.record-task,.repro-node,.rp-task-title';
/* The task or step a click just opened. Its preview waits until the pointer or focus goes elsewhere. */
var _peekOpened = null;
/* Documentation pages show none, and an export only the tasks it holds. */
function recordPeeks(kind, key) {
  if (window.DOC_MODE) return false;
  return kind === 'step' ? !!workspaceStepIndex()?.byName[key] : !window.STANDALONE || Object.hasOwn(STANDALONE_FRAGMENTS, '/node/' + key);
}
function peekRecord(anchor) {
  var d = anchor.dataset;
  if (d.peek) return { kind: 'file', key: d.peek };
  var kind = anchor.matches('.ref-step,.fn-step,.repro-node') ? 'step' : 'task', key = d.refStep ?? d.refTask ?? d.value;
  return recordPeeks(kind, key) ? { kind: kind, key: key } : null;
}
function peekAnchor(target) {
  var anchor = target.closest && target.closest(PEEK_ANCHORS);
  return anchor && peekRecord(anchor) ? anchor : null;
}
function samePeek(a, b) { return !!a && !!b && a.kind === b.kind && a.key === b.key; }
function filePeekSchedule(anchor) {
  var card = document.getElementById('file-peek');
  if (anchor && card && card._anchor === anchor) return;
  filePeekClose();
  if (!anchor) return;
  var record = peekRecord(anchor), cached = record.kind === 'file' && _peekTables.has(peekKey(record.key));
  if (samePeek(record, _peekOpened)) return;
  _peekOpened = null;
  _filePeekTimer = setTimeout(function() {
    var live = anchor.isConnected ? anchor : Array.from(document.querySelectorAll(':is(' + PEEK_ANCHORS + '):hover')).find(function(a) { return samePeek(peekRecord(a), record); });
    if (live && live.matches(':hover, :focus-visible')) filePeekShow(live);
  }, cached ? 0 : FILE_PEEK_DELAY_MS);
}
function filePeekClose() {
  clearTimeout(_filePeekTimer);
  var card = document.getElementById('file-peek');
  if (!card) return;
  card._abort.abort();
  card.remove();
}
function filePeekPlace(card, anchor) {
  /* A task box keeps its status and step counts in view under its title. */
  var a = (anchor.closest('.rp-task-top') || anchor).getBoundingClientRect(), w = window.innerWidth, h = window.innerHeight;
  var at = { left: a.left, below: a.bottom + 6, above: a.top - 6 };
  /* A held finger covers its anchor, so the card stands clear on the roomier side. */
  if (card.classList.contains('is-touch-peek')) {
    var above = a.top - 22, below = h - a.bottom - 22;
    var room = Math.max(above, below), width = card.offsetWidth;
    var side = room < 340 && Math.max(a.left, w - a.right) >= width + 24;
    card.style.setProperty('--touch-room', (side ? h - 24 : room) + 'px');
    if (side) {
      at = { left: a.left > w - a.right ? a.left - width - 12 : a.right + 12, below: (a.top + a.bottom - card.offsetHeight) / 2 };
    } else {
      at = { left: w <= 480 ? (w - width) / 2 : Math.max(12, Math.min(w - width - 12, (a.left + a.right - width) / 2)),
        below: above >= card.offsetHeight || above >= below ? a.top - card.offsetHeight - 10 : a.bottom + 10 };
    }
  } else if (at.below + card.offsetHeight > h - 8 && at.above - card.offsetHeight < 8) {
    /* Too tall for either: beside its anchor, where there is room, so the box and its Build button stay in view. */
    var gap = card.offsetWidth + 20;
    if (w - a.right >= gap) at = { left: a.right + 12, below: a.top };
    else if (a.left >= gap) at = { left: a.left - gap + 8, below: a.top };
  }
  placeFloat(card, at, windowBox());
}
/* The equation a reference names, in the hover card. A task's title heads an equation from
   that task. An equation too wide for the window shrinks to fit it. */
async function equationPeek(card, anchor) {
  var key = anchor.dataset.equation, task = anchor.dataset.equationTask, body = card.lastChild;
  card.classList.add('equation-peek');
  if (task === undefined) card.firstChild.remove();
  else card.firstChild.textContent = workspaceTaskTitle(task);
  filePeekPlace(card, anchor);
  try {
    var equation = task === undefined ? equationsByTag(document.getElementById('active-node')).get(key)
      : await equationInTask(task, key, card._abort.signal);
    if (!equation) throw new Error('No single equation (' + key + ') here.');
    var shown = equation.querySelector('.katex-display').cloneNode(true);
    body.replaceChildren(shown);
    var math = shown.querySelector('.katex-html');
    /* KaTeX lays the tag over the end of a line, so leave room for it. */
    math.style.paddingRight = math.querySelector('.tag').offsetWidth / parseFloat(getComputedStyle(math).fontSize) + 1 + 'em';
    /* Where letter widths are rounded, as on Linux, the line narrows less than its font, so measure again. */
    for (var size = 1, tries = 0; math.offsetWidth > body.clientWidth && tries < 10; tries++) {
      shown.style.fontSize = (size *= body.clientWidth / math.offsetWidth) + 'em';
    }
  } catch (e) {
    body.firstChild.className = 'repro-hint';
    body.firstChild.textContent = e.message;
  }
  if (card.isConnected) filePeekPlace(card, anchor);
}
function filePeekShow(anchor, touch) {
  filePeekClose();
  var record = peekRecord(anchor), card = document.createElement('div');
  if (!record) return;
  card.id = 'file-peek';
  card.className = 'rp-menu-body file-peek' + (touch ? ' is-touch-peek' : '');
  card.setAttribute('role', 'tooltip');
  card._anchor = anchor;
  card._abort = new AbortController();
  if (record.kind !== 'file') return recordPeekShow(card, record);
  var path = record.key;
  card.innerHTML = '<p class="rp-float-head"></p><div class="file-peek-body"><p class="repro-hint preview-loading" role="status">Loading preview…</p></div>';
  card.firstChild.textContent = path;
  var logical = anchor.dataset.refFile || (anchor.dataset.rpAction === 'file-open' && anchor.dataset.value);
  var file = logical && _reproData && reproFiles()[logical];
  if (file && !reproFileState(logical).cloud) card.firstChild.insertAdjacentHTML('beforebegin', readerFileState(file));
  var writer = file && file.producers.length && workspaceStepIndex().byName[file.producers[0]];
  if (writer) card.querySelector('.rp-float-head').insertAdjacentHTML('afterend', '<p class="file-peek-owner">Output' + escapeHtml(reproInTask(writer.task)) + '</p>');
  (anchor.closest('dialog[open]') || document.body).appendChild(card);
  if (anchor.dataset.equation) return equationPeek(card, anchor);
  filePeekPlace(card, anchor);
  readerPeek(path, card._abort.signal).then(function(peek) {
    if (!card.isConnected) return;
    if (!anchor.isConnected) return filePeekClose();
    if (!peek.exists || peek.online_only) forgetPeek(peekKey(path));
    filePeekRender(card, path, peek);
    filePeekPlace(card, anchor);
  }).catch(function(e) {
    if (!card.isConnected) return;
    card.lastChild.textContent = e.message;
    filePeekPlace(card, anchor);
  });
}
/* ── The preview of a task or step ──
   What the record is and where it stands, from data the page already holds. Only
   a task's opening lines are fetched, once its card is open. The content is inert:
   a click or tap belongs to the reference, card or box underneath. */
var RECORD_PEEK_TEXT_MAX = 600;
function recordPeekShow(card, record) {
  var anchor = card._anchor, task = record.kind === 'task';
  card.classList.add('record-peek');
  card.innerHTML = '<div inert>' + (task ? taskBriefHTML(record.key) + '<div class="record-peek-text"><p class="repro-hint">Loading the task…</p></div>' : stepBriefHTML(record.key)) + '</div>';
  card.querySelectorAll('details').forEach(function(more) { more.outerHTML = '<p class="repro-hint">' + more.querySelector('summary').innerHTML + '</p>'; });
  (anchor.closest('dialog[open]') || document.body).appendChild(card);
  filePeekPlace(card, anchor);
  if (!task) return;
  function show(html) {
    if (!card.isConnected) return;
    if (!anchor.isConnected) return filePeekClose();
    card.querySelector('.record-peek-text').innerHTML = html;
    filePeekPlace(card, anchor);
  }
  fetch(wtUrl('/node/' + record.key), { signal: card._abort.signal }).then(function(response) {
    if (!response.ok) throw new Error('not found');
    return response.text();
  }).then(function(body) { show(taskOpenings(body)); }).catch(function() { show('<p class="repro-hint">Could not load this task.</p>'); });
}
/* The first lines of a task's Objective and Results. */
function taskOpenings(body) {
  var page = new DOMParser().parseFromString(body, 'text/html');
  return ['Objective', 'Results'].map(function(name) {
    var source = page.querySelector('[data-section="' + name + '"] script[type="text/x-markdown"]');
    var html = source && sectionOpening(source.textContent);
    return html ? '<section><h4>' + name + '</h4><div class="rendered-md record-peek-lines">' + html + '</div></section>' : '';
  }).join('') || '<p class="repro-hint">This task has no Objective yet.</p>';
}
/* The text before a section's first subheading, or under it when the section
   opens with one. Figures, tables and code stay out, and links become their text. */
function sectionOpening(source) {
  var env = {}, kept = [], keep = false, size = 0;
  for (const token of md.parse(source, env)) {
    if (!token.level && token.nesting >= 0) {
      if (size > RECORD_PEEK_TEXT_MAX || token.type === 'heading_open' && kept.length) break;
      keep = /^(paragraph|bullet_list|ordered_list|blockquote)_open$|^math_block/.test(token.type);
    }
    if (!keep) continue;
    /* A paragraph that only holds a figure or an embed has no words of its own. */
    if (token.type === 'inline' && token.level === 1 && !token.children.some(function(c) { return c.type !== 'image' && c.content.trim(); })) { kept.pop(); keep = false; continue; }
    kept.push(token);
    size += token.content.length;
  }
  return DOMPurify.sanitize(md.renderer.render(kept, md.options, env),
    { ADD_ATTR: ['style', 'class'], FORBID_TAGS: ['a', 'img', 'picture', 'video', 'audio', 'table', 'button', 'input'] });
}
/* /api/file-peek answers an online-only file from its stat alone; the page shows
   this instead of a preview, so nothing reads it. */
function onlineOnlyNote(peek) {
  return REPRO_CLOUD + ' Online-only here' + (peek.size != null ? ' (' + formatArtifactBytes(peek.size) + ')' : '')
    + '. Preview unavailable until downloaded.';
}
/* How every surface shows a file: the hover card, the step reader, an attachment
   or project file page, and an embedded PDF. *file* is a /api/file-peek answer or
   a manifest entry. *view* is the surface:
     body, url   where the preview goes, and the file's bytes
     note(text)  shows one line instead of a preview
     table       the project path to sample rows from; without it a table is text
     hover       the hover card, when the surface is one
     image(img)  adapts the image to the surface
     pdf()       the element holding the page controls and, last, the page
     read()      shows text: an excerpt in a card, the document on a page
   Returns false for a file with no preview, which each surface words itself, and
   for a PDF a promise that settles when its first page is drawn or fails. */
function showFile(file, view) {
  if (file.exists === false) return view.note('Not built yet.');
  if (file.online_only) return view.note(onlineOnlyNote(file));
  if (file.size == null) return false;
  if (view.table && readerTableType(view.table)) return addDataPreview(view.body, view.table, file, view.hover);
  if (!file.previewable && (file.kind === 'image' || file.kind === 'pdf')) return view.note(artifactUnavailableReason(file));
  // An export holds a file's bytes or nothing; it never fetches them.
  if (window.STANDALONE && (file.kind === 'image' || file.kind === 'pdf') && !view.url.startsWith('data:'))
    return view.note(standaloneOmittedReason(file));
  if (file.kind === 'image') {
    var img = document.createElement('img');
    view.image(img);
    img.src = view.url;
    view.body.appendChild(img);
    return;
  }
  if (file.kind === 'pdf') {
    var slot = view.pdf();
    return filePeekPdf(slot, slot.lastChild, view.url);
  }
  if (!file.previewable && file.head == null) return false;
  return view.read();
}
/* A project file in the hover card or the step reader: its type and size, then the preview. */
function filePeekRender(card, path, peek) {
  var body = card.lastChild, hover = card._anchor && card;
  body.innerHTML = '';
  function note(text) { var p = document.createElement('p'); p.className = 'repro-hint'; p.textContent = text; body.appendChild(p); }
  if (hover && peek.online_only) {
    card.querySelector('.reader-state')?.remove();
    card.classList.add('is-online-only');
  } else if (peek.exists && !peek.online_only) {
    var format = peek.size != null && readerTableType(path);
    var meta = format ? format + ' · ' + formatArtifactBytes(peek.size) : projectFileMeta(peek);
    if (hover) {
      note(meta);
      if (format) card.classList.add('table-peek');
    } else {
      var label = card.querySelector('.reader-preview-meta');
      if (peek.size != null) label.textContent = label.textContent.split(' · ')[0] + ' · ' + formatArtifactBytes(peek.size);
      if (peek.mtime_ns) label.title = 'Modified ' + new Date(peek.mtime_ns / 1e6).toLocaleString();
      if (peek.kind === 'directory') label.textContent = meta;
    }
  }
  var shown = showFile(peek, {
    body: body, url: projectFileUrl(path, peek.mtime_ns), note: note, table: path, hover: hover,
    pdf: function() { return card; },
    image: function(img) {
      img.alt = path;
      img.onload = function() {
        if (hover) filePeekPlace(card, card._anchor);
        else if (/\.svg$/i.test(path) && img.naturalHeight) {
          img.className = 'preview-vector';
          img.style.setProperty('--vector-ratio', img.naturalWidth / img.naturalHeight);
        }
      };
      img.onerror = function() { if (img.isConnected) { img.remove(); note('Image preview unavailable.'); } };
    },
    read: function() {
      if (peek.head == null) return false;
      var language = FILE_PEEK_LANGUAGES[path.slice(path.lastIndexOf('.') + 1).toLowerCase()];
      body.appendChild(textFilePreview(path, peek, peek.head + (peek.truncated ? '\n…' : ''), language, card));
    }
  });
  if (shown === false && !hover && peek.kind !== 'directory') note('No preview is available for this file type.');
}
function base64Bytes(encoded) {
  var binary = atob(encoded), bytes = new Uint8Array(binary.length);
  for (var i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

async function pdfModuleUrl(name) {
  if (!window.STANDALONE) return '/static/' + name;
  var stream = new Blob([base64Bytes(window.STANDALONE_PDF[name])]).stream()
    .pipeThrough(new DecompressionStream('gzip'));
  var source = await new Response(stream).arrayBuffer();
  return URL.createObjectURL(new Blob([source], {type:'text/javascript'}));
}

async function pdfRenderer() {
  var lib = await import(await pdfModuleUrl('pdf.min.mjs'));
  lib.GlobalWorkerOptions.workerSrc = await pdfModuleUrl('pdf.worker.min.mjs');
  return lib;
}

/* Keep page controls outside the canvas. Only a multi-page reader needs them. */
function pdfControls(card, count, render) {
  var nav = document.createElement('div'), current = 1;
  nav.className = 'pdf-pages';
  nav.setAttribute('role', 'group');
  nav.setAttribute('aria-label', 'PDF pages');
  nav.innerHTML = '<button type="button" class="hc-btn reader-btn" aria-label="Previous page">←</button>'
    + '<span aria-live="polite"></span>'
    + '<button type="button" class="hc-btn reader-btn" aria-label="Next page">→</button>';
  var prev = nav.firstChild, next = nav.lastChild;
  prev.onclick = function() { if (current > 1) render(current - 1); };
  next.onclick = function() { if (current < count) render(current + 1); };
  return function(number) {
    if (!nav.isConnected) card.querySelector('.reader-preview-head').appendChild(nav);
    current = number;
    nav.querySelector('span').textContent = 'Page ' + number + ' of ' + count;
    prev.setAttribute('aria-disabled', String(number === 1));
    next.setAttribute('aria-disabled', String(number === count));
  };
}

async function filePeekPdf(card, body, url) {
  var hover = !!card._anchor, signal = card._abort.signal;
  function showThumbnail(data) {
    var img = document.createElement('img');
    img.alt = 'First page';
    img.onload = function() { if (card.isConnected) filePeekPlace(card, card._anchor); };
    img.src = data;
    body.replaceChildren(img);
  }
  if (hover && _filePeekThumbs.has(url)) return showThumbnail(_filePeekThumbs.get(url));
  var status = document.createElement('p');
  status.className = 'repro-hint preview-loading';
  status.setAttribute('role','status');
  status.textContent = 'Rendering first page…';
  body.appendChild(status);
  var loading, doc, task, update, busy = false;
  function live() { return body.isConnected && !signal.aborted; }
  function release() {
    signal.removeEventListener('abort', release);
    if (task) task.cancel();
    if (loading) loading.destroy().catch(function() {});
  }
  function failed(error) {
    if (!live()) return;
    status.classList.remove('preview-loading');
    status.textContent = error.name === 'RenderingCancelledException' ? 'Too complex to preview quickly — open the file.' : 'PDF preview failed.';
    body.replaceChildren(status);
  }
  async function render(number) {
    if (!live() || busy) return;
    busy = true;
    var budget;
    try {
      var page = await doc.getPage(number);
      if (!live()) return;
      /* Render at the widest reader size. A divider drag just resizes the canvas. */
      var rect = page.getViewport({scale:1});
      var width = hover ? FILE_PEEK_WIDTH : parseFloat(getComputedStyle(card.closest('.repro-detail, .active-node')).maxWidth) || card.clientWidth;
      var scale = Math.min(width * (window.devicePixelRatio || 1) / rect.width, 2048 / Math.max(rect.width, rect.height));
      var viewport = page.getViewport({scale:scale}), canvas = document.createElement('canvas');
      canvas.width = Math.ceil(viewport.width);
      canvas.height = Math.ceil(viewport.height);
      task = page.render({canvas:canvas, canvasContext:canvas.getContext('2d'), viewport:viewport});
      budget = setTimeout(function() { task.cancel(); }, FILE_PEEK_PDF_BUDGET_MS);
      await task.promise;
      if (!live()) return;
      if (hover) {
        var data = canvas.toDataURL();
        if (_filePeekThumbs.size >= 24) _filePeekThumbs.delete(_filePeekThumbs.keys().next().value);
        _filePeekThumbs.set(url, data);
        showThumbnail(data);
      } else {
        canvas.setAttribute('role', 'img');
        canvas.setAttribute('aria-label', (number === 1 ? 'First page' : 'Page ' + number) + ' of ' + card.dataset.logical);
        if (card.localName === 'inline-pdf') card.parentElement._pdfPage = number;
        body.replaceChildren(canvas);
      }
    } catch (error) {
      failed(error);
    } finally {
      clearTimeout(budget);
      task = null;
      busy = false;
      if (page && live()) page.cleanup();
      if (update && live()) update(number);
    }
  }
  try {
    if (!_pdfjs) _pdfjs = pdfRenderer().catch(function(error) { _pdfjs = null; throw error; });
    var lib = await _pdfjs;
    if (!live()) return;
    // Keep remote reads in the authenticated page. Exports use embedded bytes only.
    var data;
    if (window.STANDALONE) {
      data = base64Bytes(url.slice(url.indexOf(',') + 1));
    } else {
      var response = await fetch(url, {signal:signal});
      if (!response.ok || response.headers.get('content-type')?.split(';')[0] !== 'application/pdf') throw new Error();
      data = await response.arrayBuffer();
    }
    if (!live()) return;
    loading = lib.getDocument({data:data, isEvalSupported:false});
    signal.addEventListener('abort', release, {once:true});
    doc = await loading.promise;
    if (!live()) return;
    if (!hover && doc.numPages > 1) update = pdfControls(card, doc.numPages, render);
    await render(card.localName === 'inline-pdf' ? Math.min(card.parentElement._pdfPage || 1, doc.numPages) : 1);
  } catch (error) {
    failed(error);
  } finally {
    if (!update && !signal.aborted) release();
  }
}

/* The transient hover and the full reader have separate request lifetimes. */
function addDataPreview(body, path, peek, hover) {
  var status = document.createElement('p');
  status.className = 'repro-hint';
  status.setAttribute('role', 'status');
  body.appendChild(status);
  function offerRetry() {
    var button = document.createElement('button');
    button.type = 'button';
    button.className = 'reader-btn';
    button.textContent = 'Retry';
    button.onclick = function() { button.remove(); loadRows(); };
    status.before(button);
  }
  async function loadRows() {
    status.textContent = 'Loading rows…';
    status.classList.add('preview-loading');
    try {
      var owner = body.parentElement;
      var data = hover ? await peekTable(path, peek, hover._abort.signal) : await fetchDataPreview(path, owner._abort && owner._abort.signal);
      if (!status.isConnected) return;
      var raw = body.querySelector('.file-peek-text');
      if (raw) raw.remove();
      renderDataPreview(body, status, data, hover);
    } catch (error) {
      if (!status.isConnected || error.name === 'AbortError') return;
      status.textContent = error.message || 'Preview unavailable.';
      if (!hover) offerRetry();
    } finally {
      status.classList.remove('preview-loading');
      if (hover && hover.isConnected) filePeekPlace(hover, hover._anchor);
    }
  }
  loadRows();
}

async function fetchDataPreview(path, signal, hover = false) {
  var response = await fetch(wtUrl('/api/data-preview'), {
    method: 'POST', signal: signal, headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({path: path, hover: hover})
  });
  var data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Preview unavailable.');
  return data;
}

function renderDataPreview(body, status, data, hover, format) {
  status.textContent = data.rows.length ? (format ? 'First ' : 'Showing the first ') + data.rows.length +
    (data.rows.length === 1 ? ' row' : ' rows') :
    (data.limit_reason ? 'Showing column schema' : 'No data rows in the preview');
  if (format) status.textContent = format + ' · ' + status.textContent;
  if (data.columns.length < data.column_count) {
    status.textContent += ' · First ' + data.columns.length + ' of ' + data.column_count + ' columns';
  } else if (format) {
    status.textContent += ' · ' + data.columns.length + (data.columns.length === 1 ? ' column' : ' columns');
  }
  if (data.input_limited) status.textContent += ' · Sample stopped at the 256 KiB CSV read limit';
  if (data.limit_reason) status.textContent += ' · ' + data.limit_reason;
  if (data.inferred_types) status.textContent += hover || format ? ' · Inferred types' : ' · Types inferred from preview rows';
  if (!data.columns.length) return;
  var scroll = document.createElement('div');
  scroll.className = 'data-preview-scroll';
  if (!hover) scroll.tabIndex = 0;
  scroll.setAttribute('role', 'region');
  scroll.setAttribute('aria-label', format ? body.parentElement.dataset.label : 'Data preview');
  var table = document.createElement('table');
  var head = table.createTHead(), heading = head.insertRow(), types = head.insertRow();
  var numeric = data.types.map(function(type) {
    return /^(?:integer|number|u?int\d*|float\d*|double|half_float|decimal\w*)\b/i.test(type);
  });
  data.columns.forEach(function(name, i) {
    var header = document.createElement('th');
    header.scope = 'col';
    header.textContent = name;
    heading.appendChild(header);
    var type = document.createElement('th');
    type.scope = 'col';
    type.textContent = data.types[i];
    if (numeric[i]) header.className = type.className = 'data-number';
    types.appendChild(type);
  });
  var rows = table.createTBody();
  data.rows.forEach(function(values) {
    var row = rows.insertRow();
    data.columns.forEach(function(_, i) {
      var cell = row.insertCell();
      if (numeric[i]) cell.className = 'data-number';
      cell.textContent = values[i] ?? '';
      if (format && values[i] == null) {
        cell.classList.add('data-null');
        cell.textContent = 'null';
      }
    });
  });
  scroll.appendChild(table);
  body.appendChild(scroll);
}
/* The browser shows a title on hover only. A chip reached with the keyboard
   shows it too, unless the file preview says the same. Screen readers read the
   title itself, so the note stays out of their way. */
function hideRefNote() { var note = document.getElementById('ref-note'); if (note) note.remove(); }
function showRefNote(anchor) {
  hideRefNote();
  if (!anchor.title || anchor.dataset.peek) return;
  var note = document.createElement('div');
  note.id = 'ref-note';
  note.setAttribute('aria-hidden', 'true');
  note.textContent = anchor.title;
  (anchor.closest('dialog[open]') || document.body).appendChild(note);
  var a = anchor.getBoundingClientRect();
  placeFloat(note, { left: a.left, below: a.bottom + 6, above: a.top - 6 }, windowBox());
}
document.addEventListener('focusin', function(e) { if (e.target.matches('.ref:focus-visible')) showRefNote(e.target); else hideRefNote(); });
document.addEventListener('focusout', hideRefNote);
document.addEventListener('scroll', hideRefNote, {capture:true, passive:true});
document.addEventListener('keydown', function(e) { if (e.key === 'Escape') hideRefNote(); }, true);

/* Keep a tap as the direct path into the reader. On a chip, card or graph box,
   a still finger gets the desktop preview and can lift to read it. */
(function() {
  var pending, held, start;
  /* A held link in prose keeps the browser's own menu. */
  function holdAnchor(target) {
    var anchor = peekAnchor(target);
    return anchor && anchor.matches('button:enabled,.ref[role=button]') ? anchor : null;
  }
  function cancel() {
    if (pending) clearTimeout(pending.timer);
    pending = null;
  }
  function dismiss() {
    cancel();
    if (document.querySelector('#file-peek.is-touch-peek')) filePeekClose();
  }
  document.addEventListener('pointerdown', function(e) {
    cancel();
    held = null;
    if (e.target.closest('#file-peek.is-touch-peek')) return;
    dismiss();
    if (e.pointerType !== 'touch' || !e.isPrimary || e.button !== 0) return;
    var anchor = holdAnchor(e.target);
    if (!anchor) return;
    filePeekClose();
    start = {id:e.pointerId, x:e.clientX, y:e.clientY};
    pending = {anchor:anchor, timer:setTimeout(function() {
      pending = null;
      if (!anchor.isConnected || !anchor.getClientRects().length) return;
      held = anchor;
      filePeekShow(anchor, true);
    }, 500)};
  }, {capture:true, passive:true});
  document.addEventListener('pointermove', function(e) {
    if (!start || start.id !== e.pointerId || Math.hypot(e.clientX - start.x, e.clientY - start.y) <= 10) return;
    cancel();
    /* Moving on from a held graph box pans the map, and the box leaves its preview. */
    if (held && held.closest('.repro-canvas')) dismiss();
  }, {capture:true, passive:true});
  document.addEventListener('pointerup', cancel, true);
  /* The browser takes over a finger that scrolls, and a held card longer than its room scrolls itself. */
  document.addEventListener('pointercancel', function(e) { if (!e.target.closest('#file-peek.record-peek')) dismiss(); }, true);
  document.addEventListener('scroll', cancel, {capture:true, passive:true});
  window.addEventListener('blur', dismiss);
  window.addEventListener('resize', dismiss);
  document.addEventListener('keydown', cancel, true);
  document.addEventListener('contextmenu', function(e) {
    var anchor = holdAnchor(e.target);
    if (anchor && (pending && pending.anchor === anchor || held === anchor && e.pointerType === 'touch')) e.preventDefault();
  }, true);
  document.addEventListener('click', function(e) {
    var onPreview = e.target.closest('#file-peek.is-touch-peek');
    if (!onPreview && !(held && held.contains(e.target) && e.detail)) return;
    if (onPreview) dismiss();
    held = null;
    e.preventDefault();
    e.stopImmediatePropagation();
  }, true);
})();

/* A live update can replace the anchor of an open card, which then hears no leave. */
function dropStrayPeek() { if (document.getElementById('file-peek')?._anchor.isConnected === false) filePeekClose(); }
/* A click or tap opens the record at once, and the view it draws may put the same box back under a still pointer. */
document.addEventListener('click', function(e) {
  var anchor = peekAnchor(e.target);
  if (!anchor || anchor.dataset.peek) return;
  filePeekClose();
  _peekOpened = peekRecord(anchor);
}, true);
document.addEventListener('pointerover', function(e) {
  if (e.pointerType === 'touch') return;
  var anchor = peekAnchor(e.target);
  if (!anchor) { _peekOpened = null; dropStrayPeek(); }
  else if (!(e.relatedTarget && anchor.contains(e.relatedTarget))) filePeekSchedule(anchor);
});
document.addEventListener('pointerout', function(e) {
  var anchor = e.pointerType !== 'touch' && peekAnchor(e.target);
  if (anchor && !(e.relatedTarget && anchor.contains(e.relatedTarget))) filePeekSchedule(null);
});
/* The wheel pans the graph without a scroll event. */
document.addEventListener('wheel', function() {
  if (document.getElementById('file-peek')?._anchor.closest('.repro-canvas')) filePeekClose();
}, {capture:true, passive:true});
/* The reading pane uses a leading / for a project file and a task-relative
   path for an attachment. The href also works in a new tab and offline. */
function linkReaderFile(a, task, path, href) {
  var project = path.charAt(0) === '/';
  var file = project ? path.slice(1) : path;
  var url = project ? projectFileHash(task, file) : attachmentHash(task, file);
  var hash = href.indexOf('#');
  if (hash !== -1 && hash + 1 < href.length) url += '&anchor=' + encodeURIComponent(decodePathHref(href.slice(hash + 1)));
  a.setAttribute('href', url);
  a.removeAttribute('target');
  a.dataset.fileTask = task;
  if (project) a.dataset.filePage = file;
  else a.dataset.attachmentPage = file;
  if (!window.STANDALONE) a.dataset.peek = project ? file : taskRelOpenPath(task, file);
}

/* The link that names an embedded table or PDF, for a click on the page or table
   itself. Its page controls, and text being selected, keep the click. */
function embedSourceLink(target) {
  var slot = target.closest('.artifact-embed[data-table-source],.artifact-embed[data-pdf-source]');
  if (!slot || target.closest('a,button,input,select,summary') || String(window.getSelection())) return null;
  var path = slot.dataset.tableSource || slot.dataset.pdfSource;
  return Array.from(slot.closest('#active-node')?.querySelectorAll('a[data-ref-path]') || []).find(function(a) { return a.dataset.refPath === path; });
}
function openFilePageLink(e) {
  if (!e.target.closest || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  var link = e.target.closest('a[data-file-page],a[data-attachment-page],a[data-ref-file]');
  if (!link) { embedSourceLink(e.target)?.click(); return; }
  e.preventDefault();
  filePeekClose();
  if (link.dataset.refFile) inspectFile(link.dataset.refFile, true);
  else {
    var path = link.dataset.attachmentPage || '/' + link.dataset.filePage;
    setActive(link.dataset.fileTask || '', path, readerParams(link.hash).get('anchor'));
  }
}
document.addEventListener('click', openFilePageLink);
document.addEventListener('focusin', function(e) {
  if (e.target.matches(':focus-visible') && peekAnchor(e.target) === e.target) filePeekSchedule(e.target);
  else dropStrayPeek();
});
document.addEventListener('focusout', function(e) { if (e.target.matches(PEEK_ANCHORS)) filePeekSchedule(null); });
document.addEventListener('keydown', function(e) { if (e.key === 'Tab') _peekOpened = null; }, true);
/* A scroll closes an open card, which would drift off its anchor; a card
   still waiting to open is left to check its anchor when the wait ends. */
document.addEventListener('scroll', function(e) { if (e.target.id !== 'file-peek' && document.getElementById('file-peek')) filePeekClose(); }, true);
document.addEventListener('keydown', function(e) {
  if (e.key !== 'Escape') return;
  if (document.getElementById('file-peek')?.closest('dialog')) e.preventDefault();  // the enlarged graph stays open
  filePeekClose();
}, true);

function projectFileHash(task, path) {
  return '#/' + task + '?file=' + encodeURIComponent(path);
}
function projectFileLinkAttrs(task, path) {
  return ' href="'+escapeAttr(projectFileHash(task,path))+'" data-file-page="'+escapeAttr(path)+'" data-file-task="'+escapeAttr(task)+'"';
}
/* Collapse `.` and `..` segments; a path that climbs above the project root
   stays as written, and the server refuses it. */
function normalizeProjectPath(path) {
  var out = path.charAt(0) === '/' ? [''] : [];
  var parts = path.split('/');
  for (var i = 0; i < parts.length; i++) {
    if (!parts[i] || parts[i] === '.') continue;
    if (parts[i] !== '..') out.push(parts[i]);
    else if (out.length && out[out.length - 1] !== '') out.pop();
    else return path;
  }
  return out.join('/');
}
function projectFileUrl(path, mtime) {
  return wtUrl('/files/' + path.split('/').map(encodeURIComponent).join('/') + (mtime ? '?v=' + mtime : ''));
}
function projectFileMeta(peek) {
  if (peek.kind === 'directory') return 'Directory · ' + peek.entries + (peek.entries_capped ? '+' : '') + ' entries';
  return peek.size == null ? peek.kind : peek.kind + ' · ' + formatArtifactBytes(peek.size);
}
/* Chrome-button glyphs. Both are 2px-stroke outlines on the same 24-unit grid,
   inheriting the button's currentColor, so the card-head and header controls read
   as one family — a solid brand mark beside an outline glyph is exactly the "looks
   off" this chrome pass exists to fix, and the button's label already says which
   editor it opens.
   EDITOR_ICON: code brackets, for the control that opens a file in the editor. */
var EDITOR_ICON =
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"'
  + ' stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
  + '<path d="m16 18 6-6-6-6"></path><path d="m8 6-6 6 6 6"></path></svg>';

/* OPEN_ICON: file leaving its box, for the control that hands the file to
   whatever application the machine uses for its type — no editor named. */
var OPEN_ICON =
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"'
  + ' stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
  + '<path d="M14 3h7v7"></path><path d="M21 3 11 13"></path>'
  + '<path d="M19 14v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h6"></path></svg>';

/* vscode://file deep-link to an absolute local path (a file or a folder). The
   single place the `vscode://file/` scheme is composed, shared by the per-task
   task.md link and the header open-worktree link. */
function vscodeFileUri(absPath) {
  return 'vscode://file/' + absPath;
}

/* vscode://file deep-link to a task's task.md. Derives from the resolved task
   root (RESOLVED_ROOT absolute for local links, ROOT_PREFIX repo-relative for
   the GitHub branch) so it points at the same on-disk file the body's relative
   links resolve against, for any root — not just a `superRA/` under PROJECT_ROOT. */
function taskFileVscodeHref(path) {
  var rel = (path ? path + '/' : '') + 'task.md';
  if (REPO_FILE_BASE) {
    return repoFileHref((REPO_ROOT_PREFIX ? REPO_ROOT_PREFIX + '/' : '') + rel);
  }
  return vscodeFileUri(RESOLVED_ROOT + '/' + rel);
}

/* A file under a task's directory as a project-root-relative path — the address
   /api/open takes. Same composition the /files/ route is handed (ROOT_PREFIX +
   '/' + taskPath + …), so both agree for any --root, a nested tree, and a
   rootless forest. `rel` is task.md for the task itself, or an attachment's
   task-relative path. */
function taskRelOpenPath(path, rel) {
  return (ROOT_PREFIX ? ROOT_PREFIX + '/' : '') + (path ? path + '/' : '') + rel;
}

function taskFileOpenPath(path) {
  return taskRelOpenPath(path, 'task.md');
}

/* Report a failed or refused open. The only visible result of a successful open
   is on the researcher's desktop, so without this a refusal reads as a dead
   button. Transient, single-slot, dismisses itself. */
function showOpenError(msg) {
  var el = document.getElementById('open-toast');
  if (!el) {
    el = document.createElement('div');
    el.id = 'open-toast';
    el.className = 'open-toast';
    el.setAttribute('role', 'status');
    document.body.appendChild(el);
  }
  el.textContent = msg;
  el.classList.add('visible');
  clearTimeout(showOpenError._timer);
  showOpenError._timer = setTimeout(function() { el.classList.remove('visible'); }, 6000);
}

/* Hand a project-root-relative path to the server for opening on its own host.
   `target` is 'native' (the OS default application for the file type) or 'editor'
   (this worktree's VS Code window). When no editor CLI is installed the route
   answers with a vscode:// URI to follow instead — the pre-route behavior. */
function openLocalPath(path, target) {
  return fetch(wtUrl('/api/open'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path: path, target: target || 'native' })
  }).then(function(resp) {
    return resp.json().catch(function() { return {}; }).then(function(data) {
      if (!resp.ok) throw new Error(data.detail || ('HTTP ' + resp.status));
      if (data.status === 'fallback' && data.uri) window.location.href = data.uri;
    });
  }).catch(function(err) {
    showOpenError('Could not open ' + path + (err && err.message ? ' — ' + err.message : ''));
  });
}

/* Only explicit Open and editor controls hand files to the host. Modified
   clicks follow the link's own destination. */
document.addEventListener('click', function(e) {
  if (!window.LOCAL_OPEN || e.defaultPrevented) return;
  var el = (e.target && e.target.closest) ? e.target.closest('[data-open-path]') : null;
  if (!el) return;
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  openLocalPath(el.getAttribute('data-open-path'), el.getAttribute('data-open-target'));
});

/* Attachment data and full-pane rendering helpers. */
var _artifactPreviewToken = 0;
function resetArtifactPreview(keep) {
  if (!keep) releaseReaderPreview(document.querySelector('#active-node .artifact-pdf-preview'));
  return ++_artifactPreviewToken;
}
var _artifactManifests = Object.create(null);
var _attachmentExpanded = {};

function artifactApiUrl(taskPath, artifactPath, download) {
  var url = '/api/artifact?task=' + encodeURIComponent(taskPath || '')
    + '&path=' + encodeURIComponent(artifactPath || '');
  if (download) url += '&download=true';
  return wtUrl(url);
}

function isHtmlArtifactPath(artifactPath) {
  return /\.html?$/i.test(artifactPath || '');
}

function attachmentHash(taskPath, artifactPath) {
  return '#/' + (taskPath || '') + '?attachment=' + encodeURIComponent(artifactPath);
}

function artifactFrameUrl(taskPath, artifactPath, version) {
  var url = '/api/artifact-frame?task=' + encodeURIComponent(taskPath || '')
    + '&path=' + encodeURIComponent(artifactPath || '')
    + '&theme=' + encodeURIComponent(dashboardTheme());
  if (version != null) url += '&v=' + encodeURIComponent(version);
  return wtUrl(url);
}

/* A srcdoc page with HTML_FRAME's CSP as a <meta> and its theme script ahead of
   every byte of the page, so nothing the page holds runs before the CSP. A srcdoc
   document never enters quirks mode, so the doctype need not come first. */
function srcdocWithFramePolicy(text) {
  return '<meta http-equiv="Content-Security-Policy" content="' + escapeAttr(HTML_FRAME.csp) + '">'
    + HTML_FRAME.theme_script.replace('__THEME__', JSON.stringify(dashboardTheme()))
    + text;
}

function artifactManifestEntry(taskPath, artifactPath) {
  var manifest = attachmentManifest(taskPath);
  var files = manifest && manifest.files ? manifest.files : [];
  for (var i = 0; i < files.length; i++) {
    if (files[i].path === artifactPath) return files[i];
  }
  return null;
}

function standaloneArtifactDataUrl(taskPath, entry) {
  if (!window.STANDALONE || !entry || !window.STANDALONE_ARTIFACTS) return '';
  var exported = entry.export || {};
  if (exported.status === 'figure' && exported.image_key
      && window.STANDALONE_IMAGES
      && STANDALONE_IMAGES.hasOwnProperty(exported.image_key)) {
    return STANDALONE_IMAGES[exported.image_key];
  }
  var taskContents = STANDALONE_ARTIFACTS.contents[taskPath] || {};
  var payload = taskContents[entry.path];
  if (!payload || payload.encoding !== 'base64') return '';
  return 'data:' + (payload.mime || entry.mime || 'application/octet-stream')
    + ';base64,' + payload.data;
}

function artifactResourceUrl(taskPath, artifactPath) {
  if (!window.STANDALONE) return artifactApiUrl(taskPath, artifactPath, false);
  var entry = artifactManifestEntry(taskPath, artifactPath);
  return standaloneArtifactDataUrl(taskPath, entry) || (entry && entry.repo_url) || '';
}

function artifactOpenHref(taskPath, artifactPath) {
  if (isHtmlArtifactPath(artifactPath)) {
    /* A top-level data: page cannot run; an export opens the repo copy if any. */
    if (!window.STANDALONE) return artifactFrameUrl(taskPath, artifactPath);
    var entry = artifactManifestEntry(taskPath, artifactPath);
    return (entry && entry.repo_url) || '#';
  }
  return artifactResourceUrl(taskPath, artifactPath) || '#';
}

function artifactDownloadHref(taskPath, entry) {
  if (!entry) return '';
  if (!window.STANDALONE) return artifactApiUrl(taskPath, entry.path, true);
  return standaloneArtifactDataUrl(taskPath, entry) || entry.repo_url || '';
}

function standaloneArtifactText(taskPath, entry) {
  var taskContents = window.STANDALONE_ARTIFACTS
    && STANDALONE_ARTIFACTS.contents[taskPath];
  var payload = taskContents && taskContents[entry.path];
  if (!payload || payload.encoding !== 'base64') {
    return Promise.reject(new Error('This file was not embedded in the export.'));
  }
  try {
    return Promise.resolve(new TextDecoder('utf-8').decode(base64Bytes(payload.data)));
  } catch (e) {
    return Promise.reject(new Error('The embedded file could not be decoded.'));
  }
}

function readArtifactText(taskPath, entry) {
  if (window.STANDALONE) return standaloneArtifactText(taskPath, entry);
  return fetch(artifactApiUrl(taskPath, entry.path, false)).then(function(resp) {
    if (!resp.ok) {
      if (resp.status === 413) throw new Error('Preview unavailable: file exceeds the preview limit.');
      throw new Error('Preview unavailable (' + resp.status + ').');
    }
    return resp.text();
  });
}

function formatArtifactBytes(value) {
  var size = Number(value) || 0;
  if (size < 1024) return size + ' B';
  if (size < 1024 * 1024) return (size / 1024).toFixed(size < 10 * 1024 ? 1 : 0) + ' KiB';
  return (size / (1024 * 1024)).toFixed(1) + ' MiB';
}

function artifactUnavailableReason(entry) {
  if (entry.previewable) return '';
  if ((entry.export || {}).reason === 'names-a-folder') return standaloneOmittedReason(entry);
  if (!entry.download_only) return 'Preview unavailable — file exceeds the preview limit.';
  return 'Download only — active or unsupported content is never rendered.';
}

/* Attachment pages, project files and embedded figures share the reader's
   button preset. Links retain their URL and native keyboard behavior. */
function artifactActionRow(embedded) {
  var row = document.createElement(embedded ? 'span' : 'div');
  row.className = 'artifact-actions' + (embedded ? ' artifact-embed-actions' : '');
  row.setAttribute('role', 'group');
  row.setAttribute('aria-label', embedded ? 'Embedded file actions' : 'File actions');
  return row;
}

function addArtifactAction(row, label, target) {
  var button = typeof target === 'function';
  var el = document.createElement(button ? 'button' : 'a');
  el.className = 'reader-btn ' + (button ? 'attachment-owner-action' : 'artifact-action');
  el.textContent = label;
  if (button) {
    el.type = 'button';
    el.onclick = target;
  } else {
    el.href = target;
  }
  row.appendChild(el);
  return el;
}

function addArtifactOpen(row, taskPath, entry) {
  var href = entry.url || artifactOpenHref(taskPath, entry.path);
  // A browser refuses to open embedded bytes in a tab of their own; Download serves them.
  if (!href || href === '#' || href.startsWith('data:')) return;
  var label = entry.kind === 'html' && !window.STANDALONE ? 'Open in new tab' : 'Open';
  var open = addArtifactAction(row, label, href);
  open.target = '_blank';
  if (window.LOCAL_OPEN && entry.kind !== 'html') {
    open.title = 'Open in the default application';
    open.setAttribute('data-open-path', entry.url ? entry.path.slice(1) : taskRelOpenPath(taskPath, entry.path));
  }
}

function attachmentProjectPath(taskPath, path) {
  if (!window.STANDALONE || !RESOLVED_ROOT.startsWith(PROJECT_ROOT + '/')) return taskRelOpenPath(taskPath, path);
  return RESOLVED_ROOT.slice(PROJECT_ROOT.length + 1) + '/' + (taskPath ? taskPath + '/' : '') + path;
}
/* A file the graph declares offers what made it and what uses it, wherever its
   page was opened from. The buttons appear once the graph has loaded. */
function addArtifactLineage(row, path) {
  if (window.DOC_MODE) return;
  loadReproData(false).then(function() {
    var file = reproFileAt(path);
    if (!file || !row.isConnected) return;
    var slot = document.createElement('span');
    slot.className = 'artifact-lineage';
    slot.onclick = onReproClick;
    slot.innerHTML = readerDependencyButtons('file-filter', file.logical);
    row.firstElementChild.after(slot);
  }).catch(function() {});
}

function buildArtifactActions(taskPath, entry) {
  var actions = artifactActionRow();
  addArtifactAction(actions, 'Back to task', function() { setActive(taskPath); });
  addArtifactLineage(actions, entry.url ? entry.path.slice(1) : attachmentProjectPath(taskPath, entry.path));
  if (entry.url) {
    if (entry.size != null && !entry.online_only) {
      if (window.LOCAL_OPEN && entry.kind !== 'html') addArtifactOpen(actions, taskPath, entry);
      addArtifactAction(actions, 'Download', entry.url).download = entry.name;
    }
    return actions;
  }
  addArtifactOpen(actions, taskPath, entry);
  var downloadHref = artifactDownloadHref(taskPath, entry);
  if (downloadHref) {
    var download = addArtifactAction(actions, 'Download', downloadHref);
    if (downloadHref.indexOf('data:') === 0) download.download = entry.name;
    else download.target = '_blank';
  }
  return actions;
}

function renderArtifactCode(text, language) {
  var pre = document.createElement('pre');
  var code = document.createElement('code');
  if (language && window.hljs && hljs.getLanguage(language)) {
    try {
      code.className = 'hljs language-' + language;
      code.innerHTML = hljs.highlight(text, {
        language: language,
        ignoreIllegals: true,
      }).value;
    } catch (e) {
      code.textContent = text;
    }
  } else {
    code.textContent = text;
  }
  pre.appendChild(code);
  return pre;
}

/* Attachments share the task tree and the normal reading pane. They are
   navigation-only pseudo-nodes: the owning task remains activePath, while the
   attachment path is the optional second part of the URL state. */
function attachmentManifest(taskPath) {
  return _artifactManifests[taskPath]
    || (window.STANDALONE && window.STANDALONE_ARTIFACTS
      && STANDALONE_ARTIFACTS.manifests[taskPath])
    || null;
}

/* Sidebar, embeds and reader can open the same manifest concurrently. A
   worktree switch or full reload replaces the cache. An SSE update wins over
   a response that started before it. */
var _manifestRequests = new Map();
async function fetchAttachmentManifest(taskPath) {
  var existing = attachmentManifest(taskPath), cache = _artifactManifests;
  if (existing || window.STANDALONE) return existing;
  var pending = _manifestRequests.get(taskPath);
  if (pending && pending.cache === cache) return pending.promise;
  var promise = fetch(wtUrl('/api/artifacts?task=' + encodeURIComponent(taskPath || '')))
    .then(function(resp) { return resp.ok ? resp.json() : null; })
    .then(function(manifest) {
      if (cache !== _artifactManifests) return null;
      return cache[taskPath] || (cache[taskPath] = manifest);
    });
  var request = {cache: cache, promise: promise};
  _manifestRequests.set(taskPath, request);
  try { return await promise; }
  finally { if (_manifestRequests.get(taskPath) === request) _manifestRequests.delete(taskPath); }
}

function attachmentTree(entries) {
  var root = { directories: {}, files: [] };
  (entries || []).forEach(function(entry) {
    var parts = entry.path.replace(/^attachments\//, '').split('/');
    var cursor = root;
    for (var i = 0; i < parts.length - 1; i++) {
      cursor.directories[parts[i]] = cursor.directories[parts[i]]
        || { directories: {}, files: [] };
      cursor = cursor.directories[parts[i]];
    }
    cursor.files.push({ name: parts[parts.length - 1], entry: entry });
  });
  return root;
}

function renderAttachmentLevel(owner, tree, level, taskLevel) {
  var list = document.createElement('ul');
  list.className = 'attachment-tree-level';
  list.setAttribute('role', 'group');
  Object.keys(tree.directories).sort().forEach(function(name) {
    var item = document.createElement('li');
    item.className = 'attachment-directory';
    item.setAttribute('role', 'none');
    var directory = document.createElement('button');
    directory.type = 'button';
    directory.className = 'attachment-directory-row';
    directory.setAttribute('role', 'treeitem');
    directory.setAttribute('aria-level', String(taskLevel + level + 2));
    directory.setAttribute('aria-expanded', 'true');
    directory.tabIndex = -1;
    directory.innerHTML = '<span class="attachment-directory-caret" aria-hidden="true">▾</span>'
      + reproFileTypeTag('folder');
    var label = document.createElement('span');
    label.className = 'attachment-directory-label';
    label.textContent = name;
    directory.appendChild(label);
    var nested = renderAttachmentLevel(
      owner, tree.directories[name], level + 1, taskLevel
    );
    directory.onclick = function(event) {
      event.stopPropagation();
      var expanded = directory.getAttribute('aria-expanded') === 'true';
      directory.setAttribute('aria-expanded', expanded ? 'false' : 'true');
      nested.hidden = expanded;
    };
    item.appendChild(directory);
    item.appendChild(nested);
    list.appendChild(item);
  });
  tree.files.sort(function(a, b) { return a.name.localeCompare(b.name); })
    .forEach(function(file) {
      var item = document.createElement('li');
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'attachment-file-row';
      button.setAttribute('role', 'treeitem');
      button.setAttribute('aria-level', String(taskLevel + level + 2));
      button.tabIndex = -1;
      button.dataset.artifactOwner = owner;
      button.dataset.artifactPath = file.entry.path;
      button.setAttribute('aria-label', 'Open attachment ' + file.entry.path);
      var type = reproFileType(file.name);
      button.innerHTML = reproFileTypeTag(type === 'folder' ? 'other' : type, '', '', file.entry.online_only);
      var name = document.createElement('span');
      name.className = 'attachment-file-name';
      name.textContent = file.name;
      button.appendChild(name);
      var kind = document.createElement('span');
      kind.className = 'attachment-file-kind';
      kind.textContent = file.entry.kind;
      button.appendChild(kind);
      button.classList.toggle(
        'nav-active',
        owner === activePath && file.entry.path === activeArtifactPath
      );
      button.onclick = function(event) {
        event.stopPropagation();
        setActive(owner, file.entry.path);
      };
      item.appendChild(button);
      list.appendChild(item);
    });
  return list;
}

function renderAttachmentBranch(taskPath, manifest) {
  holdSidebar(function() { drawAttachmentBranch(taskPath, manifest); });
}
function drawAttachmentBranch(taskPath, manifest) {
  var node = document.getElementById(navNodeId(taskPath));
  if (!node) return;
  var old = node.querySelector(':scope > .attachment-branch');
  var wasExpanded = old
    ? old.classList.contains('expanded')
    : !!_attachmentExpanded[taskPath];
  if (old) old.remove();
  var files = manifest && manifest.files ? manifest.files : [];
  if (!files.length) return;

  var branch = document.createElement('div');
  branch.className = 'attachment-branch' + (wasExpanded ? ' expanded' : '');
  branch.dataset.owner = taskPath;
  var toggle = document.createElement('button');
  toggle.type = 'button';
  toggle.className = 'attachment-branch-toggle';
  toggle.tabIndex = -1;
  toggle.setAttribute('role', 'treeitem');
  var taskRow = node.querySelector(':scope > .task-row');
  var taskLevel = Number(taskRow && taskRow.getAttribute('aria-level')) || 1;
  toggle.setAttribute('aria-level', String(taskLevel + 1));
  toggle.setAttribute('aria-expanded', wasExpanded ? 'true' : 'false');
  toggle.innerHTML = '<span class="attachment-branch-caret" aria-hidden="true">▸</span>'
    + '<span>Attachments</span><span class="attachment-branch-count">'
    + files.length + '</span>';
  var children = document.createElement('div');
  children.className = 'attachment-branch-children';
  children.setAttribute('role', 'group');
  children.hidden = !wasExpanded;
  children.appendChild(
    renderAttachmentLevel(taskPath, attachmentTree(files), 0, taskLevel)
  );
  toggle.onclick = function(event) {
    event.stopPropagation();
    var expanded = !branch.classList.contains('expanded');
    _attachmentExpanded[taskPath] = expanded;
    branch.classList.toggle('expanded', expanded);
    children.hidden = !expanded;
    toggle.setAttribute('aria-expanded', expanded ? 'true' : 'false');
  };
  branch.appendChild(toggle);
  branch.appendChild(children);
  var childrenContainer = node.querySelector(':scope > .task-children');
  node.insertBefore(branch, childrenContainer || null);
  refreshRovingTabindex();
}

function loadAttachmentBranches(nodes) {
  nodes.forEach(function(node) {
    if (!window.STANDALONE && !node.hasAttribute('data-attachments')) return;
    var owner = node.dataset.path || '';
    fetchAttachmentManifest(owner).then(function(manifest) {
      if (!manifest || !node.isConnected) return;
      renderAttachmentBranch(owner, manifest);
    }).catch(function() {
      /* Soft-fail: a missing manifest just leaves the Attachments branch absent
         from this background sidebar decoration, not a user-initiated navigation
         that needs an error state. */
    });
  });
}

/* Locate the heading inside this file only. Keep authored IDs and support
   ordinary Markdown heading fragments without putting document IDs into the app. */
function revealArtifactAnchor(body, anchor, focus) {
  var target = Array.from(body.querySelectorAll('h1,h2,h3,h4,h5,h6')).find(function(h) {
    var slug = headingSlug(h.textContent);
    return h.id === anchor || slug === anchor.toLowerCase();
  }) || equationAtAnchor(body, anchor);
  /* Source links use #L42 or #L42C3. Place a marker in the existing text
     nodes so jumping to a line preserves syntax highlighting and copy/paste. */
  var code = body.querySelector(':scope > pre > code');
  var line = code && anchor.match(/^L([1-9]\d*)(?:C([1-9]\d*))?(?:-L?\d+(?:C\d+)?)?$/);
  if (!target && line) {
    var lines = code.textContent.split('\n'), index = Number(line[1]) - 1;
    if (index >= lines.length) return;
    var offset = lines.slice(0, index).join('\n').length + (index ? 1 : 0)
      + Math.min(lines[index].length, Number(line[2] || 1) - 1);
    var nodes = document.createTreeWalker(code, NodeFilter.SHOW_TEXT), node;
    while ((node = nodes.nextNode())) {
      if (offset <= node.length) {
        target = document.createElement('span');
        target.setAttribute('aria-label', 'Line ' + line[1]);
        node.splitText(offset).before(target);
        break;
      }
      offset -= node.length;
    }
  }
  if (!target) return;
  /* Wait for any ongoing sidebar transition and font swap before aligning the heading. */
  var spacer = document.querySelector('.sidebar-spacer');
  var ready = spacer ? spacer.getAnimations().map(function(a) { return a.finished; }) : [];
  ready.push(document.fonts.ready);
  Promise.allSettled(ready).then(function() {
    if (!target.isConnected) return;
    var pane = document.getElementById('task-preview');
    var bar = pane.querySelector('.reader-topline');
    pane.scrollTop += target.getBoundingClientRect().top - bar.getBoundingClientRect().bottom - 12;
    if (focus && document.activeElement === pane.querySelector('.attachment-active-head h2')) {
      target.tabIndex = -1;
      target.focus({ preventScroll: true });
    }
  });
}

/* The body of an attachment or project file page. *entry* has a `url` when it is a
   project file: only those sample table rows, and only an attachment renders HTML. */
function renderActiveArtifactBody(taskPath, entry, body, token) {
  var shown = showFile(entry, {
    body: body, url: entry.url || artifactResourceUrl(taskPath, entry.path),
    table: entry.url && entry.path.slice(1),
    note: function(text) { body.appendChild(artifactStateNote(text)); },
    image: function(img) {
      img.className = 'artifact-image-preview';
      img.alt = entry.name;
    },
    pdf: function() {
      var slot = document.createElement('div');
      slot.className = 'reader-preview artifact-pdf-preview';
      slot.dataset.logical = entry.path;
      slot._abort = new AbortController();
      slot.innerHTML = '<div class="reader-preview-head"></div><div class="file-peek-body"></div>';
      slot.firstChild.appendChild(body.previousElementSibling);
      body.appendChild(slot);
      fitReaderPreview(slot);
      return slot;
    },
    read: function() { readArtifactDocument(taskPath, entry, body, token); }
  });
  if (shown === false) {
    body.appendChild(artifactStateNote(entry.size == null
      ? 'Folders and special files have no preview.' : artifactUnavailableReason(entry)));
  }
}

function readArtifactDocument(taskPath, entry, body, token) {
  var languages = { python: 'python', julia: 'julia', r: 'r' };
  if (!entry.previewable) {
    var partial = document.createElement('p');
    partial.className = 'artifact-state';
    partial.textContent = 'Showing the first ' + formatArtifactBytes(new Blob([entry.head]).size) + ' of '
      + formatArtifactBytes(entry.size) + ' — download the file for the rest.';
    body.appendChild(partial);
    body.appendChild(renderArtifactCode(entry.head, languages[entry.kind] || ''));
    return;
  }
  if (entry.kind === 'html') {
    openHtmlFrame(taskPath, entry, 'HTML attachment: ' + entry.name)
      .catch(function(error) { return artifactStateNote(error.message); })
      .then(function(shown) { if (token === _artifactPreviewToken) body.appendChild(shown); });
    return;
  }
  var focusAnchor = _moveFocusOnLoad;
  body.textContent = 'Loading preview…';
  var contentBase = entry.url
    ? { projectDir: artifactDirectory(entry.path.slice(1)), projectPath: entry.path.slice(1) }
    : { artifactPath: entry.path };
  var read = entry.url ? fetch(entry.url).then(function(resp) {
    if (!resp.ok) throw new Error('Preview unavailable (' + resp.status + ').');
    return resp.text();
  }) : readArtifactText(taskPath, entry);
  read.then(function(text) {
    if (token !== _artifactPreviewToken || taskPath !== activePath
        || entry.path !== activeArtifactPath) return;
    body.innerHTML = '';
    if (entry.kind === 'markdown') {
      var markdown = document.createElement('div');
      markdown.className = 'rendered-md artifact-markdown-preview';
      markdown.innerHTML = renderMarkdown(text, null, taskPath, contentBase);
      body.appendChild(markdown);
    } else if (entry.kind === 'notebook') {
      body.appendChild(renderNotebookPreview(text, taskPath, contentBase));
    } else {
      body.appendChild(textFilePreview(entry.path, entry, text, languages[entry.kind]));
    }
    linkEquations(body, function(a, hash) { linkReaderFile(a, taskPath, entry.path, hash); });
    hydrateEmbeds(body);
    if (activeArtifactAnchor) revealArtifactAnchor(body, activeArtifactAnchor, focusAnchor);
  }).catch(function(error) {
    if (token !== _artifactPreviewToken) return;
    body.replaceChildren(artifactStateNote(error.message));
  });
}

/* An HTML attachment runs only inside a frame with HTML_FRAME's sandbox: live
   from /api/artifact-frame (which adds the CSP), in an export from srcdoc with
   the CSP injected as a <meta>. */
function loadHtmlFrame(frame, taskPath, path, version) {
  if (!window.REMOTE_DASHBOARD) {
    frame.src = artifactFrameUrl(taskPath, path, version);
    return;
  }
  var url = artifactFrameUrl(taskPath, path, version);
  frame.dataset.source = url;
  fetch(url).then(function(response) {
    if (!response.ok) throw new Error();
    return response.text();
  }).then(function(text) {
    if (frame.dataset.source === url) {
      frame.srcdoc = '<meta http-equiv="Content-Security-Policy" content="' + escapeAttr(HTML_FRAME.csp) + '">' + text;
    }
  }).catch(function() {
    if (frame.dataset.source === url) frame.replaceWith(artifactStateNote('HTML preview unavailable.'));
  });
}

/* A frame holding one HTML attachment, for a page or an embed. */
async function openHtmlFrame(taskPath, entry, title) {
  var frame = document.createElement('iframe');
  frame.className = 'artifact-html-frame';
  frame.setAttribute('sandbox', HTML_FRAME.sandbox);
  frame.title = title;
  frame.dataset.artifactOwner = taskPath;
  frame.dataset.artifactPath = entry.path;
  frame.dataset.mtime = String(entry.mtime_ns);
  /* A toggle between the src request and the page's load is caught up here. */
  frame.addEventListener('load', function() { postHtmlFrameTheme(frame); });
  if (!window.STANDALONE) {
    loadHtmlFrame(frame, taskPath, entry.path, entry.mtime_ns);
    return frame;
  }
  try {
    frame.srcdoc = srcdocWithFramePolicy(await standaloneArtifactText(taskPath, entry));
  } catch (_) {
    throw new Error(standaloneOmittedReason(entry));
  }
  return frame;
}

function standaloneOmittedReason(entry) {
  return {
    'total-byte-limit': 'Not embedded — this export reached its total size limit.',
    'names-a-folder': 'Left out — this file names a folder on the computer that made this copy.',
  }[(entry.export || {}).reason] || 'This file was not embedded in the export.';
}

function artifactStateNote(text) {
  var state = document.createElement('p');
  state.className = 'artifact-state artifact-state-unavailable';
  state.textContent = text;
  return state;
}

/* An `embed`-titled link leaves a slot for
   hydrateEmbeds, which needs the slot in the document. A poster link (one
   holding an image) moves inside its slot and stays the fallback; a text link
   stays put, with its slot after the paragraph or list item that holds it. */
function placeEmbed(a, taskPath, artifactPath, container) {
  a.removeAttribute('title');
  var poster = a.querySelector('img');
  var slot = document.createElement(poster ? 'span' : 'div');
  slot.className = 'artifact-embed';
  slot.dataset.artifactOwner = taskPath || '';
  slot.dataset.artifactPath = artifactPath;
  slot.dataset.label = a.textContent.trim()
    || (poster && poster.getAttribute('alt')) || artifactPath.split('/').pop();
  if (poster) {
    a.parentNode.insertBefore(slot, a);
    slot.appendChild(a);
    return;
  }
  var block = a.closest('p, li');
  if (!block) {
    block = a;
    while (block.parentNode !== container) block = block.parentNode;
  }
  var parent = block.tagName === 'LI' ? block : block.parentNode;
  var before = block.tagName === 'LI'
    ? block.querySelector(':scope > ul, :scope > ol') : block.nextSibling;
  while (before && before.classList && before.classList.contains('artifact-embed')) {
    before = before.nextSibling;
  }
  parent.insertBefore(slot, before);
  return slot;
}

/* Compare only the files in the current reader. The task stream already
   refreshes attachment documents through their owning manifest. */
var watchedEmbeds = [], embedFrame;
function stopEmbedWatch() {
  cancelAnimationFrame(embedFrame);
  if (watchedEmbeds.length) _sseSource?.setEmbedFiles?.([]);
  watchedEmbeds = [];
}

function scheduleEmbedWatch() {
  if (window.STANDALONE) return;
  if (document.hidden) return stopEmbedWatch();
  cancelAnimationFrame(embedFrame);
  embedFrame = requestAnimationFrame(watchEmbedFiles);
}

function watchEmbedFiles() {
  if (!_sseSource?.setEmbedFiles) return;
  var slots = [...document.querySelectorAll('#active-node [data-embed-file]')].filter(slot => {
    var shown = slot.hidden ? slot.nextElementSibling : slot;
    if (!shown?.getClientRects().length || slot.closest('.section-content:not(.open)')) return false;
    var deferred = slot.querySelector(':scope > :is(inline-pdf, data-table-preview)');
    return !deferred || deferred._abort || slot._embedVersion !== undefined;
  });
  if (slots.length === watchedEmbeds.length && slots.every((slot, i) => slot === watchedEmbeds[i])) return;
  watchedEmbeds = slots;
  _sseSource.setEmbedFiles([...new Set(slots.map(slot => slot.dataset.embedFile))]);
}

/* Take the baseline before fetching. If the stream is slow, show the file
   anyway and revalidate it once when the first snapshot finally arrives. */
function startEmbeddedFile(slot, start) {
  if (!slot.dataset.embedFile || slot._embedVersion !== undefined) return start();
  var timer = setTimeout(begin, 500);
  function begin() {
    clearTimeout(timer);
    if (slot._beginEmbed !== begin) return;
    delete slot._beginEmbed;
    if (slot.isConnected) start();
  }
  slot._beginEmbed = begin;
  scheduleEmbedWatch();
}

/* An online-only image shows the reader's note in its place, unread. */
function loadEmbeddedImage(img) {
  var version = img._embedVersion, note = img.nextElementSibling;
  if (!note?.classList.contains('embed-online-note')) note = null;
  img.hidden = version === 'online';
  if (version === 'online') {
    if (!note) {
      note = document.createElement('span');
      note.className = 'repro-hint embed-online-note';
      note.setAttribute('role', 'note');
      img.after(note);
    }
    note.textContent = (img.alt ? img.alt + ': ' : '') + onlineOnlyNote({});
  } else note?.remove();
  if (version === null || version === 'online') return img.removeAttribute('src');
  var url = new URL(img.dataset.embedSrc, document.baseURI);
  if (version) url.searchParams.set('v', version);
  img.src = url.href;
}

function receiveEmbedVersions(source, versions) {
  if (document.hidden || source !== _sseSource) return;
  for (var slot of watchedEmbeds) {
    var path = slot.dataset.embedFile;
    if (!slot.isConnected || !versions.has(path)) continue;
    var version = versions.get(path);
    if (slot._embedVersion === version) continue;
    slot._embedVersion = version;
    if (slot._beginEmbed) slot._beginEmbed();
    else if (slot.tagName === 'IMG') loadEmbeddedImage(slot);
    else hydrateFileEmbed(slot);
  }
}

if (!window.STANDALONE) {
  document.addEventListener('visibilitychange', scheduleEmbedWatch);
  window.addEventListener('pagehide', stopEmbedWatch);
  window.addEventListener('pageshow', scheduleEmbedWatch);
  const reader = document.getElementById('active-node');
  new ResizeObserver(scheduleEmbedWatch).observe(reader);
  new MutationObserver(scheduleEmbedWatch).observe(reader, {childList:true});
}

/* A refresh replaces the card *before*. A picture that it showed comes back at
   once, in the version already loaded, so the text below does not move. */
function hydrateEmbeds(root, before) {
  var shown = new Map();
  before?.querySelectorAll('img[data-embed-src]').forEach(img => {
    if (img.naturalWidth) shown.set(img.dataset.embedSrc, img._embedVersion);
  });
  root.querySelectorAll('img[data-embed-file][data-embed-src]').forEach(img => {
    if (shown.has(img.dataset.embedSrc)) img._embedVersion = shown.get(img.dataset.embedSrc);
    startEmbeddedFile(img, () => loadEmbeddedImage(img));
  });
  root.querySelectorAll('.artifact-embed:not([data-embed-state])').forEach(function(slot) {
    var path = slot.dataset.tableSource || slot.dataset.pdfSource;
    if (!path) return hydrateHtmlEmbed(slot);
    if (!window.STANDALONE && !slot.dataset.artifactPath && !path.startsWith('/')) slot.dataset.embedFile = path;
    hydrateFileEmbed(slot);
  });
  if (root.querySelector('[data-embed-file]')) scheduleEmbedWatch();
}

async function embedAttachment(slot) {
  var owner = slot.dataset.artifactOwner, path = slot.dataset.artifactPath;
  if (path) {
    await fetchAttachmentManifest(owner);
    var entry = artifactManifestEntry(owner, path);
    if (!entry) throw new Error('This attachment is unavailable.');
    slot.dataset.mtime = entry.mtime_ns;
    return entry;
  }
  if (window.STANDALONE) throw new Error('This project file is outside the export.');
}

function hydrateFileEmbed(slot) {
  if (slot.dataset.embedState === 'shown') slot.style.setProperty('--embed-height', slot.offsetHeight + 'px');
  if (slot.dataset.tableSource) return queueTableEmbed(slot);
  slot.dataset.embedState = 'pending';
  var preview = document.createElement('inline-pdf');
  preview.className = 'reader-preview';
  preview.dataset.logical = slot.dataset.label;
  preview.setAttribute('role', 'group');
  preview.setAttribute('aria-label', slot.dataset.label);
  preview.innerHTML = '<div class="reader-preview-head"></div><div class="file-peek-body">'
    + '<p class="repro-hint preview-loading" role="status">Loading PDF…</p></div>';
  slot.replaceChildren(preview);
}

customElements.define('inline-pdf', class extends DeferredFilePreview {
  async load(signal) {
    if (signal.aborted) return;
    var slot = this.parentElement, file = slot.dataset.pdfSource;
    try {
      var entry = await embedAttachment(slot);
      if (signal.aborted) return;
      var meta = window.STANDALONE ? entry : await readerPeek(file, signal);
      if (signal.aborted) return;
      if (meta.kind !== 'pdf' && !meta.online_only) throw new Error('PDF unavailable.');
      await showFile(meta, {
        url: entry ? artifactResourceUrl(slot.dataset.artifactOwner, entry.path) : projectFileUrl(file, meta.mtime_ns),
        note: function(text) { throw new Error(text); },
        pdf: () => {
          this.lastChild.replaceChildren();
          fitReaderPreview(this);
          return this;
        }
      });
      if (!signal.aborted) slot.dataset.embedState = this.querySelector('canvas') ? 'shown' : 'failed';
    } catch (error) {
      if (signal.aborted) return;
      slot.dataset.embedState = 'failed';
      this.replaceChildren(artifactStateNote(error.message));
    }
  }
});

/* Each HTML embed becomes a frame under HTML_FRAME's policy
   once the owner's manifest names a previewable page: live from
   /api/artifact-frame, in an export from srcdoc. Otherwise a poster stays, and
   a text link's slot names the reason. */
function hydrateHtmlEmbed(slot) {
  slot.dataset.embedState = 'pending';
  var owner = slot.dataset.artifactOwner || '';
  var path = slot.dataset.artifactPath;
  var entry = null;
  fetchAttachmentManifest(owner).then(function(manifest) {
    if (!slot.isConnected) return;
    entry = artifactManifestEntry(owner, path);
    if (!entry) throw new Error('This attachment is unavailable.');
    if (entry.kind !== 'html' || !entry.previewable) throw new Error(artifactUnavailableReason(entry));
    return openHtmlFrame(owner, entry, 'Interactive page: ' + slot.dataset.label);
  }).then(function(frame) {
    frame.classList.add('artifact-embed-frame');
    slot.innerHTML = '';
    slot.appendChild(frame);
    slot.appendChild(htmlEmbedActions(owner, entry));
    slot.dataset.embedState = 'shown';
  }).catch(function(error) {
    showHtmlEmbedFailure(slot, error.message);
  });
}

/* A poster stays as the failed slot's content; a text link's slot names why. */
function showHtmlEmbedFailure(slot, reason) {
  slot.dataset.embedState = 'failed';
  var note = slot.querySelector('.artifact-state');
  if (note) note.remove();
  if (!slot.querySelector('img')) slot.appendChild(artifactStateNote(reason));
}

function htmlEmbedActions(taskPath, entry) {
  var actions = artifactActionRow(true);
  addArtifactAction(actions, 'Expand', attachmentHash(taskPath, entry.path));
  addArtifactOpen(actions, taskPath, entry);
  return actions;
}

/* An embed frame takes its height from its own page's reports
   (HTML_THEME_SCRIPT), between a floor and 80% of the window, so neither a
   hostile value nor a viewport-sized page can push the task view around. */
var HTML_EMBED_MIN_HEIGHT = 120;

function sizeHtmlEmbed(frame) {
  var style = getComputedStyle(frame);
  var cap = Math.max(HTML_EMBED_MIN_HEIGHT, Math.floor(window.innerHeight * 0.8));
  var inner = Math.min(cap, Math.max(HTML_EMBED_MIN_HEIGHT, Number(frame.dataset.reportedHeight)));
  frame.style.height = (inner + parseFloat(style.borderTopWidth) + parseFloat(style.borderBottomWidth)) + 'px';
}

window.addEventListener('message', function(event) {
  var data = event.data;
  if (!data || data.type !== 'superra-height'
      || typeof data.height !== 'number' || !isFinite(data.height)) return;
  var frames = document.querySelectorAll('iframe.artifact-embed-frame');
  for (var i = 0; i < frames.length; i++) {
    if (frames[i].contentWindow === event.source) {
      frames[i].dataset.reportedHeight = String(Math.ceil(data.height));
      sizeHtmlEmbed(frames[i]);
      return;
    }
  }
});

window.addEventListener('resize', function() {
  document.querySelectorAll('iframe.artifact-embed-frame[data-reported-height]')
    .forEach(sizeHtmlEmbed);
});

/* After the owner's manifest changes: a changed page reloads in place, as the
   pane frame does; a slot that failed tries again; a removed page leaves a note. */
function refreshEmbeds(taskPath) {
  document.querySelectorAll('.artifact-embed[data-embed-state]').forEach(function(slot) {
    if (slot.dataset.artifactOwner !== taskPath) return;
    var entry = artifactManifestEntry(taskPath, slot.dataset.artifactPath);
    var state = slot.dataset.embedState;
    if (slot.dataset.tableSource || slot.dataset.pdfSource) {
      if (slot.dataset.artifactPath && (state === 'failed' || !entry ||
          String(entry.mtime_ns) !== slot.dataset.mtime)) hydrateFileEmbed(slot);
      return;
    }
    if (state === 'failed') {
      if (entry) hydrateHtmlEmbed(slot);
      return;
    }
    if (state !== 'shown') return;
    if (!entry) {
      slot.innerHTML = '';
      showHtmlEmbedFailure(slot, 'This attachment is unavailable.');
      return;
    }
    var frame = slot.querySelector('iframe.artifact-embed-frame');
    if (frame.dataset.mtime === String(entry.mtime_ns)) return;
    frame.dataset.mtime = String(entry.mtime_ns);
    loadHtmlFrame(frame, taskPath, entry.path, entry.mtime_ns);
  });
}

/* The reading-pane header an attachment and a project file share. */
function buildArtifactPageHead(taskPath, entry) {
  var head = document.createElement('header');
  head.className = 'active-node-head attachment-active-head';
  var heading = document.createElement('h2');
  heading.className = 'active-node-title';
  heading.tabIndex = -1;
  heading.textContent = entry.name;
  setTabTitle(entry.name);
  head.append(heading, buildArtifactActions(taskPath, entry));
  return head;
}

function showArtifactLoadError(region, token, error) {
  if (token !== _artifactPreviewToken) return;
  releaseReaderPreview(region.querySelector('.artifact-pdf-preview'));
  region.replaceChildren(artifactStateNote(error.message));
  /* The pane names no attachment now, so neither may the tab. */
  setTabTitle('');
}

function finishArtifactPage(region) {
  var heading = region.querySelector('.active-node-title');
  if (_moveFocusOnLoad && heading) {
    _moveFocusOnLoad = false;
    document.getElementById('task-preview').scrollTop = 0;
    heading.focus({ preventScroll: true });
  }
}

function mountArtifactPage(region, head, description, entry) {
  var current = region.querySelector('.attachment-active-body');
  var stamp = [entry.kind, entry.previewable, readerPeekStamp(entry)].join(':');
  if (current) {
    if (entry.mtime_ns && current._stamp === stamp && current._path === entry.path) return null;
    releaseReaderPreview(current.querySelector('.artifact-pdf-preview'));
  }
  var meta = document.createElement('p');
  meta.className = 'attachment-active-meta';
  meta.textContent = description;
  var body = document.createElement('div');
  body.className = 'artifact-preview-body attachment-active-body';
  body._stamp = stamp;
  body._path = entry.path;
  region.replaceChildren(head, meta, body);
  return body;
}

function loadProjectFile(taskPath, filePath, region, token) {
  readerPeek(filePath).then(function(peek) {
    if (token !== _artifactPreviewToken || taskPath !== activePath
        || '/' + filePath !== activeArtifactPath) return;
    var name = filePath.split('/').pop() || filePath, url = projectFileUrl(filePath, peek.mtime_ns);
    var entry = Object.assign({}, peek, { path: '/' + filePath, name: name, url: url });
    var head = buildArtifactPageHead(taskPath, entry);
    var description = filePath + (peek.exists && !peek.online_only ? ' · ' + projectFileMeta(peek) : '');
    var body = mountArtifactPage(region, head, description, entry);
    syncAttachmentRowActive(taskPath, activeArtifactPath);
    if (!body) return;
    renderActiveArtifactBody(taskPath, entry, body, token);
    finishArtifactPage(region);
  }).catch(function(error) { showArtifactLoadError(region, token, error); });
}

function artifactMetaText(entry) {
  return entry.path + ' · ' + entry.kind + ' · ' + formatArtifactBytes(entry.size);
}

function syncAttachmentRowActive(taskPath, artifactPath) {
  document.querySelectorAll('.attachment-file-row').forEach(function(row) {
    row.classList.toggle('nav-active',
      row.dataset.artifactOwner === taskPath
      && row.dataset.artifactPath === artifactPath);
  });
}

function loadActiveArtifact(taskPath, artifactPath, refresh) {
  var region = document.getElementById('active-node');
  if (!region) return;
  loadActiveNode._token = (loadActiveNode._token || 0) + 1;
  // Keep a page or a focused Markdown link through updates to unrelated files.
  var keep = refresh && region.querySelector('.artifact-pdf-preview canvas, .artifact-markdown-preview');
  var token = resetArtifactPreview(keep);
  /* The same live HTML attachment stays in place: a refresh swaps only its
     frame src, so the pane's scroll and the route survive an edit. */
  var frame = window.STANDALONE ? null : region.querySelector('iframe.artifact-html-frame:not(.artifact-embed-frame)');
  var inPlace = !!frame && frame.dataset.artifactOwner === taskPath
    && frame.dataset.artifactPath === artifactPath;
  if (!inPlace && !keep) region.innerHTML = '<p class="artifact-state">Loading ' + (artifactPath.charAt(0) === '/' ? 'file' : 'attachment') + '…</p>';
  if (artifactPath.charAt(0) === '/') { loadProjectFile(taskPath, artifactPath.slice(1), region, token); return; }
  fetchAttachmentManifest(taskPath).then(function(manifest) {
    if (token !== _artifactPreviewToken || taskPath !== activePath
        || artifactPath !== activeArtifactPath) return;
    renderAttachmentBranch(taskPath, manifest);
    var entry = artifactManifestEntry(taskPath, artifactPath);
    if (!entry) throw new Error('This attachment is unavailable.');
    if (inPlace && entry.kind === 'html' && entry.previewable) {
      if (frame.dataset.mtime !== String(entry.mtime_ns)) {
        frame.dataset.mtime = String(entry.mtime_ns);
        loadHtmlFrame(frame, taskPath, entry.path, entry.mtime_ns);
      }
      var liveMeta = region.querySelector('.attachment-active-meta');
      if (liveMeta) liveMeta.textContent = artifactMetaText(entry);
      syncAttachmentRowActive(taskPath, artifactPath);
      return;
    }
    var head = buildArtifactPageHead(taskPath, entry);
    var body = mountArtifactPage(region, head, artifactMetaText(entry), entry);
    syncAttachmentRowActive(taskPath, artifactPath);
    if (!body) return;
    renderActiveArtifactBody(taskPath, entry, body, token);
    finishArtifactPage(region);
  }).catch(function(error) { showArtifactLoadError(region, token, error); });
}

function refreshAttachmentManifest(taskPath, manifest) {
  _artifactManifests[taskPath] = manifest;
  renderAttachmentBranch(taskPath, manifest);
  refreshEmbeds(taskPath);
  if (taskPath === activePath && activeArtifactPath) {
    loadActiveArtifact(taskPath, activeArtifactPath, true);
  }
}

/* notebookjs supplies the notebook/worksheet/cell model. Its permissive default
   renderers are replaced once with this dashboard's existing safe stack. */
var _notebookRenderContext = null;

function notebookJoin(value) {
  if (Array.isArray(value)) return value.map(notebookJoin).join('');
  return value == null ? '' : String(value);
}

function notebookUnsupported(label) {
  var fallback = document.createElement('div');
  fallback.className = 'nb-unsupported-output';
  fallback.setAttribute('role', 'note');
  fallback.textContent = 'Unsupported notebook content: ' + label;
  return fallback;
}

function notebookLanguage(cell) {
  var ctx = _notebookRenderContext || {};
  var notebook = ctx.notebook || {};
  var metadata = notebook.metadata || {};
  var value = (cell.raw && cell.raw.language)
    || metadata.language
    || (metadata.kernelspec && metadata.kernelspec.language)
    || (metadata.language_info && metadata.language_info.name)
    || '';
  return String(value).toLowerCase() === 'r' ? 'r' : String(value).toLowerCase();
}

function utf8ToBase64(value) {
  var bytes = new TextEncoder().encode(value);
  var binary = '';
  for (var i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  }
  return btoa(binary);
}

function notebookAttachmentDataUrl(bundle) {
  if (!bundle || typeof bundle !== 'object') return '';
  if (bundle['image/png']) {
    return 'data:image/png;base64,' + notebookJoin(bundle['image/png']).replace(/\s/g, '');
  }
  if (bundle['image/jpeg']) {
    return 'data:image/jpeg;base64,' + notebookJoin(bundle['image/jpeg']).replace(/\s/g, '');
  }
  if (bundle['image/svg+xml']) {
    var safeSvg = DOMPurify.sanitize(notebookJoin(bundle['image/svg+xml']), {
      USE_PROFILES: { svg: true, svgFilters: true },
    });
    return 'data:image/svg+xml;base64,' + utf8ToBase64(safeSvg);
  }
  return '';
}

function materializeNotebookAttachments(markdown, attachments) {
  var warnings = [];
  var text = markdown.replace(/attachment:([^\s)"'<>]+)/g, function(match, encodedName) {
    var name = encodedName;
    try { name = decodeURIComponent(encodedName); } catch (e) {}
    var value = notebookAttachmentDataUrl(attachments && attachments[name]);
    if (!value) {
      if (warnings.indexOf(name) === -1) warnings.push(name);
      return match;
    }
    return value;
  });
  return { text: text, warnings: warnings };
}

function renderNotebookHtml(value) {
  var ctx = _notebookRenderContext || {};
  var holder = document.createElement('div');
  holder.className = 'nb-html-output rendered-md';
  holder.innerHTML = renderMarkdown(
    notebookJoin(value),
    null,
    ctx.taskPath || '',
    { artifactPath: ctx.artifactPath || '' }
  );
  return holder;
}

function renderNotebookLatex(value) {
  var holder = document.createElement('div');
  holder.className = 'nb-latex-output rendered-md';
  try {
    holder.innerHTML = DOMPurify.sanitize(katex.renderToString(
      notebookJoin(value),
      { displayMode: true, throwOnError: false, trust: false }
    ), { ADD_ATTR: ['style', 'class'] });
  } catch (e) {
    holder.textContent = notebookJoin(value);
  }
  return holder;
}

function renderNotebookSvg(value) {
  var holder = document.createElement('div');
  holder.className = 'nb-svg-output';
  holder.innerHTML = DOMPurify.sanitize(notebookJoin(value), {
    USE_PROFILES: { svg: true, svgFilters: true },
  });
  return holder;
}

function renderNotebookOutput(raw) {
  raw = raw || {};
  if (raw.output_type === 'stream') {
    var stream = renderArtifactCode(notebookJoin(raw.text), '');
    stream.classList.add('nb-stream-output');
    return stream;
  }
  if (raw.output_type === 'error' || raw.output_type === 'pyerr') {
    var traceback = raw.traceback
      ? notebookJoin(Array.isArray(raw.traceback) ? raw.traceback.join('\n') : raw.traceback)
      : [raw.ename, raw.evalue].filter(Boolean).join(': ');
    var error = renderArtifactCode(traceback, '');
    error.classList.add('nb-error-output');
    return error;
  }

  var bundle = raw.data || raw;
  var safeFormats = [
    'image/png', 'png', 'image/jpeg', 'jpeg',
    'image/svg+xml', 'text/svg+xml', 'svg',
    'text/html', 'html', 'text/markdown',
    'text/latex', 'latex', 'text/plain', 'text',
  ];
  var format = safeFormats.find(function(name) {
    return bundle[name] !== undefined && bundle[name] !== null;
  });
  if (!format) {
    var formats = Object.keys(bundle).filter(function(name) {
      return name.indexOf('/') !== -1 || name === 'javascript';
    });
    return notebookUnsupported(formats.length ? formats.join(', ') : (raw.output_type || 'unknown output'));
  }
  var value = bundle[format];
  if (format === 'image/png' || format === 'png'
      || format === 'image/jpeg' || format === 'jpeg') {
    var image = document.createElement('img');
    image.className = 'nb-image-output';
    var subtype = (format === 'image/jpeg' || format === 'jpeg') ? 'jpeg' : 'png';
    image.src = 'data:image/' + subtype + ';base64,' + notebookJoin(value).replace(/\s/g, '');
    image.alt = 'Notebook output';
    return image;
  }
  if (format === 'image/svg+xml' || format === 'text/svg+xml' || format === 'svg') {
    return renderNotebookSvg(value);
  }
  if (format === 'text/html' || format === 'html' || format === 'text/markdown') {
    return renderNotebookHtml(value);
  }
  if (format === 'text/latex' || format === 'latex') {
    return renderNotebookLatex(value);
  }
  return renderArtifactCode(notebookJoin(value), '');
}

function installNotebookAdapter() {
  if (!window.nb || nb._superraAdapterInstalled) return !!window.nb;
  nb._superraAdapterInstalled = true;
  nb.executeJavaScript = false;
  nb.sanitizer = function(value) {
    return DOMPurify.sanitize(value, { ADD_ATTR: ['style', 'class'] });
  };
  nb.markdown = function(value) {
    var ctx = _notebookRenderContext || {};
    return renderMarkdown(
      notebookJoin(value),
      null,
      ctx.taskPath || '',
      ctx.contentBase || {}
    );
  };
  nb.highlighter = function(value, pre, code, language) {
    if (!language || !window.hljs || !hljs.getLanguage(language)) return value;
    try {
      return hljs.highlight(value, {
        language: language,
        ignoreIllegals: true,
      }).value;
    } catch (e) {
      return value;
    }
  };

  nb.Output.prototype.render = function() {
    var outer = document.createElement('div');
    outer.className = 'nb-output';
    outer.appendChild(renderNotebookOutput(this.raw));
    this.el = outer;
    return outer;
  };
  nb.Cell.prototype.render = function() {
    var cell = document.createElement('section');
    cell.className = 'nb-cell nb-' + (this.type || 'unknown') + '-cell';
    if (this.type === 'markdown') {
      var attached = materializeNotebookAttachments(
        notebookJoin(this.raw.source),
        this.raw.attachments || {}
      );
      var markdown = document.createElement('div');
      markdown.className = 'rendered-md';
      var ctx = _notebookRenderContext || {};
      markdown.innerHTML = renderMarkdown(
        attached.text,
        null,
        ctx.taskPath || '',
        ctx.contentBase || {}
      );
      cell.appendChild(markdown);
      attached.warnings.forEach(function(name) {
        cell.appendChild(notebookUnsupported('cell attachment ' + name));
      });
    } else if (this.type === 'raw') {
      var raw = document.createElement('pre');
      raw.className = 'nb-raw-cell';
      raw.textContent = notebookJoin(this.raw.source);
      cell.appendChild(raw);
    } else if (this.type === 'code') {
      var source = this.input ? notebookJoin(this.input.raw) : notebookJoin(this.raw.source || this.raw.input);
      if (source) {
        var input = document.createElement('div');
        input.className = 'nb-input';
        input.appendChild(renderArtifactCode(source, notebookLanguage(this)));
        cell.appendChild(input);
      }
      (this.outputs || []).forEach(function(output) {
        cell.appendChild(output.render());
      });
    } else {
      cell.appendChild(notebookUnsupported('cell type ' + (this.type || 'unknown')));
    }
    this.el = cell;
    return cell;
  };
  return true;
}

function renderNotebookPreview(rawText, taskPath, contentBase) {
  var outer = document.createElement('div');
  outer.className = 'notebook-preview';
  if (!installNotebookAdapter()) {
    outer.appendChild(notebookUnsupported('notebook renderer unavailable'));
    return outer;
  }
  var parsed;
  try {
    parsed = JSON.parse(rawText);
  } catch (e) {
    outer.appendChild(notebookUnsupported('invalid notebook JSON'));
    return outer;
  }
  if (!parsed || typeof parsed !== 'object'
      || (!Array.isArray(parsed.cells)
          && !(Array.isArray(parsed.worksheets) && parsed.worksheets.length))) {
    outer.appendChild(notebookUnsupported('missing cells'));
    return outer;
  }
  _notebookRenderContext = {
    taskPath: taskPath,
    contentBase: contentBase,
    notebook: parsed,
  };
  try {
    var rendered = nb.parse(parsed).render();
    var staging = document.createElement('div');
    staging.appendChild(rendered);
    outer.innerHTML = DOMPurify.sanitize(staging.innerHTML, {
      ADD_ATTR: ['style', 'class', 'data-prompt-number', 'data-language'],
    });
  } catch (e) {
    outer.innerHTML = '';
    outer.appendChild(notebookUnsupported('malformed notebook structure'));
  } finally {
    _notebookRenderContext = null;
  }
  return outer;
}

/* LaTeX table fragments. HaTeX parses in a disposable worker, never on the
   reader thread. Only the sanitized table, caption and notes reach the page. */
var TEX_TABLE_LIMIT = 128 * 1024;
function isTexFile(path) { return /\.tex$/i.test(path); }

function parseTableMessage(event) {
  try {
    var source = event.data.replace(/\\sym\s*\{(\*{1,4})\}/g, '\\textsuperscript{$1}');
    if (!/\\begin\{(?:tabular\*?|tabularx|tabulary|longtable)\}/.test(source) ||
        /\\(?:input|include|includegraphics|documentclass|begin\{(?:document|tikzpicture)\})/.test(source)) {
      throw new Error();
    }
    /* The linter stops at the first closing brace in a column spec.
       Expand the common regression shorthand before counting cells. */
    var lintSource = source.replace(/\*\{(\d+)\}\{([lcr]+)\}/g, function(_, n, cols) {
      if (n * cols.length > 128) throw new Error();
      return cols.repeat(n);
    });
    /* HaTeX 1.11.2 mistakes an opening brace at offset zero for an empty
       stack. Stata's esttab commonly wraps the whole fragment in braces. */
    var issues = HaTeX.lint(' ' + lintSource);
    if (issues.some(function(issue) { return issue.severity === 'error'; })) throw new Error();
    /* A significance marker can appear in text or inside a math cell. */
    var math = self.katex, mathError = false;
    HaTeX.use({katex: {renderToString: function(tex, options) {
      tex = tex.replace(/\\textsuperscript\{(\*{1,4})\}/g, '^{$1}');
      try {
        return math.renderToString(tex, Object.assign(options, {throwOnError: true, maxSize: 20}));
      } catch (_) {
        mathError = true;
        return math.renderToString(tex, Object.assign(options, {throwOnError: false}));
      }
    }}});
    var html = HaTeX.parse(source);
    if (html.length > 2 * 1024 * 1024) throw new Error();
    self.postMessage({html: html, warning: issues.length > 0 || mathError || !!self.hatexUnknownCommand});
  } catch (_) {
    self.postMessage(null);
  }
}

function tableWorker() {
  /* In exports both sources are already in the document. Live requests use
     only the pinned same-origin assets, loaded on the first table. */
  var scripts = window.STANDALONE
    ? [document.getElementById('table-katex').textContent, '\n', document.getElementById('table-renderer').textContent]
    : ['importScripts(' + JSON.stringify(location.origin + '/static/katex.min.js') + ','
       + JSON.stringify(location.origin + '/static/hatex.js') + ');'];
  scripts.push('\nself.onmessage = ', parseTableMessage.toString(), ';');
  var url = URL.createObjectURL(new Blob(scripts, {type:'text/javascript'}));
  try { return new Worker(url); }
  finally { URL.revokeObjectURL(url); }
}

async function parseTableSource(source) {
  var worker = tableWorker(), timer;
  try {
    return await new Promise(function(resolve, reject) {
      function fail() { reject(new Error('Cannot render this LaTeX table. Check the source above.')); }
      timer = setTimeout(fail, 5000);
      worker.onerror = fail;
      worker.onmessage = function(event) { if (event.data) resolve(event.data); else fail(); };
      worker.postMessage(source);
    });
  } finally {
    clearTimeout(timer);
    worker.terminate();
  }
}

function cleanTable(result, label) {
  var content = DOMPurify.sanitize(result.html, {
    RETURN_DOM_FRAGMENT: true, ALLOW_DATA_ATTR: false,
    ALLOWED_TAGS: ['figure','figcaption','div','table','thead','tbody','tfoot','tr','th','td',
      'span','sup','sub','em','strong','i','b','small','br','p','code','ul','li','svg','path'],
    ALLOWED_ATTR: ['colspan','rowspan','class','style','role','viewBox','preserveAspectRatio','width','height','d']
  });
  /* KaTeX draws radicals and wide accents as paths. Keep only that
     geometry and numeric layout, including accent widths such as calc(100% - 0.1667em). */
  content.querySelectorAll('svg').forEach(function(el) {
    if (!el.closest('.katex')) el.remove();
  });
  content.querySelectorAll('[style]').forEach(function(el) {
    var css = el.getAttribute('style').replace(/calc\(100% [-+] [\d.]+em\)/g, '100%');
    if (!el.closest('.katex') || !/^(?:[a-z-]+:\s*-?[\d.]+(?:em|ex|px|%)?;\s*)+$/.test(css)) {
      el.removeAttribute('style');
    }
  });
  var tables = content.querySelectorAll('table.latex-table');
  if (!tables.length || content.querySelectorAll('td, th').length > 2000) {
    throw new Error('Table unavailable or too large to display. Check the source above.');
  }
  var output = document.createDocumentFragment();
  tables.forEach(function(table) {
    table.setAttribute('aria-label', label);
    var group = table.closest('figure') || table;
    if (!output.contains(group)) output.appendChild(group);
  });
  /* Each file is parsed independently. Its local table number is meaningless. */
  output.querySelectorAll('.latex-cap-label').forEach(function(el) { el.remove(); });
  if (result.warning) {
    output.appendChild(artifactStateNote('Some LaTeX may be incomplete. Check the source file.'));
  }
  return output;
}

async function tableAttachment(slot) {
  var owner = slot.dataset.artifactOwner, path = slot.dataset.artifactPath;
  if (path) {
    await fetchAttachmentManifest(owner);
    var entry = artifactManifestEntry(owner, path);
    if (!entry) throw new Error('Table attachment unavailable.');
    slot.dataset.mtime = entry.mtime_ns;
    return entry;
  }
  if (window.STANDALONE) throw new Error('This project file is outside the export.');
}

async function tableSource(slot) {
  var entry = await tableAttachment(slot);
  var file = slot.dataset.tableSource;
  var meta = window.STANDALONE ? entry : await readerPeek(file);
  if (meta.online_only) throw new Error(onlineOnlyNote(meta));
  if (!meta.previewable || meta.kind !== 'text') throw new Error('Table source unavailable.');
  if (meta.size > TEX_TABLE_LIMIT) throw new Error('Table source exceeds the 128 KiB preview limit.');
  if (entry) return readArtifactText(slot.dataset.artifactOwner, entry);
  return projectTableSource(file, meta);
}

async function projectTableSource(file, meta, signal) {
  if (meta.head != null && !meta.truncated) return meta.head;
  var response = await fetch(projectFileUrl(file, meta.mtime_ns), {signal:signal});
  if (!response.ok) throw new Error('Table source unavailable.');
  return response.text();
}

/* A file preview already has the source or its first 4 KiB. Keep the original
   text preview as the fallback for manuscripts and unsupported fragments. */
function textFilePreview(path, meta, text, language, card) {
  var pre = renderArtifactCode(text, language);
  if (card) pre.className = 'repro-log file-peek-text';
  if (!isTexFile(path) || meta.kind !== 'text' || !meta.previewable || meta.size > TEX_TABLE_LIMIT) return pre;
  var hover = card && card._anchor ? card : null;
  var slot = document.createElement('div');
  slot.className = 'rendered-md artifact-embed';
  slot.dataset.tableSource = path;
  slot.dataset.label = path.split('/').pop();
  queueTableEmbed(slot, {
    read: () => card ? projectTableSource(path, meta, hover?._abort.signal) : text,
    fallback: pre, hover: hover
  });
  return slot;
}

/* One native decoder at a time. Defer offscreen samples and release the
   server's reader slot when navigation or a file edit removes the embed. */
var sampleQueue = Promise.resolve();
customElements.define('data-table-preview', class extends HTMLElement {
  connectedCallback() {
    this.observer = new IntersectionObserver(entries => {
      if (!this.isConnected || !entries.some(entry => entry.isIntersecting)) return;
      this.observer.disconnect();
      this.request = new AbortController();
      var signal = this.request.signal;
      sampleQueue = sampleQueue.then(() => this.load(signal));
    }, {rootMargin:'240px'});
    this.observer.observe(this);
  }
  disconnectedCallback() {
    this.observer.disconnect();
    if (this.request) this.request.abort();
  }
  async load(signal) {
    if (signal.aborted) return;
    var slot = this.parentElement, file = slot.dataset.tableSource;
    try {
      var entry = await tableAttachment(slot);
      if (signal.aborted) return;
      var data;
      if (window.STANDALONE) {
        var payload = STANDALONE_ARTIFACTS.contents[slot.dataset.artifactOwner]?.[entry.path];
        if (!payload) throw new Error(standaloneOmittedReason(entry));
        if (!payload.table) throw new Error(payload.tableError || 'No table preview in this export.');
        data = payload.table;
      } else {
        data = await fetchDataPreview(file, signal);
      }
      if (signal.aborted) return;
      var status = document.createElement('p');
      status.setAttribute('role', 'status');
      this.replaceChildren();
      renderDataPreview(this, status, data, false, readerTableType(file));
      this.appendChild(status);
      slot.dataset.embedState = 'shown';
    } catch (error) {
      if (signal.aborted) return;
      slot.dataset.embedState = 'failed';
      this.replaceChildren(artifactStateNote(error.message));
      if (!window.STANDALONE) {
        var retry = document.createElement('button');
        retry.type = 'button';
        retry.className = 'hc-btn';
        retry.textContent = 'Retry preview';
        retry.onclick = () => queueTableEmbed(slot);
        this.appendChild(retry);
      }
    }
  }
});

/* Serialize TeX conversions separately from data samples. */
var tableQueue = Promise.resolve();
function queueTableEmbed(slot, preview) {
  var loading = document.createElement('p');
  loading.className = 'artifact-state preview-loading';
  loading.setAttribute('role', 'status');
  loading.textContent = 'Loading table…';
  slot.dataset.embedState = 'pending';
  if (readerTableType(slot.dataset.tableSource)) {
    var preview = document.createElement('data-table-preview');
    preview.appendChild(loading);
    slot.replaceChildren(preview);
    return;
  }
  slot.replaceChildren(loading);
  tableQueue = tableQueue.then(async function() {
    if (!loading.isConnected) return;
    try {
      var source = await (preview ? preview.read() : tableSource(slot));
      if (!loading.isConnected) return;
      var result = await parseTableSource(source);
      if (!loading.isConnected) return;
      slot.replaceChildren(cleanTable(result, slot.dataset.label));
      if (preview?.hover) preview.hover.classList.add('table-peek');
      else slot.tabIndex = 0;
      slot.dataset.embedState = 'shown';
    } catch (error) {
      if (!loading.isConnected) return;
      if (preview) slot.replaceWith(preview.fallback);
      else {
        slot.replaceChildren(artifactStateNote(error.message));
        slot.dataset.embedState = 'failed';
      }
    }
    if (preview?.hover) filePeekPlace(preview.hover, preview.hover._anchor);
  });
}

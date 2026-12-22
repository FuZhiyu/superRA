/* ══════════════════════════════════════════════════════════════════════════
   STANDALONE MODE — server-less single-file export.
   ──────────────────────────────────────────────────────────────────────────
   The live dashboard fetches HTML/JSON fragments from the FastAPI server
   (/nav, /nav/<path>, /node/<path>, /api/*). A file
   opened via file:// has no server, so generate_dashboard() pre-renders every
   one of those fragments with the SAME Jinja partials the server uses and
   embeds them here as a {url -> fragment} map. The fetch shim below resolves
   the client's fetch() calls from that map (and no-ops the server-only /api/*
   writes), so navigation, view-switching, lazy nav loads, and markdown/figure
   rendering all work offline with zero network calls for task data. Server-only
   affordances (comments, worktree switch, SSE auto-refresh) are degraded: their
   controls are hidden in the template and their fetches resolve to empty.
   ══════════════════════════════════════════════════════════════════════════ */
/* Build a fake Response that yields a pre-rendered fragment (or [] for the
   comment/summary JSON endpoints). Mirrors just enough of the fetch Response
   contract for the existing loaders: ok, status, text(), json(). */
function _standaloneResponse(payload, found) {
  return Promise.resolve({
    ok: found,
    status: found ? 200 : 404,
    text: function () { return Promise.resolve(found ? payload : ''); },
    json: function () { return Promise.resolve(found ? payload : null); },
  });
}

/* Resolve a fetch URL against the embedded data instead of the network.
   - Exact fragment hits (/nav, /node/<path>, /nav/<path>, /api/repro/*) return
     their pre-rendered HTML/JSON. The map is keyed by the raw (decoded) path;
     an encoded request is decoded before the lookup.
   - Comment GETs return [] / {} so loadComments + the summary badge no-op.
   - Worktree GET returns a single-entry payload so the selector stays hidden.
   - Server-only writes (POST/PATCH/DELETE /api/*) resolve ok with no effect;
     their UI controls are hidden in standalone mode, so they are never reached
     in normal use — this only keeps a stray call from throwing. */
function standaloneFetch(url) {
  if (STANDALONE_FRAGMENTS.hasOwnProperty(url)) {
    return _standaloneResponse(STANDALONE_FRAGMENTS[url], true);
  }
  var decoded = decodeURIComponent(url);
  if (decoded !== url && STANDALONE_FRAGMENTS.hasOwnProperty(decoded)) {
    return _standaloneResponse(STANDALONE_FRAGMENTS[decoded], true);
  }
  if (/\/comments($|\?)/.test(url)) return _standaloneResponse([], true);
  if (url.indexOf('/api/comments/summary') !== -1) return _standaloneResponse({}, true);
  if (url.indexOf('/api/worktrees') !== -1) {
    return _standaloneResponse({ launch_wt_id: '', worktrees: [] }, true);
  }
  return _standaloneResponse(null, false);
}

/* Replace window.fetch wholesale when window.STANDALONE is true (set by the
   inline config script in base.html before this file loads). Every task-data
   load in this page goes through fetch(); routing them here guarantees zero
   network calls for task content from a file:// open. */
if (window.STANDALONE) {
  window.fetch = function (input) {
    var url = typeof input === 'string' ? input : (input && input.url) || '';
    return standaloneFetch(url);
  };
}

/* ── Markdown-it setup ── */
/* Syntax-highlight fenced code via highlight.js when a known language tag is
   present; unknown/absent tags fall through to markdown-it's default escaping
   (today's plain rendering). The `hljs` class on <code> is what the theme CSS
   targets, and `language-<lang>` mirrors markdown-it's own convention. */
function highlightFence(code, lang) {
  if (lang && window.hljs && hljs.getLanguage(lang)) {
    try {
      var out = hljs.highlight(code, { language: lang, ignoreIllegals: true }).value;
      return '<pre><code class="hljs language-' + lang + '">' + out + '</code></pre>';
    } catch (e) { /* fall through to plain rendering */ }
  }
  return '';  /* '' -> markdown-it uses its default escaped <pre><code> */
}
var md = window.markdownit({ html: true, linkify: true, highlight: highlightFence });
md.use(texmath, { engine: katex, delimiters: 'dollars' });
/* Only top-level, flush-left repro fences participate in Details indexing.
   markdown-it also gives e.g. "repro example" the class language-repro. */
var reproFenceAttr = 'data-repro-' + Math.random().toString(36).slice(2);
md.core.ruler.push('repro-fences', function(state) {
  var lines, n = 0;
  state.tokens.forEach(function(token) {
    if (token.type !== 'fence' || token.level || token.info.trim() !== 'repro') return;
    if (!lines) lines = state.src.split('\n');
    if (lines[token.map[0]].startsWith(token.markup)) token.attrSet(reproFenceAttr, n++);
  });
});

/* ── Active worktree (the ?wt= dimension of the URL) ──
   The active worktree is carried in location.search as `?wt=<id>`, separate from
   the task path in location.hash. ACTIVE_WT is the resolved id ('' = the launch
   worktree, which the server serves by default and keeps out of the URL). Every
   server fetch goes through wtUrl() so all panels render this worktree; the SSE
   connect and PROJECT_ROOT follow it too. In standalone (file://) mode there is
   no server and ?wt= is meaningless: ACTIVE_WT stays '' and wtUrl() returns the
   URL untouched so the exact-string fetch shim still matches. */
function readActiveWt() {
  if (window.STANDALONE) return '';
  try { return new URLSearchParams(location.search).get('wt') || ''; }
  catch (e) { return ''; }
}
var ACTIVE_WT = readActiveWt();

/* HTTP/1.1 has a small per-origin connection pool. One permanent stream
   per tab can occupy every slot before /node finishes. Keep the pairing
   service worker in charge of authenticated remote streams. */
if (!window.STANDALONE && !window.REMOTE_DASHBOARD && window.SharedWorker && window.htmx) {
  var streamScript = new URL('dashboard-stream.js', document.currentScript.src);
  streamScript.search = new URL(document.currentScript.src).search;
  var directStream = htmx.createEventSource;
  htmx.createEventSource = function(url) {
    var script = new URL(streamScript);
    script.searchParams.set('wt', new URL(url, location.href).searchParams.get('wt') || '');
    var worker;
    try { worker = new SharedWorker(script); }
    catch (e) { return directStream(url); }
    var port = worker.port, source = new EventTarget(), names = new Set(), pending = [];
    source.url = new URL(url, location.href).href;
    source.readyState = EventSource.CONNECTING;
    source.addEventListener = function(name, handler) {
      EventTarget.prototype.addEventListener.call(this, name, handler);
      if (names.has(name)) return;
      names.add(name);
      if (!pending.length) queueMicrotask(function() { port.postMessage(pending); pending = []; });
      pending.push(name);
    };
    source.setEmbedFiles = files => port.postMessage({files});
    source.close = function() {
      if (source.readyState === EventSource.CLOSED) return;
      source.readyState = EventSource.CLOSED;
      port.postMessage('close');
      port.close();
      window.removeEventListener('pagehide', source.close);
    };
    window.addEventListener('pagehide', source.close);
    port.onmessage = function(e) {
      if (source.readyState === EventSource.CLOSED) return;
      var msg = e.data;
      if (msg.type === 'open') {
        source.readyState = EventSource.OPEN;
        source.onopen(e);
      } else if (msg.type === 'error') {
        if (msg.state === EventSource.CLOSED) source.close();
        else source.readyState = msg.state;
        source.onerror(e);
      } else if (msg.type === 'embed-versions') receiveEmbedVersions(source, new Map(msg.data));
      else source.dispatchEvent(new MessageEvent(msg.type, {data:msg.data}));
    };
    worker.onerror = function(e) {
      if (source.readyState === EventSource.CLOSED) return;
      htmx.createEventSource = directStream;
      source.close();
      source.onerror(e);
    };
    return source;
  };
  window.addEventListener('pageshow', function(e) {
    if (e.persisted) { reconnectSse(); onFullReload(); }
  });
}

/* Append the active `?wt=` to a same-origin server URL, merging with any query
   string the URL already carries (e.g. /export?root=<path>).
   No-op when ACTIVE_WT is '' (launch worktree) or in standalone mode. */
function wtUrl(url) {
  if (!ACTIVE_WT) return url;
  var sep = url.indexOf('?') === -1 ? '?' : '&';
  return url + sep + 'wt=' + encodeURIComponent(ACTIVE_WT);
}

function encodeRepoPath(path) {
  var splitAt = path.search(/[?#]/);
  var body = splitAt === -1 ? path : path.slice(0, splitAt);
  var suffix = splitAt === -1 ? '' : path.slice(splitAt);
  return body.split('/').map(function(part) {
    return encodeURIComponent(part);
  }).join('/') + suffix;
}

function repoFileHref(path) {
  if (REPO_FILE_BASE) return REPO_FILE_BASE.replace(/\/+$/, '') + '/' + encodeRepoPath(path);
  return '';
}

/* Undo markdown-it's percent-encoding of a link href, which turns `my file.md`
   into `my%20file.md` and `résumé.pdf` into `r%C3%A9sum%C3%A9.pdf`. /api/open
   takes a real filesystem path in a JSON body, so the encoding has to come off
   here. A malformed sequence (a literal `%` in a filename) keeps the raw text. */
function decodePathHref(path) {
  try {
    return decodeURIComponent(path);
  } catch (e) {
    return path;
  }
}

function isRelativeResource(value) {
  return !!value
    && value.charAt(0) !== '/'
    && value.indexOf('//') !== 0
    && !/^[A-Za-z][A-Za-z0-9+.-]*:/.test(value);
}

function artifactDirectory(path) {
  var i = (path || '').lastIndexOf('/');
  return i === -1 ? '' : path.slice(0, i);
}

/* Resolve a link from a companion's own directory while staying inside the
   owning task's public artifact surface: attachments/** only, matching the
   server's _validated_parts contract. */
function resolveArtifactRelativePath(sourcePath, href) {
  if (!isRelativeResource(href) || href.charAt(0) === '#') return '';
  var clean = href.replace(/[?#].*$/, '');
  try { clean = decodeURIComponent(clean); } catch (e) {}
  var base = artifactDirectory(sourcePath);
  var parts = (base ? base.split('/') : []).concat(clean.split('/'));
  var out = [];
  for (var i = 0; i < parts.length; i++) {
    var part = parts[i];
    if (!part || part === '.') continue;
    if (part === '..') {
      if (!out.length) return '';
      out.pop();
    } else {
      out.push(part);
    }
  }
  if (out.length < 2 || out[0] !== 'attachments') return '';
  return out.join('/');
}

/* Resolve a task-relative href (`task.md`, `../merge/task.md`, `sibling/task.md`)
   against the active task's tree path and, if it names a real task, return that
   task's canonical tree path; otherwise null (a regular file link).
   A target is an in-tree task when, after dropping a trailing `/task.md` or a
   bare trailing `/`, the search index names it, even in an unloaded branch. */
function resolveInternalTaskPath(href, taskPath, contentBaseDir) {
  /* Strip any #fragment / ?query — they don't affect which task is referenced. */
  var clean = href.replace(/[?#].*$/, '');
  if (!clean) return null;

  /* Base segments: the directory of the active task. An href rooted at the
     resolved root's name (ROOT_PREFIX, e.g. `superRA/...`) resolves from the
     tree root instead of the active task's dir. The literal `superRA/` and
     legacy `.plan/` prefixes stay accepted for any root and migrated prose. */
  var segs;
  var rootRoots = [];
  if (ROOT_PREFIX) rootRoots.push(ROOT_PREFIX + '/');
  if (rootRoots.indexOf('superRA/') === -1) rootRoots.push('superRA/');
  if (rootRoots.indexOf('.plan/') === -1) rootRoots.push('.plan/');
  var matchedRoot = null;
  for (var ri = 0; ri < rootRoots.length; ri++) {
    if (clean.indexOf(rootRoots[ri]) === 0) { matchedRoot = rootRoots[ri]; break; }
  }
  if (matchedRoot !== null) {
    segs = clean.slice(matchedRoot.length).split('/');
  } else if (clean.charAt(0) === '/') {
    return null;  /* filesystem-absolute, not a tree path */
  } else {
    segs = (taskPath ? taskPath.split('/') : [])
      .concat(contentBaseDir ? contentBaseDir.split('/') : [])
      .concat(clean.split('/'));
  }

  /* Normalize . / .. segments into a clean tree path. */
  var out = [];
  for (var i = 0; i < segs.length; i++) {
    var s = segs[i];
    if (s === '' || s === '.') continue;
    if (s === '..') { if (out.length) out.pop(); else return null; continue; }
    out.push(s);
  }

  /* Drop a trailing `task.md` (or bare trailing slash already handled by the
     empty-segment skip) so a directory ref and a task.md ref both canonicalize
     to the same tree path. */
  if (out.length && out[out.length - 1] === 'task.md') out.pop();

  var path = out.join('/');
  return path && workspaceTaskIndex().searchByPath[path] ? path : null;
}

/**
 * Render markdown text via markdown-it, then post-process:
 * - In-tree task references -> internal hash navigation (#/<task-path>)
 * - Other relative file paths -> vscode://file/{resolved_root}/{task-rel path}
 * - Image src -> /files/{src}
 * - Wrap each block-level element in a .commentable-block container
 *   with data-section and data-block attributes (when sectionName given)
 */
function renderMarkdown(text, sectionName, taskPath, contentBase) {
  /* markdown-it runs with html:true so agent-authored HTML (layouts, diagrams,
     callouts) survives. Exports are published, so every render result is
     untrusted reader input — sanitize before it touches the DOM. DOMPurify's
     default allowlist strips scripts/iframes/event handlers/javascript: URLs;
     ADD_ATTR keeps class/style so authored HTML can use inline styles and the
     dashboard CSS tokens. <details>/<summary> are on the default allowlist. */
  var html = DOMPurify.sanitize(md.render(text), { ADD_ATTR: ['style', 'class'] });
  var container = document.createElement('div');
  container.innerHTML = html;
  /* Embed slots come only from placeEmbed below, never from authored markup. */
  container.querySelectorAll('.artifact-embed, [data-embed-state], [data-embed-file]').forEach(function(el) {
    el.classList.remove('artifact-embed');
    el.removeAttribute('data-embed-state');
    el.removeAttribute('data-embed-file');
  });

  /* Base directory for resolving relative paths within a task, derived from the
     resolved task root (any --root, not just `superRA`). Two bases:
     - taskDirRel: the task's dir relative to the resolved root (`taskPath/`),
       prepended to RESOLVED_ROOT (absolute) for the local vscode://file link.
     - repoPathPrefix: the same path prefixed with the root's repo-relative name
       (ROOT_PREFIX), passed to repoFileHref for the GitHub branch. */
  var artifactPath = contentBase && contentBase.artifactPath;
  var sourceFile = artifactPath || (contentBase && contentBase.projectPath && '/' + contentBase.projectPath);
  var contentBaseDir = artifactPath ? artifactDirectory(artifactPath) : '';
  var taskDirRel = taskPath ? taskPath + '/' : '';
  var contentDirRel = taskDirRel + (contentBaseDir ? contentBaseDir + '/' : '');
  var rootRel = ROOT_PREFIX ? ROOT_PREFIX + '/' : '';
  var repoPathPrefix = rootRel + contentDirRel;
  /* The GitHub-branch prefix uses the repo-root-relative root path (so a tree
     below the repo root keeps its `docs/...` prefix); /files/ and vscode keep
     ROOT_PREFIX / RESOLVED_ROOT. */
  var repoRootRel = REPO_ROOT_PREFIX ? REPO_ROOT_PREFIX + '/' : '';
  var repoLinkPrefix = repoRootRel + contentDirRel;
  /* A project file in the reading pane resolves against its own folder under
     the project root, and none of its links name a task. */
  var projectDir = contentBase && contentBase.projectDir;
  var fileRoot = RESOLVED_ROOT;
  if (projectDir != null) {
    contentDirRel = projectDir ? projectDir + '/' : '';
    rootRel = repoRootRel = '';
    repoPathPrefix = repoLinkPrefix = contentDirRel;
    fileRoot = PROJECT_ROOT;
  }

  /* Preserve task and step navigation. Other relative links use the reader
     when the file is available here, including attachments in exports. */
  var proseSteps=false;
  container.querySelectorAll('a[href]').forEach(function(a) {
    var href = a.getAttribute('href');
    var stepMatch=href&&href.match(/#step-([A-Za-z0-9][A-Za-z0-9._-]*)$/);
    if(stepMatch&&isRelativeResource(href)&&projectDir==null){
      var owner=href.startsWith('#')&&!artifactPath?taskPath:resolveInternalTaskPath(href,taskPath,contentBaseDir);
      if(owner!==null){a.setAttribute('href','#/'+owner+'?step='+encodeURIComponent(stepMatch[1]));a.classList.add('task-link');a.removeAttribute('target');proseRecordRef(a,'step',stepMatch[1]);proseSteps=true;return;}
    }
    if (sourceFile && href && href.startsWith('#') && !href.startsWith('#/')) {
      linkReaderFile(a, taskPath, sourceFile, href);
      return;
    }
    if (href && isRelativeResource(href) && !href.startsWith('#')) {
      var internal = projectDir == null ? resolveInternalTaskPath(href, taskPath, contentBaseDir) : null;
      if (internal !== null) {
        a.setAttribute('href', '#/' + internal);
        a.removeAttribute('target');
        a.classList.add('task-link');
        if (!window.DOC_MODE) proseRecordRef(a, 'task', internal);
      } else {
        var attachment = projectDir == null
          ? resolveArtifactRelativePath(artifactPath || '', href) : '';
        if (isHtmlArtifactPath(attachment)) {
          a.setAttribute('href', attachmentHash(taskPath, attachment));
          a.removeAttribute('target');
          if (a.getAttribute('title') === 'embed') placeEmbed(a, taskPath, attachment, container);
          return;
        }
        /* Preserve the original destination for modified clicks. Scoped
           exports rebase task paths, but graph file paths stay project-relative. */
        if (!window.DOC_MODE && !/[?#]/.test(href) && !a.querySelector('img')) {
          var graphRoot = window.STANDALONE && RESOLVED_ROOT.startsWith(PROJECT_ROOT + '/')
            ? RESOLVED_ROOT.slice(PROJECT_ROOT.length + 1) + '/' : rootRel;
          a.dataset.refPath = normalizeProjectPath(graphRoot + contentDirRel + decodePathHref(href));
          if (a.title === 'embed' && /\.pdf$/i.test(a.dataset.refPath)) {
            placeEmbed(a, taskPath, attachment, container).dataset.pdfSource = a.dataset.refPath;
          } else if (a.title === 'embed' && (isTexFile(a.dataset.refPath) || readerTableType(a.dataset.refPath))) {
            var slot = placeEmbed(a, taskPath, attachment, container);
            slot.dataset.tableSource = a.dataset.refPath;
            if (attachment) {
              a.href = attachmentHash(taskPath, attachment);
              a.removeAttribute('target');
              if (_reproData) setProseFileState(a);
              return;
            }
          }
          if (_reproData) setProseFileState(a);
        }
        if (attachment && (!window.DOC_MODE || artifactPath)) {
          linkReaderFile(a, taskPath, attachment, href);
          return;
        }
        if (window.DOC_MODE) {
          /* Doc pages cite repo files by repo-root-relative path (the authoring
             contract), so the href IS the repo path — resolve it against the repo
             root, not the doc node's dir. A link to a sibling export the build
             emits beside the site (DOC_LOCAL_LINKS) is a build artifact, not a
             repo file, so it stays a plain relative href. An attachment's link
             is relative to its own folder, as outside doc mode. */
          var docClean = href.replace(/[?#].*$/, '');
          if (DOC_LOCAL_LINKS.indexOf(docClean) !== -1) {
            a.setAttribute('target', '_blank');
            return;
          }
          if (REPO_FILE_BASE) {
            a.setAttribute('href', repoFileHref(artifactPath ? repoLinkPrefix + href : href));
            a.setAttribute('target', '_blank');
          }
          /* No REPO_FILE_BASE (e.g. a local doc-mode preview): leave the
             repo-relative href untouched rather than forging a vscode:// path
             against the docs root, which would not resolve. */
          return;
        }
        if (REPO_FILE_BASE) {
          a.setAttribute('href', repoFileHref(repoLinkPrefix + href));
        } else if (!window.STANDALONE) {
          var fileRel = normalizeProjectPath(rootRel + contentDirRel + decodePathHref(href.replace(/[?#].*$/, '')));
          linkReaderFile(a, taskPath, '/' + fileRel, href);
          return;
        } else {
          /* A standalone export cannot read unbundled files. Keep the editor
             fallback, translating line fragments to its path:line:column form. */
          var relHref = href;
          var loc = '';
          var lm = relHref.match(/#L(\d+)(?:C(\d+))?(?:-L?\d+(?:C\d+)?)?$/);
          if (lm) {
            loc = ':' + lm[1] + (lm[2] ? ':' + lm[2] : '');
            relHref = relHref.slice(0, lm.index);
          }
          a.setAttribute('href', 'vscode://file/' + fileRoot + '/' + contentDirRel + relHref + loc);
        }
        a.setAttribute('target', '_blank');
      }
    }
  });

  /* Rewrite relative image sources. In server mode they resolve via the /files/
     route; in standalone mode there is no server, so resolve them relative to
     the dashboard file (STANDALONE_PLAN_DIR points at the embedded task tree)
     so figures load from a file:// open. */
  container.querySelectorAll('img[src]').forEach(function(img) {
    var src = img.getAttribute('src');
    if (src && isRelativeResource(src)) {
      if (artifactPath) {
        var artifactImage = resolveArtifactRelativePath(artifactPath, src);
        var artifactImageUrl = artifactImage
          ? artifactResourceUrl(taskPath, artifactImage)
          : '';
        if (artifactImageUrl) {
          img.setAttribute('src', artifactImageUrl);
          if (!window.STANDALONE) img.dataset.embedFile = taskRelOpenPath(taskPath, artifactImage);
        }
      } else if (window.STANDALONE) {
        /* Prefer the base64 data URI embedded at build time (figure-portable in a
           moved/offline file). Key it exactly as the build helper does: taskPath +
           '/' + src for a task body, bare src for the root body. Fall back to the
           relative-path rewrite when no embedded bytes exist for this src. */
        var key = taskPath ? taskPath + '/' + src : src;
        if (STANDALONE_IMAGES.hasOwnProperty(key)) {
          img.setAttribute('src', STANDALONE_IMAGES[key]);
        } else {
          var rel = taskPath ? STANDALONE_PLAN_DIR + taskPath + '/' + src : STANDALONE_PLAN_DIR + src;
          img.setAttribute('src', rel);
        }
      } else {
        /* Server mode: the /files/ route resolves relative to project_root
           (= resolved-root parent), so the path must carry the root's
           repo-relative name plus the task dir — the same repoPathPrefix the
           GitHub/relative-link branch builds (ROOT_PREFIX + '/' + taskPath + '/'). */
        var imagePath = normalizeProjectPath(repoPathPrefix + decodePathHref(src.replace(/[?#].*$/, '')));
        if (imagePath && !imagePath.startsWith('/')) img.dataset.embedFile = imagePath;
        var hash = src.indexOf('#');
        img.setAttribute('src', wtUrl('/files/' + repoPathPrefix + (hash < 0 ? src : src.slice(0, hash))) + (hash < 0 ? '' : src.slice(hash)));
      }
      if (img.dataset.embedFile && window.htmx) {
        img.dataset.embedSrc = img.getAttribute('src');
        img.removeAttribute('src');
      }
    }
  });

  /* Wrap top-level block elements in commentable containers */
  if (sectionName) {
    var blockTags = ['P','UL','OL','PRE','BLOCKQUOTE','TABLE','H1','H2','H3','H4','H5','H6'];
    var children = Array.from(container.childNodes);
    var blockIndex = 0;
    for (var i = 0; i < children.length; i++) {
      var child = children[i];
      if (child.nodeType === 1 && blockTags.indexOf(child.tagName) >= 0) {
        var wrapper = document.createElement('div');
        wrapper.className = 'commentable-block';
        wrapper.setAttribute('data-section', sectionName);
        wrapper.setAttribute('data-block', blockIndex);
        container.insertBefore(wrapper, child);
        /* The comment "+" gutter button needs the server to persist a comment;
           in standalone mode there is no server, so omit it — no dead control. */
        if (!window.STANDALONE) {
          var btn = document.createElement('button');
          btn.className = 'comment-gutter-btn';
          btn.textContent = '+';
          btn.setAttribute('onclick', 'showCommentForm(this)');
          wrapper.appendChild(btn);
        }
        wrapper.appendChild(child);
        blockIndex++;
      }
    }
  }

  if(proseSteps&&!_reproData)loadReproData(false).then(refreshProseRefs).catch(function(){});
  return container.innerHTML;
}
/* Keep authored link text and formatting. A bare identifier follows the
   record title through live changes, without changing the link target. */
function proseRefLabel(a) {
  var label=document.createElement('span');label.className='ref-name';
  while(a.firstChild)label.appendChild(a.firstChild);
  return label;
}
function proseRecordRef(a, kind, key) {
  if (a.querySelector('img')) return;
  var label = proseRefLabel(a), text = label.textContent.trim();
  if (text === key || kind === 'task' && text === key.split('/').pop()) label.dataset.autoTitle = '';
  a.classList.add('ref', 'ref-' + kind);
  if (kind === 'step') {
    a.dataset.refStep = key;
    a.innerHTML = reproStepMark('unknown') + ' ';
  } else {
    a.dataset.refTask = key;
    a.innerHTML = reproTaskMark('') + ' ';
  }
  a.appendChild(label);
  updateProseRecord(a);
}
function updateProseRecord(a) {
  var mark = a.querySelector('.ref-mark'), label = a.querySelector('.ref-name[data-auto-title]');
  if (a.dataset.refStep) {
    var name = a.dataset.refStep, index = workspaceStepIndex(), step = index?.byName[name];
    var state = index?.state[name] || 'unknown';
    a.dataset.state = mark.dataset.state = state;
    mark.textContent = REPRO_GLYPHS[state] || '?';
    a.title = [step?.title, name, state, step?.description].filter(Boolean).join(' · ');
    if (label) label.textContent = workspaceStepLabel(name);
    a.classList.toggle('has-title', !!(label && step?.title));
  } else {
    var path = a.dataset.refTask, status = reproTaskStatus(path), title = workspaceTaskTitle(path);
    a.dataset.status = mark.dataset.status = status;
    a.title = [title, status].filter(Boolean).join(' · ');
    if (label) label.textContent = title;
  }
}
/* A relative Markdown link can name a resolved file behind a logical
   variable. Ambiguous aliases keep the ordinary link. */
function setProseFileState(a) {
  var files = reproFiles(), path = a.dataset.refPath;
  if (!files) return;
  var resolved = _reproFilesMemo.resolved;
  var f = files[path] || (resolved.has(path) ? resolved.get(path) : resolved.get(PROJECT_ROOT + '/' + path));
  if (a.dataset.refFile) {
    var label = a.querySelector(':scope > .ref-name');
    if (label) a.replaceChildren(...label.childNodes);
    a.classList.remove('ref', 'ref-file');
    delete a.dataset.refFile;
    delete a.dataset.state;
    if (a.dataset.refTitle) a.title = a.dataset.refTitle;
    else a.removeAttribute('title');
  }
  if (!f) return;
  var state = reproFileState(f.logical), content = proseRefLabel(a);
  a.dataset.refTitle = a.title;
  a.title = [a.title, f.logical, state.state === 'none' ? 'external input' : reproFileStateLabel(f, state)].filter(Boolean).join(' · ');
  a.dataset.refFile = f.logical;
  a.dataset.state = state.state;
  a.classList.add('ref', 'ref-file');
  a.insertAdjacentHTML('afterbegin', reproFileTypeTag(f.type, state.state, 'ref-mark', state.cloud) + ' ');
  a.appendChild(content);
  a.insertAdjacentHTML('beforeend', reproFileTags(state));
}
function refreshProseRefs() {
  document.querySelectorAll('a.ref-step[data-ref-step]').forEach(updateProseRecord);
  refreshTaskReferences();
  document.querySelectorAll('a[data-ref-path]').forEach(setProseFileState);
}

/* ── Theme toggle ── */
(function() {
  var saved = localStorage.getItem('dashboard-theme') || 'light';
  document.documentElement.setAttribute('data-theme', saved);
})();

function toggleTheme() {
  var html = document.documentElement;
  var next = html.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
  html.setAttribute('data-theme', next);
  localStorage.setItem('dashboard-theme', next);
  document.querySelectorAll('iframe.artifact-html-frame').forEach(postHtmlFrameTheme);
  document.querySelectorAll('a[href*="/api/artifact-frame?"]').forEach(function(a) {
    a.setAttribute('href', a.getAttribute('href').replace(/([?&]theme=)[^&]*/, '$1' + next));
  });
}

function dashboardTheme() {
  return document.documentElement.getAttribute('data-theme') || '';
}

/* The framed page's injected theme script accepts this message only from its
   parent; the opaque-origin frame leaves '*' as the only usable target. */
function postHtmlFrameTheme(frame) {
  if (frame.contentWindow) {
    frame.contentWindow.postMessage({ type: 'superra-theme', theme: dashboardTheme() }, '*');
  }
}

/* Shared navigation state: layout changes do not change what is selected or filtered.
   Facets AND together, values within a facet OR, and dependency anchors union,
   each walking its own direction. */
var WORKSPACE_STATUSES=['not-started','in-progress','implemented','revise','approved','archived','postponed'];
var WORKSPACE_STATUS_GROUPS=[['Open',['not-started','in-progress','revise']],['In review',['implemented']],['Done',['approved']],['Shelved',['postponed','archived']]];
var WORKSPACE_STEP_GROUPS=[['Needs attention',['stale','missing','failed']],['Up to date',['fresh']],['Other',['unverified','unknown']]];
var WORKSPACE_QUICK_FILTERS=[
  {label:'Active work',desc:'not-started, in-progress, revise',apply:function(f){f.status={neg:false,values:['in-progress','not-started','revise']};}},
  {label:'Awaiting review',desc:'implemented',apply:function(f){f.status={neg:false,values:['implemented']};}},
  {label:'Needs a rebuild',desc:'steps stale, missing, or failed',apply:function(f){f.steps=['failed','missing','stale'];}},
  {label:'Hide shelved',desc:'status is not postponed or archived',apply:function(f){f.status={neg:true,values:['archived','postponed']};}}
];
var LINEAGE_DIRECTIONS={both:'Dependencies of',up:'Upstream of',down:'Downstream of'};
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
/* A legacy `tasks` selection becomes the one-list subtree filter (`In` or `Not in`) that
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
/* Accepts the current hash shape and the legacy forms: `statuses`, a `tasks`
   selection, and a `hidden` list, which maps to `Not in`. */
function normalizeWorkspaceFilters(value) {
  value=value&&typeof value==='object'?value:{};
  var out=emptyWorkspaceFilters(),status=value.status&&typeof value.status==='object'?value.status:{values:value.statuses},scope=value.scope&&typeof value.scope==='object'?value.scope:null;
  out.status={neg:status.neg===true,values:workspaceStrings(status.values,WORKSPACE_STATUSES)};
  out.steps=workspaceStrings(value.steps,REPRO_STATES.map(function(s){return s.key;}));
  if(scope)out.scope={in:workspaceScopeRoots(workspaceStrings(scope.in)),out:workspaceScopeRoots(workspaceStrings(scope.out))};
  else if(Array.isArray(value.tasks))out.scope=workspaceScopeFromSelection(workspaceStrings(value.tasks));
  else if(Array.isArray(value.hidden))out.scope.out=workspaceScopeRoots(workspaceStrings(value.hidden));
  if(!out.status.values.length)out.status.neg=false;
  out.lineage=normalizeLineageFilter(value.lineage);
  return out;
}
function workspaceAnchorKey(a) { return a.file?'file:'+a.file:a.step?'step:'+a.step:'task:'+a.task; }
/* Dependency anchors, each {task}, {step}, or {file} with its direction. A file
   anchor covers the step that writes it (up) and the steps that read it (down). A legacy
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
/* Only active facets enter the hash: {status:{neg,values}, steps, scope:{in,out}, lineage:[{task|step, direction}]}. */
function workspaceFiltersForHash(f) {
  if(!workspaceFilterCount(f))return undefined;
  var out={};
  if(f.status.values.length)out.status={neg:f.status.neg,values:f.status.values};
  if(f.steps.length)out.steps=f.steps;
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
    var state = Object.create(null), byTask = Object.create(null), byName = Object.create(null), counts = new Map();
    (_reproData.graph.steps || []).forEach(function(step) {
      byName[step.name] = step;
      state[step.name] = reproChannels(statuses[step.name]).state;
      (byTask[step.task] || (byTask[step.task] = [])).push(step.name);
      for (var path = step.task; ; path = parentPath(path)) {
        counts.set(path, (counts.get(path) || 0) + 1);
        if (!path) break;
      }
    });
    _workspaceStepMemo = {data: _reproData, state: state, byTask: byTask, byName: byName, counts: counts};
  }
  return _workspaceStepMemo;
}
function workspaceStepLabel(name) { return workspaceStepIndex()?.byName[name]?.title || name; }
function lineageAnchorLabel(anchor) { return anchor.file?reproLeaf(anchor.file):anchor.step?workspaceStepLabel(anchor.step):workspaceTaskTitle(anchor.task); }
function lineageAnchorLead(anchor) { return LINEAGE_DIRECTIONS[anchor.direction]; }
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
    if(workspaceFilterCount()&&!fileFocusAnchor()&&!returned){var ancestors=Array.from(visibility.visible).filter(function(p){return !visibility.matches.has(p);});restoreExpandedNavPaths(ancestors);ancestors.forEach(function(p){if(!_reproNav.expanded.includes(p))_reproNav.expanded.push(p);});}
    workspaceWriteHistory();
    if(currentView==='reproduction'&&_reproData)drawReproView(document.getElementById('view-reproduction'),_reproData);
    if(returned&&currentView==='reproduction'){_reproViewport=Object.assign({},origin.viewport);reproTransform();}
    renderReproDetail(_reproSelected);
    workspacePopRender();
  }
}
function workspaceSummarize(list, max) { return list.length<=max?list.join(', '):list.slice(0,max).join(', ')+' +'+(list.length-max); }
function workspaceGlyphHTML(state) { return '<span class="wf-glyph">' + reproStepMark(state) + '</span>'; }
function workspaceStateHTML(state) { return workspaceGlyphHTML(state)+state; }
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
  if(f.steps.length){var states=REPRO_STATES.map(function(s){return s.key;}).filter(function(s){return f.steps.includes(s);});
    chips+=workspaceChipHTML('steps','<span class="wf-k">Steps</span><span class="wf-op">are</span><span class="wf-v">'+states.map(workspaceStateHTML).join(' ')+'</span>','Steps are '+states.join(', '));}
  [['in','In'],['out','Not in']].forEach(function(list){
    if(!f.scope[list[0]].length)return;
    var titles=workspaceSummarize(f.scope[list[0]].map(workspaceTaskTitle),2);
    chips+=workspaceChipHTML('scope-'+list[0],'<span class="wf-k">'+list[1]+'</span><span class="wf-v">'+escapeHtml(titles)+'</span>',list[1]+' '+titles);
  });
  f.lineage.forEach(function(a,i){
    var label=lineageAnchorLead(a)+' '+lineageAnchorLabel(a),index=a.step&&workspaceStepIndex(),glyph=a.file?reproFileTypeTag(reproFileType(a.file)):a.step?workspaceGlyphHTML(index&&index.state[a.step]||'unknown'):reproTaskMark(reproTaskStatus(a.task))+' ';
    var directions=[['up','Upstream'],['both','Both'],['down','Downstream']].map(function(option){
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
    body:WORKSPACE_STEP_GROUPS.map(function(g){return workspaceGroupHTML('steps',g[0],g[1],selected,g[0]==='Needs attention')+g[1].map(function(v){return workspaceValueRowHTML('steps',v,selected.includes(v),workspaceStateHTML(v),counts[v]||0);}).join('');}).join(''),
    foot:'A step matches on its reported state, as its Graph card shows it.'};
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
      return '<div class="wf-row'+(counts[p]?'':' is-zero')+'" style="--wf-depth:'+(q?0:r.depth)+'"><label class="wf-grow"><input type="checkbox" data-wf-scope="'+escapeAttr(p)+'" data-wf-key="scope:'+escapeAttr(p)+'"'+(covered||paths.includes(p)?' checked':'')+(covered?' disabled':'')+'><span class="wf-label">'+reproTaskMark(reproTaskStatus(p))+' '+escapeHtml(r.task.title||p||'Project root')+'<small>'+escapeHtml(p||'Project root')+'</small></span></label>'
        +workspaceActsHTML('task',p,false)+'<span class="wf-cnt">'+(counts[p]||0)+'</span></div>';}).join('')||'<p class="wf-empty">No tasks match.</p>',
    foot:'Check a task to '+(list==='out'?'exclude':'include')+' its whole subtree.'};
}
function workspaceDepsView(q) {
  var anchors=new Set(_workspaceFilters.lineage.map(workspaceAnchorKey)),index=workspaceStepIndex(),out='';
  workspaceTaskOrder().forEach(function(r){
    var t=r.task,hit=!q||workspaceTaskText(t).includes(q),steps=(index&&index.byTask[t.path]||[]).filter(function(n){return hit||scoreSearchRecord(stepSearchRecord(index.byName[n]),q)>0;}),depth=q?0:r.depth;
    if(!hit&&!steps.length)return;
    if(t.path)out+='<button type="button" class="wf-row wf-pick" style="--wf-depth:'+depth+'" data-wf-pick="task|'+escapeAttr(t.path)+'" data-wf-key="pick:task|'+escapeAttr(t.path)+'"><span class="wf-label">'+(anchors.has('task:'+t.path)?'✓ ':'')+reproTaskMark(reproTaskStatus(t.path))+' '+escapeHtml(workspaceTaskTitle(t.path))+'<small>'+escapeHtml(t.path)+'</small></span></button>';
    steps.forEach(function(n){out+='<button type="button" class="wf-row wf-pick is-step" style="--wf-depth:'+(depth+(t.path?1:0))+'" data-wf-pick="step|'+escapeAttr(n)+'" data-wf-key="pick:step|'+escapeAttr(n)+'">'+workspaceGlyphHTML(index.state[n])+'<span class="wf-label">'+(anchors.has('step:'+n)?'✓ ':'')+escapeHtml(workspaceStepLabel(n))+(index.byName[n].title?'<small>'+escapeHtml(n)+'</small>':'')+'</span></button>';});
  });
  return {label:'Dependencies of a task or step',head:'<strong>Dependencies of…</strong>'+workspaceSegHTML('data-wf-depdir',[['up','⇡ Up'],['down','⇣ Down'],['both','⇅ Both']],_wfDepDirection),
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
  var head='<strong>Dependencies of…</strong>'+workspaceSegHTML('data-wf-depdir',[['up','⇡ Up'],['down','⇣ Down'],['both','⇅ Both']],_wfDepDirection);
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
    REPRO_STATES.filter(function(s){return s.key.includes(q);}).forEach(function(s){add('Step state','<span class="wf-grow">Steps are '+workspaceStateHTML(s.key)+'</span><span class="wf-cnt">'+(stepCounts?stepCounts[s.key]||0:'…')+'</span>',function(){_workspaceFilters.steps=workspaceStrings(_workspaceFilters.steps.concat([s.key]));done();});});
    workspaceTasks().map(function(t){return {t:t,score:scoreSearchRecord({title:t.title||'',slug:t.path},q)};}).filter(function(x){return x.score>0;}).sort(function(a,b){return b.score-a.score;}).slice(0,6).forEach(function(x){var p=x.t.path;
      add('Tasks',reproTaskMark(reproTaskStatus(p))+'<span class="wf-grow wf-label">'+escapeHtml(x.t.title||p||'Project root')+'<small>'+escapeHtml(p||'Project root')+'</small></span>'+workspaceActsHTML('task',p,true),function(){workspaceScopeAdd(p,'in');done();},p?function(){workspacePopClose(true);addLineageAnchor({task:p});}:null);});
    if(index)(_reproData.graph.steps||[]).map(function(s){return {s:s,score:scoreSearchRecord(stepSearchRecord(s),q)};}).filter(function(x){return x.score>0;}).sort(function(a,b){return b.score-a.score;}).slice(0,6).forEach(function(x){var n=x.s.name;
      add('Steps',workspaceGlyphHTML(index.state[n])+'<span class="wf-grow wf-label is-step">'+escapeHtml(workspaceStepLabel(n))+'<small>'+escapeHtml((x.s.title?n+' · ':'')+workspaceTaskTitle(x.s.task))+'</small></span>'+workspaceActsHTML('step',n,false),function(){workspacePopClose(true);addLineageAnchor({step:n});});});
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
  if(path)items.push(null,['up','⇡','Show what it depends on','upstream'],['down','⇣','Show what depends on it','downstream'],['both','⇅','Show both directions']);
  items.push(null,['open','↗','View task']);
  el.className='row-menu'+(sheet?' is-sheet':'');el.id='row-menu';el.setAttribute('role','menu');el.setAttribute('aria-label','Filter options for '+title);
  el.innerHTML=(sheet?'<div class="row-menu-grab" aria-hidden="true"></div>':'')+'<div class="row-menu-title" aria-hidden="true">'+escapeHtml(title)+'</div>'+(sheet?'<div class="row-menu-path" aria-hidden="true">'+escapeHtml(path||'Project root')+'</div>':'')
    +items.map(function(it){return it?'<button type="button" role="menuitem" tabindex="-1" data-row-action="'+it[0]+'"><span class="row-menu-ic" aria-hidden="true">'+it[1]+'</span>'+it[2]+(it[3]&&!sheet?'<span class="row-menu-kb">'+it[3]+'</span>':'')+'</button>':'<hr role="separator">';}).join('')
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
  return {kind:'Step',step:s.name,path:s.task,title:workspaceStepLabel(s.name),slug:s.name,text:s.description||''};
}
function workspaceSearchRecords() {
  var records=(SEARCH_INDEX||[]).slice();
  if(!_reproData)return records;
  var owner={},files=reproFiles();
  (_reproData.graph.steps||[]).forEach(function(s){owner[s.name]=s.task;var rec=stepSearchRecord(s);rec.text+=' '+reproTaskTitle(s.task);records.push(rec);});
  /* Index external inputs as well as outputs; file selection opens its direct neighborhood. */
  Object.keys(files).forEach(function(k){
    var f=files[k],step=f.producers[0]||f.readers[0];
    records.push({kind:'File',step:step,file:k,path:owner[step],title:k,slug:k,text:(f.producers.length?f.producers.join(' '):'external input')+' '+f.readers.join(' ')+' '+reproTaskTitle(owner[step])});
  });
  return records;
}
function syncTreeRollups(nodes) {
  var index = workspaceStepIndex();
  if (!index) return;
  var statuses = reproStatusIndex(_reproData);
  (nodes || document.querySelectorAll('#nav-tree .task-node')).forEach(function(node) {
    var names = index.byTask[node.dataset.path];
    var row = node.querySelector(':scope > .task-row');
    var badge = row.querySelector(':scope > .nav-repro-rollup');
    if (!names) { if (badge) badge.remove(); return; }
    var rollup = reproRollup(names, statuses);
    if (!badge) {
      badge = document.createElement('span');
      row.insertBefore(badge, row.querySelector(':scope > .badge'));
    }
    badge.className = 'nav-repro-rollup' + (rollup.hatched ? ' rp-hatched' : '');
    badge.innerHTML = rollup.compact;
    badge.title = names.length + ' steps: ' + rollup.text;
  });
}
function updateNavigationToggle() {
  var button=document.getElementById('navigation-toggle');if(!button)return;
  var graph=currentView==='reproduction',visible=graph?!_reproReaderClosed:!_treeSidebarHidden;
  button.textContent=graph?'Details':(visible?'Hide sidebar':'Show sidebar');
  button.setAttribute('aria-label',graph?(visible?'Hide details':'Show details'):button.textContent);
  button.setAttribute('aria-controls',graph?'task-preview':'sidebar');button.setAttribute('aria-expanded',String(visible));
  document.getElementById('workspace').classList.toggle('tree-sidebar-hidden',_treeSidebarHidden);
  var hamburger=document.getElementById('nav-hamburger');if(hamburger)hamburger.hidden=graph;
}
function toggleNavigationPane() {
  if(currentView==='reproduction'){reproSetReader(_reproReaderClosed);return;}
  _treeSidebarHidden=!_treeSidebarHidden;
  try{localStorage.setItem('dashboard-tree-hidden',JSON.stringify(_treeSidebarHidden));}catch(e){}
  updateNavigationToggle();
}
function initProjectMenu() {
  var toggle=document.getElementById('project-toggle'), info=document.getElementById('project-info');
  function expanded(){return toggle.getAttribute('aria-expanded')==='true';}
  function close(){toggle.setAttribute('aria-expanded','false');}
  toggle.onclick=function(){
    info.querySelector('.project-title').textContent=document.getElementById('header-title').textContent;
    toggle.setAttribute('aria-expanded',String(!expanded()));
  };
  function dismiss(e){if(expanded()&&!info.contains(e.target)&&!toggle.contains(e.target))close();}
  document.addEventListener('pointerdown',dismiss);
  document.addEventListener('focusin',dismiss);
  document.addEventListener('keydown',function(e){
    if(e.key==='Escape'&&expanded()){close();toggle.focus({preventScroll:true});}
  });
  window.addEventListener('resize',function(){if(!toggle.offsetWidth)close();});
}
function initWorkspaceControls() {
  initProjectMenu();
  try{_treeSidebarHidden=JSON.parse(localStorage.getItem('dashboard-tree-hidden'))===true;}catch(e){}
  updateNavigationToggle();
  var bar=document.getElementById('workspace-filter-bar');if(bar)bar.addEventListener('click',onWorkspaceFilterBarClick);
  window.addEventListener('resize',workspacePopPosition);
  if(window.visualViewport){
    window.visualViewport.addEventListener('resize',positionDialogs);
    window.visualViewport.addEventListener('scroll',positionDialogs);
  }
  document.addEventListener('scroll',function(e){if(_wfPop&&!_wfPop.el.contains(e.target))workspacePopPosition();},{capture:true,passive:true});
  initRowMenu();
  loadReproData(false).then(function(){renderReproDetail(_reproSelected);reproReaderControls();workspacePopRender();}).catch(function(){});
}

/* ── View switching ── Tree and Graph ── */
var currentView = 'workspace';
/* The passage at the top of the reader and its offset, so a layout switch that
   reflows the reader keeps the same passage in view. */
function readerAnchor() {
  var pane=document.getElementById('task-preview'),box=pane.getBoundingClientRect();
  var bar=pane.querySelector('.reader-topline').getBoundingClientRect();
  var el=pane.scrollTop&&box.width?document.elementFromPoint(box.left+box.width/2,Math.max(bar.bottom,box.top)+8):null;
  return {top:pane.scrollTop,el:el&&el!==pane&&pane.contains(el)?el:null,offset:el?el.getBoundingClientRect().top-box.top:0};
}
function restoreReaderAnchor(anchor) {
  var pane=document.getElementById('task-preview');
  if(!anchor.el||!anchor.el.isConnected){pane.scrollTop=anchor.top;return;}
  pane.scrollTop+=anchor.el.getBoundingClientRect().top-pane.getBoundingClientRect().top-anchor.offset;
}

function showView(view) {
  view=view==='reproduction'?'reproduction':'workspace';
  var reader=document.getElementById('task-preview'), anchor=readerAnchor(), pageScroll=window.scrollY;
  var previewToken = _artifactPreviewToken;
  var previousView=currentView;currentView=view;
  if(!restoring && previousView==='workspace' && view==='reproduction')_reproPhoneReader=false;
  if(previousView!==view)reproCloseGraphDetail(false);
  if(view==='reproduction')closeDrawer();
  ['workspace','reproduction'].forEach(function(v){
    var button=document.getElementById('btn-'+v);
    button.classList.toggle('active',v===view);
    button.setAttribute('aria-pressed',String(v===view));
  });
  var workspace=document.getElementById('workspace');
  workspace.classList.remove('hidden');workspace.classList.toggle('dag-mode',view==='reproduction');
  workspace.classList.toggle('dag-reader-closed',_reproReaderClosed);
  document.getElementById('view-reproduction').classList.toggle('hidden',view!=='reproduction');
  document.getElementById('dag-reader-controls').classList.toggle('hidden',view!=='reproduction');
  updateNavigationToggle();
  if(view==='reproduction') {
    reproSizeWorkspace();_reproEntered=true;
    if(!restoring&&previousView==='workspace'&&activePath)reproRevealOwner(_reproSelected?activePath:parentPath(activePath));
    renderReproView(false);
  } else {
    _lastSidebarUpdate=updateSidebar(activePath);
    renderReproDetail(_reproSelected);
  }
  /* The layout is a view of the current entry, not a step Back retraces. */
  if(!restoring)history.replaceState(history.state,'',reproHash());
  requestAnimationFrame(function(){
    if(_readerReturn)restoreReaderPosition();
    /* An offline file can finish loading before this frame. Its destination
       takes priority over the previous document's scroll position. */
    else if (previewToken === _artifactPreviewToken) restoreReaderAnchor(anchor);
    if(view==='workspace')window.scrollTo(0,pageScroll);
  });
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
    var pathLabel = (rec.kind||'Task')+' · '+(rec.kind==='Step'&&rec.step!==rec.title?rec.step+' · ':'')+(rec.path||'root')+(workspaceTaskMatches(rec.path||'')?'':' · Hidden by filters');
    return '<li class="search-result" role="option" data-idx="' + idx + '"'
      + (idx === 0 ? ' aria-selected="true"' : '')
      + ' onmousedown="onSearchResultClick(event, ' + idx + ')">'
      + '<span class="search-result-title">' + escapeHtml(rec.title || pathLabel) + '</span>'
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
  closeSearchPalette();
  if(rec.file)inspectFile(rec.file,true);
  else if(rec.step)revealReproStep(rec.step);
  else reproFollowTask(rec.path||'');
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

/* ── Uncap helper: remove max-height after expand transition finishes ── */
function uncapAfterTransition(el) {
  var done = false;
  function finish() {
    if (done) return;
    done = true;
    el.removeEventListener('transitionend', handler);
    if (el.classList.contains('open')) el.classList.add('uncapped');
  }
  /* Wait for el's OWN max-height transition (0.3s) — not the shorter opacity/
     padding transitions (0.2s), and not a child's bubbled transitionend.
     Removing the listener on the first event of any property would fire before
     max-height finishes and leave content clipped at the animated cap. */
  function handler(e) {
    if (e.target === el && e.propertyName === 'max-height') finish();
  }
  el.addEventListener('transitionend', handler);
  /* Fallback: transitionend can be missed (interrupted/reduced-motion, or
     content shorter than the animated cap). Uncap unconditionally after the
     transition window so long bodies are never left capped. */
  setTimeout(finish, 400);
}

function recapForCollapse(el) {
  el.classList.remove('uncapped');
  el.style.maxHeight = el.scrollHeight + 'px';
  el.offsetHeight; /* force layout */
  el.classList.remove('open');
  el.style.maxHeight = '';
}

/* ── Section expand/collapse (inside task body) ── */
function toggleSection(toggleEl, event) {
  event.stopPropagation();
  var content = toggleEl.nextElementSibling;
  var icon = toggleEl.querySelector('.section-icon');
  var preview = toggleEl.querySelector('.section-preview');

  scheduleEmbedWatch();
  var wasOpen = content.classList.contains('open');

  if (wasOpen) {
    /* Collapse */
    icon.classList.remove('expanded');
    recapForCollapse(content);
    if (preview) preview.style.display = '';
  } else {
    var taskNode = toggleEl.closest('.task-node');
    revealCardSection(toggleEl.parentElement, taskNode ? taskNode.dataset.path : '');
    if (taskNode) loadComments(taskNode.dataset.path);
  }
}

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
function reproButton(label, action, value, accessibleLabel, cls) {
  return '<button type="button" class="hc-btn'+(cls?' '+cls:'')+'"'+(accessibleLabel?' aria-label="'+escapeAttr(accessibleLabel)+'"':'')+' data-rp-action="' + action + '" data-value="'
    + escapeAttr(value || '') + '">' + escapeHtml(label) + '</button>';
}
/* ── One reader anatomy ──
   Every reader, and the explain card, opens with the same header: a kind label,
   the title, the slug or path in mono, then the record's state. One action row
   follows, every command in one button style (.reader-btn); each reader section
   heads with .reader-section-title and an optional .reader-count. */
function readerButton(label, action, value, accessibleLabel) { return reproButton(label, action, value, accessibleLabel, 'reader-btn'); }
function readerHeadHTML(kind, title, slug, state, o) {
  o = o || {};
  var tag = o.card ? 'p' : 'h2';
  return '<header class="reader-head' + (o.cls ? ' ' + o.cls : '') + '">' + (kind ? '<p class="reader-kind">' + escapeHtml(kind) + '</p>' : '')
    + '<' + tag + ' class="reader-title' + (o.titleCls ? ' ' + o.titleCls : '') + '"' + (o.card ? '' : ' tabindex="-1"') + '>' + (o.file?escapeHtml(title).replaceAll('_','_<wbr>'):escapeHtml(title)) + '</' + tag + '>'
    + (slug || state ? '<p class="reader-meta">' + (slug ? '<code class="reader-slug' + (o.slugCls ? ' ' + o.slugCls : '') + '">' + escapeHtml(slug) + '</code>' : '') + (state || '') + '</p>' : '')
    + (o.after || '') + '</header>';
}
function readerStepState(ch) {
  return '<span class="repro-step-state reader-state ' + ch.cls + '"><span class="repro-glyph">' + ch.glyph + '</span> ' + escapeHtml(ch.label) + '</span>';
}
/* A file's state as the reference chips read it (reproFileState), or an external input's change. */
/* A file can exist before its producer has a saved run. Only a comparison
   that names the file can tell us it is absent. */
function reproFileStateLabel(f, s) {
  if (s.state !== 'missing' || !f.producers.length || s.tag === 'missing') return s.state;
  if (s.tag === 'file or record missing') return s.tag;
  var statuses = reproStatusIndex(_reproData);
  var source = statuses[f.producers.find(name => statuses[name]?.status === 'missing')];
  if (source?.origin) return 'upstream result missing';
  if (source?.kind === 'check') return 'no saved confirmation';
  return source && !source.changes?.length ? 'no saved run' : 'source incomplete';
}
function readerFileState(f) {
  var s = reproFileState(f.logical), words = [f.producers.length ? reproFileStateLabel(f, s) : 'external input'];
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
   once file edges are grouped by task is a view, not an error. */
function reproHierarchy(graph, nav, project) {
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
  logical.forEach(function(e) { edge(taskReps[e.from],taskReps[e.to],e); });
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
  var HEAD = 108; /* task header height, and a leaf card's minimum height */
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
      band.label = band.isolated ? 'No connections in this view'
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
  function portOffset(side, count) { return (side === 'right' ? 28 : 61.5) + 7 * count; }
  var panelTop=stacked?HEAD+6:76;
  if(railOwner) ['left','right'].forEach(function(side){
    var count=(ports[railOwner.id+'|'+side]||[]).length;
    panelTop=Math.max(panelTop,Math.ceil(portOffset(side,count))+6);
  });
  var left=railOwner&&!stacked&&inspection.ins?panelWidth+gap:0;
  var right=railOwner&&!stacked&&inspection.outs?panelWidth+gap:0;
  var railHeight=inspection?inspection.height:0;
  var inset=railOwner&&stacked?panelTop-HEAD+railHeight+gap:0;
  function contentTop(id){return vertical ? 0 : HEAD+(railOwner&&id===railOwner.id?inset:0);}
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
      else if (vertical) { n.width = n.type === 'task' ? HEAD : 96; n.height = 178; }
      else { n.width = model.local ? 226 : 260; n.height = HEAD; }
      n.height = Math.max(n.height, 80 + 7 * (ports[n.id + '|left'] || []).length,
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
    if (parent) { byId[parent].width = info.width + (vertical ? HEAD : 0); byId[parent].height = contentTop(parent) + info.height; }
  }
  size(null);
  function place(n, x, y) {
    pos[n.id] = {x: x + n.x, y: y + n.y, width: n.width, height: n.height,
      routeRight: x + n.routeRight, routeLeft: x + n.routeLeft};
    n.children.forEach(function(c) { place(c, x + n.x + (vertical ? HEAD : 0), y + n.y + contentTop(n.id)); });
  }
  model.nodes.filter(function(n) { return !n.parent; }).forEach(function(n) { place(n, 0, 0); });

  /* Route: port y on a card side, gutter x beside a card, track y above its band. */
  function portY(id, side, i) {
    return pos[id].y + portOffset(side, ports[id + '|' + side].indexOf(i) + 1);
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
  return name(e.from)+' → '+name(e.to)+(reproLogicalOnly(e)?' · depends_on':'')+(e.cycle?' · '+e.cycleKind:'');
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
    cls:'file-target', current:path === _reproFile, rowEvidence:true,
    tail:note || tags ? '<span class="rp-port-note">' + tags + escapeHtml(note) + '</span>' : ''
  });
  return '<button type="button" class="file-target ' + (compact ? 'record-card' : 'rp-port')
    + '" data-rp-action="file-open" data-value="' + escapeAttr(path) + '" aria-label="' + escapeAttr(label) + '"'
    + (peek || ' title="' + escapeAttr(path) + '"')
    + (path === _reproFile ? ' aria-current="true"' : '') + '>'
    + reproFileTypeTag(f.type, state.state, '', cloud || state.cloud) + '<span class="file-identity"><span class="rp-port-name">' + escapeHtml(reproLeaf(path) || path) + '</span>'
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
  var meta=side==='in'?(f.producers.length>1?f.producers.length+' steps':f.producers.length?workspaceStepLabel(f.producers[0]):'external'):(f.readers.length?'→ '+f.readers.length:'final');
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
    : '<button type="button" class="rp-port" data-rp-action="file-open" data-value="'+value+'"'+(f.logical===_reproFile?' aria-current="true"':'')+peek+' aria-label="'+escapeAttr(reproFileSummary(f))+'">'
      +reproFileTypeTag(f.type,state.state,'',state.cloud)+'<span class="rp-port-name">'+escapeHtml(name)+'</span><span class="rp-port-meta">'+escapeHtml(meta)+'</span></button>';
  return '<div data-port-side="'+side+'" class="rp-port-row'+(info?' record-card':'')+(info&&info.selected?' is-context-file':'')+(info&&info.online?' is-online-only':'')+(info&&info.change?' is-changed':'')+'">'+target
    +(f.members.length&&!nested?'<button type="button" class="rp-port-fold" data-rp-action="port-fold" data-value="'+value+'" aria-expanded="'+open+'" aria-label="'+escapeAttr((open?'Hide the ':'Show the ')+f.members.length+' declared files in '+f.logical)+'" title="'+f.members.length+' declared files">'+(open?'▾':'▸')+'</button>':'')+'</div>'
    +(open?'<div class="rp-port-members">'+reproFileList(f.members, p=>p, p=>reproPortHTML(reproFiles()[p],side,true,info&&{},members))+'</div>':'');
}
function reproFileSummary(f){
  return f.logical+' · '+(f.producers.length>1?'written by '+f.producers.length+' steps':f.producers.length?'written by '+workspaceStepLabel(f.producers[0]):'external input')+' · '+(f.readers.length?'read by '+f.readers.length+' step'+(f.readers.length===1?'':'s'):'no step reads it');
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
  if (box) rows=reproPortGroup(side,'rp-ports-head',(side==='in'?'Reads ':'Writes ')+list.length,rows);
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
  return '<p>Connections by file type</p>'+REPRO_FILE_TYPES.filter(function(t){return counts[t.key]||_reproHiddenTypes.indexOf(t.key)>=0;}).map(function(t){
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
  var prefix=local?'local-':'', selected=local?local.selected:_reproSelected;
  var html='<svg class="repro-edges" width="'+lay.width+'" height="'+lay.height+'"><defs><marker id="'+prefix+'rp-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerUnits="userSpaceOnUse" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="currentColor"/></marker><marker id="'+prefix+'rp-arrow-cycle" viewBox="0 0 10 10" refX="9" refY="5" markerUnits="userSpaceOnUse" markerWidth="6" markerHeight="6" orient="auto"><path d="M 0 0 L 10 5 L 0 10 z"/></marker><marker id="'+prefix+'rp-arrow-active" viewBox="0 0 10 10" refX="9" refY="5" markerUnits="userSpaceOnUse" markerWidth="6" markerHeight="6" orient="auto"><path d="M 0 0 L 10 5 L 0 10 z"/></marker></defs>';
  html+=lay.edges.map(function(e,i){return '<path class="rp-wire-halo" d="'+e.d+'"/><path class="rp-wire'+(reproLogicalOnly(e)?' is-logical':'')+(e.cycle?' is-cycle':'')+'" id="'+prefix+'rp-edge-'+escapeAttr(encodeURIComponent(JSON.stringify([e.from,e.to])))+'" tabindex="0" role="button" aria-label="'+escapeAttr(reproEdgeLabel(lay,e))+'" data-rp-action="edge" aria-pressed="false" data-value="'+i+'" data-from="'+escapeAttr(e.from)+'" data-to="'+escapeAttr(e.to)+'" d="'+e.d+'" marker-end="url(#'+prefix+'rp-arrow)"><title>'+escapeHtml(reproEdgeLabel(lay,e)+' · '+e.evidence.length+' connections')+'</title></path>';}).join('')+'</svg>';
  html+=lay.bands.filter(function(b){return b.label;}).map(function(b){return '<div class="rp-component-label" role="heading" aria-level="3" data-component-parent="'+escapeAttr(b.parent||'')+'" data-component-kind="'+(b.isolated?'isolated':'connected')+'" style="left:'+b.x+'px;top:'+b.y+'px;width:'+b.width+'px">'+escapeHtml(b.label)+'</div>';}).join('');
  html+=lay.model.nodes.map(function(n){var p=lay.pos[n.id],style='left:'+p.x+'px;top:'+p.y+'px;width:'+p.width+'px;height:'+p.height+'px';
    if(n.type==='step') {var entry=statuses[n.id],ch=reproChannels(entry),st=ch.state,code=reproStepCode(n.step),base=ch.label+(n.cycle?' · '+n.cycleKind:'')+(n.step.kind==='check'?' · check':''),target=reproStepTarget(n.step);
      return '<button class="repro-node '+ch.cls+(code.length?' has-code':'')+(n.step.kind==='check'?' is-check':'')+(n.cycle?' is-cycle':'')+(reproIsRunning(n.id,entry)?' is-running':'')+'" data-rp-action="select" aria-controls="'+(local?'local-step-files':'task-preview')+'" data-value="'+escapeAttr(n.id)+'" data-node-id="'+escapeAttr(n.id)+'" data-step="'+escapeAttr(n.id)+'"'+(!local&&reproExplainable(st)?' data-rp-explain="'+escapeAttr(target)+'"':'')+' id="'+prefix+reproNodeId(n.id)+'" style="'+style+'"><span class="repro-node-name'+(n.step.title?' has-title':'')+'" title="'+escapeAttr([n.step.title,n.id,n.step.description].filter(Boolean).join(' · '))+'">'+escapeHtml(workspaceStepLabel(n.id))+(ch.cloud?'<span class="repro-cloud-tag" title="Online-only here">'+REPRO_CLOUD_HTML+' online-only</span>':'')+'</span>'+(code.length?'<span class="repro-node-code" title="'+escapeAttr(code.map(function(d){return d.logical;}).join('\n'))+'">'+reproFileTypeTag('code', '', '', reproFileState(code[0].logical).cloud)+escapeHtml(reproLeaf(code[0].logical))+(code.length>1?' +'+(code.length-1):'')+'</span>':'')+'<span class="repro-node-state"><span class="repro-glyph">'+ch.glyph+'</span> <span class="repro-node-label" data-base="'+escapeAttr(base)+'">'+escapeHtml(base+reproNodeMeta(n.id,entry))+'</span></span></button>'
        +(local?'':reproChipHTML(target,'▶','rp-build-chip-step',n.id,'left:'+(p.x+p.width-26)+'px;top:'+(p.y+4)+'px'));}
    var total=0,explain=false;n.steps.forEach(function(s){var e=statuses[s.name];if(e&&e.duration!=null)total+=e.duration;if(reproExplainable(reproStateOf(e)))explain=true;});
    var containsSelected=!n.expanded&&n.steps.some(function(s){return s.name===selected;}),rollup=reproRollup(n.steps,statuses);
    var countLabel=n.steps.length>1?n.steps.length+' steps · ':'',tail=total?' · '+reproDuration(total):'',summary=countLabel+rollup.text+tail;
    var errorLabel=n.errors+' error'+(n.errors===1?'':'s');
    var title=n.title||reproTaskTitle(n.task),taskAction=' data-rp-action="task" data-value="'+escapeAttr(n.task)+'"';
    var header='<button type="button" class="rp-task-title" aria-controls="task-preview"'+taskAction+' title="'+escapeAttr(title)+'" aria-label="View task '+escapeAttr(title)+'"><span class="rp-task-name">'+escapeHtml(title)+'</span></button>';
    var foldLabel=n.expanded?'Collapse':'Expand';
    var disclosure=n.expandable?'<button type="button" class="rp-task-fold" data-rp-action="fold" data-value="'+escapeAttr(n.task)+'" aria-expanded="'+n.expanded+'" aria-label="'+foldLabel+' '+escapeAttr(title)+'" title="'+foldLabel+'"><svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M2.5 4.5 6 8l3.5-3.5"/></svg></button>':'';
    return '<section class="rp-task'+(rollup.hatched?' rp-hatched':'')+(n.cycle?' is-cycle':'')+(n.errors?' is-error':'')+(n.expanded&&n.expandable?' rp-expanded':'')+(!local&&!selected&&n.task===activePath?' is-selected':'')+'" data-node-id="'+escapeAttr(n.id)+'" data-task="'+escapeAttr(n.task)+'" style="'+style+'"><div class="rp-task-head"'+taskAction+'>'+header+'<span class="rp-task-actions">'+(!local&&n.steps.length?reproChipHTML(reproTaskTarget(n.task),'▶ Build','',n.title||reproTaskTitle(n.task)):'')+disclosure+'</span></div><div class="rp-task-meta"'+taskAction+'><span class="badge badge-'+escapeAttr(n.status)+'">'+escapeHtml(n.status)+'</span> <span class="rp-task-freshness" title="'+escapeAttr(summary)+'">'+(n.cycle?'<span class="rp-cycle-label" aria-label="'+escapeAttr(n.cycleKind)+'" title="'+escapeAttr(n.cycleKind)+'">↻ Cycle · </span>':'')+(n.errors?'<button class="rp-error-link" data-rp-action="finding" data-value="'+escapeAttr(n.task)+'" title="Show '+errorLabel+'">✕ '+errorLabel+'</button> · ':'')+'<span class="rp-task-summary"'+(containsSelected?' hidden':'')+(!local&&explain?' tabindex="0" data-rp-explain="'+escapeAttr(reproTaskTarget(n.task))+'"':'')+'>'+escapeHtml(countLabel)+rollup.html+escapeHtml(tail)+'</span><span class="rp-selected-inside"'+(containsSelected?'':' hidden')+'>Contains selected step</span></span>'+'</div></section>';
  }).join('');return html;
}
function reproHeadHTML() {
  return '<div class="repro-head"><strong>Project graph</strong>'
    +'<div class="repro-viewport-controls" role="group" aria-label="Graph viewport">'
    +reproButton('−','zoom-out','','Zoom out')+'<span id="repro-zoom"></span>'
    +reproButton('+','zoom-in','','Zoom in')+reproButton('Fit','fit')+'</div>'
    +reproButton('Overview','overview','','Project overview')+'</div>';
}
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
  var title=side==='in'?'Source':'Used in', groups=new Map(), shown=0;
  var matches=names.filter(function(name){
    if(!steps.has(name))return false;
    shown++;
    var path=steps.get(name).task;
    return !query || [name,steps.get(name).title,path,workspaceTaskTitle(path)].join(' ').toLowerCase().includes(query);
  });
  // Give exceptional uses their own rows before the ordinary task groups.
  // A single difference should never require expanding a long task.
  var grouped=shown>FILE_NEIGHBOR_CAP, priority=new Set();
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
  /* Each step once, with its state and, when not fresh, a Build menu; the writer also says why. */
  function row(name){
    var inOrigin=name===origin||(taskSide&&reproWithin(steps.get(name).task,context.originTask));
    var ch=reproChannels(statuses[name]);
    return '<div class="fn-row">'+stepCardButton(steps.get(name), ch, {grouped:true, selected:!!inOrigin})
      +(side==='out'&&evidence[name]?' <span class="fn-evidence">'+escapeHtml(evidence[name])+'</span>':'')
      +(ch.state==='fresh'?'':reproChipHTML(reproStepTarget(steps.get(name)),'▶ Build','reader-btn rp-build-chip-reader',name))
      +(side==='in'&&(ch.state!=='fresh'||statuses[name]?.acceptance)?'<div class="fn-causes">'+reproCausesHTML(statuses[name],false,statuses)+'</div>':'')+'</div>';
  }
  function taskCard(path, items, fold) {
    var rows = items.map(row).join('');
    if (fold) {
      var key = side + '|' + path, count = items.length + (items.length === 1 ? ' step' : ' steps');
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
  return '<div class="fn-'+side+'"><h4>'+title+'</h4>'+body+'</div>';
}

function renderFileConnections(container, file, direction, groups, statuses){
  var hasReaders=direction!=='up',hasWriters=direction!=='down';
  var steps=new Map(), visibility=workspaceVisibility(),lineage=workspaceLineage();
  _reproData.graph.steps.forEach(function(s){
    if(visibility.matches.has(s.task)&&workspaceStepMatches(s.name,null,lineage))steps.set(s.name,s);
  });
  var saved=history.state&&history.state.neighborhood;
  var state=saved&&saved.file===file.logical?saved:{file:file.logical,query:'',open:[],all:{}};
  function remember(){history.replaceState(Object.assign({},history.state,{neighborhood:state}),'',location.href);}
  var searchable=Math.max(hasReaders?file.readers.length:0,hasWriters?file.producers.length:0)>FILE_NEIGHBOR_CAP;
  container.innerHTML=(searchable?'<input type="search" class="wf-pop-search fn-search" aria-label="Find a connected step or task" placeholder="Find a step or task…" value="'+escapeAttr(state.query)+'">':'')+'<div class="file-relationships"></div>';
  var map=container.querySelector('.file-relationships');
  var exceptions=new Set(), evidence=reproFileRowEvidence(groups,file.readers.length,exceptions);
  function render(){
    var query=state.query.trim().toLowerCase();
    map.innerHTML=(hasWriters?fileNeighborhoodSide(file.producers,steps,query,'in',state,evidence,statuses):'')
      +(hasReaders?fileNeighborhoodSide(file.readers,steps,query,'out',state,evidence,statuses,exceptions):'');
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

function drawReproView(container,data) {
  if(!container||!data)return;
  (data.graph.dependencies && data.graph.dependencies.tasks || []).forEach(function(t){pathTitles[t.path]=t.title;});
  var focused=document.activeElement,focusId=focused&&focused.id;
  var openMenu=container.querySelector('.rp-menu[open]');
  var menuKey=openMenu&&openMenu.dataset.rpMenu;
  var filteredGraph=workspaceGraph(data.graph);
  if(_reproSelected&&!(data.graph.steps||[]).some(function(s){return s.name===_reproSelected;})){_reproNotice='The selected step was removed. Select another step.';_reproSelected='';_reproNav.selected='';}
  var visibleGraph=reproTypeFilter(filteredGraph),project=reproProject(visibleGraph),statuses=reproStatusIndex(data),paths=reproTasks(data.graph);
  var model=reproHierarchy(visibleGraph,_reproNav,project);
  var owner=reproPortOwner();
  model.inspection=owner&&(owner.ins.length||owner.outs.length)?{
    id:owner.id,ins:owner.ins.length,outs:owner.outs.length,compact:window.innerWidth<760,
    height:Math.max(reproPortHeight(owner.ins),reproPortHeight(owner.outs))
  }:null;
  var signature=JSON.stringify([model.inspection,model.nodes.map(function(n){return [n.id,n.parent,n.expanded];}),model.edges]);
  var oldCanvas=container.querySelector('.repro-canvas'),same=_reproLayoutCache&&_reproLayoutCache.signature===signature&&oldCanvas;
  if(oldCanvas){
    if(_reproViewNext!=='restore'){_reproViewport.x-=oldCanvas.scrollLeft;_reproViewport.y-=oldCanvas.scrollTop;}
    oldCanvas.scrollLeft=0;oldCanvas.scrollTop=0;
  }
  var oldLayout=_reproLayoutCache&&_reproLayoutCache.layout, lay=same?_reproLayoutCache.layout:reproHierarchyLayout(model);
  lay.model=model;
  var anchor=_reproPreserve||_reproSelected||'task:'+activePath;_reproPreserve='';
  if(!same&&oldLayout&&oldLayout.pos[anchor]&&lay.pos[anchor]&&!_reproViewNext){_reproViewport.x+=(oldLayout.pos[anchor].x-lay.pos[anchor].x)*_reproViewport.zoom;_reproViewport.y+=(oldLayout.pos[anchor].y-lay.pos[anchor].y)*_reproViewport.zoom;}
  _reproLayoutCache={signature:signature,layout:lay};
  var findings=data.graph.findings||[];
  var errors=findings.filter(function(f){return f.severity==='error';}).length;
  _reproDrawn={steps:project.steps,statuses:statuses,status:data.status,graph:visibleGraph};var scope=reproScopeHTML(_reproDrawn);
  var diagnosticLabel=(errors?errors+' error'+(errors===1?'':'s'):'')+(errors&&findings.length>errors?' · ':'')+(findings.length>errors?(findings.length-errors)+' warning'+(findings.length-errors===1?'':'s'):'');
  container.innerHTML=reproHeadHTML()
    +'<div class="repro-summary"><span id="repro-step-count">'+scope.count+'</span><details class="rp-menu rp-legend-menu" data-rp-menu="legend"><summary>Status key</summary><div class="rp-menu-body">'+scope.legend+'</div></details>'
    +((filteredGraph.step_edges||[]).length?'<details class="rp-menu rp-files-menu" data-rp-menu="files"><summary title="Filter connections by file type">Files'+(_reproHiddenTypes.length?' · '+_reproHiddenTypes.length+' hidden':'')+'</summary><div class="rp-menu-body">'+reproTypeMenuHTML(filteredGraph)+'</div></details>':'')
    +(findings.length?'<details class="rp-menu rp-diagnostics" data-rp-menu="diagnostics"><summary>'+escapeHtml(diagnosticLabel)+(errors?' · graph blocked':'')+'</summary><div class="rp-menu-body">'+reproFindingsHTML(findings)+'</div></details>':'')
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
  if(declarations.length)count.push(declarations.length===1?'Declared prerequisite':declarations.length+' declarations');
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
    if(r.kind==='logical'){logical+='<li>'+escapeHtml('Logical prerequisite · '+r.declaration)+'</li>';return;}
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
  host.querySelector('summary').innerHTML='Connections'+(edges.length?' <span class="reader-count">'+count+'</span>':'');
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
    var label=side==='in'?'Upstream':'Downstream',other=side==='in'?'Inputs':'Outputs';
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
  revealCardSection(section,path);
  var card=document.getElementById('step-'+selected);
  var source=card?card.parentElement.nextElementSibling:section.querySelector('.repro-source');
  if(source)source.open=true;
  if(card)card.classList.add('is-selected');
  (source||section).scrollIntoView({block:'start'});
}
function reproRevealOwner(path){
  var expanded=new Set(_reproNav.expanded||[]);var p=path;expanded.add(p);while(p){p=parentPath(p);expanded.add(p);}_reproNav.expanded=Array.from(expanded);
}
function reproFollowTask(path){
  if(currentView!=='reproduction')return setActive(path);
  reproRevealOwner(parentPath(path)||'');
  var loading=reproSelectTask(path);
  drawReproView(document.getElementById('view-reproduction'),_reproData);
  reproBringSelectionIntoView();
  return loading;
}
function reproSelectTask(path){
  var leaving=leaveFileNeighborhood();
  if(leaving){
    reproRevealOwner(parentPath(path)||'');
    if(currentView==='reproduction'&&_reproReaderClosed)reproSetReader(true);
  }
  _reproNav.selected='';_reproSelected='';_reproFile='';_reproInspectorClosed=false;
  var loading=setActive(path);renderReproDetail('');reproReaderControls();
  if(leaving&&currentView==='reproduction')drawReproView(document.getElementById('view-reproduction'),_reproData);
  _reproNotice='';
  document.querySelectorAll('#view-reproduction .rp-task').forEach(function(n){
    n.classList.toggle('is-selected',n.dataset.task===path);
    var indicator=n.querySelector('.rp-selected-inside'),summary=n.querySelector('.rp-task-summary');
    if(indicator)indicator.hidden=true;if(summary)summary.hidden=false;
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
  if(!e.target.closest('#rp-explain-card'))reproCloseExplain(false);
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

function reproLegendHTML(steps, byName, status, label) {
  var counts = {}, checks = 0;
  steps.forEach(function(s) {
    var st = reproStateOf(byName[s.name]);
    counts[st] = (counts[st] || 0) + 1;
    if (s.kind === 'check') checks++;
  });
  var items = REPRO_STATES.filter(function(s) { return s.key !== 'unknown' || counts.unknown; }).map(function(s) {
    var n = counts[s.key] || 0;
    return '<span class="repro-legend-item rp-' + s.key + (n ? '' : ' is-off') + '">'
      + '<span class="repro-glyph">' + s.glyph + '</span>' + s.key
      + '<span class="repro-count">' + n + '</span></span>';
  });
  items.push('<span class="repro-legend-item is-kind' + (checks ? '' : ' is-off') + '">'
    + '<span class="repro-glyph">✓</span>check step<span class="repro-count">' + checks + '</span></span>');
  var fills = [['rp-stale', 'tinted', "the step's own state"], ['rp-stale rp-inherited', 'empty', 'inherited from upstream'],
    ['rp-unverified rp-hatched', 'hatched', 'online-only here']].map(function(f) {
    return '<span class="repro-legend-item"><span class="repro-fill-swatch ' + f[0] + '"></span><strong>' + f[1] + '</strong> ' + f[2] + '</span>';
  });
  var banner = status.unavailable
    ? '<div class="repro-findings">Runner state is unavailable, so every step reads <code>unknown</code>: '
      + escapeHtml(status.unavailable) + '</div>'
    : '';
  var wires = '<div class="repro-legend">'
    + '<span class="repro-legend-item"><svg class="repro-legend-wire" width="28" height="8"><line x1="0" y1="4" x2="28" y2="4"/></svg>file dependency</span>'
    + '<span class="repro-legend-item"><svg class="repro-legend-wire is-logical" width="28" height="8"><line x1="0" y1="4" x2="28" y2="4"/></svg>depends_on only</span></div>';
  return '<p class="repro-legend-head">' + label + '</p><div class="repro-legend">' + items.join('') + '</div>'
    + '<p class="repro-legend-head">Fill · the step\'s own evidence</p><div class="repro-legend">' + fills.join('') + '</div>' + wires + banner;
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
  if (seconds < 1) return Math.round(seconds * 1000) + 'ms';
  if (seconds < 60) return seconds.toFixed(1) + 's';
  return Math.floor(seconds / 60) + 'm' + Math.round(seconds % 60) + 's';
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
    else if(action==='build-stop')reproStopBuild(value);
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
    else if(action==='lineage-step')addLineageAnchor({step:value});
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
    else if(action==='file-filter')addLineageAnchor({file:value});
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
      reproRevealOwner(activePath);_reproViewNext='open';addLineageAnchor({step:value},'down');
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
      message='Filters hide this file’s connections.';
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
  var count=n+(n===1?' step':' steps');
  var name = count;
  if (file) {
    var peek = filePeekAttrs(file);
    var attrs = peek ? peek + ' tabindex="0" data-ref-file="' + escapeAttr(file.logical) + '" aria-description="' + escapeAttr(file.logical) + '"'
      : ' title="' + escapeAttr(file.logical) + '"';
    name = '<b class="repro-scope-name"' + attrs + '>' + escapeHtml(reproLeaf(file.logical) || file.logical) + '</b>';
  } else if (set && anchor) {
    name = anchor.step ? reproStepLink(anchor.step) : reproTaskLink(anchor.task);
  }
  var subset=set&&n<total?' · '+n+' of '+total+' steps':'';
  return {legend:reproLegendHTML(members,drawn.statuses,drawn.status,count+(set?' highlighted':' in view')),
    count:name+subset};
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
    var indicator=node.querySelector('.rp-selected-inside'),summary=node.querySelector('.rp-task-summary');
    if(indicator)indicator.hidden=!contains;if(summary)summary.hidden=contains;
  });
  reproApplySelection();
  renderReproDetail(name);
  var reader=document.getElementById('task-preview');if(reader)reader.scrollTop=0;
  var heading=document.querySelector('.repro-detail-title');if(heading)heading.focus({preventScroll:true});

}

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
/* Where a declared file's link leads: the repository, the local editor, or the dashboard's file page. */
function reproFileLinkAttrs(resolved, task, explicitOpen) {
  var native = explicitOpen && window.LOCAL_OPEN;
  return REPO_FILE_BASE?' href="'+escapeAttr(repoFileHref(resolved))+'" target="_blank"'
    :(native||window.STANDALONE)?' href="'+escapeAttr(vscodeFileUri(resolved.startsWith('/')?resolved:PROJECT_ROOT+'/'+resolved))+'" target="_blank"'+(native?' data-open-path="'+escapeAttr(resolved)+'"':'')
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
  var role=_fileOverview&&_fileOverview.originSide==='out'?'Output of':'Input to';
  var reader=_fileOverview&&_fileOverview.routeReader;
  var route=(origin?role+' '+(_fileOverview.originStep?reproStepLink(origin):reproTaskLink(_fileOverview.originTask)):'')
    +(reader&&reader!==origin?(origin?' · ':'')+'Used in '+reproStepLink(reader):'');
  host.innerHTML='<article class="repro-detail repro-file-detail">'
    +readerHeadHTML('File',reproLeaf(f.logical)||f.logical,f.logical,readerFileState(f),{file:f,cls:'repro-detail-head',titleCls:'repro-detail-title',slugCls:'repro-detail-name',after:route?'<p class="rp-file-context">'+route+'</p>':''})
    +'<div class="reader-actions repro-detail-actions">'+(anchor?'':readerButton('Filter to dependencies','file-filter',f.logical))+'<a class="hc-btn reader-btn"'+reproFileLinkAttrs(f.resolved,step?step.task:activePath,true)+'>Open file</a></div>'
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
    var section=host.querySelector(output?'.fn-in':'.fn-out');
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
  accepted: 'used a different version and kept the result after review without rerunning',
  reviewed: 'result accepted without a new run',
  reviewMatch: 'matches the saved run but differs from the reviewed version',
  reviewDiff: 'differs from the reviewed version',
  reviewSame: 'differs from the saved run but matches the reviewed version',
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
/* The file page's Freshness section, from the status payload: what each reader's
   evidence says about the file, then the writer and every reader with its state
   and a Build menu (renderFileConnections fills .repro-file-connections). The
   recorded and current evidence comes from explain on a live server
   (reproFileEvidence). */
function reproFileFreshnessHTML(f,groups,detailsOpen) {
  var row = groups.unknown.row;
  var note = row && !row.online_only && !reproAbsentExternal(f.logical) ? 'This computer can’t verify this file.' : '';
  if (groups.changed.length>1 && groups.changed.length===f.readers.length) note='This file differs from the version used by each step.';
  return '<section class="repro-detail-section repro-freshness"><h3 class="reader-section-title">Freshness</h3>'+(note?'<p class="repro-hint">'+note+'</p>':'')
    +'<div class="repro-file-connections"></div>'+(window.STANDALONE?'':reproDisclosure('file-evidence','Technical details','<div class="rp-fresh-evidence">Loading…</div>',detailsOpen,true))+'</section>';
}
/* Escaped *text* with each declared step name in it as a step link: explain's
   source labels name lock entries by step. */
function reproLinkStepNames(text){
  var names=workspaceStepIndex().state;
  return String(text||'').split(/([A-Za-z0-9_.-]+)/).map(function(part,i){return i%2&&Object.prototype.hasOwnProperty.call(names,part)?reproStepLink(part):escapeHtml(part);}).join('');
}
/* A hash as the CLI prints it: the digest's first eight characters. */
function reproShortHash(value){return value==null?'—':String(value).replace(/^(saved-input|dir):/,'').split(':')[0].slice(0,8);}
/* Fill the Freshness section's evidence from explain: the current bytes and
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
      return '<li>'+reproStepLink(row.step)+' recorded <code>'+escapeHtml(reproShortHash(row.recorded))+'</code> as its '+escapeHtml({dependency:'input'}[row.kind]||row.kind)+'<div class="rp-explain-evidence">'+reproLinkStepNames(row.evidence)+'</div></li>';
    }).join('');
    box.innerHTML='<p>'+now+'</p>'+(rows?'<ul class="rp-fresh-recorded">'+rows+'</ul>':result.current!=null?'<p class="repro-hint">No differing hashes recorded.</p>':'');
  }).catch(function(e){if(box.isConnected)box.innerHTML='<p class="repro-hint">'+escapeHtml(e.message)+'</p>';});
}
function savedInputsHTML(files, task) {
  return '<ul class="repro-files">' + files.map(function(file) {
    var logical=file.logical, resolved=file.resolved||logical;
    var slash=logical.lastIndexOf('/'), leaf=logical.slice(slash+1), dir=logical.slice(0,slash+1);
    var attrs=reproFileLinkAttrs(resolved,task);
    var link='<a'+attrs+(!window.STANDALONE?' data-peek="'+escapeAttr(resolved)+'"':'')+'>'+escapeHtml(leaf||logical)+'</a>';
    return '<li><div class="repro-file-name">'+link+'</div>'+(dir?'<div class="repro-file-dir">'+escapeHtml(dir)+'</div>':'')
      +'<div class="repro-file-note">'+escapeHtml(file.provenance+' · '+file.producer)+'</div></li>';
  }).join('')+'</ul>';
}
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
function filePeekSchedule(anchor) {
  var card = document.getElementById('file-peek');
  if (anchor && card && card._anchor === anchor) return;
  filePeekClose();
  if (!anchor) return;
  var cached = _peekTables.has(peekKey(anchor.dataset.peek));
  _filePeekTimer = setTimeout(function() {
    var live = anchor.isConnected ? anchor : Array.from(document.querySelectorAll('[data-peek]:hover')).find(function(a) { return a.dataset.peek === anchor.dataset.peek; });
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
  var a = anchor.getBoundingClientRect(), w = window.innerWidth, h = window.innerHeight;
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
  }
  placeFloat(card, at, windowBox());
}
function filePeekShow(anchor, touch) {
  filePeekClose();
  var path = anchor.dataset.peek;
  var card = document.createElement('div');
  card.id = 'file-peek';
  card.className = 'rp-menu-body file-peek' + (touch ? ' is-touch-peek' : '');
  card.setAttribute('role', 'tooltip');
  card._anchor = anchor;
  card._abort = new AbortController();
  card.innerHTML = '<p class="rp-float-head"></p><div class="file-peek-body"><p class="repro-hint preview-loading" role="status">Loading preview…</p></div>';
  card.firstChild.textContent = path;
  var logical = anchor.dataset.refFile || (anchor.dataset.rpAction === 'file-open' && anchor.dataset.value);
  var file = logical && _reproData && reproFiles()[logical];
  if (file && !reproFileState(logical).cloud) card.firstChild.insertAdjacentHTML('beforebegin', readerFileState(file));
  (anchor.closest('dialog[open]') || document.body).appendChild(card);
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
  if (file.kind === 'image') {
    var img = document.createElement('img');
    view.image(img);
    img.src = view.url;
    view.body.appendChild(img);
    return;
  }
  if (file.kind === 'pdf') {
    // An export holds a file's bytes or nothing; it never fetches them.
    if (window.STANDALONE && !view.url.startsWith('data:')) return view.note(standaloneOmittedReason(file));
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
/* Keep a tap as the direct path into the reader. On file buttons only,
   a still finger gets the desktop preview and can lift to read it. */
(function() {
  var pending, held;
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
    var anchor = e.target.closest('button[data-peek]:enabled');
    if (!anchor) return;
    filePeekClose();
    pending = {id:e.pointerId, anchor:anchor, x:e.clientX, y:e.clientY, timer:setTimeout(function() {
      pending = null;
      if (!anchor.isConnected || !anchor.getClientRects().length) return;
      held = anchor;
      filePeekShow(anchor, true);
    }, 500)};
  }, {capture:true, passive:true});
  document.addEventListener('pointermove', function(e) {
    if (pending && pending.id === e.pointerId && Math.hypot(e.clientX - pending.x, e.clientY - pending.y) > 10) cancel();
  }, {capture:true, passive:true});
  document.addEventListener('pointerup', cancel, true);
  document.addEventListener('pointercancel', dismiss, true);
  document.addEventListener('scroll', cancel, {capture:true, passive:true});
  window.addEventListener('blur', dismiss);
  window.addEventListener('resize', dismiss);
  document.addEventListener('keydown', cancel, true);
  document.addEventListener('contextmenu', function(e) {
    var anchor = e.target.closest('button[data-peek]');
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

document.addEventListener('pointerover', function(e) {
  var anchor = e.pointerType !== 'touch' && e.target.closest && e.target.closest('[data-peek]');
  if (anchor && !(e.relatedTarget && anchor.contains(e.relatedTarget))) filePeekSchedule(anchor);
});
document.addEventListener('pointerout', function(e) {
  var anchor = e.pointerType !== 'touch' && e.target.closest && e.target.closest('[data-peek]');
  if (anchor && !(e.relatedTarget && anchor.contains(e.relatedTarget))) filePeekSchedule(null);
});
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

function openFilePageLink(e) {
  var link = e.target.closest && e.target.closest('a[data-file-page],a[data-attachment-page],a[data-ref-file]');
  if (!link || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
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
  if (e.target.matches('[data-peek]:focus-visible')) filePeekSchedule(e.target);
});
document.addEventListener('focusout', function(e) { if (e.target.matches('[data-peek]')) filePeekSchedule(null); });
['scroll', 'keydown'].forEach(function(type) {
  /* A scroll closes an open card, which would drift off its anchor; a card
     still waiting to open is left to check its anchor when the wait ends. */
  document.addEventListener(type, function(e) { if (type === 'scroll' ? document.getElementById('file-peek') : e.key === 'Escape') filePeekClose(); }, true);
});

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
      note:item.sidecar?'Freshness checked via '+item.sidecar.logical:''};
  };
}
function renderReproDetail(name) {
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
  var entry=reproStatusIndex(_reproData)[name], state=reproStateOf(entry);
  var external={};(_reproData.graph.external_inputs||[]).filter(function(e){return (e.consumers||[]).indexOf(name)!==-1;}).forEach(function(e){external[e.logical]=e;});
  var inputs=(step.deps||[]).map(reproRowInfo(entry,'dependency'));
  inputs.forEach(function(info){
    var d=info.path;
    var origins=(step.dependency_origins&&step.dependency_origins[d.logical]||[]).map(function(o){return typeof o==='string'?o:({declared:'Declared input',script:'Script',include:'Included source',environment:'Environment'}[o.kind]||o.kind)+(o.via?' via '+o.via:'');});
    if(external[d.logical])origins.push(info.online?'External input':external[d.logical].exists?'External input · available':'External input · missing');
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
  var evidence='',ch=reproChannels(entry),own='';
  var files=inputs.concat(outs),origins=files.filter(i=>i.note);
  if(files.some(i=>i.online))evidence+='<p>Before downloading, read <code>references/online-only-files.md</code> in the superRA:reproducibility skill.</p>';
  if(origins.length)evidence+='<h4>File sources</h4><ul>'+origins.map(i=>'<li>'+reproFileLink(i.path.logical)+' · '+escapeHtml(i.note)+'</li>').join('')+'</ul>';
  if(entry&&entry.reason&&entry.reason!=='up to date')evidence+='<h4>Run status</h4><pre class="repro-log">'+escapeHtml(entry.reason)+'</pre>';
  if(ch.own!==state&&ch.own==='fresh'&&!entry.acceptance)own='<p class="repro-own-line">This step still matches its saved run.</p>';
  if(entry&&entry.boundary_inputs&&entry.boundary_inputs.length)evidence+='<h4>Saved inputs</h4>'+savedInputsHTML(entry.boundary_inputs,step.task);
  if(entry&&entry.acceptance)evidence+='<h4>Reviewed reuse</h4><p>'+escapeHtml(entry.acceptance.reason||'Reviewed unchanged output')+'</p>';
  if(entry&&entry.last_run)evidence+='<p>Last run: '+escapeHtml(new Date(entry.last_run*1000).toLocaleString())+(entry.duration!=null?' · '+reproDuration(entry.duration):'')+'</p>';
  else if(entry&&entry.duration!=null)evidence+='<p>Duration: '+reproDuration(entry.duration)+'</p>';
  if(entry&&entry.log_tail)evidence+='<h4>Run log</h4><pre class="repro-log">'+escapeHtml(entry.log_tail)+'</pre>';
  var command=step.cmd||step.cmd_logical||'', declared=step.cmd_logical||command;
  var code=escapeHtml(command);if(window.hljs&&hljs.getLanguage('bash'))code=hljs.highlight(command,{language:'bash',ignoreIllegals:true}).value;
  host.dataset.step=name;host.dataset.state=state;
  reproReaderBack(focused?readerButton('← Back to file','back-to-file'):readerButton('← Back to task','task',step.task));
  host.innerHTML='<article class="repro-detail">'
    +readerHeadHTML(step.kind==='check'?'Check step':'Build step',reproStepTitle(name),name,readerStepState(ch),{cls:'repro-detail-head',titleCls:'repro-detail-title',slugCls:'repro-detail-name',
      after:stepDescription(step)+(focused?'<p class="rp-file-context">'+(focusFile.producers.includes(name)?'Writes':'Reads')+' '+reproFileLink(focused,'back-to-file','',focused)+'</p>':'')+'<div class="repro-status-line">'+reproCausesHTML(entry)+'</div>'+own})
    +'<div class="reader-actions repro-detail-actions">'+readerButton('View declaration','declaration')+(focused?readerButton('Explore downstream','file-downstream',name):readerButton('Filter to dependencies','lineage-step',name))
    +readerButton('Copy command','copy-command')+reproChipHTML(reproStepTarget(step),'▶ Build','reader-btn rp-build-chip-reader',name)+'<span class="repro-copy-status" role="status"></span></div>'
    +'<section class="repro-detail-section"><h3 class="reader-section-title">Command</h3><p class="repro-hint">Run from the project directory.</p><pre class="repro-command"><code class="hljs language-bash">'+code+'</code></pre>'
    +(declared!==command?reproDisclosure('declared','Declared command','<pre class="repro-command"><code>'+escapeHtml(declared)+'</code></pre>',opened.has('declared'),true):'')+'</section>'
    +'<section class="repro-detail-section" data-outputs><h3 class="reader-section-title" tabindex="-1">Outputs <span class="reader-count">'+outs.length+'</span></h3>'+reproOnlineSummary(outs)+(outs.length?rows(outs,'out'):'<p class="repro-hint">No files declared.</p>')+'</section>'
    +reproDisclosure('inputs','Inputs <span class="reader-count">'+inputs.length+'</span>'+(inputs.some(function(i){return i.online;})?' <span class="repro-cloud-tag">'+REPRO_CLOUD_HTML+' online-only</span>':''),reproOnlineSummary(inputs)+(inputs.length?rows(inputs,'in'):'<p class="repro-hint">No files declared.</p>'),opened.has('inputs')||(!same&&inputs.some(i=>reproKeepFile(i.path.logical,i))))
    +(Object.keys(step.params||{}).length?reproDisclosure('params','Parameters','<dl class="repro-params">'+Object.keys(step.params).map(function(key){return reproDetailRow(escapeHtml(key),'<code>'+escapeHtml(JSON.stringify(step.params[key]))+'</code>');}).join('')+'</dl>',opened.has('params')):'')
    +(evidence?reproDisclosure('evidence','Run & evidence',evidence,same&&opened.has('evidence')):'')+'</article>';
}
async function reproCopyCommand(button) {
  var step=_reproData&&workspaceStepIndex().byName[_reproSelected];if(!step)return;
  var message=document.querySelector('#repro-detail .repro-copy-status');
  try{await navigator.clipboard.writeText(step.cmd||step.cmd_logical||'');button.textContent='Copied';if(message)message.textContent='Command copied.';}
  catch(e){if(message)message.textContent='Could not copy. Select the command text to copy it.';}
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
  container.addEventListener('wheel', function() { reproCloseBuildMenu(false); if (!_reproExplainPinned) reproCloseExplain(false); }, { passive: true });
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
    head = readerHeadHTML(step && step.kind === 'check' ? 'Check step' : 'Build step', reproStepTitle(name), name, readerStepState(reproChannels(entry)), { card: true, cls: 'reader-head-card', after: stepDescription(step) })
      + '<div class="rp-explain-reason">' + reproCausesHTML(entry, pinned, statuses) + '</div>';
  } else {
    var path = target === '.' ? '' : target, steps = (_reproData.graph.steps || []).filter(function(s) { return reproWithin(s.task, path); });
    var stale = steps.filter(function(s) { return reproStateOf(statuses[s.name]) !== 'fresh'; }), status = reproTaskStatus(path);
    head = readerHeadHTML('Task', reproTaskTitle(path), path, status && !window.DOC_MODE ? '<span class="badge badge-' + escapeAttr(status) + '">' + escapeHtml(status) + '</span>' : '', { card: true, cls: 'reader-head-card' })
      + (stale.length?'<div class="rp-explain-reason">'+reproStepLink(stale[0].name)+reproCausesHTML(statuses[stale[0].name],false,statuses)+'</div>':'');
  }
  if (pinned && !result) body = '<p class="repro-hint">Loading details…</p>';
  else if (result?.error) body = '<p class="rp-build-error">' + escapeHtml(result.error) + '</p>';
  else if (result) {
    body = (result.groups||[]).map(function(group) {
      return '<section><h4>' + escapeHtml(group.hint || group.cause) + '</h4><ul>' + group.rows.map(row=>reproExplainRow(row,hash<0)).join('') + '</ul></section>';
    }).join('');
    var bare = (result.steps || []).filter(s=>s.status!=='fresh' && (!s.rows.length || s.status==='failed'));
    if (hash < 0 && bare.length) body += '<section><h4>Step status</h4><ul>' + bare.map(function(s) { return '<li>' + reproStepLink(s.name) + ' <span class="repro-hint">' + escapeHtml(s.status) + '</span>' + reproCausesHTML(statuses[s.name]||s,true,statuses) + '</li>'; }).join('') + '</ul></section>';
    if (result.errors?.length) body += '<section><h4>Graph errors</h4><ul>' + result.errors.map(f=>'<li>'+escapeHtml(f.message)+'</li>').join('') + '</ul></section>';
    if (!body) body = '<p class="repro-hint">No further file differences recorded.</p>';
  }
  if(reproActionsOn())body += '<div class="rp-explain-actions">' + (pinned ? readerButton('Close', 'explain-close') : readerButton('Show details', 'explain-pin')) + '</div>';
  card.innerHTML = head + '<div class="rp-explain-body">' + body + '</div>';
  var stage = card.parentElement;
  if (stage && card._anchor && card._anchor.isConnected) reproPlaceFloat(card, card._anchor, stage);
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
    + (grouped ? '<span class="record-kind">Task</span>' : '') + reproTaskMark(status)
    + '<span class="record-title">' + escapeHtml(title) + '</span>'
    + (status ? '<span class="badge badge-' + escapeAttr(status) + '">' + escapeHtml(status) + '</span>' : '') + '</button>';
}
function stepCardButton(step, ch, {grouped = false, selected = false} = {}) {
  var name = escapeAttr(step.name), check = step.kind === 'check';
  var label = step.title ? '<span class="record-title step-title">' + escapeHtml(step.title) + '</span>'
    : '<code class="record-title ref-name">' + escapeHtml(step.name) + '</code>';
  return '<button type="button" class="record-row record-step repro-step-name ref-step' + (grouped ? ' fn-step' : '') + '"'
    + (grouped ? ' data-rp-action="file-step" aria-pressed="' + selected + '"' : ' data-rp-action="related" data-step="' + name + '"')
    + ' data-value="' + name + '" data-state="' + ch.state + '" title="' + name + ' · ' + escapeAttr(ch.label) + '">'
    + (grouped ? '<span class="record-kind">Step</span>' : '') + reproStepMark(ch.state) + label
    + (!grouped && (check || !step.title) ? '<span class="step-kind">' + (check ? 'Check step' : 'Build step') + '</span>' : '')
    + '<span class="repro-step-state ' + ch.cls + '">' + escapeHtml(ch.label) + '</span></button>';
}
function stepCardHTML(step, statuses) {
  var entry = statuses[step.name], ch = reproChannels(entry), check = step.kind === 'check';
  var name = escapeAttr(step.name), command = step.cmd_logical || step.cmd;
  var inputs = (step.deps || []).length, outputs = (step.outs || []).length;
  var room = inputs > outputs * 1.5 ? 'inputs' : outputs > inputs * 1.5 ? 'outputs' : 'even';
  var folders = reproFileFolders((step.deps || []).map(f => f.logical).concat((step.outs || []).map(f => f.path.logical)));
  var files = stepCardFiles(step, 'inputs', entry, folders) + stepCardFiles(step, 'outputs', entry, folders);
  return '<article class="record-card step-card' + (check ? ' is-check' : '') + '" id="step-' + name + '">'
    + '<div class="step-lead">' + stepCardButton(step, ch)
    + (command ? '<details class="step-run" data-reader-section="command-' + name + '"><summary class="reader-btn">Command</summary>'
        + '<pre class="step-command"><code>' + escapeHtml(command) + '</code></pre></details>' : '')
    + readerButton('Show in graph', 'locate-step', step.name, 'Show ' + workspaceStepLabel(step.name) + ' in task graph') + '</div>'
    + '<div class="step-card-body">' + stepDescription(step)
    + (entry && entry.status === 'fresh' && !entry.running && !entry.acceptance && entry.reason === 'up to date'
      ? '' : reproCausesHTML(entry, false, statuses))
    + (files ? '<div class="step-io" data-room="' + room + '">' + files + '</div>' : '') + '</div></article>';
}
/* The reader owns a single graph. Restrict the projection before grouping or
   laying anything out, keeping the original file index for boundary evidence. */
function taskProjection(data, path) {
  var graph = data.graph, deps = graph.dependencies || {}, index = workspaceStepIndex();
  var steps = (graph.steps || []).filter(function(s) { return reproWithin(s.task, path); });
  var inside = new Set(steps.map(function(s) { return s.name; }));
  function child(p) { return p !== path && reproWithin(p, path) && index.counts.has(p); }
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

function renderTaskGraph(owner, data) {
  if (!owner || !owner.isConnected || owner._wt !== ACTIVE_WT || window.DOC_MODE) return;
  var path = owner.dataset.path, count = data && workspaceStepIndex().counts.get(path);
  var legacy = owner.querySelector(':scope > [data-section="Reproduction"] > .section-toggle .section-label');
  if (legacy) legacy.textContent = count ? 'Step declarations' : REPRO_SECTION;
  var details = owner.querySelector(':scope > .task-graph');
  if (!count) { if (details) details.remove(); return; }
  if (!details) {
    details = document.createElement('details');
    details.className = 'task-graph';
    details.dataset.readerSection = 'task-graph';
    details.innerHTML = '<summary class="reader-section-title">Reproduction <span class="reader-count"></span></summary>'
      + '<task-graph-view></task-graph-view>';
    var objective = owner.querySelector(':scope > [data-section="Objective"]');
    if (objective) objective.after(details); else owner.prepend(details);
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
      if (!_reproData && _reproPending) await _reproPending.catch(() => {});
      if (!details.isConnected || view.data !== _reproData ||
          workspaceStepIndex()?.byName[name]?.task !== path) return;
      details.open = true;
      view.mount();
      view.select(name, true);
      view.querySelector('.repro-stage').scrollIntoView({block:'center'});
    };
  }
  details.querySelector('.reader-count').textContent = count + (count === 1 ? ' step' : ' steps');
  var scene = details.lastElementChild;
  scene.path = path;
  scene.data = data;
  if (details.open && scene.canvas) scene.draw();
  else if (details.open && scene.inView) scene.mount();
}

customElements.define('task-graph-view', class extends HTMLElement {
  connectedCallback() {
    this.expanded = new Set();
    this.selected = '';
    this.visible = new IntersectionObserver(entries => {
      this.inView = entries[entries.length - 1].isIntersecting;
      if (this.isConnected && this.inView && this.parentElement.open) this.mount();
    });
    this.visible.observe(this);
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
    this.plot.classList.toggle('is-vertical', model.vertical);
    var signature = JSON.stringify([model.vertical, model.nodes.map(n => [n.id,n.parent,n.expanded]), model.edges]);
    var changed = signature !== this.signature;
    if (changed) this.layout = reproHierarchyLayout(model);
    this.layout.model = model;
    this.signature = signature;
    this.rendered = this.data;
    this.graph = graph;
    var focused = this.contains(document.activeElement) && document.activeElement.id;
    this.style.setProperty('--scene-height', this.layout.height + 4 + 'px');
    this.plot.style.width = this.layout.width + 'px';
    this.plot.style.height = this.layout.height + 'px';
    if (model.reps[this.selected] !== this.selected) this.selected = '';
    this.plot.innerHTML = reproGraphHTML(this.layout, reproStatusIndex(this.data), this);
    this.select(this.selected, false,
      this.edge && this.plot.querySelector('#' + CSS.escape(this.edge)));
    if (changed) this.fit(true);
    if (focused) this.querySelector('#' + CSS.escape(focused))?.focus({preventScroll:true});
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
    if (!button || this.data !== _reproData) return;
    e.preventDefault();
    var action = button.dataset.rpAction, value = button.dataset.value, c = this.canvas;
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
  revealCardSection(section, step.task);
  var card = document.getElementById('step-' + step.name);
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

/* A build rewrote the lock: drop the cached payloads and repaint whatever is
   showing them. */
function onReproUpdated(fromBuild) {
  if (!fromBuild && reproActionsOn()) reproPollBuild();
  scheduleEmbedWatch();
  _reproData = null;
  _reproExplainCache = {};
  if (currentView === 'reproduction') renderReproView(true);
  else loadReproData(true).then(function(data) {
    if (data !== _reproData) return;
    renderReproDetail(_reproSelected);
    reproReaderControls();
  }).catch(function() {});
  _reproPending?.catch(function() { if (!_reproData) refreshReproCards(); });
}

/* ════════════════════════════════════════════════════════════════════════
   activePath hash router — the single source of truth for navigation.
   ──────────────────────────────────────────────────────────────────────
   `activePath` names the task currently shown in the main panel. Everything
   else (sidebar highlight, breadcrumb, active-node body, Subtasks list) is a
   pure function of it. The URL hash mirrors it verbatim: `#/<task/path>`,
   `#/` (or empty) = the root. setActive() is the one entry point; the
   browser's own back/forward stack drives navigation via popstate.
   ════════════════════════════════════════════════════════════════════════ */

var activePath = '';        /* owning task; '' = root */
var activeArtifactPath = ''; /* attachment or project file in the normal reading pane */
var activeArtifactAnchor = '';
var restoring = false;      /* true while applying a load/popstate hash — suppress pushState */
/* Each history entry records how many dashboard entries precede it, so the
   reader's Back is enabled only when an earlier selection exists. A plain hash
   link adds an entry without state; popstate numbers it on arrival. */
var _historyDepth = history.state && history.state.depth || 0;
/* A history step to an entry this page has not numbered: a followed or edited hash link. */
var _linkEntry = false;
(function() {
  var push = history.pushState.bind(history), replace = history.replaceState.bind(history);
  history.pushState = function(state, title, url) { push(Object.assign({}, state, { depth: ++_historyDepth }), title, url); reproReaderBack(); };
  history.replaceState = function(state, title, url) { replace(Object.assign({}, state, { depth: _historyDepth }), title, url); };
  window.addEventListener('popstate', function() {
    _linkEntry = !(history.state && history.state.depth != null);
    if (!_linkEntry) _historyDepth = history.state.depth;
    else replace(Object.assign({}, history.state, { depth: ++_historyDepth }), '', location.href);
    reproReaderBack();
  });
})();
var _moveFocusOnLoad = false; /* set per user-nav so loadActiveNode lands focus on the new heading */
/* The in-flight (or last-settled) updateSidebar() promise from the current
   setActive() call — a completion hook that patchCardBadgeWhenReady awaits
   instead of polling for the sidebar row to land. */
var _lastSidebarUpdate = Promise.resolve();

/* A path -> display-title lookup. sidebar-nav populates this from /nav; until
   then the breadcrumb falls back to the path slug. */
var pathTitles = {};

/* ── Tab title ──
   Dashboards of the same repo differ only by worktree, so the tab reads
   "<active page> · <where it lives>" — the page leads because tabs truncate
   from the right. SITE_TITLE is the server-rendered <title>, i.e. the tree's
   own name: the right name for the root node, and the second half wherever
   there is no worktree to name. The page half tracks navigation in every mode;
   only the second half is mode-dependent. */
var SITE_TITLE = document.title;
var _tabTaskTitle = '';   /* display title of the task the main panel shows */

/* Name the active task in the tab. */
function setTabTitle(title) {
  _tabTaskTitle = title || '';
  refreshTabTitle();
}

/* Repaint from current state — also called when the worktree half lands
   (fetchWorktrees resolves after the first render) or changes. */
function refreshTabTitle() {
  var name = _tabTaskTitle || SITE_TITLE;
  /* A doc site and a downloaded export have no worktree — and must not name one
     that does not exist where the file ends up — so they carry their own name as
     the second half. Live, that half is the worktree, absent until its fetch
     lands. */
  var context = (window.DOC_MODE || window.STANDALONE)
    ? SITE_TITLE
    : (_wtTabLabels[ACTIVE_WT || _launchWtId] || '');
  document.title = (context && context !== name) ? (name + ' · ' + context) : name;
}

/* Read location.hash as `#/<task/path>` -> the path verbatim ('' for root). */
function parseHash() {
  var h = location.hash || '';
  if (h.charAt(0) === '#') h = h.slice(1);   /* strip leading # */
  if (h.charAt(0) === '/') h = h.slice(1);   /* strip leading / */
  var query = h.indexOf('?');
  return query === -1 ? h : h.slice(0, query);
}

function readerParams(hash) {
  var query = hash.indexOf('?');
  return new URLSearchParams(query === -1 ? '' : hash.slice(query + 1));
}

function parseArtifactHash() {
  var params = readerParams(location.hash);
  return params.get('attachment') || (params.get('file') ? '/' + params.get('file') : '');
}

/* The one navigation entry point. Sets activePath, writes history (unless
   restoring), then refreshes every derived region. */
function setActive(path, artifactPath, anchor) {
  reproCloseGraphDetail(false);
  path = path || '';
  if(!restoring){leaveFileNeighborhood();_reproSelected='';_reproNav.selected='';_reproFile='';renderReproDetail('');}
  activePath = path;
  activeArtifactPath = artifactPath || '';
  if (restoring) anchor = readerParams(location.hash).get('anchor');
  activeArtifactAnchor = activeArtifactPath ? anchor || '' : '';

  if (!restoring) {
    var hash = reproHash();
    /* Relative '#/...' keeps location.search (the ?wt=) intact, so a task-path
       navigation never drops the active worktree from the URL. */
    if (location.hash !== hash) history.pushState({ path: path, wt: ACTIVE_WT }, '', hash);
    /* User-initiated navigation: land focus on the new card heading once it
       paints (a11y — SR users follow focus to the new content). Suppressed on
       initial load / popstate restores (restoring=true), which must not steal
       focus from the page. */
    _moveFocusOnLoad = true;
  }

  /* A node click always means "show me the workspace." */
  if (activeArtifactPath) showView('workspace');

  updateBreadcrumb(path, activeArtifactPath);
  /* The header VS Code button opens the active task's file, so it follows nav. */
  updateWorktreeOpenHref();
  _lastSidebarUpdate = updateSidebar(path).then(renderSubtasks);
  var loading = activeArtifactPath ? loadActiveArtifact(path, activeArtifactPath) : loadActiveNode(path);

  /* Chrome: a selection means "done navigating" — auto-hide the unpinned
     overlay and close the narrow-screen drawer. Defined in the sidebar-chrome
     module below; guard so the router still works if it ever loads first. */
  if (typeof onNavigationChrome === 'function') onNavigationChrome();
  renderWorkspaceFilterBar();
  return loading;
}

/* Rebuild the breadcrumb from the active path: root › seg › … › active.
   Each non-active crumb is a button that ascends by setting that ancestor
   active; the active crumb is inert. */
function updateBreadcrumb(path, artifactPath) {
  var crumbs = document.getElementById('crumbs');
  if (!crumbs) return;
  crumbs.innerHTML = '';

  var segs = path ? path.split('/') : [];

  function addCrumb(label, crumbPath, isActive) {
    var btn = document.createElement('button');
    btn.className = 'crumb' + (isActive ? ' active' : '');
    btn.textContent = label;
    if (isActive) {
      btn.setAttribute('aria-current', 'page');
      btn.disabled = !_reproSelected;
    }
    btn.addEventListener('click', function() { reproFollowTask(crumbPath); });
    crumbs.appendChild(btn);
  }

  function addSep() {
    var sep = document.createElement('span');
    sep.className = 'crumb-sep';
    sep.textContent = '›';
    crumbs.appendChild(sep);
  }

  /* Root crumb (active when at the root). In doc-mode the literal "root" slug is
     task anatomy — label it with the site title (the tree root's title, carried
     by the header-title element). */
  var rootLabel = 'root';
  if (window.DOC_MODE) {
    var hdr = document.getElementById('header-title');
    if (hdr && hdr.textContent.trim()) rootLabel = hdr.textContent.trim();
  }
  addCrumb(rootLabel, '', segs.length === 0 && !artifactPath);

  var accumulated = '';
  for (var i = 0; i < segs.length; i++) {
    accumulated = i === 0 ? segs[i] : accumulated + '/' + segs[i];
    addSep();
    /* Prefer the real title once the sidebar supplies it; fall back to slug. */
    var label = pathTitles[accumulated] || segs[i];
    addCrumb(label, accumulated, i === segs.length - 1 && !artifactPath);
  }
  if (artifactPath) {
    addSep();
    addCrumb(artifactPath.replace(/^attachments\/|^\//, ''), path, true);
  }
}

/* ── Region content loaders ──
   updateSidebar is implemented below (sidebar-nav); loadActiveNode fills the
   reader with the active node's body, a pure function of activePath refetched
   on every nav. */

/* Active-node card: the focused detail view for the current task. Fetch the
   body-only /node/<path> partial and wrap it in a `.task-node[data-path]` so
   the existing section + comment pipeline (toggleSection, loadComments,
   updateSectionBadges, the comment forms) works byte-for-byte as in the old
   tree body — every one of those walks up to `.task-node[data-path]`. The
   breadcrumb already shows the path, so the card header is just title + status.
   Sections default to EXPANDED here (this is the detail view, not a tree row). */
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

/* A refused comment write (an untrusted Host, say) names its reason instead of
   leaving the form or button looking dead. */
function reportCommentRefusal(resp) {
  if (resp.ok) return;
  resp.json().catch(function() { return {}; }).then(function(data) {
    var detail = data.detail;
    if (detail && typeof detail !== 'string') detail = JSON.stringify(detail);
    showOpenError('Comment not saved: ' + (detail || ('HTTP ' + resp.status)));
  });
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

document.addEventListener('click',function(e){
  var link=e.target.closest&&e.target.closest('a.task-link');
  if(!link||e.button!==0||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
  var href=link.getAttribute('href');if(!href||!href.startsWith('#/'))return;
  e.preventDefault();var parts=href.slice(2).split('?'),params=new URLSearchParams(parts.slice(1).join('?'));
  if(params.has('step'))revealReproStep(params.get('step'),parts[0]);else reproFollowTask(parts[0]);
});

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

/* Leave a draft attached to its original paragraph. Once the last editor
   closes, read the latest version, even if several saves arrived meanwhile. */
function deferForComment(card) {
  var editors = '.comment-form textarea, .comment-edit-textarea';
  if (!card.querySelector(editors)) return false;
  if (!card._waiting) {
    card._waiting = new MutationObserver(function() {
      if (card.isConnected && card.querySelector(editors)) return;
      card._waiting.disconnect();
      card._waiting = null;
      if (card.isConnected && card._wt === ACTIVE_WT && card.dataset.path === activePath && !activeArtifactPath)
        loadActiveNode(activePath);
    });
    card._waiting.observe(card.parentNode, {childList:true, subtree:true});
  }
  return true;
}

async function loadActiveNode(path) {
  var region = document.getElementById('active-node');
  if (!region) return;
  var card = region.querySelector('.active-node-body');
  if (card && (card._wt !== ACTIVE_WT || card.dataset.path !== path || _moveFocusOnLoad)) card = null;
  if (card && deferForComment(card)) return;
  resetArtifactPreview();

  /* Guard against a slow fetch landing after the user has navigated away. */
  var token = (loadActiveNode._token = (loadActiveNode._token || 0) + 1);

  var slug = path ? path.split('/').pop() : '';

  try {
    var resp = await fetch(wtUrl('/node/' + path));
    if (token !== loadActiveNode._token) return;  /* superseded */
    if (!resp.ok) {
      if (card) return;
      region.innerHTML = '<p style="color:var(--text-mute)">Could not load this task.</p>';
      /* The card names no task now, so neither may the tab — leaving the
         previously shown task there would describe a page that is gone. Falls
         back to the tree's own name, exactly as a cold load of a bad link. */
      setTabTitle('');
      return;
    }
    var body = await resp.text();
    if (token !== loadActiveNode._token) return;  /* superseded */
    if (card && deferForComment(card)) return;

    /* Read title + status after the fetch resolves: updateSidebar (started in
       the same setActive tick) has had time to materialize the row, so its
       data-status and the indexed title are usually available even on a fresh
       descent. Both fall back gracefully when the sidebar row isn't in yet. */
    /* At the root, path/slug are empty; the tracker falls back to "root", but a
       doc page's root is the site itself, so use the site title there. */
    var rootTitle = 'root';
    if (window.DOC_MODE) {
      var hdrEl = document.getElementById('header-title');
      if (hdrEl && hdrEl.textContent.trim()) rootTitle = hdrEl.textContent.trim();
    }
    var title = pathTitles[path] || slug || rootTitle;
    /* The tab names this task; at the root the tree's own name is that name. */
    setTabTitle(path ? title : SITE_TITLE);
    var status = navRowStatus(path);
    var pane = document.getElementById('task-preview');
    var top = pane.scrollTop;
    var folded = new Set();
    if (card) {
      if (card._source === body && card._title === title && card._status === status) {
        loadComments(path);
        return;
      }
      card.querySelectorAll(':scope > [data-section]').forEach(function(section) {
        if (!section.querySelector(':scope > .section-content.open')) folded.add(section.dataset.section);
      });
    }
    /* With the local-open route the button hands task.md to whatever application
       this machine uses for markdown; a standalone export keeps the vscode://
       deep link.  A live page on another machine has nothing to open it with,
       and the card already shows it, so it gets no button. */
    var openNative = window.LOCAL_OPEN && !REPO_FILE_BASE;
    var fileButtonTitle = REPO_FILE_BASE ? 'Open task.md on GitHub'
      : (openNative ? 'Open task.md in the default application' : 'Open task.md in VS Code');
    var fileButtonLabel = REPO_FILE_BASE ? 'GitHub' : (openNative ? 'Open' : 'VS Code');
    var fileButtonIcon = openNative ? OPEN_ICON : EDITOR_ICON;

    /* Doc mode hides workflow chrome: no kind label, slug, or badge. */
    region.innerHTML =
      readerHeadHTML(window.DOC_MODE ? '' : 'Task', title, window.DOC_MODE ? '' : path,
        (status && !window.DOC_MODE) ? '<span class="badge badge-' + status + '">' + status + '</span>' : '', { cls: 'active-node-head', titleCls: 'active-node-title' })
      + '<div class="reader-actions active-node-actions">'
      /* Open this task's task.md in the configured file target. */
      + ((openNative || REPO_FILE_BASE || window.STANDALONE) ? '<a class="open-btn reader-btn" target="_blank" title="' + fileButtonTitle + '">'
      + fileButtonIcon + '<span>' + fileButtonLabel + (openNative?' task.md':'') + '</span></a>' : '')
      /* Share/Export: download this node's subtree as a standalone HTML file.
         Server-backed (/export), so it is omitted in standalone mode — a
         downloaded file has no server to re-export from. */
      + (window.STANDALONE ? '' :
         '<button class="share-btn reader-btn" type="button" title="Download this subtree as a standalone HTML file">Share</button>')
      + ((path && !window.DOC_MODE) ? '<button class="share-btn lineage-btn reader-btn" type="button" title="Show only this task and what depends on it; the filter chip changes direction">Filter to dependencies</button>' : '')
      + '</div>'
      /* Wrap the body in a real .task-node so the comment/section helpers,
         which all resolve via `.task-node[data-path]`, find their context. */
      + '<div class="task-node active-node-body" data-path="' + escapeAttr(path) + '">' + body + '</div>'
      + '';

    var actions = region.querySelector('.active-node-actions');
    actions.after(reproTaskRelations);
    var bodyNode = region.querySelector('.active-node-body');
    var results = bodyNode.querySelector(':scope > [data-section="Results"]');
    if (results) results.after(readerSubtasks);
    else bodyNode.append(readerSubtasks);
    actions.onclick = function(e) { if (e.target.closest('[data-rp-action]')) onReproClick(e); };
    readerTaskBuild(actions, path);
    renderSubtasks();

    /* Set the title via textContent (avoids HTML injection from titles). In
       doc-mode the slug is task anatomy — show the title alone. */
    var titleEl = region.querySelector('.active-node-title');
    titleEl.textContent=title;
    if(slug&&!window.DOC_MODE)titleEl.title=path;

    reproReaderControls();

    /* Point the file button at this task's task.md. Set the href as a property
       (not an attribute string) so the path needs no escaping; it stays the
       modifier-click target even when the plain click goes through /api/open. */
    var vsBtn = region.querySelector('.open-btn');
    if (vsBtn) {
      vsBtn.href = taskFileVscodeHref(path);
      if (openNative) vsBtn.setAttribute('data-open-path', taskFileOpenPath(path));
    }

    /* Wire the Share button via a closure over `path` — an inline onclick can't
       carry the path safely (a quoted path breaks the double-quoted attribute). */
    var shareBtn = region.querySelector('.share-btn:not(.lineage-btn)');
    if (shareBtn) shareBtn.onclick = function() { shareSubtree(path); };
    var lineageBtn = region.querySelector('.lineage-btn');
    if (lineageBtn) lineageBtn.onclick = function() { addLineageAnchor({ task: path }); };

    /* a11y: on a user-initiated navigation, move focus to the new heading so
       keyboard/SR users land on the freshly-loaded content. Consume the flag so
       SSE-driven re-renders of the same card never yank focus. */
    if (_moveFocusOnLoad && titleEl) {
      _moveFocusOnLoad = false;
      titleEl.focus({ preventScroll: true });
    }

    var taskNode = region.querySelector('.task-node[data-path]');
    if (taskNode) {
      Object.assign(taskNode, {_wt:ACTIVE_WT, _source:body, _title:title, _status:status});
      taskNode.querySelectorAll(':scope > [data-section]').forEach(function(wrapper) {
        if (folded.has(wrapper.dataset.section)) return;
        /* A live replacement must have its final height before restoring scroll. */
        if (card) wrapper.querySelector('.section-content').classList.add('uncapped');
        revealCardSection(wrapper, path);
      });
      renderTaskGraph(taskNode, _reproData);
      if (card) pane.scrollTop = top;
      loadComments(path);
    }

    /* If the sidebar row hadn't landed yet, the status badge is missing. The
       deep-descent ancestor-walk in updateSidebar can outlast this fetch, so
       patch the badge once the row materializes (best-effort, single retry). */
    if (!status) patchCardBadgeWhenReady(path, token);
    /* Same race for the title: the tab is on the path slug until that row lands. */
    if (path && !pathTitles[path]) patchTabTitleWhenReady(path, token);
  } catch (e) {
    if (token !== loadActiveNode._token) return;
    if (card && card.isConnected) return;
    region.innerHTML = '<p style="color:var(--st-rev-t)">Load error: ' + escapeHtml(e.message) + '</p><button type="button" class="hc-btn" id="retry-task-load">Retry</button>';
    region.querySelector('#retry-task-load').onclick=function(){loadActiveNode(path);};
    setTabTitle('');   /* same card/tab agreement as the not-ok branch above */
  }
}

/* Share/Export: hand off to the server's /export route, which returns the
   subtree's standalone HTML with Content-Disposition: attachment so the browser
   saves it directly. A bare-path root exports the whole tree; a task path scopes
   to that subtree. We navigate a hidden anchor (not location.href) so the
   attachment download never replaces the dashboard page. Server-only — the
   button is omitted in standalone mode. */
function shareSubtree(path) {
  var url = wtUrl('/export' + (path ? '?root=' + encodeURIComponent(path) : ''));
  var a = document.createElement('a');
  a.href = url;
  if (!window.REMOTE_DASHBOARD) a.download = '';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}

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
  if (!href || href === '#') return;
  var label = entry.kind === 'html' && !window.STANDALONE ? 'Open in new tab' : 'Open';
  var open = addArtifactAction(row, label, href);
  open.target = '_blank';
  if (window.LOCAL_OPEN && entry.kind !== 'html') {
    open.title = 'Open in the default application';
    open.setAttribute('data-open-path', entry.url ? entry.path.slice(1) : taskRelOpenPath(taskPath, entry.path));
  }
}

function buildArtifactActions(taskPath, entry) {
  var actions = artifactActionRow();
  addArtifactAction(actions, 'Back to task', function() { setActive(taskPath); });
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
    var slug = h.textContent.trim().toLowerCase().replace(/[^\p{L}\p{N}\s_-]/gu, '').replace(/\s+/g, '-');
    return h.id === anchor || slug === anchor.toLowerCase();
  });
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
  return (entry.export || {}).reason === 'total-byte-limit'
    ? 'Not embedded — this export reached its total size limit.'
    : 'This file was not embedded in the export.';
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

function hydrateEmbeds(root) {
  root.querySelectorAll('img[data-embed-file][data-embed-src]').forEach(img => {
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

/* Open one section in the active-node card: mirror toggleSection's expand
   branch (open + uncap + lazy-render the x-markdown payload) without the toggle
   event, since the card opens sections programmatically rather than on click. */
function revealCardSection(wrapper, taskPath) {
  var content = wrapper.querySelector(':scope > .section-content');
  var toggle = wrapper.querySelector(':scope > .section-toggle');
  if (!content) return;
  var icon = toggle ? toggle.querySelector('.section-icon') : null;
  var preview = toggle ? toggle.querySelector('.section-preview') : null;
  var sectionName = wrapper.getAttribute('data-section') || '';

  content.classList.add('open');
  if (icon) icon.classList.add('expanded');
  uncapAfterTransition(content);
  if (preview) preview.style.display = 'none';

  var renderedMd = content.querySelector('.rendered-md');
  if (renderedMd && !renderedMd.dataset.rendered) {
    var tmpl = renderedMd.querySelector('script[type="text/x-markdown"]');
    if (tmpl) {
      renderedMd.innerHTML = renderMarkdown(tmpl.textContent, sectionName, taskPath);
      renderedMd.dataset.rendered = 'true';
      hydrateEmbeds(renderedMd);
    }
    if (sectionName === REPRO_SECTION || wrapper.hasAttribute('data-repro-start')) renderReproCards(renderedMd, taskPath);
  }
}

/* Status of a task from its sidebar row, when that row is in the DOM (the
   nav rows carry data-status). Falls back to '' so the caller omits the badge
   for a deep-link target whose row hasn't materialized yet. */
function navRowStatus(path) {
  var row = document.getElementById(navNodeId(path));
  return row ? (row.dataset.status || '') : '';
}

/* Wait for the sidebar update kicked off by the same setActive() call to
   finish materializing the row (a completion hook on updateSidebar's promise,
   not a fixed-interval poll), then inject the status badge into the card
   header. Bails if the card has since navigated away (token mismatch) or the
   row never appeared. Best-effort cosmetic fill for fresh deep descents. */
function patchCardBadgeWhenReady(path, token) {
  _lastSidebarUpdate.then(function() {
    if (token !== loadActiveNode._token || window.DOC_MODE) return;        /* navigated away; doc mode shows no badge */
    var status = navRowStatus(path);
    var head = document.querySelector('#active-node .active-node-head');
    if (status && head && !head.querySelector('.badge')) {
      var badge = document.createElement('span');
      badge.className = 'badge badge-' + status;
      badge.textContent = status;
      var meta = head.querySelector('.reader-meta');
      if (!meta) { meta = document.createElement('p'); meta.className = 'reader-meta'; head.appendChild(meta); }
      meta.appendChild(badge);
    }
  });
}
/* The task reader's Build menu trigger, once the graph says the task has steps. */
function readerTaskBuild(actions, path) {
  if (!reproActionsOn()) return;
  var token = loadActiveNode._token;
  loadReproData(false).then(function(data) {
    if (token !== loadActiveNode._token || !actions.isConnected || actions.querySelector('.rp-build-chip')) return;
    if ((data.graph.steps || []).some(function(s) { return reproWithin(s.task, path); }))
      actions.insertAdjacentHTML('beforeend', reproChipHTML(reproTaskTarget(path), '▶ Build', 'reader-btn rp-build-chip-reader', reproTaskTitle(path)));
  }).catch(function() {});
}

/* Same deep-descent race for the tab: pathTitles is harvested from the sidebar
   row, so a fresh descent names the tab after the path slug until the row lands.
   Re-read the title once this tick's sidebar update settles. */
function patchTabTitleWhenReady(path, token) {
  _lastSidebarUpdate.then(function() {
    if (token !== loadActiveNode._token) return;        /* navigated away */
    if (pathTitles[path]) setTabTitle(pathTitles[path]);
  });
}

/* The reader's Subtasks list: the active task's direct children with their
   status, read off its sidebar rows, which SSE swaps keep current. Archived
   children are left out. */
var readerSubtasks = document.getElementById('task-subtasks');
function refreshTaskReferences() {
  document.querySelectorAll('a.ref-task[data-ref-task]').forEach(updateProseRecord);
  document.querySelectorAll('button.record-task,button.ref-task').forEach(function(button) {
    var path = button.dataset.value, status = reproTaskStatus(path), title = workspaceTaskTitle(path);
    var label = button.querySelector('.record-title,.ref-name');
    if (label.textContent === title && button.dataset.status === status) return;
    var template = document.createElement('template');
    template.innerHTML = button.classList.contains('record-task')
      ? taskCardButton(path, button.classList.contains('fn-task')) : reproTaskLink(path);
    var next = template.content.firstElementChild;
    button.dataset.status = status;
    if (next.title) button.title = next.title;
    button.replaceChildren(...next.childNodes);
  });
}
function renderSubtasks() {
  var host = readerSubtasks;
  if (!host) return;
  var node = document.getElementById(navNodeId(activePath));
  var box = node ? node.querySelector(':scope > .task-children') : (activePath ? null : document.getElementById('nav-tree'));
  var rows = box ? Array.from(box.querySelectorAll(':scope > .task-node')).filter(function(n) { return n.dataset.status !== 'archived'; }) : [];
  var html = rows.map(function(n) {
    return '<li>' + taskCardButton(n.dataset.path) + '</li>';
  }).join('');
  host.hidden = !rows.length;
  host.querySelector('summary').innerHTML = 'Subtasks <span class="reader-count">' + rows.length + '</span>';
  var list = host.querySelector('ul');
  if (list._html !== html) { list.innerHTML = html; list._html = html; }
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"]/g, function(c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
  });
}
function escapeAttr(s) { return escapeHtml(s).replace(/'/g, '&#39;'); }

/* popstate (back/forward): re-apply the URL without writing new history.
   The worktree lives in location.search and the task path in location.hash, so a
   single back/forward step can cross a ?wt= boundary. Detect that first: if the
   active worktree changed, re-point everything to the new worktree (sidebar, SSE,
   PROJECT_ROOT) before applying the hash; otherwise it's a plain task-path step. */
window.addEventListener('popstate', function() {
  queueReaderReturn(history.state&&history.state.rpReader);
  var urlWt = readActiveWt();
  if (urlWt !== ACTIVE_WT) {
    applyWorktree(urlWt, parseHash(), parseArtifactHash());
    return;
  }
  restoring = true;
  setActive(parseHash(), parseArtifactHash());
  restoring = false;
  reproReadHash(true);
});

/* hashchange (manual address-bar hash edit): navigate to the new hash without
   writing new history. setActive's own pushState mutates location.hash and
   re-fires this event, so no-op when the hash already matches activePath;
   otherwise apply it in restoring mode (no extra pushState/history entry). */
window.addEventListener('hashchange', function() {
  queueReaderReturn(history.state&&history.state.rpReader);
  if (parseHash() === activePath && parseArtifactHash() === activeArtifactPath
      && (readerParams(location.hash).get('anchor') || '') === activeArtifactAnchor) {
    reproReadHash(true);
    return;
  }
  restoring = true;
  setActive(parseHash(), parseArtifactHash());
  restoring = false;
  reproReadHash(true);
});

/* Resolve the initial hash on load (default the root), normalize it with
   replaceState so reload/back land cleanly, then activate it. */
function initRouter() {
  var path = parseHash();
  var artifactPath = parseArtifactHash();
  var routeParams = readerParams(location.hash);
  var reproState = routeParams.get('repro'), stepState=routeParams.get('step');
  restoring = true;
  history.replaceState(
    Object.assign({},history.state,{path:path,attachment:artifactPath,wt:ACTIVE_WT}),
    '',
    '#/'+path+(routeParams.toString()?'?'+routeParams.toString():'')
  );
  setActive(path, artifactPath);
  restoring = false;
  if (reproState || stepState) reproReadHash();
}

/* ════════════════════════════════════════════════════════════════════════
   Sidebar navigation tree — fills #nav-tree and is the only place the sidebar's
   fold state and active highlight live.
   ──────────────────────────────────────────────────────────────────────
   The sidebar is navigation-only: rows carry no task body. Two affordances per
   row — the disclosure caret folds children *in the sidebar only* (a local
   state independent of activePath), and the row label calls setActive(). The
   active highlight, ancestor auto-expand, and scroll-into-view are derived
   from activePath via updateSidebar(), so there is no second source of truth.
   ════════════════════════════════════════════════════════════════════════ */

/* Fetch the body-free nav tree, populate #nav-tree, then index its titles so
   the breadcrumb can show real titles. Resolves once the inline rows exist;
   deeper (>=3) branches stay lazy until their caret first opens. */
async function loadNavTree() {
  var container = document.getElementById('nav-tree');
  return container && loadNavFragment(container, '/nav');
}

/* Only newly inserted rows need titles, tree levels and attachment branches.
   Selection changes leave these rows and their step summaries intact. */
function initNavRows(scope) {
  var nodes = Array.from(scope.querySelectorAll('.task-node'));
  if (scope.matches('.task-node')) nodes.unshift(scope);
  nodes.forEach(function(node) {
    var row = node.querySelector(':scope > .task-row');
    row.setAttribute('aria-level', String(nodeDepth(node)));
    if (node.dataset.path) pathTitles[node.dataset.path] = row.querySelector('.task-title-text').textContent;
  });
  syncTreeRollups(nodes);
  if (workspaceFilterCount()) applyWorkspaceFilters(false);
  else refreshRovingTabindex();
  loadAttachmentBranches(nodes);
}

async function loadNavFragment(container, url) {
  var wt = ACTIVE_WT;
  try {
    var resp = await fetch(wtUrl(url));
    if (!resp.ok) return false;
    var html = await resp.text();
    if (wt !== ACTIVE_WT || !container.isConnected) return false;
    container.innerHTML = html;
    initNavRows(container);
    /* innerHTML bypasses htmx's automatic SSE wiring. */
    if (window.htmx) htmx.process(container);
    return true;
  } catch (e) { return false; }
}

/* DOM id of a nav row, mirroring nav_node.html's id attribute (path with '/'
   replaced by '-', falling back to 'root' when empty) — the root task (empty
   path) is `task-root`, not `task-`. */
function navNodeId(path) {
  return 'task-' + ((path || '').replace(/\//g, '-') || 'root');
}

/* Caret/label click handling, delegated from #nav-tree so it survives the
   innerHTML swaps from /nav and lazy /nav/{path} loads. */
function initSidebarEvents() {
  var container = document.getElementById('nav-tree');
  if (!container) return;
  container.addEventListener('click', function(ev) {
    var toggle = ev.target.closest('.task-toggle');
    if (toggle && container.contains(toggle) && !toggle.classList.contains('leaf')) {
      ev.stopPropagation();
      toggleNavCaret(toggle.closest('.task-node'));
      return;
    }
    var row = ev.target.closest('.task-row');
    if (row && container.contains(row)) {
      var node = row.closest('.task-node');
      if (node && node.dataset.path !== undefined) reproFollowTask(node.dataset.path);
    }
  });
}

/* Fold/unfold one node's children in the sidebar only — never touches
   activePath. On first open of a lazy (>=3 depth) branch, fetch its children
   via /nav/{path} and index the new titles. */
async function toggleNavCaret(node) {
  if (!node) return;
  var toggle = node.querySelector(':scope > .task-row > .task-toggle');
  var children = node.querySelector(':scope > .task-children');
  if (!toggle || !children) return;

  var row = node.querySelector(':scope > .task-row');

  if (toggle.classList.contains('expanded')) {
    toggle.classList.remove('expanded');
    children.style.display = 'none';
    if (row) row.setAttribute('aria-expanded', 'false');
    refreshRovingTabindex();   /* rows just hidden may have held the tabbable row */
    return;
  }

  await expandNavNode(node);
  refreshRovingTabindex();
}

/* Expand a node's children in the sidebar (no toggle of activePath). Loads
   lazily if needed so the next segment of an ancestor walk is present. */
async function expandNavNode(node) {
  if (!node) return;
  var toggle = node.querySelector(':scope > .task-row > .task-toggle');
  var children = node.querySelector(':scope > .task-children');
  if (!toggle || toggle.classList.contains('leaf') || !children) return;
  toggle.classList.add('expanded');
  children.style.display = '';
  var row = node.querySelector(':scope > .task-row');
  if (row) row.setAttribute('aria-expanded', 'true');
  await loadNavChildren(node);
}

async function loadNavChildren(node) {
  if (node.dataset.needsLoad === 'true') {
    if (!node._loading) {
      var children = node.querySelector(':scope > .task-children');
      node._loading = loadNavFragment(children, '/nav/' + node.dataset.path).then(function(ok) {
        if (ok) delete node.dataset.needsLoad;
        node._loading = null;
      });
    }
    await node._loading;
  }
}

/* A collapsed ancestor may hide a lazy branch. Keep the selected task's
   event listeners attached without changing which branches are open. */
async function restoreActiveRow(path) {
  var node = document.getElementById(navNodeId(path));
  if (!node && path) {
    var parent = await restoreActiveRow(parentPath(path));
    if (parent && parent.isConnected) await loadNavChildren(parent);
    node = document.getElementById(navNodeId(path));
  }
  return node;
}

/* Snapshot every currently-expanded nav node's path, so a sidebar rebuild can
   put the tree back the way the user left it instead of folding to the root.
   Returns data-path values for nodes whose own caret is open. */
function getExpandedNavPaths() {
  return expandedNavPaths(document.getElementById('nav-tree'));
}
function expandedNavPaths(scope) {
  var paths = [];
  scope.querySelectorAll('.task-toggle.expanded').forEach(function(toggle) {
    var node = toggle.closest('.task-node');
    if (node) paths.push(node.dataset.path);
  });
  return paths;
}

/* Re-open the given paths after a fresh /nav rebuild. Shallow-to-deep so each
   parent is expanded (lazy-loading its children into the DOM) before its
   descendants are reached — deeper paths need their ancestor's lazy-loaded
   children in the DOM to be found at all. Paths that share a depth have no
   such dependency on each other, so each depth level's expandNavNode fetches
   run concurrently; only crossing to the next depth level waits. Best-effort:
   paths whose task was deleted are simply absent and skipped. */
async function restoreExpandedNavPaths(paths) {
  if (!paths || !paths.length) return;
  var byDepth = {};
  paths.forEach(function(p) {
    var depth = p ? p.split('/').length : 0;
    (byDepth[depth] = byDepth[depth] || []).push(p);
  });
  var depths = Object.keys(byDepth).map(Number).sort(function(a, b) { return a - b; });
  for (var i = 0; i < depths.length; i++) {
    await Promise.all(byDepth[depths[i]].map(function(p) {
      var node = document.getElementById(navNodeId(p));
      return node ? expandNavNode(node) : Promise.resolve();
    }));
  }
}

/* updateSidebar(path): the activePath-derived sidebar refresh. Highlights
   exactly the matching row, expands its full ancestor chain AND the current
   page's own children (lazy-loading any branch not yet in the DOM via the
   proven ancestor-walk-and-await loop), and scrolls it into view. Entirely
   best-effort — a failed sidebar branch never throws and never blocks the main
   panel, which fetches by full path. */
async function updateSidebar(path) {
  var container = document.getElementById('nav-tree');
  if (!container) return;

  /* Exactly one active row: clear the previous highlight + aria-selected. */
  container.querySelectorAll('.task-row.nav-active').forEach(function(r) {
    r.classList.remove('nav-active');
    r.removeAttribute('aria-selected');
  });

  try {
    /* The root/umbrella container (path "") holds every top-level task but is
       named by no path segment, so the segment walk below never reaches it. On a
       fresh deep-link load it starts collapsed, which leaves even a top-level
       target hidden inside a display:none .task-children. Expand it first so the
       ancestor chain is fully revealed. */
    var rootNode = document.getElementById(navNodeId(''));
    if (rootNode) await expandNavNode(rootNode);

    /* Walk root -> target, expanding (and lazy-loading) each ancestor so the
       next segment's node is in the DOM before we reach it. */
    var segs = path ? path.split('/') : [];
    var accumulated = '';
    for (var i = 0; i < segs.length - 1; i++) {
      accumulated = i === 0 ? segs[i] : accumulated + '/' + segs[i];
      var ancestor = document.getElementById(navNodeId(accumulated));
      if (!ancestor) break;  /* branch unresolvable in the current tree */
      await expandNavNode(ancestor);
    }
  } catch (e) { /* swallow: sidebar reveal is best-effort */ }

  var target = document.getElementById(navNodeId(path));
  if (!target) return;

  /* Show the current page's own children too: a selected branch reads more
     naturally expanded one level than as a closed caret the user must re-open
     to see what they just navigated into. Leaf nodes are a no-op (guarded in
     expandNavNode). */
  await expandNavNode(target);
  if (path !== activePath || !target.isConnected) return;

  highlightSidebar(target, true);
}

function highlightSidebar(target, reveal) {
  var row = target && target.querySelector(':scope > .task-row');
  if (row) {
    row.classList.add('nav-active');
    row.setAttribute('aria-selected', 'true');
    refreshRovingTabindex();
    if (reveal) requestAnimationFrame(function() {
      row.scrollIntoView({ block: 'nearest' });
    });
  }
}

/* ════════════════════════════════════════════════════════════════════════
   Sidebar chrome — pin/unpin auto-hide, resizable width, narrow-screen drawer.
   ──────────────────────────────────────────────────────────────────────
   Pure presentation: none of this touches activePath. The workspace carries
   the mode class (.sb-pinned / .sb-unpinned / .sb-drawer) and the live
   --sidebar-width custom property; the sidebar slides via transform so pin and
   reveal stay smooth. Pin state + chosen width persist in localStorage.
   ════════════════════════════════════════════════════════════════════════ */
var SB_WIDTH_MIN = 200, SB_WIDTH_DEFAULT = 280;
var SB_NARROW = 860;                 /* px: below this the sidebar is a drawer */
var sbPinned = true;                 /* set from localStorage on init */
var sbWidth = SB_WIDTH_DEFAULT;
var _sbHideTimer = null;             /* auto-hide grace-delay timer (unpinned) */

function workspaceEl() { return document.getElementById('workspace'); }

/* Capability detection: a coarse-pointer / no-hover device (phone, tablet) has
   no usable hover, so the hover-reveal .sb-unpinned mode is unreachable by tap.
   Cached matchMedia, re-evaluated when an iPad gains/loses a trackpad keyboard
   (the `change` listener in initSidebarChrome re-applies the mode). */
var _sbTouchMQ = (typeof window.matchMedia === 'function')
  ? window.matchMedia('(hover: none), (pointer: coarse)') : null;
function sbIsTouch() { return !!(_sbTouchMQ && _sbTouchMQ.matches); }

/* Portrait orientation (touch tablets in portrait always get the drawer, so a
   12.9" iPad at 1024×1366 portrait is treated as a tablet, not a desktop). */
var _sbPortraitMQ = (typeof window.matchMedia === 'function')
  ? window.matchMedia('(orientation: portrait)') : null;
function sbIsPortrait() { return !!(_sbPortraitMQ && _sbPortraitMQ.matches); }

/* Apply the chosen width as the workspace custom property + sync the resizer's
   aria-valuenow. Clamped by the caller. */
function applySidebarWidth(w) {
  sbWidth = w;
  renderSidebarWidth(w);
}

/* Paint a width without touching the sbWidth preference: the mode re-clamp
   in applySidebarMode shows a narrower width while a drawer cap binds, but the
   user's chosen width must survive rotating back to a roomier layout. */
function renderSidebarWidth(w) {
  var ws = workspaceEl();
  if (ws) ws.style.setProperty('--sidebar-width', w + 'px');
  var rz = document.getElementById('sidebar-resizer');
  if (rz) {
    rz.setAttribute('aria-valuenow', String(w));
    rz.setAttribute('aria-valuemax', String(sidebarWidthMax()));
  }
}

/* Reachable max for the current mode: the drawer is CSS-capped at 86vw, so
   the JS cap matches and the handle never runs past the drawer's real edge. */
function sidebarWidthMax() {
  var ws = workspaceEl();
  if (ws && ws.classList.contains('sb-drawer')) {
    return Math.max(SB_WIDTH_MIN, Math.floor(window.innerWidth * 0.86));
  }
  return Math.max(SB_WIDTH_MIN,ws.clientWidth-360);
}

function clampSidebarWidth(w) {
  if (isNaN(w)) return SB_WIDTH_DEFAULT;
  return Math.max(SB_WIDTH_MIN, Math.min(sidebarWidthMax(), Math.round(w)));
}

/* A collapsed touch sidebar opens as a drawer. Only a mouse can reveal a rail. */
function applySidebarMode() {
  var ws = workspaceEl();
  if (!ws) return;
  var touch = sbIsTouch();
  var forcedDrawer = ws.clientWidth <= SB_NARROW || (touch && sbIsPortrait());
  var drawer = forcedDrawer || (touch && !sbPinned);
  var unpinned = !drawer && !sbPinned;
  document.getElementById('pin-toggle').hidden = forcedDrawer;
  ws.classList.toggle('sb-touch', touch);
  ws.classList.toggle('sb-drawer', drawer);
  document.getElementById('sidebar').inert = drawer && !ws.classList.contains('sb-drawer-open');
  ws.classList.toggle('sb-pinned', !drawer && sbPinned);
  ws.classList.toggle('sb-unpinned', unpinned);
  /* Mirror drawer mode onto <body>: the hamburger lives in the header (outside
     the workspace), so the header chrome keys off the body class to show it
     above the 860px width breakpoint (touch landscape collapsed to drawer). */
  document.body.classList.toggle('sb-drawer-mode', drawer);
  /* The drawer cap (86vw) can be tighter than the desktop max: show the
     clamped width but keep the sbWidth preference intact. */
  renderSidebarWidth(clampSidebarWidth(sbWidth));
  if (!unpinned) {
    /* Leaving the unpinned hover context: clear any reveal state. */
    ws.classList.remove('sb-revealed');
    clearTimeout(_sbHideTimer);
  }
  if (!drawer) closeDrawer();   /* a resize/rotate out of drawer drops it */
  syncPinToggle();
}

function syncPinToggle() {
  var btn = document.getElementById('pin-toggle');
  if (!btn) return;
  btn.setAttribute('aria-pressed', sbPinned ? 'true' : 'false');
  if (sbIsTouch()) {
    /* On touch the two pin states map to persistent-pinned <-> drawer, not
       pinned <-> auto-hide (there is no hover to reveal an auto-hidden bar). */
    if (sbPinned) {
      btn.setAttribute('aria-label', 'Collapse sidebar to drawer');
      btn.title = 'Pinned — tap to collapse to a drawer';
    } else {
      btn.setAttribute('aria-label', 'Pin sidebar (keep open)');
      btn.title = 'Drawer — tap to pin open';
    }
  } else if (sbPinned) {
    btn.setAttribute('aria-label', 'Unpin sidebar (auto-hide)');
    btn.title = 'Pinned — click to auto-hide';
  } else {
    btn.setAttribute('aria-label', 'Pin sidebar (keep open)');
    btn.title = 'Auto-hide — click to pin';
  }
}

/* Pin toggle: flip pinned/unpinned, persist, re-apply mode. On touch this maps
   pinned <-> drawer; on desktop pinned <-> auto-hide. */
function toggleSidebarPin() {
  sbPinned = !sbPinned;
  try { localStorage.setItem('dashboard-sidebar-pinned', sbPinned ? '1' : '0'); } catch (e) {}
  applySidebarMode();
}

/* ── Unpinned auto-hide: hover the rail/edge to reveal, mouse-leave to hide ── */
function revealSidebar() {
  var ws = workspaceEl();
  if (!ws || !ws.classList.contains('sb-unpinned')) return;
  clearTimeout(_sbHideTimer);
  ws.classList.add('sb-revealed');
}
/* Hide after a short grace delay so a brief cursor slip off the edge doesn't
   snap it shut. A navigation selection calls this with delay=0. */
function hideSidebar(delay) {
  var ws = workspaceEl();
  if (!ws || !ws.classList.contains('sb-unpinned')) return;
  clearTimeout(_sbHideTimer);
  _sbHideTimer = setTimeout(function() {
    ws.classList.remove('sb-revealed');
  }, delay == null ? 220 : delay);
}

function initSidebarChrome() {
  /* Restore persisted pin + width. */
  try {
    var savedPin = localStorage.getItem('dashboard-sidebar-pinned');
    if (savedPin !== null) sbPinned = savedPin === '1';
    var savedW = parseInt(localStorage.getItem('dashboard-sidebar-width'), 10);
    if (!isNaN(savedW)) sbWidth = Math.max(SB_WIDTH_MIN,savedW);
  } catch (e) {}
  applySidebarMode();
  // Start at the saved width or a closed drawer. Only later changes should slide.
  workspaceEl().querySelectorAll(':scope > .sidebar-spacer, :scope > .nav-tree').forEach(function(el) {
    el.getAnimations().forEach(function(a) { a.finish(); });
  });

  var sidebar = document.getElementById('sidebar');

  /* Hover-reveal: the retracted sidebar's visible edge is the hover target (the
     rail is pure decoration above it). Entering reveals; leaving starts the
     grace-delay hide. */
  if (sidebar) {
    sidebar.addEventListener('mouseenter', revealSidebar);
    sidebar.addEventListener('mouseleave', function() { hideSidebar(); });
  }

  initSidebarResizer();

  /* Re-evaluate mode on viewport changes (debounced via rAF). */
  var rafPending = false;
  window.addEventListener('resize', function() {
    if (rafPending) return;
    rafPending = true;
    requestAnimationFrame(function() { rafPending = false; applySidebarMode(); });
  });

  /* Re-evaluate when input capability changes (an iPad gains/loses a pointer
     when a trackpad keyboard attaches/detaches) or the device is rotated —
     a portrait iPad must drop the persistent sidebar for the drawer. */
  function onCapabilityChange() { applySidebarMode(); }
  [_sbTouchMQ, _sbPortraitMQ].forEach(function(mq) {
    if (!mq) return;
    if (mq.addEventListener) mq.addEventListener('change', onCapabilityChange);
    else if (mq.addListener) mq.addListener(onCapabilityChange);  /* older Safari */
  });
}

/* ── Resizable width: pointer drag + keyboard (←/→) on the separator handle ── */
function initSidebarResizer() {
  var rz = document.getElementById('sidebar-resizer');
  var ws = workspaceEl();
  if (!rz || !ws) return;

  var dragging = false;

  function onMove(ev) {
    if (!dragging) return;
    /* Width = pointer X relative to the sidebar's left edge: the workspace
       edge when laid out beside the content, the viewport edge (0) when the
       drawer is fixed to the viewport. */
    var left = ws.classList.contains('sb-drawer') ? 0 : ws.getBoundingClientRect().left;
    applySidebarWidth(clampSidebarWidth(ev.clientX - left));
  }
  function onUp(ev) {
    if (!dragging) return;
    dragging = false;
    ws.classList.remove('sb-resizing');
    document.body.classList.remove('sb-resizing-active');
    try { rz.releasePointerCapture(ev.pointerId); } catch (e) {}
    window.removeEventListener('pointermove', onMove);
    window.removeEventListener('pointerup', onUp);
    window.removeEventListener('pointercancel', onUp);
    persistSidebarWidth();
  }
  rz.addEventListener('pointerdown', function(ev) {
    /* The handle is laid out beside the content (pinned/unpinned) or on the
       open drawer's edge; a closed drawer hides it, so refuse a stray press. */
    if (ws.classList.contains('sb-drawer') && !ws.classList.contains('sb-drawer-open')) return;
    ev.preventDefault();
    dragging = true;
    ws.classList.add('sb-resizing');
    document.body.classList.add('sb-resizing-active');
    /* Unpinned + drag: keep the sidebar revealed so the user sees the resize. */
    revealSidebar();
    /* Capture the pointer so a touch that leaves the strip keeps driving the
       drag; the listeners sit on window so the drag still ends cleanly when
       capture is unavailable. */
    try { rz.setPointerCapture(ev.pointerId); } catch (e) {}
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onUp);
  });

  /* Keyboard: ←/← nudge by 16px, Home/End jump to clamp bounds. */
  rz.addEventListener('keydown', function(ev) {
    var step = ev.shiftKey ? 48 : 16;
    var next = null;
    var shown=Number(rz.getAttribute('aria-valuenow'));
    if (ev.key === 'ArrowLeft')       next = shown - step;
    else if (ev.key === 'ArrowRight') next = shown + step;
    else if (ev.key === 'Home')       next = SB_WIDTH_MIN;
    else if (ev.key === 'End')        next = sidebarWidthMax();
    if (next === null) return;
    ev.preventDefault();
    revealSidebar();
    applySidebarWidth(clampSidebarWidth(next));
    persistSidebarWidth();
  });
}

function persistSidebarWidth() {
  try { localStorage.setItem('dashboard-sidebar-width', String(sbWidth)); } catch (e) {}
}

/* ── Narrow-screen overlay drawer ──
   Toggled by the header hamburger. Open: show backdrop, trap focus inside the
   sidebar, Esc closes, and any navigation (setActive) closes it. Works only in
   drawer mode (narrow); on desktop the hamburger is hidden. */
var _drawerLastFocus = null;       /* element to restore focus to on close */

function toggleDrawer() {
  var ws = workspaceEl();
  if (!ws) return;
  if (ws.classList.contains('sb-drawer-open')) closeDrawer();
  else openDrawer();
}

function openDrawer() {
  var ws = workspaceEl();
  if (!ws || !ws.classList.contains('sb-drawer')) return;
  _drawerLastFocus = document.activeElement;
  ws.classList.add('sb-drawer-open');
  document.getElementById('sidebar').inert = false;
  var ham = document.getElementById('nav-hamburger');
  if (ham) { ham.setAttribute('aria-expanded', 'true'); ham.setAttribute('aria-label', 'Close navigation'); }
  /* Move focus into the drawer so SR/keyboard users land inside it. */
  var first = drawerFocusables()[0];
  if (first) first.focus();
  document.addEventListener('keydown', drawerKeydown);
}

function closeDrawer() {
  var ws = workspaceEl();
  if (!ws || !ws.classList.contains('sb-drawer-open')) return;
  ws.classList.remove('sb-drawer-open');
  document.getElementById('sidebar').inert = ws.classList.contains('sb-drawer');
  var ham = document.getElementById('nav-hamburger');
  if (ham) { ham.setAttribute('aria-expanded', 'false'); ham.setAttribute('aria-label', 'Open navigation'); }
  document.removeEventListener('keydown', drawerKeydown);
  /* Restore focus to the opener (hamburger) for keyboard continuity. */
  if (_drawerLastFocus && document.contains(_drawerLastFocus)) _drawerLastFocus.focus();
  else if (ham) ham.focus();
  _drawerLastFocus = null;
}

/* Focusable elements inside the open drawer, for the focus trap. */
function drawerFocusables() {
  return Array.from(document.querySelectorAll(
    '#sidebar .sidebar-head button, #nav-tree [tabindex="0"], #sidebar-resizer'
  )).filter(function(el) { return el.getClientRects().length; });
}

/* Esc closes; Tab/Shift+Tab cycle within the drawer (focus trap). */
function drawerKeydown(ev) {
  if (ev.defaultPrevented) return;
  if (ev.key === 'Escape') {
    ev.preventDefault();
    closeDrawer();
    return;
  }
  if (ev.key !== 'Tab') return;
  var f = drawerFocusables();
  if (f.length === 0) return;
  var first = f[0], last = f[f.length - 1];
  if (ev.shiftKey && document.activeElement === first) {
    ev.preventDefault(); last.focus();
  } else if (!ev.shiftKey && document.activeElement === last) {
    ev.preventDefault(); first.focus();
  }
}

/* Called from setActive after a navigation: auto-hide the unpinned overlay and
   close the drawer (a selection is a "done navigating" signal). */
function onNavigationChrome() {
  hideSidebar(0);
  closeDrawer();
}

/* ════════════════════════════════════════════════════════════════════════
   Keyboard navigation for the sidebar tree (role="tree", roving tabindex).
   ──────────────────────────────────────────────────────────────────────
   Exactly one row is tab-focusable at a time (roving tabindex); arrows move
   focus among the *visible* rows, →/← expand/collapse (or move in/out), and
   Enter/Space activate via setActive. ARIA (role, aria-expanded, aria-level,
   aria-selected) is applied to the injected rows after every nav load.
   ════════════════════════════════════════════════════════════════════════ */

/* 1-based aria-level from the number of .task-children ancestors. */
function nodeDepth(node) {
  var level = 1, p = node.parentElement;
  while (p) {
    if (p.classList && p.classList.contains('task-children')) level++;
    p = p.parentElement;
  }
  return level;
}

/* Ensure exactly one row is tabbable (tabindex=0): the active row if present,
   else the first visible row. Everything else is tabindex=-1. */
function refreshRovingTabindex() {
  var root = document.getElementById('nav-tree');
  if (!root) return;
  var active = root.querySelector('.attachment-file-row.nav-active')
    || root.querySelector('.task-row.nav-active');
  var target = (active && isRowVisible(active)) ? active : firstVisibleRow();
  setTabStop(root, target);
}

function setTabStop(root, row) {
  root.querySelectorAll('[role="treeitem"][tabindex="0"]').forEach(function(previous) {
    if (previous !== row) previous.tabIndex = -1;
  });
  if (row && row.tabIndex !== 0) row.tabIndex = 0;
}

/* Visible = the row's node and all ancestor groups are displayed (not folded,
   not filtered out). */
function isRowVisible(row) {
  var el = row;
  while (el && el.id !== 'nav-tree') {
    if (el.nodeType === 1) {
      if (el.hidden) return false;
      var cs = el.style && el.style.display === 'none';
      if (cs || (el.classList && el.classList.contains('hidden'))) return false;
    }
    el = el.parentElement;
  }
  return true;
}

function firstVisibleRow() {
  var root = document.getElementById('nav-tree');
  if (!root) return null;
  var rows = root.querySelectorAll('[role="treeitem"]');
  for (var i = 0; i < rows.length; i++) {
    if (isRowVisible(rows[i])) return rows[i];
  }
  return null;
}

/* Ordered list of currently-visible rows (document order = visual order). */
function visibleRows() {
  var root = document.getElementById('nav-tree');
  if (!root) return [];
  return Array.prototype.filter.call(
    root.querySelectorAll('[role="treeitem"]'), isRowVisible);
}

/* Move roving focus to a row: make it the only tabbable row and focus it. */
function focusRow(row) {
  if (!row) return;
  var root = document.getElementById('nav-tree');
  if (root) setTabStop(root, row);
  row.focus();
  row.scrollIntoView({ block: 'nearest' });
}

/* Keyboard handler for the tree, delegated from #nav-tree (survives row swaps).
   ↑/↓ move among visible rows; →/← expand/collapse or move in/out; Enter/Space
   activate; Home/End jump to first/last visible row. */
function initTreeKeyboard() {
  var root = document.getElementById('nav-tree');
  if (!root) return;
  root.addEventListener('keydown', function(ev) {
    var row = ev.target.closest ? ev.target.closest('[role="treeitem"]') : null;
    if (!row || !root.contains(row)) return;
    var isTask = row.classList.contains('task-row');
    var node = isTask ? row.closest('.task-node') : null;
    var toggle = isTask ? row.querySelector(':scope > .task-toggle') : null;
    var isAttachmentParent = row.classList.contains('attachment-branch-toggle')
      || row.classList.contains('attachment-directory-row');
    var isParent = isAttachmentParent
      || (toggle && !toggle.classList.contains('leaf'));
    var expanded = isAttachmentParent
      ? row.getAttribute('aria-expanded') === 'true'
      : (isParent && toggle.classList.contains('expanded'));
    var rows = visibleRows();
    var idx = rows.indexOf(row);

    switch (ev.key) {
      case 'ArrowDown':
        ev.preventDefault();
        if (idx >= 0 && idx < rows.length - 1) focusRow(rows[idx + 1]);
        break;
      case 'ArrowUp':
        ev.preventDefault();
        if (idx > 0) focusRow(rows[idx - 1]);
        break;
      case 'ArrowRight':
        ev.preventDefault();
        if (isTask) {
          var attachmentChild = node.querySelector(
            ':scope > .attachment-branch > .attachment-branch-toggle'
          );
          if (attachmentChild) {
            focusRow(attachmentChild);
          } else if (isParent && !expanded) {
            toggleNavCaret(node);
          } else if (isParent && expanded && idx < rows.length - 1) {
            focusRow(rows[idx + 1]);
          }
        } else if (isParent && !expanded) {
          row.click();
        } else if (isParent && expanded && idx < rows.length - 1) {
          focusRow(rows[idx + 1]);
        }
        break;
      case 'ArrowLeft':
        ev.preventDefault();
        if (!isTask && isParent && expanded) {
          row.click();
        } else if (!isTask) {
          if (row.classList.contains('attachment-branch-toggle')) {
            var ownerRow = row.closest('.task-node')
              .querySelector(':scope > .task-row');
            if (ownerRow) focusRow(ownerRow);
            break;
          }
          var parentGroup = row.parentElement
            ? row.parentElement.parentElement : null;
          var parentDirectory = parentGroup
            ? parentGroup.closest('.attachment-directory') : null;
          var parentControl = parentDirectory
            ? parentDirectory.querySelector(':scope > .attachment-directory-row')
            : row.closest('.attachment-branch')
              .querySelector(':scope > .attachment-branch-toggle');
          if (parentControl) focusRow(parentControl);
        } else if (isParent && expanded) {
          toggleNavCaret(node);                 /* collapse */
        } else {
          /* Move to parent row. */
          var parentNode = node.parentElement
            ? node.parentElement.closest('.task-node') : null;
          var prow = parentNode
            ? parentNode.querySelector(':scope > .task-row') : null;
          if (prow) focusRow(prow);
        }
        break;
      case 'Enter':
      case ' ':
        if (isTask) {
          ev.preventDefault();
          if (node && node.dataset.path !== undefined) reproFollowTask(node.dataset.path);
        }
        break;
      case 'Home':
        ev.preventDefault();
        if (rows.length) focusRow(rows[0]);
        break;
      case 'End':
        ev.preventDefault();
        if (rows.length) focusRow(rows[rows.length - 1]);
        break;
    }
  });
}

/* ── Live sidebar and reader updates ── */
/* parent('a/b/c') -> 'a/b'; parent('a') -> '' (root); parent('') -> null. */
function parentPath(path) {
  if (!path) return null;
  var i = path.lastIndexOf('/');
  return i === -1 ? '' : path.slice(0, i);
}

/* Capture open branches before htmx replaces the node, then hydrate only
   that subtree. A parent edit can replace the active row too. */
function onTaskUpdate(path) {
  searchNeedsRefresh = true;
  if (document.getElementById('search-palette').classList.contains('open')) {
    clearTimeout(onTaskUpdate.searchTimer);
    onTaskUpdate.searchTimer = setTimeout(refreshSearchIndex, 100);
  }
  var oldNode = document.getElementById(navNodeId(path));
  var folds = oldNode ? expandedNavPaths(oldNode) : [];
  var wt = ACTIVE_WT;
  setTimeout(async function() {
    var node = document.getElementById(navNodeId(path));
    if (!node || node === oldNode || wt !== ACTIVE_WT) return;
    initNavRows(node);
    await restoreExpandedNavPaths(folds);
    if (reproWithin(activePath, path)) await restoreActiveRow(activePath);
    if (!node.isConnected || wt !== ACTIVE_WT) return;
    if (reproWithin(activePath, path)) highlightSidebar(document.getElementById(navNodeId(activePath)));
    updateBreadcrumb(activePath, activeArtifactPath);
    refreshTaskReferences();
    if (reproWithin(activePath, path) && !activeArtifactPath) loadActiveNode(activePath);
    if (path !== activePath && parentPath(path) === activePath) renderSubtasks();
  }, 0);
}

/* A tree change or reconnect is navigation only when the selection vanished. */
async function onFullReload() {
  var wt = ACTIVE_WT;
  var nav = document.getElementById('nav-tree');
  var top = nav.scrollTop;
  var focused = nav.contains(document.activeElement) && document.activeElement.closest('.task-node');
  /* Capture the open branches before the rebuild wipes them, so the tree
     reopens where the user left it instead of folding back to the root. */
  var expanded = getExpandedNavPaths();
  _artifactManifests = Object.create(null);
  var metadata = Promise.all([refreshSearchIndex(), fetchWorktrees()]);
  if (!await loadNavTree() || wt !== ACTIVE_WT) return;
  await Promise.all([restoreExpandedNavPaths(expanded), restoreActiveRow(activePath), metadata]);
  if(wt!==ACTIVE_WT)return;
  var wanted=activePath,target = resolveSurvivingPath(wanted);
  if (target !== wanted) {
    restoring = true;
    history.replaceState({ path: target, wt: ACTIVE_WT }, '', '#/' + target);
    setActive(target);
    restoring = false;
  } else {
    highlightSidebar(document.getElementById(navNodeId(target)));
    if (focused && document.activeElement === document.body) {
      var row = document.getElementById(focused.id);
      if (row) row.querySelector('.task-row').focus({preventScroll:true});
    }
    nav.scrollTop = top;
    updateBreadcrumb(target, activeArtifactPath);
    renderSubtasks();
    if (activeArtifactPath) loadActiveArtifact(target, activeArtifactPath, true);
    else loadActiveNode(target);
  }
  onReproUpdated();
}

/* The search index includes tasks whose sidebar rows are still lazy. */
function resolveSurvivingPath(path) {
  var p = path;
  var tasks = workspaceTaskIndex().searchByPath;
  while (p) {
    if (tasks[p] || document.getElementById(navNodeId(p))) return p;
    p = parentPath(p);
  }
  return '';  /* root */
}

/* ── Comment UI: suppress SSE node-swap after local comment changes ── */
var _commentEditPaths = {};  /* taskPath -> timestamp of last local comment op */
var _activeCommentEdit = null; /* { textarea: el, ... } — at most one open editor */

/* ── htmx SSE pre-message: the single dispatch point for task:<path> edits ──
   htmx owns the declarative `sse-swap="task:<path>"` swap of the body-free
   sidebar row. We hook sseBeforeMessage (not sseMessage) because the row swap is
   `hx-swap="outerHTML"`: htmx fires sseMessage on the *old* element AFTER it has
   been detached by the swap, so a body-level sseMessage listener never sees it.
   sseBeforeMessage fires on the still-attached row, before the swap, and bubbles
   to body — so it's the reliable place to react.

   event.target is the matched sidebar row (data-path); event.data is the new
   body-free fragment. Two responsibilities:
     1. Comment-edit suppression: a local comment write records a timestamp in
        _commentEditPaths; when the watcher's own echo for that path lands within
        3s, preventDefault so htmx doesn't clobber the freshly-edited row, clear
        the window, and skip the detail-panel refresh (re-fetching /node mid-edit
        would clobber the open editor).
     2. Dispatch onTaskUpdate to restore navigation and refresh the reader. */
function withinCommentEditWindow(taskPath) {
  var ts = _commentEditPaths[taskPath];
  return !!(ts && (Date.now() - ts) < 3000);
}
document.body.addEventListener('htmx:sseBeforeMessage', function(event) {
  var artifactOwner = event.target && event.target.dataset
    ? event.target.dataset.artifactOwner
    : undefined;
  if (artifactOwner !== undefined) {
    event.preventDefault();
    try {
      var artifactData = event.detail && event.detail.data !== undefined
        ? event.detail.data
        : event.data;
      refreshAttachmentManifest(artifactOwner, JSON.parse(artifactData));
    } catch (e) {
      if (artifactOwner === activePath && activeArtifactPath) {
        var activeRegion = document.getElementById('active-node');
        if (activeRegion) {
          activeRegion.replaceChildren(artifactStateNote('The updated attachment list could not be read.'));
        }
      }
    }
    return;
  }
  var taskPath = event.target && event.target.dataset ? event.target.dataset.path : undefined;
  if (taskPath === undefined) return;  /* not a sidebar row (summary bar / full-reload) */
  if (withinCommentEditWindow(taskPath)) {
    event.preventDefault();
    delete _commentEditPaths[taskPath];
    return;
  }
  onTaskUpdate(taskPath);
  /* Recompute the sidebar comment-count badges after the row swap settles.
     Debounced so a burst of task: events (e.g. a script touching several
     tasks) collapses to a single /api/comments/summary fetch and a single
     badge repaint instead of one per event. */
  scheduleTreeCommentBadgeRefresh();
});

/* ── Worktree selector ──
   "Switching" is a navigation, not a server mutation: the selector pushes a new
   ?wt= into the URL and re-renders this tab's panels against that worktree. No
   POST, no all-clients SSE reload — other tabs viewing other worktrees are
   untouched. The option value is the worktree's ?wt= token (wt_id); the launch
   worktree's token is '' so its URL stays clean (`/` with no ?wt=). The current
   selection follows the URL (ACTIVE_WT), falling back to the launch worktree. */

/* The launch worktree's id from the last /api/worktrees fetch, used to map the
   empty (default) selector value <-> the launch worktree. */
var _launchWtId = '';
/* path (project root) of each worktree by its wt_id, so PROJECT_ROOT can follow
   the active ?wt= without another round-trip. */
var _wtProjectRoots = {};
/* resolved task-root absolute path of each worktree by its wt_id, so
   RESOLVED_ROOT / ROOT_PREFIX (the file-link base) can follow the active ?wt=. */
var _wtResolvedRoots = {};
/* Human name of each worktree by its wt_id, for the tab title's worktree half. */
var _wtTabLabels = {};

/* What to call a worktree: its branch, or its directory name when it has none
   (detached HEAD). The selector decorates this with the plan title and the
   agent marker; the tab title uses it bare. */
function worktreeLabel(wt) {
  return wt.branch || wt.path.split('/').pop();
}

/* Signature of the last-rendered worktree option set (ids + labels + active
   id). Lets a refresh-on-open re-fetch skip the innerHTML rebuild when nothing
   changed, so reopening the dropdown never flickers the native popup. */
var _wtSignature = '';

function populateWorktreeSelector(data) {
  var selector = document.getElementById('worktree-selector');
  var select = document.getElementById('worktree-select');
  if (!selector || !select) return;

  /* Hide if single worktree or no data */
  if (!data || !data.worktrees || data.worktrees.length <= 1) {
    selector.style.display = 'none';
    _wtSignature = '';
    return;
  }

  /* The active worktree = the URL's ?wt=, defaulting to the launch worktree when
     the URL names none. Match the option whose token equals that id. */
  var activeId = ACTIVE_WT || _launchWtId;

  /* Skip the rebuild when the option set and selection are unchanged — a
     refresh-on-open fires this on every dropdown click, and rewriting the
     options under an open native picker would collapse it. */
  var signature = activeId + '|' + data.worktrees.map(function(wt) {
    return (wt.wt_id || '') + ':' + (wt.branch || '') + ':' + (wt.plan_title || '') + ':' + (wt.is_agent ? 1 : 0);
  }).join('|');
  if (signature === _wtSignature && select.options.length) {
    selector.style.display = 'flex';
    return;
  }
  _wtSignature = signature;

  /* Build options */
  select.innerHTML = '';
  data.worktrees.forEach(function(wt) {
    var opt = document.createElement('option');
    /* Value is the ?wt= token. The launch worktree carries '' so selecting it
       navigates to a clean `/` (handled in switchWorktree). */
    var token = (wt.wt_id === data.launch_wt_id) ? '' : (wt.wt_id || '');
    opt.value = token;
    var label = worktreeLabel(wt);
    if (wt.plan_title) label += ' — ' + wt.plan_title;
    if (wt.is_agent) label = '[agent] ' + label;
    opt.textContent = label;
    if (wt.is_agent) opt.style.opacity = '0.6';
    if ((wt.wt_id || '') === activeId) opt.selected = true;
    select.appendChild(opt);
  });

  selector.style.display = 'flex';
}

/* The header VS Code button. With the local-open route it opens the ACTIVE task's
   file in the VS Code window already holding this worktree (the route passes the
   worktree folder alongside the file, so several worktrees of one repo each land
   in their own window); setActive re-points it as the researcher navigates.
   Without the route it keeps its vscode:// deep link to the worktree root
   (PROJECT_ROOT, re-pointed per ?wt= in fetchWorktrees). Labelled "VS Code" —
   "Workspace" is the #btn-workspace view toggle in the same header. Hidden in
   GitHub-file mode, which has no local checkout; doc-mode hides it via the shared
   .open-btn rule and standalone omits it from the template. Idempotent. */
function updateWorktreeOpenHref() {
  var btn = document.getElementById('worktree-open-btn');
  if (!btn) return;
  /* Only a browser on this machine has an editor to open; elsewhere a vscode://
     link would name the server's paths on the viewer's disk. */
  if (REPO_FILE_BASE || !window.LOCAL_OPEN) { btn.style.display = 'none'; return; }
  if (!btn.innerHTML) btn.innerHTML = EDITOR_ICON + '<span>VS Code</span>';
  btn.href = taskFileVscodeHref(activePath);
  btn.setAttribute('data-open-path', taskFileOpenPath(activePath));
  btn.setAttribute('data-open-target', 'editor');
  btn.title = "Open this task's file in this worktree's VS Code window";
  btn.style.display = '';
}

function fetchWorktrees() {
  /* Returns the fetch promise so onFullReload / applyWorktree can await the
     refreshed worktree metadata before re-rendering the active card (whose VS
     Code button bakes in PROJECT_ROOT). */
  return fetch(wtUrl('/api/worktrees'))
    .then(function(r) { return r.ok ? r.json() : null; })
    .then(function(data) {
      if (!data) return;
      _launchWtId = data.launch_wt_id || '';
      /* Index each worktree's project root and resolved task root by its ?wt=
         token so PROJECT_ROOT / RESOLVED_ROOT / ROOT_PREFIX can follow the
         active worktree (each worktree's root may sit at a different path and
         even a different basename). */
      _wtProjectRoots = {};
      _wtResolvedRoots = {};
      _wtTabLabels = {};
      data.worktrees.forEach(function(wt) {
        _wtProjectRoots[wt.wt_id || ''] = wt.path;
        _wtResolvedRoots[wt.wt_id || ''] = wt.plan_root || '';
        _wtTabLabels[wt.wt_id || ''] = worktreeLabel(wt);
      });
      /* Point PROJECT_ROOT / RESOLVED_ROOT at the URL's worktree so every
         vscode://file/ href resolves against the worktree this tab is bound to.
         The non-empty guard preserves the baked-in roots in standalone (file://)
         mode, where the fetch shim returns an empty worktree list. */
      var activeId = ACTIVE_WT || _launchWtId;
      var root = _wtProjectRoots[activeId];
      if (root) PROJECT_ROOT = root;
      var resolved = _wtResolvedRoots[activeId];
      if (resolved) {
        RESOLVED_ROOT = resolved;
        ROOT_PREFIX = resolved.split('/').filter(function(s) { return s; }).pop() || '';
      }
      populateWorktreeSelector(data);
      updateWorktreeOpenHref();
      /* This fetch lands after the first card render, and again on every
         worktree switch — the tab's worktree half follows it. */
      refreshTabTitle();
    })
    .catch(function() { /* graceful: hide selector */ });
}

/* Selector onchange: navigate this tab to the chosen worktree. The empty value
   is the launch worktree (clean `/`); a non-empty value sets ?wt=<token>. We
   keep the current task path (location.hash) so the same task opens in the new
   worktree when it exists; applyWorktree's sidebar rebuild falls back to the
   nearest surviving ancestor when it does not. */
function switchWorktree(token) {
  token = token || '';
  if (token === ACTIVE_WT) return;
  var hash = location.hash || '';
  var search = token ? ('?wt=' + encodeURIComponent(token)) : '';
  history.pushState(
    { path: parseHash(), attachment: parseArtifactHash(), wt: token },
    '',
    location.pathname + search + hash
  );
  applyWorktree(token, parseHash(), parseArtifactHash());
}

/* Re-point the whole tab at worktree *wtId* (the ?wt= token) without a full page
   reload: update ACTIVE_WT, reconnect the live-reload stream to the new
   worktree, refresh PROJECT_ROOT + the selector, then rebuild the sidebar and
   re-render the panels for *path* (or its nearest surviving ancestor). Used by
   the selector and by back/forward across a ?wt= boundary. */
async function applyWorktree(wtId, path, artifactPath) {
  /* Finish an existing inline edit against its owner before changing routes.
     Old controls and in-flight reader responses must not reach the next tree. */
  _dismissActiveEdit();
  _commentEditPaths = {};
  loadActiveNode._token = (loadActiveNode._token || 0) + 1;
  resetArtifactPreview();
  filePeekClose();
  releaseReaderPreview(document.querySelector('#repro-detail .repro-file-preview'));
  document.getElementById('repro-detail').replaceChildren();
  document.getElementById('active-node').replaceChildren();
  _reproWorktrees[ACTIVE_WT]={projectMap:_projectMap,file:_reproFile,fileOverview:_fileOverview,nav:JSON.parse(JSON.stringify(_reproNav)),viewport:Object.assign({},_reproViewport),entered:_reproEntered,view:currentView,phoneReader:_reproPhoneReader,inspectorClosed:_reproInspectorClosed,notice:_reproNotice,filters:JSON.parse(JSON.stringify(_workspaceFilters))};
  stopEmbedWatch();
  ACTIVE_WT = wtId || '';
  reproCloseFloats(false);
  _reproExplainCache = {};
  reproBuildSession();
  if (reproActionsOn()) reproPollBuild();
  var remembered=_reproWorktrees[ACTIVE_WT];
  _workspaceFilters=normalizeWorkspaceFilters(remembered&&remembered.filters);
  _projectMap=!!(remembered&&remembered.projectMap);
  _fileOverview=remembered&&remembered.fileOverview||null;_reproFile=remembered&&remembered.file||'';
  _reproNav=remembered?remembered.nav:{selected:'',expanded:[]};
  _reproViewport=remembered?remembered.viewport:{x:0,y:0,zoom:1};
  _reproPhoneReader=!!remembered?.phoneReader;
  reproSizeWorkspace();
  document.getElementById('workspace').classList.toggle('dag-full-reader',_reproReaderCompact);
  document.getElementById('workspace').classList.toggle('dag-reader-closed',_reproReaderClosed);
  _reproEntered=!!remembered;_reproSelected=_reproNav.selected;
  _reproData=null;_reproPending=null;_reproLoadSeq++;_reproLayoutCache=null;_reproInspectorClosed=!!(remembered&&remembered.inspectorClosed);_reproNotice=remembered?remembered.notice:'';_reproViewNext=remembered?'':'open';
  _artifactManifests = Object.create(null);
  _attachmentExpanded = {};
  SEARCH_INDEX = [];
  pathTitles = {};
  reconnectSse();
  await Promise.all([loadNavTree(), refreshSearchIndex(), fetchWorktrees()]);
  if (ACTIVE_WT !== (wtId || '')) return;
  var target = resolveSurvivingPath(path || '');
  restoring = true;
  if (target !== (path || '')) {
    history.replaceState({ path: target, wt: ACTIVE_WT }, '', location.pathname + location.search + '#/' + target);
  }
  setActive(target, target === (path || '') ? (artifactPath || '') : '');
  scheduleTreeCommentBadgeRefresh();
  showView(remembered?remembered.view:'workspace');
  history.replaceState({wt:ACTIVE_WT,fileOverview:_fileOverview},'',reproHash());
  applyWorkspaceFilters(false);
  restoring = false;
  if (currentView === 'workspace') loadReproData(false).then(function(data) {
    if (data === _reproData) renderReproDetail(_reproSelected);
  }).catch(function() {});
}

/* Re-point the htmx SSE stream at the active worktree's /events. The htmx sse
   extension caches its EventSource in the connect element's internalData; close
   the old one (left open, it keeps delivering the previous worktree's summary
   and reload events to this page), rewrite sse-connect to carry the new ?wt=, then re-process the
   element so the extension opens a fresh source and re-binds every sse-swap
   listener under it (summary bar, full-reload sentinel, and — after the sidebar
   rebuild re-runs htmx.process — the nav rows). No-op in standalone mode. */
function reconnectSse() {
  if (window.STANDALONE || !window.htmx) return;
  var main = document.querySelector('.main-content');
  if (!main) return;
  /* htmx 2 keeps that record on the element and exposes no getter for it; the
     stream the last htmx:sseOpen reported covers a build that stores it elsewhere. */
  var data = main['htmx-internal-data'], source = (data && data.sseEventSource) || _sseSource;
  if (source) { try { source.close(); } catch (e) {} }
  if (data) data.sseEventSource = null;
  main.setAttribute('sse-connect', wtUrl('/events'));
  _sseOpened = false;
  _sseSource = null;
  htmx.process(main);
}

/* Refresh the worktree list whenever the user reaches for the dropdown, so a
   worktree created or removed since page load shows up without a manual page
   refresh. The signature guard in populateWorktreeSelector makes this a no-op
   when nothing changed, so reopening never flickers the popup. focus covers
   keyboard; mousedown covers the click that opens the native picker. */
function initWorktreeSelectorRefresh() {
  var select = document.getElementById('worktree-select');
  if (!select) return;
  /* Opening the dropdown by mouse fires both mousedown and focus on the same
     click; opening by keyboard fires focus alone. Coalesce same-tick pairs
     into a single fetch. */
  var pending = false;
  var refresh = function() {
    if (pending) return;
    pending = true;
    setTimeout(function() { pending = false; }, 0);
    fetchWorktrees();
  };
  select.addEventListener('mousedown', refresh);
  select.addEventListener('focus', refresh);
}

/* Fetch worktrees on page load */
updateWorktreeOpenHref();  /* reveal off the baked-in PROJECT_ROOT before the fetch resolves */
fetchWorktrees();
initWorktreeSelectorRefresh();

/* ── SSE full-reload: structural changes (task added/deleted, worktree switch) ──
   #sse-full-reload carries hx-swap="none", so htmx never mutates the DOM for this
   event — the sse extension calls api.swap with a none-spec and fires no
   htmx:beforeSwap. The reliable signal is htmx:sseBeforeMessage on the element
   itself (the same hook task:<path> rows use); use it purely as a trigger to
   rebuild the sidebar and restore activePath. */
var fullReloadEl = document.getElementById('sse-full-reload');
if (fullReloadEl) {
  fullReloadEl.addEventListener('htmx:sseBeforeMessage', function() { onFullReload(); });
}

/* ── SSE reopen: the stream dropped, so events may have been missed ──
   The server reloads a page on its first connect only when the tree changed
   since the cache it was rendered from. Every later open of the same stream
   (a server restart, a network drop) refetches here, since the page may be
   older than that cache. reconnectSse resets the flag: a worktree switch
   reloads by itself. */
var _sseOpened = false, _sseSource = null;
document.body.addEventListener('htmx:sseOpen', function(e) {
  var source = e.detail?.source;
  if (source && source !== _sseSource) {
    _sseSource = source;
    if (!source.setEmbedFiles) {
      source.setEmbedFiles = bindEmbedChannel(source, versions => receiveEmbedVersions(source, versions));
    }
    watchedEmbeds = [];
    scheduleEmbedWatch();
  }
  if (_sseOpened) onFullReload();
  _sseOpened = true;
});

/* ── SSE repro-updated: a build rewrote the committed lock ──
   Same hx-swap="none" trigger-only pattern as full-reload; the payload is empty
   because the client re-fetches both reproduction payloads itself. */
var reproUpdatedEl = document.getElementById('sse-repro-updated');
if (reproUpdatedEl) {
  reproUpdatedEl.addEventListener('htmx:sseBeforeMessage', function() { onReproUpdated(); });
}

/* ── Comment UI functions ── */

function showCommentForm(btn) {
  var block = btn.closest('.commentable-block');
  /* If a form already exists in this block, just focus it */
  var existing = block.querySelector('.comment-form');
  if (existing) { existing.querySelector('textarea').focus(); return; }

  var form = document.createElement('div');
  form.className = 'comment-form';
  var ta = document.createElement('textarea');
  ta.placeholder = 'Add a comment...';
  var submitBtn = document.createElement('button');
  submitBtn.textContent = 'Comment';

  function submitComment() {
    var body = ta.value.trim();
    if (!body) return;

    var section = block.getAttribute('data-section');
    var blockIndex = parseInt(block.getAttribute('data-block'), 10);
    /* Extract text preview: first 60 chars of the block's text */
    var blockContent = block.querySelector('p, ul, ol, pre, blockquote, table, h1, h2, h3, h4, h5, h6');
    var textPreview = blockContent ? blockContent.textContent.substring(0, 60) : '';

    var taskNode = block.closest('.task-node');
    var taskPath = taskNode ? taskNode.dataset.path : '';

    /* Remember which sections are open before reloading comments */
    var openSections = [];
    taskNode.querySelectorAll('.section-content.open').forEach(function(sec) {
      var toggle = sec.previousElementSibling;
      var label = toggle ? toggle.querySelector('.section-label') : null;
      if (label) openSections.push(label.textContent);
    });

    _commentEditPaths[taskPath] = Date.now();
    fetch(wtUrl('/api/task/' + taskPath + '/comment'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        section: section,
        block_index: blockIndex,
        text_preview: textPreview,
        body: body
      })
    }).then(function(resp) {
      reportCommentRefusal(resp);
      if (resp.ok) {
        form.remove();
        loadComments(taskPath);
      }
    });
  }

  submitBtn.onclick = submitComment;
  var cancelBtn = document.createElement('button');
  cancelBtn.textContent = 'Cancel';
  cancelBtn.classList.add('btn-secondary');
  cancelBtn.onclick = function() { form.remove(); };
  ta.addEventListener('keydown', function(e) {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      submitComment();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      form.remove();
    }
  });
  form.appendChild(ta);
  form.appendChild(submitBtn);
  form.appendChild(cancelBtn);
  block.appendChild(form);
  ta.focus();
}

/* Resolve the task node that holds a task's commentable blocks + sections.
   Those live in the active-node card (#active-node), not the body-free sidebar
   rows — and both carry `.task-node[data-path]`, with the sidebar row first in
   the DOM. So prefer the card; fall back to a global match for any caller that
   runs before the card exists. */
function commentTaskNode(taskPath) {
  var card = document.querySelector('#active-node .task-node[data-path="' + taskPath + '"]');
  return card || document.querySelector('.task-node[data-path="' + taskPath + '"]');
}

function loadComments(taskPath) {
  var taskNode = commentTaskNode(taskPath);
  if (!taskNode || taskNode._wt !== ACTIVE_WT) return;
  fetch(wtUrl('/api/task/' + taskPath + '/comments'))
    .then(function(resp) { return resp.ok ? resp.json() : []; })
    .then(function(comments) {
      if (!taskNode.isConnected || taskNode._wt !== ACTIVE_WT) return;

      /* Remove existing comment threads in this task */
      taskNode.querySelectorAll('.comment-thread').forEach(function(t) { t.remove(); });
      taskNode.querySelectorAll('.comment-orphan-warning').forEach(function(w) { w.remove(); });

      /* Group comments by section + block_index */
      var grouped = {};
      var orphaned = [];
      for (var i = 0; i < comments.length; i++) {
        var c = comments[i];
        var key = c.anchor.section + '::' + c.anchor.block_index;
        /* Check if the target block exists. CSS.escape guards against a
           section name (task-file content, e.g. a `##` header) containing a
           `"` — unescaped, that throws and aborts comment loading for the
           whole task. */
        var block = taskNode.querySelector(
          '.commentable-block[data-section="' + CSS.escape(c.anchor.section) + '"][data-block="' + CSS.escape(String(c.anchor.block_index)) + '"]'
        );
        if (block) {
          if (!grouped[key]) grouped[key] = { block: block, comments: [] };
          grouped[key].comments.push(c);
        } else {
          orphaned.push(c);
        }
      }

      /* Render grouped comments below their blocks */
      for (var key in grouped) {
        var entry = grouped[key];
        var thread = renderCommentThread(entry.comments, taskPath);
        entry.block.appendChild(thread);
        var source = entry.block.closest('.repro-source');
        if (source) source.open = true;
      }

      /* Render orphaned comments at the section level */
      if (orphaned.length > 0) {
        var orphanBySection = {};
        for (var j = 0; j < orphaned.length; j++) {
          var sec = orphaned[j].anchor.section;
          if (!orphanBySection[sec]) orphanBySection[sec] = [];
          orphanBySection[sec].push(orphaned[j]);
        }
        for (var secName in orphanBySection) {
          var sectionDiv = taskNode.querySelector('[data-section="' + CSS.escape(secName) + '"] .section-content');
          if (sectionDiv && sectionDiv.classList.contains('open')) {
            var warning = document.createElement('div');
            warning.className = 'comment-orphan-warning';
            warning.textContent = 'Orphaned comments (anchor lost):';
            sectionDiv.appendChild(warning);
            var thread2 = renderCommentThread(orphanBySection[secName], taskPath);
            sectionDiv.appendChild(thread2);
          }
        }
      }

      /* Update section header badges with unresolved counts */
      updateSectionBadges(taskPath, comments);
    });
}

function renderCommentThread(comments, taskPath) {
  var thread = document.createElement('div');
  thread.className = 'comment-thread';
  for (var i = 0; i < comments.length; i++) {
    (function(c) {
      var item = document.createElement('div');
      item.className = 'comment-item' + (c.resolved ? ' comment-resolved' : '');

      var meta = document.createElement('div');
      meta.className = 'comment-meta';
      var ts = c.timestamp.substring(0, 16).replace('T', ' ');
      meta.textContent = (c.author || 'anonymous') + ' · ' + ts;

      var body = document.createElement('div');
      body.className = 'comment-body';
      body.textContent = c.body;

      var actions = document.createElement('div');
      actions.classList.add('comment-actions');

      var editBtn = document.createElement('button');
      editBtn.textContent = 'Edit';
      editBtn.classList.add('comment-action-btn');
      editBtn.onclick = function() { startEditComment(item, body, c, taskPath); };

      var resolveBtn = document.createElement('button');
      resolveBtn.textContent = c.resolved ? 'Unresolve' : 'Resolve';
      resolveBtn.classList.add('comment-action-btn');
      resolveBtn.onclick = function() { resolveComment(taskPath, c.id); };

      var deleteBtn = document.createElement('button');
      deleteBtn.textContent = 'Delete';
      deleteBtn.classList.add('comment-action-btn', 'comment-action-btn--danger');
      deleteBtn.onclick = function() { deleteComment(taskPath, c.id); };

      actions.appendChild(editBtn);
      actions.appendChild(resolveBtn);
      actions.appendChild(deleteBtn);
      item.appendChild(meta);
      item.appendChild(body);
      item.appendChild(actions);
      thread.appendChild(item);
    })(comments[i]);
  }
  return thread;
}

function updateSectionBadges(taskPath, comments) {
  var taskNode = commentTaskNode(taskPath);
  if (!taskNode) return;

  /* Count unresolved comments per section */
  var counts = {};
  for (var i = 0; i < comments.length; i++) {
    var c = comments[i];
    if (!c.resolved) {
      var sec = c.anchor.section;
      counts[sec] = (counts[sec] || 0) + 1;
    }
  }

  /* Update or create badges on each section-toggle */
  taskNode.querySelectorAll('[data-section]').forEach(function(wrapper) {
    var sectionName = wrapper.getAttribute('data-section');
    var toggle = wrapper.querySelector('.section-toggle');
    if (!toggle) return;

    var badge = toggle.querySelector('.section-comment-badge');
    var count = counts[sectionName] || 0;

    if (count > 0) {
      if (!badge) {
        badge = document.createElement('span');
        badge.className = 'section-comment-badge';
        toggle.appendChild(badge);
      }
      badge.textContent = count;
      badge.title = count + ' unresolved comment' + (count > 1 ? 's' : '');
    } else if (badge) {
      badge.remove();
    }
  });
}

/* ── Tree-level comment badges (bubble up through collapsed ancestors) ── */
/* Debounce window so a burst of SSE task: events triggers exactly one
   refresh (see the htmx:sseBeforeMessage handler above). */
var COMMENT_BADGE_DEBOUNCE_MS = 150;
var _commentBadgeRefreshTimer = null;
function scheduleTreeCommentBadgeRefresh() {
  clearTimeout(_commentBadgeRefreshTimer);
  _commentBadgeRefreshTimer = setTimeout(updateTreeCommentBadges, COMMENT_BADGE_DEBOUNCE_MS);
}

function updateTreeCommentBadges() {
  var wt = ACTIVE_WT;
  fetch(wtUrl('/api/comments/summary'))
    .then(function(resp) { return resp.ok ? resp.json() : {}; })
    .then(function(summary) {
      if (wt !== ACTIVE_WT) return;
      /* Build a map: target task-row element -> aggregated count */
      var targetCounts = new Map();

      for (var taskPath in summary) {
        var count = summary[taskPath];
        if (count <= 0) continue;

        var node = document.querySelector('.task-node[data-path="' + taskPath + '"]');
        if (!node) {
          /* Node not in DOM (lazy-loaded children). Walk up path segments
             until we find an ancestor that IS rendered. */
          var parts = taskPath.split('/');
          while (parts.length > 1 && !node) {
            parts.pop();
            node = document.querySelector('.task-node[data-path="' + parts.join('/') + '"]');
          }
          if (!node) continue;
        }

        /* Walk up ancestors: if an ancestor's children container is hidden,
           the current node isn't visible — bubble the badge to that ancestor.
           Stop as soon as we reach an ancestor whose children are shown. */
        var target = node;
        var parent = node.parentElement;
        while (parent) {
          var ancestorNode = parent.closest('.task-node');
          if (!ancestorNode) break;
          var ancestorChildren = ancestorNode.querySelector(':scope > .task-children');
          if (ancestorChildren && ancestorChildren.style.display === 'none') {
            target = ancestorNode;
          } else {
            break;
          }
          parent = ancestorNode.parentElement;
        }

        var targetRow = target.querySelector(':scope > .task-row');
        if (!targetRow) continue;

        var prev = targetCounts.get(targetRow) || 0;
        targetCounts.set(targetRow, prev + count);
      }

      /* Swap old badges for new in one synchronous pass — clearing only now,
         with the replacement set already computed, means existing badges
         never disappear while the fetch is in flight (no flicker window). */
      document.querySelectorAll('.tree-comment-badge').forEach(function(b) { b.remove(); });

      /* Keep unresolved comments beside the task status. */
      targetCounts.forEach(function(count, row) {
        var badge = document.createElement('span');
        badge.className = 'tree-comment-badge';
        badge.textContent = count;
        badge.title = count + ' unresolved comment' + (count > 1 ? 's' : '');
        var anchor = row.querySelector('.badge');
        if (anchor && anchor.nextSibling) {
          row.insertBefore(badge, anchor.nextSibling);
        } else if (anchor) {
          anchor.after(badge);
        } else {
          row.appendChild(badge);
        }
      });
    });
}

function _dismissActiveEdit() {
  /* Close the currently-open comment editor if any.
     Auto-saves if content changed, otherwise cancels.
     Does NOT call loadComments — caller can safely set up a new editor on any task. */
  if (!_activeCommentEdit) return;
  var prev = _activeCommentEdit;
  _activeCommentEdit = null;
  var newBody = prev.textarea.value.trim();
  var changed = newBody && newBody !== prev.originalText;
  /* Restore DOM: show original body + actions, remove textarea + controls */
  prev.bodyEl.textContent = changed ? newBody : prev.originalText;
  prev.bodyEl.style.display = '';
  prev.controls.remove();
  prev.textarea.remove();
  prev.actionsDiv.style.display = '';
  /* Fire-and-forget API save if content changed */
  if (changed) {
    _commentEditPaths[prev.taskPath] = Date.now();
    fetch(prev.url, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ body: newBody })
    }).then(reportCommentRefusal);
  }
}

function startEditComment(item, bodyEl, comment, taskPath) {
  /* Single-edit mode: close any already-open editor first */
  _dismissActiveEdit();
  var url = wtUrl('/api/task/' + taskPath + '/comment/' + comment.id);

  /* Replace body text with an editable textarea + Save/Cancel */
  var originalText = comment.body;
  var actionsDiv = item.querySelector('div:last-child'); /* Edit/Resolve/Delete container */
  actionsDiv.style.display = 'none';

  var ta = document.createElement('textarea');
  ta.value = originalText;
  ta.classList.add('comment-edit-textarea');

  var controls = document.createElement('div');
  controls.classList.add('comment-actions');

  var saveBtn = document.createElement('button');
  saveBtn.textContent = 'Save';
  saveBtn.classList.add('comment-edit-btn');

  var cancelBtn = document.createElement('button');
  cancelBtn.textContent = 'Cancel';
  cancelBtn.classList.add('comment-edit-btn', 'btn-secondary');

  function saveEdit() {
    _activeCommentEdit = null;
    var newBody = ta.value.trim();
    if (!newBody || newBody === originalText) { cancelEdit(); return; }
    _commentEditPaths[taskPath] = Date.now();
    fetch(url, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ body: newBody })
    }).then(function(resp) {
      reportCommentRefusal(resp);
      if (resp.ok && item.isConnected) loadComments(taskPath);
    });
  }

  function cancelEdit() {
    _activeCommentEdit = null;
    bodyEl.textContent = originalText;
    bodyEl.style.display = '';
    controls.remove();
    ta.remove();
    actionsDiv.style.display = '';
  }

  saveBtn.onclick = saveEdit;
  cancelBtn.onclick = cancelEdit;

  ta.addEventListener('keydown', function(e) {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      saveEdit();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      cancelEdit();
    }
  });

  controls.appendChild(saveBtn);
  controls.appendChild(cancelBtn);

  bodyEl.style.display = 'none';
  bodyEl.parentNode.insertBefore(ta, bodyEl.nextSibling);
  ta.parentNode.insertBefore(controls, ta.nextSibling);
  ta.focus();
  ta.selectionStart = ta.selectionEnd = ta.value.length;

  _activeCommentEdit = {
    textarea: ta, controls: controls,
    bodyEl: bodyEl, actionsDiv: actionsDiv, originalText: originalText,
    taskPath: taskPath, url: url
  };
}

function resolveComment(taskPath, commentId) {
  _commentEditPaths[taskPath] = Date.now();
  fetch(wtUrl('/api/task/' + taskPath + '/comment/' + commentId), { method: 'PATCH' })
    .then(function(resp) { reportCommentRefusal(resp); if (resp.ok) loadComments(taskPath); });
}

function deleteComment(taskPath, commentId) {
  _commentEditPaths[taskPath] = Date.now();
  fetch(wtUrl('/api/task/' + taskPath + '/comment/' + commentId), { method: 'DELETE' })
    .then(function(resp) { reportCommentRefusal(resp); if (resp.ok) loadComments(taskPath); });
}

/* ── Page load: populate the sidebar, then start the hash router ──
   The nav rows must exist before initRouter's first setActive so the active
   highlight lands on a real row (deep hashes still lazy-load their ancestors
   inside updateSidebar). Sidebar load is awaited but best-effort. */
document.addEventListener('DOMContentLoaded', async function() {
  initReproReader();
  initReaderHistory();
  initSidebarChrome();    /* pin/resize/drawer chrome — pure presentation */
  initSidebarEvents();
  initTreeKeyboard();      /* roving-tabindex keyboard nav on #nav-tree */
  await loadNavTree();
  initRouter();
  initWorkspaceControls();
  updateTreeCommentBadges();
});

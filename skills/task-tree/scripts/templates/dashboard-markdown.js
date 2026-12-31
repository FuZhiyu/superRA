/* Markdown rendering: fenced code, relative links and images, and references to
   tasks, steps and files in prose. */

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

/* Only Markdown headings at document level can start task folds. Consume
   the adjacent hint before it can become the next block's comment source. */
var outlineHeadingAttr = 'data-heading-' + Math.random().toString(36).slice(2);
md.core.ruler.push('task-headings', function(state) {
  if (!state.env.taskHeadings) return;
  var tokens = state.tokens;
  state.tokens = tokens.filter(function(token, i) {
    if (token.type === 'heading_open' && !token.level && /^#{3,6}$/.test(token.markup))
      token.attrSet(outlineHeadingAttr, 'open');
    if (token.type !== 'html_block' || token.level || token.content.trim() !== '<!-- superra:fold -->') return true;
    /* An ATX heading is an open, inline and close token. */
    var heading = tokens[i - 3];
    if (!heading || !heading.attrGet(outlineHeadingAttr) || heading.map[1] !== token.map[0]) return true;
    heading.attrSet(outlineHeadingAttr, 'fold');
    return false;
  });
});

/* The HTML of *text*, with a marker before each top-level block that holds its source up to the
   first blank line or list item, where the reader of a comment (`split_into_blocks`) ends a
   block. Rendering changes the text, so a comment is anchored to this. */
var blockSourceAttr = 'data-source-' + Math.random().toString(36).slice(2);
function renderWithSources(text, env) {
  var lines = text.split('\n');
  var tokens = md.parse(text, env).flatMap(function(token) {
    if (token.level || token.nesting < 0 || !token.map) return [token];
    var source = lines.slice(token.map[0], token.map[1]).join('\n').trim().split(/_list_open$/.test(token.type) ? '\n' : /\n\s*\n/)[0];
    return [{type: 'html_block', content: '<span ' + blockSourceAttr + '="' + escapeAttr(source) + '"></span>'}, token];
  });
  return md.renderer.render(tokens, md.options, env);
}
/* Take the markers out again. The first of several belongs to the element that follows them. */
function takeBlockSources(container) {
  var sources = new Map(), source = null;
  Array.from(container.children).forEach(function(child) {
    if (child.hasAttribute(blockSourceAttr)) source = source === null ? child.getAttribute(blockSourceAttr) : source;
    else { if (source) sources.set(child, source); source = null; }
  });
  container.querySelectorAll('[' + blockSourceAttr + ']').forEach(function(marker) { marker.remove(); });
  return sources;
}

function headingSlug(text) {
  return text.trim().toLowerCase().replace(/[^\p{L}\p{N}\s_-]/gu, '').replace(/\s+/g, '-');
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
 * - Other relative file paths -> the repository or the reading pane; plain text in an export with neither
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
  var commentable = sectionName && !window.STANDALONE;
  var env = {taskHeadings: !!sectionName};
  var html = DOMPurify.sanitize(commentable ? renderWithSources(text, env) : md.render(text, env), { ADD_ATTR: ['style', 'class'] });
  var container = document.createElement('div');
  container.innerHTML = html;
  var sources = commentable && takeBlockSources(container);
  /* Embed slots come only from placeEmbed below, never from authored markup. */
  container.querySelectorAll('.artifact-embed, [data-embed-state], [data-embed-file]').forEach(function(el) {
    el.classList.remove('artifact-embed');
    el.removeAttribute('data-embed-state');
    el.removeAttribute('data-embed-file');
  });

  /* Base directory for resolving relative paths within a task, derived from the
     resolved task root (any --root, not just `superRA`). Two bases:
     - taskDirRel: the task's dir relative to the resolved root (`taskPath/`),
       prepended to the root's name for the reading pane.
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
     below the repo root keeps its `docs/...` prefix); /files/ keeps ROOT_PREFIX. */
  var repoRootRel = REPO_ROOT_PREFIX ? REPO_ROOT_PREFIX + '/' : '';
  var repoLinkPrefix = repoRootRel + contentDirRel;
  /* A project file in the reading pane resolves against its own folder under
     the project root, and none of its links name a task. */
  var projectDir = contentBase && contentBase.projectDir;
  if (projectDir != null) {
    contentDirRel = projectDir ? projectDir + '/' : '';
    rootRel = repoRootRel = '';
    repoPathPrefix = repoLinkPrefix = contentDirRel;
  }
  /* A scoped export rebases task paths, but graph file paths stay project-relative. */
  var graphRootRel = window.STANDALONE && RESOLVED_ROOT.startsWith(PROJECT_ROOT + '/')
    ? RESOLVED_ROOT.slice(PROJECT_ROOT.length + 1) + '/' : rootRel;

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
    var fragment = !window.DOC_MODE && href && href.includes('#') ? href.slice(href.indexOf('#') + 1) : '';
    var anchor = fragment ? '?anchor=' + encodeURIComponent(decodePathHref(fragment)) : '';
    if (!sourceFile && sectionName && anchor && href.startsWith('#') && !href.startsWith('#/')) {
      a.setAttribute('href', '#/' + taskPath + anchor);
      a.classList.add('task-link');
      return;
    }
    if (href && isRelativeResource(href) && !href.startsWith('#')) {
      var internal = projectDir == null ? resolveInternalTaskPath(href, taskPath, contentBaseDir) : null;
      if (internal !== null) {
        a.setAttribute('href', '#/' + internal + anchor);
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
        /* Preserve the original destination for modified clicks. */
        if (!window.DOC_MODE && !/[?#]/.test(href) && !a.querySelector('img')) {
          a.dataset.refPath = normalizeProjectPath(graphRootRel + contentDirRel + decodePathHref(href));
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
          /* An export cannot reach a file it does not hold: the words stay, as
             plain text. One the graph declares opens its record (setProseFileState). */
          a.removeAttribute('href');
          a.removeAttribute('target');
          if (_reproData) setProseFileState(a);
          return;
        }
        a.setAttribute('target', '_blank');
      }
    }
  });

  /* A picture opens its own page: the record that names what made it when the
     graph declares the file, else the page that shows it. An authored link around
     the picture keeps its destination. */
  if (!window.DOC_MODE) container.querySelectorAll('img[src]').forEach(function(img) {
    var src = img.getAttribute('src');
    if (!src || !isRelativeResource(src) || img.closest('a')) return;
    var attachment = projectDir == null ? resolveArtifactRelativePath(artifactPath || '', src) : '';
    var path = normalizeProjectPath(graphRootRel + contentDirRel + decodePathHref(src.replace(/[?#].*$/, '')));
    var a = document.createElement('a');
    a.className = 'figure-link';
    a.dataset.figure = path;
    if (attachment || !window.STANDALONE) linkReaderFile(a, taskPath, attachment || '/' + path, attachment || path);
    a.removeAttribute('data-peek');  // the picture is already in view
    img.replaceWith(a);
    a.appendChild(img);
    if (_reproData) setFigureRecord(a); else proseSteps = true;
  });

  /* Rewrite relative image sources. In server mode they resolve via the /files/
     route; in standalone mode there is no server, so resolve them relative to
     the dashboard file (STANDALONE_TREE_DIR points at the embedded task tree)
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
          var rel = taskPath ? STANDALONE_TREE_DIR + taskPath + '/' + src : STANDALONE_TREE_DIR + src;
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
        if (commentable) {
          if (sources.has(child)) wrapper.dataset.source = sources.get(child);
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
    a.innerHTML = reproRefLead('');
  } else {
    a.dataset.refTask = key;
    a.innerHTML = reproRefLead(reproTaskMark(), 'task');
  }
  a.appendChild(label);
  updateProseRecord(a);
}
function updateProseRecord(a) {
  var label = a.querySelector('.ref-name[data-auto-title]');
  if (a.dataset.refStep) {
    var name = a.dataset.refStep, index = workspaceStepIndex(), step = index?.byName[name];
    var state = index?.state[name] || 'unknown';
    a.dataset.state = state;
    var check = step?.kind === 'check';
    /* The kind stays out until the step data says which it is. */
    a.querySelector('.ref-lead').outerHTML = reproRefLead(reproStepMark(state, check), step && (check ? 'check' : 'step'));
    a.classList.toggle('is-check', check);
    if (label) label.textContent = workspaceStepLabel(name);
    setRecordNote(a, 'step', name, [reproStepNote(name, a.querySelector('.ref-name').textContent), step?.description].filter(Boolean).join(' · '));
    a.classList.toggle('has-title', !!(label && step?.title));
  } else {
    var path = a.dataset.refTask, status = reproTaskStatus(path), title = workspaceTaskTitle(path);
    a.dataset.status = status;
    if (label) label.textContent = title;
    setRecordNote(a, 'task', path, reproTaskNote(path, a.querySelector('.ref-name').textContent));
  }
}
/* The declared file at a project path, or behind a logical variable that resolves
   to it. An ambiguous alias is none. */
function reproFileAt(path) {
  var files = reproFiles();
  if (!files) return null;
  var resolved = _reproFilesMemo.resolved;
  return files[path] || (resolved.has(path) ? resolved.get(path) : resolved.get(PROJECT_ROOT + '/' + path));
}
function reproFileHref(f) {
  return '#/' + activePath + '?repro=' + encodeURIComponent(JSON.stringify({ layout: 'tree', file: f.logical }));
}
function setFigureRecord(a) {
  var f = reproFileAt(a.dataset.figure);
  if (f) {
    a.dataset.refFile = f.logical;
    if (!a.hasAttribute('href')) a.href = reproFileHref(f);
  } else delete a.dataset.refFile;
  if (a.hasAttribute('href')) a.title = 'Open ' + a.dataset.figure.split('/').pop();
}
function setProseFileState(a) {
  if (!reproFiles()) return;
  var f = reproFileAt(a.dataset.refPath);
  if (a.dataset.refFile) {
    var label = a.querySelector(':scope > .ref-name');
    if (label) a.replaceChildren(...label.childNodes);
    a.classList.remove('ref', 'ref-file');
    delete a.dataset.refFile;
    delete a.dataset.state;
    if (a.dataset.refTitle) a.title = a.dataset.refTitle;
    else a.removeAttribute('title');
    if (a.dataset.refRecord) { delete a.dataset.refRecord; a.removeAttribute('href'); }
  }
  if (!f) return;
  var state = reproFileState(f.logical), content = proseRefLabel(a);
  a.dataset.refTitle = a.title;
  a.title = [reproFileNote(f, state), a.title].filter(Boolean).join(' · ');
  a.dataset.refFile = f.logical;
  if (!a.hasAttribute('href')) {
    a.dataset.refRecord = '';
    a.href = reproFileHref(f);
  }
  a.dataset.state = state.state;
  a.classList.add('ref', 'ref-file');
  a.insertAdjacentHTML('afterbegin', reproRefLead(reproFileTypeTag(f.type, state.state, 'ref-mark', state.cloud)));
  a.appendChild(content);
  a.insertAdjacentHTML('beforeend', reproFileTags(state));
}
function refreshProseRefs() {
  document.querySelectorAll('a.ref-step[data-ref-step]').forEach(updateProseRecord);
  refreshTaskReferences();
  document.querySelectorAll('a[data-ref-path]').forEach(setProseFileState);
  document.querySelectorAll('a[data-figure]').forEach(setFigureRecord);
}

/* ── Equation references ──
   "(3)" or "equation (3)" in the text links to the display equation of the same page
   that carries \tag{3}. The words stay plain where no equation or two have the tag, where
   the text places the number elsewhere ("(3) of the demand page"), and after "column" or in
   a table heading, where (1) numbers a regression. */
var EQUATION_ANCHOR = 'eq-';
var EQUATION_MENTION = /(?:\b(?:equations?|eqs?\.?|eqns?\.?)\s*)?\(([^()]{1,24})\)/gi;
var NOT_HERE_BEFORE = /\b(?:col(?:umn)?s?\.?|(?:page|paper),?)\s*$/i;
var NOT_HERE_AFTER = /^\s+(?:of|in|on)\s+(?:the|that)\s+(?:[\p{L}\p{N}’'–-]+\s+)?(?:page|paper|task)\b/iu;
function equationKey(text) {
  return text.replace(/[\u{200b}\s]/gu, '').replace(/[′’]/g, "'");
}
/* The display equations under *root* by tag; null for a tag that two of them carry. */
function equationsByTag(root) {
  var found = new Map();
  root.querySelectorAll('.katex-display .tag .mord.text').forEach(function(label) {
    if (label.parentElement.closest('.mord.text')) return;  // words inside the tag itself
    var key = equationKey(label.textContent).replace(/^\((.*)\)$/, '$1');
    found.set(key, found.has(key) ? null : label.closest('section'));
  });
  return found;
}
function equationAtAnchor(root, anchor) {
  return anchor.startsWith(EQUATION_ANCHOR) ? equationsByTag(root).get(anchor.slice(EQUATION_ANCHOR.length)) : null;
}
/* Link the mentions under *root*; *link*(a, hash) sets the destination on this page.
   A link the author wrote to an equation of this or another task gets the same preview. */
function linkEquations(root, link) {
  var equations = equationsByTag(root), texts = [];
  root.querySelectorAll('.rendered-md').forEach(function(body) {
    var walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
    while (equations.size && walker.nextNode()) {
      var text = walker.currentNode;
      if (text.data.includes('(') && !text.parentElement.closest('a, button, code, pre, th, script, svg, .katex, .repro-steps')) texts.push(text);
    }
  });
  texts.forEach(function(node) {
    var text = node.data, end = 0, elsewhere = false, parts = [];
    for (var m of text.matchAll(EQUATION_MENTION)) {
      var before = text.slice(end, m.index), key = equationKey(m[1]);
      elsewhere = NOT_HERE_BEFORE.test(before) || elsewhere && /^[\s,–—-]*(?:and|or|to)?\s*$/.test(before);
      if (elsewhere || NOT_HERE_AFTER.test(text.slice(m.index + m[0].length)) || /[\p{L}\p{N}]$/u.test(before) || !equations.get(key)) {
        parts.push(before + m[0]);
      } else {
        var a = document.createElement('a');
        a.textContent = m[0];
        link(a, '#' + EQUATION_ANCHOR + key);
        parts.push(before, a);
      }
      end = m.index + m[0].length;
    }
    if (parts.some(function(part) { return part.nodeType; })) node.replaceWith(...parts, text.slice(end));
  });
  root.querySelectorAll('.rendered-md a[href*="anchor=' + EQUATION_ANCHOR + '"]').forEach(function(a) {
    var href = a.getAttribute('href'), owner = href.slice(2).split('?')[0], params = readerParams(href);
    var file = params.get('attachment') || (params.has('file') ? '/' + params.get('file') : '');
    if (owner !== activePath || file !== activeArtifactPath) {
      if (file) return;  // another file keeps its own preview
      a.dataset.equationTask = owner;
    }
    a.dataset.equation = params.get('anchor').slice(EQUATION_ANCHOR.length);
    a.dataset.peek = href;
  });
}
/* An equation of another task. Only the display equations of its text are rendered. */
async function equationInTask(path, key, signal) {
  var resp = await fetch(wtUrl('/node/' + path), {signal: signal});
  if (!resp.ok) throw new Error('Could not load this task.');
  var page = new DOMParser().parseFromString(await resp.text(), 'text/html'), body = document.createElement('div');
  var tokens = Array.from(page.querySelectorAll('script[type="text/x-markdown"]')).flatMap(function(source) {
    return md.parse(source.textContent, {}).flatMap(function(token) { return [token].concat(token.children || []); });
  }).filter(function(token) { return /^math_(block|inline_double)/.test(token.type); });
  body.innerHTML = renderMarkdown(tokens.map(function(token) { return '$$\n' + token.content.trim() + '\n$$'; }).join('\n\n'), null, path);
  return equationsByTag(body).get(key);
}

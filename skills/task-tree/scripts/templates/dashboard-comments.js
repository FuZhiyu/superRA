/* ── Comment UI functions ── */

function commentBlocks(taskNode, section) {
  return Array.from(taskNode.querySelectorAll('.commentable-block[data-section="' + CSS.escape(section) + '"]'));
}
/* The start of a block's source: 60 characters, or more if another block holds the same. */
function commentPreview(block, blocks) {
  var source = block.dataset.source, end = 60;
  if (!source) {
    var content = block.querySelector('p, ul, ol, pre, blockquote, table, h1, h2, h3, h4, h5, h6');
    return content ? content.textContent.substring(0, 60) : '';
  }
  while (end < source.length && blocks.some(b => b !== block && (b.dataset.source || '').includes(source.slice(0, end)))) end += 60;
  return source.slice(0, end);
}
/* The block of a comment: the nearest to its saved number that holds the saved text, as
   `_reanchor` finds it for the agent. Older comments saved the start of the rendered text. */
function commentBlock(taskNode, anchor) {
  var preview = anchor.text_preview.trim(), away = b => Math.abs(b.dataset.block - anchor.block_index);
  return commentBlocks(taskNode, anchor.section).sort((a, b) => away(a) - away(b))
    .find(b => (b.dataset.source || '').includes(preview) || b.textContent.includes(preview));
}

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
    var taskNode = block.closest('.task-node');
    var textPreview = commentPreview(block, commentBlocks(taskNode, section));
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
  if (!window.DOC_MODE) form.insertAdjacentHTML('beforeend', '<p class="comment-meta">The agent receives your comment with your next message.</p>');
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

      /* Group comments by block */
      var grouped = {};
      var orphaned = [];
      for (var i = 0; i < comments.length; i++) {
        var c = comments[i];
        var block = commentBlock(taskNode, c.anchor);
        if (block) {
          var key = c.anchor.section + '::' + block.dataset.block;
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
   refresh (see the htmx:sseBeforeMessage handler in dashboard-live.js). */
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

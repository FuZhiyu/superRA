/* The live reader, export and documentation site share one outline. Only task
   files participate. The server owns level two; markdown-it marks level three
   through six. On a documentation page, level two stays open and the page title
   stands in for Objective, whose own heading is hidden there. */
var taskOutline = initTaskOutline();

function initTaskOutline() {
  const pane = document.getElementById('task-preview');
  const host = document.getElementById('active-node');
  const bar = pane.querySelector('.reader-topline');
  const trigger = bar.querySelector('.ro-trigger');
  const tray = bar.querySelector('.ro-tray');
  const pin = tray.querySelector('.ro-pin');
  const list = tray.querySelector('.ro-items');
  const sheet = pane.querySelector('.ro-sheet');
  /* landing: where a jump or an edit left the reader. hold: keep it there while the page changes height. */
  let card, entries = [], current, landing, passage;
  let mode, frame, paneWidth, paneHeight, hostHeight;
  const base = 'superra:outline:' + location.pathname + ':';
  const memory = new Map();
  function read(key) {
    if (memory.has(key)) return memory.get(key);
    try { return sessionStorage.getItem(key); } catch { return null; }
  }
  function save(key, value) {
    memory.set(key, value);
    try { sessionStorage.setItem(key, value); } catch {}
  }

  function make(tag, cls) {
    const el = document.createElement(tag);
    el.className = cls;
    if (tag === 'button') el.type = 'button';
    return el;
  }

  function labelOf(heading) {
    const copy = heading.cloneNode(true);
    copy.querySelectorAll('.katex-html').forEach(el => el.remove());
    /* After sanitizing MathML, the TeX annotation can be a bare text
       node following the visual expression. Read exactly one copy. */
    copy.querySelectorAll('.katex-mathml').forEach(el => {
      const tex = el.querySelector('annotation') || el.querySelector('math')?.lastChild;
      el.replaceWith(tex?.textContent || el.textContent);
    });
    copy.querySelectorAll('img').forEach(img => img.replaceWith(img.alt));
    return copy.textContent.replace(/\s+/g, ' ').trim();
  }

  /* A row always navigates. Only the control in the text toggles a fold. */
  function add(parent, level, title, body, label) {
    const name = JSON.stringify([level, label]);
    const occurrence = parent.names.get(name) || 0;
    parent.names.set(name, occurrence + 1);
    const key = parent.key + JSON.stringify([level, label, occurrence]);
    if (!parent.list) {
      parent.list = document.createElement('ol');
      parent.item.append(parent.list);
    }
    const item = document.createElement('li');
    const row = make('button', 'ro-link');
    row.classList.toggle('ro-top', level === 2);
    row.style.setProperty('--indent', parent.depth + 1);
    row.textContent = label;
    item.append(row);
    parent.list.append(item);
    const entry = {level, title, body, label, item, row, key, names:new Map(), depth:parent.depth + 1,
      parent:level === 2 ? null : parent};
    entries.push(entry);
    row.onclick = () => jump(entry);
    title.tabIndex = title.matches('button') ? 0 : -1;
    title.setAttribute('aria-label', label);
    body.id = 'ro-part-' + entries.length;
    return entry;
  }

  /* Group the already sanitized, anchored blocks in source order. Move
     whole nodes so a comment, source declaration or embed stays intact. */
  function section(wrapper, root) {
    const header = wrapper.querySelector(':scope > .section-toggle');
    const body = wrapper.querySelector(':scope > .section-content');
    let title = header, label = wrapper.dataset.section;
    if (!window.DOC_MODE) {
      title = make('button', 'section-toggle');
      title.append(...header.childNodes);
      header.replaceWith(title);
    } else if (label === 'Objective') {
      title = host.querySelector('.active-node-title');
      label = title.textContent;
    }
    const major = add(root, 2, title, body, label);
    if (!window.DOC_MODE) major.toggle = title;
    const mdBody = body.querySelector('.rendered-md');
    const stack = [major];
    for (const block of [...mdBody.childNodes]) {
      const h = block.classList?.contains('commentable-block') &&
        block.querySelector(':scope > [' + outlineHeadingAttr + ']');
      if (h) {
        const level = Number(h.tagName[1]);
        while (stack.at(-1).level >= level) stack.pop();
        const parent = stack.at(-1);
        const label = labelOf(h);
        const folded = h.getAttribute(outlineHeadingAttr) === 'fold';
        h.removeAttribute(outlineHeadingAttr);
        if (label) {
          const group = make('div', 'ro-branch');
          const content = make('div', 'ro-body');
          if (parent === major) block.before(group);
          else parent.body.append(group);
          group.append(block, content);
          const child = add(parent, level, h, content, label);
          child.folded = folded;
          stack.push(child);
          continue;
        }
      }
      if (stack.length > 1) stack.at(-1).body.append(block);
    }
  }

  function wire(entry) {
    const {title, body} = entry;
    if (!entry.parent && !entry.toggle) return;
    if (entry.parent) {
      if (!body.childElementCount && !body.textContent.trim()) {
        body.remove();
        return;
      }
      const words = make('span', 'ro-words');
      words.append(...title.childNodes);
      entry.toggle = make('button', 'ro-caret');
      entry.toggle.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7"/></svg>';
      title.classList.add('ro-heading');
      title.append(entry.toggle, words);
    }
    entry.toggle.setAttribute('aria-controls', body.id);
    title.addEventListener('click', event => {
      if (event.target.closest('a, input, [role=button], .ro-comment, button:not(.ro-caret, .section-toggle)')) return;
      if (!event.target.closest('button') && getSelection()?.toString()) return;
      setOpen(entry, !entry.open, true);
    });
    const saved = read(entry.key);
    setOpen(entry, saved ? saved === 'open' : !entry.folded, false);
  }

  function setOpen(entry, open, remember) {
    const {body, toggle, row, label} = entry;
    if (!toggle || entry.open === open) return;
    entry.open = open;
    if (entry.parent) {
      body.hidden = !open;
      toggle.title = (open ? 'Fold ' : 'Expand ') + label;
      toggle.setAttribute('aria-label', toggle.title);
    } else {
      toggle.querySelector('.section-icon').classList.toggle('expanded', open);
      toggle.querySelector('.section-preview').hidden = open;
      body.inert = !open;
      if (!remember) {
        body.classList.toggle('open', open);
        body.classList.toggle('uncapped', open);
      } else if (open) {
        body.classList.add('open');
        uncapAfterTransition(body);
      } else recapForCollapse(body);
    }
    toggle.setAttribute('aria-expanded', String(open));
    row.classList.toggle('ro-closed', !open);
    row.setAttribute('aria-label', label + (open ? '' : ', folded'));
    if (remember) {
      save(entry.key, open ? 'open' : 'closed');
      landing = null;
      scheduleEmbedWatch();
      schedule();
    }
  }

  /* Once the heading is offscreen, anchor the block being read. Sample
     just above and below the middle too, for the gap between paragraphs. The
     block can belong to the next section, whose heading is not at the top yet. */
  function readingPosition({title}) {
    const box = pane.getBoundingClientRect();
    let el = title;
    if (!landing?.entry && title.getBoundingClientRect().bottom < box.top) {
      const column = host.getBoundingClientRect();
      const x = column.left + column.width / 2, y = (bar.getBoundingClientRect().bottom + box.bottom) / 2;
      for (const dy of [0, -12, 12]) {
        const block = document.elementsFromPoint(x, y + dy).find(e =>
          e.classList.contains('commentable-block') && card.contains(e));
        if (block) { el = block; break; }
      }
    }
    return {el, offset:el.getBoundingClientRect().top - box.top};
  }

  /* Live replacement discards the nodes. Match the heading by its fold
     key, and the paragraph by the same source anchor used for comments. */
  function savePlace() {
    if (!current || mode === 'none' || !pane.scrollTop) return;
    const {key, title} = current;
    const {el, offset} = readingPosition(current);
    const {section, block, source} = el.dataset;
    const headingOffset = title.getBoundingClientRect().top - pane.getBoundingClientRect().top;
    const selected = landing?.entry === current;
    return () => {
      const entry = entries.find(e => e.key === key);
      if (!entry || entry.title.closest('[hidden], [inert]')) return;
      const match = source && commentBlock(card, {section, block_index:block, text_preview:source});
      const anchor = match && !match.closest('[hidden], [inert]') ? {el:match, offset} : {el:entry.title, offset:headingOffset};
      restoreReaderAnchor(anchor);
      landing = {...anchor, entry:selected ? entry : null, top:pane.scrollTop, hold:true};
    };
  }

  function mount(next) {
    card = next;
    entries = [];
    current = landing = passage = null;
    list.replaceChildren();
    if (card) {
      const root = {key:base + JSON.stringify([card._wt, card.dataset.path]), names:new Map(), depth:-1, list};
      card.querySelectorAll(':scope > [data-section]').forEach(wrapper => section(wrapper, root));
      entries.forEach(wire);
    }
    layout(true);
    schedule();
  }

  /* Reveal the shortest path to a direct link, step, comment or search hit.
     Siblings and a reopened heading's own children keep their choices. */
  function reveal(target) {
    if (!card?.contains(target)) return;
    for (const e of entries) {
      if (e.title === target || e.body.contains(target)) {
        setOpen(e, true, true);
        if (!e.parent) e.body.classList.add('uncapped');
      }
    }
  }

  function align(dest) {
    pane.scrollTop += dest.getBoundingClientRect().top - bar.getBoundingClientRect().bottom - 14;
  }

  function jump(entry, target = entry?.title) {
    if (mode !== 'rail') show(false);
    if (target) reveal(target);
    const dest = target || host.querySelector('.active-node-title');
    if (!dest) return;
    if (target) align(dest);
    else pane.scrollTop = 0;
    landing = target ? {entry, el:dest, top:pane.scrollTop, hold:true} : null;
    select(entry || entries[0]);
    if (target && !entry) dest.tabIndex = -1;
    dest.focus({preventScroll:true});
    if (target) {
      dest.classList.add('ro-arrival');
      setTimeout(() => dest.classList.remove('ro-arrival'), 1000);
    }
    schedule();
  }

  function jumpToSection(path, name) {
    if (card?.dataset.path !== path) return;
    const entry = entries.find(e => e.level === 2 && e.label === name);
    if (entry) jump(entry);
  }

  function link(anchor) {
    const wanted = anchor.toLowerCase();
    const used = new Set();
    for (const entry of entries) {
      const stem = headingSlug(entry.label);
      let slug = stem, i = 1;
      while (used.has(slug)) slug = stem + '-' + i++;
      used.add(slug);
      if (slug === wanted) return jump(entry);
    }
    const equation = card && equationAtAnchor(card, anchor);
    if (equation) jump(null, equation);
  }

  function find(query) {
    if (!query || !card) return;
    const contains = text => text.toLowerCase().replace(/\s+/g, ' ').includes(query);
    /* Display math renders as a standalone section without a comment wrapper. */
    const targets = '.section-label, .commentable-block, :is(.rendered-md, .ro-body) > section';
    for (const block of card.querySelectorAll(targets)) {
      if (block.matches('.section-label')) {
        const major = contains(block.textContent) && entries.find(e => e.title.contains(block));
        if (major) return jump(major);
        continue;
      }
      const text = block.matches('section') ? block : block.querySelector(':scope > :not(.comment-gutter-btn)');
      if (!text || text.matches('pre') || !contains(text.textContent)) continue;
      const entry = entries.find(e => e.title === text);
      return jump(entry, text);
    }
  }

  /* A folded proof can hide a discussion. Its count jumps straight to the
     first unresolved comment, including through nested folds. */
  function comments() {
    for (const e of entries) {
      if (!e.parent || !e.toggle) continue;
      e.title.querySelector('.ro-comment')?.remove();
      const items = e.body.querySelectorAll('.comment-item:not(.comment-resolved)');
      if (!items.length) continue;
      const button = make('button', 'ro-comment section-comment-badge');
      button.textContent = items.length;
      button.title = items.length + ' unresolved comment' + (items.length === 1 ? '' : 's');
      button.setAttribute('aria-label', button.title + ' under ' + e.label);
      button.onclick = () => jump(null, items[0]);
      e.title.append(button);
    }
  }

  function keepRowVisible(entry) {
    if (!entry || tray.hidden) return;
    const r = entry.row.getBoundingClientRect(), b = list.getBoundingClientRect();
    if (r.top < b.top + 3 || r.bottom > b.bottom - 3)
      list.scrollTop += (r.top + r.bottom - b.top - b.bottom) / 2;
  }
  function select(entry) {
    /* During a reflow the same block can straddle the viewport center.
       Only pick another block once the reader has moved away from it. */
    if (!entry || !pane.scrollTop) passage = null;
    else if (current !== entry || !passage ||
             Math.abs(passage.el.getBoundingClientRect().top - pane.getBoundingClientRect().top - passage.offset) > 1)
      passage = readingPosition(entry);
    if (current === entry) return;
    current?.row.removeAttribute('aria-current');
    current = entry;
    if (!entry) return;
    entry.row.setAttribute('aria-current', 'location');
    if (!list.matches(':hover') && !list.contains(document.activeElement)) keepRowVisible(entry);
  }
  function trackPosition() {
    frame = 0;
    if (!card || !entries.length || mode === 'none') return;
    /* During a sidebar transition, and when a picture loads, scroll fires
       before ResizeObserver. Restore the place before choosing a new row. */
    if (pane.clientWidth !== paneWidth || pane.clientHeight !== paneHeight || host.offsetHeight !== hostHeight) return;
    if (landing) {
      /* Late font and toolbar layout can shorten the page at its end. */
      const top = Math.min(landing.top, pane.scrollHeight - pane.clientHeight);
      if (Math.abs(pane.scrollTop - top) > 1) landing = null;
      else if (landing.entry) return select(landing.entry);
    }
    const start = bar.getBoundingClientRect().bottom + 24;
    const end = pane.scrollTop > 0 && pane.scrollTop + pane.clientHeight >= pane.scrollHeight - 1;
    let active = entries[0];
    for (const e of entries) {
      if (e.title.closest('[hidden], [inert]')) continue;
      if (!end && e.title.getBoundingClientRect().top > start) break;
      active = e;
    }
    select(active);
  }
  function schedule() {
    if (!frame) frame = requestAnimationFrame(trackPosition);
  }

  /* Measure the pane, not the window. Resizing the task tree also changes
     how much of the reading column is available for a pinned outline. */
  let preference = read(base + 'pin');
  let dismissed = read(base + 'dismiss') === 'yes';
  function layout(reset = false, keepOpen = false) {
    const width = pane.clientWidth, height = pane.clientHeight;
    const available = card && entries.length >= 2 && width && !pane.classList.contains('step-reading')
      && !pane.querySelector('#repro-edge-detail:not(:empty)');
    const canPin = width >= 1050 && height >= 450 && !pane.closest('.dag-mode');
    const pinned = canPin && (preference ? preference === 'yes' : entries.length >= 5);
    const next = !available ? 'none' : pinned ? 'rail' : width < 580 || height < 360 ? 'sheet' : 'popover';
    const changed = mode !== next;
    const steady = !reset && available && mode !== 'none';
    const reflow = steady && (width !== paneWidth || height !== paneHeight);
    const grew = steady && host.offsetHeight !== hostHeight;
    hostHeight = host.offsetHeight;
    paneWidth = width;
    paneHeight = height;
    mode = next;
    pin.hidden = !canPin;
    pin.dataset.pinned = String(pinned);
    const caption = pinned ? 'Unpin' : 'Pin';
    if (pin.lastElementChild.textContent !== caption) pin.lastElementChild.textContent = caption;
    pin.setAttribute('aria-label', caption + ' contents');
    pin.title = pinned ? 'Float contents over the page' : 'Keep contents beside the text';
    pane.style.setProperty('--dag-reader-offset', (bar.offsetHeight - 8) + 'px');
    pane.style.setProperty('--ro-height', Math.max(110, height - bar.offsetHeight - 36) + 'px');
    if (changed || reset) show(keepOpen || (mode === 'rail' && !dismissed));
    /* Pictures and tables above a heading load after the jump to it, or after
       an edit, and would push it away. */
    if (!landing?.el.isConnected) landing = null;
    if (landing && (landing.hold ? reflow || grew : reflow && landing.entry)) {
      if (landing.offset === undefined) align(landing.el);
      else restoreReaderAnchor(landing);
      landing.top = pane.scrollTop;
    } else if (reflow && passage) restoreReaderAnchor(passage);
    schedule();
  }
  function show(visible, focus = false) {
    if (sheet.open && (!visible || mode !== 'sheet')) {
      sheet.close();
      bar.append(tray);
    }
    pane.classList.toggle('ro-wide', mode === 'rail' && visible);
    tray.classList.toggle('ro-floating', mode === 'popover');
    trigger.hidden = mode === 'none' || (mode === 'rail' && visible);
    trigger.setAttribute('aria-expanded', String(visible));
    tray.hidden = !visible;
    if (visible && mode === 'sheet' && !sheet.open) {
      sheet.append(tray);
      sheet.showModal();
    }
    if (visible) {
      keepRowVisible(current);
      if (focus) (current || entries[0]).row.focus({preventScroll:true});
    } else if (focus) trigger.focus({preventScroll:true});
  }
  function keepPlace(change) {
    const anchor = current && pane.scrollTop ? readingPosition(current) : readerAnchor();
    change();
    restoreReaderAnchor(anchor);
    if (landing) landing.top = pane.scrollTop;
  }
  function toggle(visible) {
    if (mode !== 'rail') return show(visible, true);
    dismissed = !visible;
    save(base + 'dismiss', dismissed ? 'yes' : 'no');
    keepPlace(() => show(visible, true));
  }
  trigger.onclick = () => toggle(tray.hidden);
  pin.onclick = () => {
    preference = mode === 'rail' ? 'no' : 'yes';
    dismissed = false;
    save(base + 'pin', preference);
    save(base + 'dismiss', 'no');
    keepPlace(() => layout(true, true));
    pin.focus({preventScroll:true});
  };
  tray.querySelector('.ro-close').onclick = () => toggle(false);
  tray.querySelector('.ro-top-link').onclick = () => jump(null);
  function outside(event) {
    if (mode === 'popover' && !tray.hidden && !tray.contains(event.target) && !trigger.contains(event.target)) show(false);
  }
  document.addEventListener('pointerdown', outside);
  document.addEventListener('focusin', outside);
  document.addEventListener('keydown', event => {
    if (tray.hidden) return;
    if (event.key === 'Escape' && (mode !== 'rail' || tray.contains(event.target))) {
      event.stopImmediatePropagation();
      event.preventDefault();
      toggle(false);
    }
    if (!list.contains(event.target)) return;
    const i = entries.findIndex(e => e.row === event.target);
    const index = {ArrowDown:i+1, ArrowUp:i-1, Home:0, End:entries.length-1}[event.key];
    if (typeof index !== 'number') return;
    event.preventDefault();
    event.stopImmediatePropagation();
    const next = entries[Math.max(0, Math.min(entries.length - 1, index))];
    next.row.focus({preventScroll:true});
    keepRowVisible(next);
  }, true);
  sheet.oncancel = event => { event.preventDefault(); toggle(false); };
  sheet.onclick = event => { if (event.target === sheet) toggle(false); };
  pane.addEventListener('scroll', schedule, {passive:true});
  /* From the reader's first move on, what opens or loads no longer moves the page. */
  function release() { if (landing) landing.hold = false; }
  for (const move of ['pointerdown', 'wheel', 'keydown'])
    pane.addEventListener(move, release, {capture:true, passive:true});
  /* A press inside an interactive exhibit reaches this page only as a loss of focus. */
  window.addEventListener('blur', () => { if (document.activeElement?.tagName === 'IFRAME') release(); });
  const resize = new ResizeObserver(() => layout());
  resize.observe(pane);
  resize.observe(bar);
  resize.observe(host);
  const views = new MutationObserver(() => layout());
  views.observe(pane, {attributes:true, attributeFilter:['class']});
  views.observe(document.getElementById('workspace'), {attributes:true, attributeFilter:['class']});
  views.observe(document.getElementById('repro-edge-detail'), {childList:true});
  new MutationObserver(() => {
    if (card && !card.isConnected) mount(null);
  }).observe(host, {childList:true});
  return {mount, savePlace, reveal, jumpToSection, link, find, comments};
}

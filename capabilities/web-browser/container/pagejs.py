"""The scripts that run inside a page.

They only look: which things can be clicked or typed into, which layer lies
on top, what the text says.  The one thing they write is an attribute
(`data-selu-ref`) on each element they list, so that the same element is
found again at the next call and no other is ever taken for it.
"""

REF_ATTRIBUTE = "data-selu-ref"

# One call per frame.  `opts`: { start, prefix, pictures }.
# Returns { next, url, title, elements, pictures, layers, covered, text, state }.
COLLECT = r"""
(opts) => {
  const ATTR = 'data-selu-ref';
  let counter = opts.start;
  const prefix = opts.prefix || '';
  const vw = window.innerWidth || 1, vh = window.innerHeight || 1;
  const norm = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const cut = (s, n) => (s.length > n ? s.slice(0, n - 1) + '…' : s);
  const CONSENT = /cookie|consent|gdpr|dsgvo|datenschutz|privacy|onetrust|usercentrics|didomi|borlabs|klaro|cmp[-_]?(box|wrapper|container|banner|ui)|cky-|truste|sp_message|iubenda|osano|tarteaucitron|cookiebot|complianz/i;
  const ROLES = new Set(['button', 'link', 'tab', 'menuitem', 'menuitemcheckbox', 'menuitemradio', 'checkbox',
    'radio', 'switch', 'option', 'combobox', 'textbox', 'searchbox', 'slider', 'spinbutton', 'treeitem']);

  const shadowText = [];
  function* walk(root) {
    const tw = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    let n;
    while ((n = tw.nextNode())) {
      yield n;
      if (n.shadowRoot) {
        // What a shadow root shows is not part of the body's text.
        const own = Array.from(n.shadowRoot.children).map((c) => c.innerText || '').join('\n').trim();
        if (own) shadowText.push(own);
        yield* walk(n.shadowRoot);
      }
    }
  }
  const up = (el) => el.parentElement || (el.getRootNode() && el.getRootNode().host) || null;
  const inside = (el, root) => {
    for (let p = el; p; p = up(p)) if (p === root) return true;
    return false;
  };
  function shown(el, cs, control) {
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return null;
    if (cs.display === 'none' || cs.visibility === 'hidden' || cs.visibility === 'collapse') return null;
    if (!control && parseFloat(cs.opacity) === 0) return null;
    return r;
  }
  function kindOf(el, cs) {
    const tag = el.localName;
    const role = (el.getAttribute('role') || '').toLowerCase();
    if (tag === 'a' || tag === 'area') return 'link';
    if (tag === 'button' || tag === 'summary') return 'button';
    if (tag === 'input') {
      const t = (el.getAttribute('type') || 'text').toLowerCase();
      if (t === 'hidden') return null;
      return ['button', 'submit', 'reset', 'image'].includes(t) ? 'button' : 'input';
    }
    if (tag === 'textarea') return 'textarea';
    if (tag === 'select') return 'select';
    if (ROLES.has(role)) {
      if (['textbox', 'searchbox', 'combobox', 'spinbutton'].includes(role)) return 'input';
      return role;
    }
    if (el.isContentEditable && !(el.parentElement && el.parentElement.isContentEditable)) return 'textarea';
    if (el.hasAttribute('onclick')) return 'clickable';
    const ti = el.getAttribute('tabindex');
    if (ti !== null && ti !== '-1') return 'clickable';
    if (cs.cursor === 'pointer') {
      const p = up(el);
      if (p && p.nodeType === 1 && getComputedStyle(p).cursor === 'pointer') return null;
      return 'clickable';
    }
    return null;
  }
  function labelOf(el, kind) {
    const tag = el.localName;
    let t = '';
    if (kind === 'input' || kind === 'textarea' || kind === 'select') {
      if (el.labels && el.labels.length) t = norm(el.labels[0].innerText);
      if (!t) t = norm(el.getAttribute('aria-label') || el.getAttribute('title') || '');
      const by = el.getAttribute('aria-labelledby');
      if (!t && by) t = norm(by.split(/\s+/).map((i) => (document.getElementById(i) || {}).innerText || '').join(' '));
      return cut(t, 80);
    }
    if (tag === 'input') t = norm(el.value || el.getAttribute('alt') || '');
    if (!t) t = norm(el.innerText);
    if (!t) t = norm(el.getAttribute('aria-label') || el.getAttribute('title') || '');
    if (!t) {
      const img = el.querySelector('img[alt]:not([alt=""])');
      if (img) t = norm(img.getAttribute('alt'));
    }
    if (!t) {
      const st = el.querySelector('svg title');
      if (st) t = norm(st.textContent);
    }
    if (!t) t = norm(el.textContent);
    if (!t) {
      const hint = (el.className && typeof el.className === 'string' ? el.className : '') + ' ' + (el.id || '');
      if (/clos|schlie|dismiss/i.test(hint)) t = 'close';
      else if (/menu|burger|nav-?toggle/i.test(hint)) t = 'menu';
      else if (/search|such/i.test(hint)) t = 'search';
      else if (/next|weiter|forward/i.test(hint)) t = 'next';
      else if (/prev|zur(ü|ue)ck|back/i.test(hint)) t = 'previous';
    }
    return cut(t, 80);
  }
  function contextOf(el, label) {
    let p = up(el);
    for (let i = 0; i < 7 && p && p !== document.body; i++, p = up(p)) {
      if (!p.querySelector) continue;
      const h = p.querySelector('h1,h2,h3,h4,h5,h6,[role="heading"],legend,caption');
      if (h && !h.contains(el) && !el.contains(h)) {
        const t = norm(h.innerText);
        if (t && t !== label) return cut(t, 70);
      }
    }
    const box = el.closest ? el.closest('article,li,tr,section,form,fieldset') : null;
    if (box && box !== document.body) {
      const t = norm(box.innerText).replace(label, '').trim();
      if (t) return cut(t, 70);
    }
    return '';
  }
  const nearId = (el) => {
    for (let p = el, i = 0; p && i < 6; p = up(p), i++) if (p.id && p !== el) return p.id;
    return '';
  };
  const refOf = (el) => {
    let r = el.getAttribute(ATTR);
    if (!r || !r.startsWith(prefix + 'e')) {
      r = prefix + 'e' + counter++;
      el.setAttribute(ATTR, r);
    }
    return r;
  };

  // ── One pass over everything ────────────────────────────────────────────
  const found = [];
  const pictureEls = [];
  const state = [];
  for (const el of walk(document.documentElement)) {
    const tag = el.localName;
    if (tag === 'script' || tag === 'style' || tag === 'head' || tag === 'meta' || tag === 'link') continue;
    const cs = getComputedStyle(el);
    const control = tag === 'input' || tag === 'select' || tag === 'textarea';
    const kind = kindOf(el, cs);
    if (control) {
      const type = (el.getAttribute('type') || '').toLowerCase();
      state.push(type === 'checkbox' || type === 'radio' ? (el.checked ? '1' : '0') : String((el.value || '').length) + ':' + (type === 'password' ? '' : el.value || ''));
    }
    for (const a of ['aria-expanded', 'aria-selected', 'aria-pressed', 'aria-checked', 'open']) {
      if (el.hasAttribute(a)) state.push(a[5] + (el.getAttribute(a) || '1'));
    }
    if (!kind && !opts.pictures) continue;
    const rect = shown(el, cs, control);
    if (!rect) continue;
    if (kind) found.push({ el, kind, rect, cs });
    if (opts.pictures && rect.width >= 120 && rect.height >= 80) {
      let src = '';
      let how = '';
      if (tag === 'img') {
        src = el.currentSrc || el.src || '';
        how = 'image';
      } else if (tag === 'canvas') {
        how = 'canvas';
      } else if (tag === 'svg' && rect.width >= 200 && rect.height >= 120) {
        how = 'drawing';
      } else {
        const m = /url\((["']?)(.*?)\1\)/.exec(cs.backgroundImage || '');
        if (m && m[2] && !m[2].startsWith('data:image/svg')) {
          src = new URL(m[2], document.baseURI).href;
          how = 'background';
        }
      }
      if (how) pictureEls.push({ el, src, how, rect });
    }
  }

  // ── Layers on top of the page ───────────────────────────────────────────
  const isPositioned = (cs) => cs.position === 'fixed' || (cs.position === 'absolute' && parseInt(cs.zIndex, 10) >= 10);
  const consentish = (el) => CONSENT.test((el.id || '') + ' ' + (typeof el.className === 'string' ? el.className : '') + ' ' + (el.getAttribute('aria-label') || ''));
  const candidates = new Set();
  const addCandidate = (el) => {
    if (!el || el === document.body || el === document.documentElement) return;
    const cs = getComputedStyle(el);
    if (!shown(el, cs, false)) return;
    candidates.add(el);
  };
  for (const el of document.querySelectorAll('dialog[open],[role="dialog"],[role="alertdialog"],[aria-modal="true"]')) addCandidate(el);
  for (const el of document.querySelectorAll('[id*="cookie" i],[class*="cookie" i],[id*="consent" i],[class*="consent" i],[class*="modal" i],[class*="popup" i],[class*="lightbox" i],[class*="overlay" i],[id*="overlay" i]')) {
    const cs = getComputedStyle(el);
    if (isPositioned(cs) || (consentish(el) && (cs.position === 'sticky' || cs.position === 'absolute'))) addCandidate(el);
  }
  const hit = (x, y) => {
    let el = document.elementFromPoint(x, y);
    while (el && el.shadowRoot && el.shadowRoot.elementFromPoint) {
      const inner = el.shadowRoot.elementFromPoint(x, y);
      if (!inner || inner === el) break;
      el = inner;
    }
    return el;
  };
  const points = [[0.5, 0.5], [0.5, 0.2], [0.5, 0.8], [0.2, 0.5], [0.8, 0.5], [0.5, 0.95], [0.5, 0.05]];
  const hits = points.map(([fx, fy]) => hit(vw * fx, vh * fy));
  for (const el of hits) {
    let root = null;
    for (let p = el; p && p !== document.body && p !== document.documentElement; p = up(p)) {
      const cs = getComputedStyle(p);
      if (isPositioned(cs) || p.matches('dialog[open],[role="dialog"],[role="alertdialog"],[aria-modal="true"]')) root = p;
    }
    if (root) addCandidate(root);
  }
  let outer = [...candidates].filter((el) => ![...candidates].some((o) => o !== el && inside(el, o)));
  let covered = false;
  const layerEls = [];
  for (const el of outer) {
    const r = el.getBoundingClientRect();
    const tag = el.localName;
    const role = (el.getAttribute('role') || '').toLowerCase();
    const text = norm(el.innerText);
    const consent = consentish(el) || (text.length < 1500 && /cookie/i.test(text) && /(akzept|accept|zustimm|agree|ablehn|reject|decline|einverstanden|notwendig|necessary)/i.test(text));
    const w = Math.max(0, Math.min(r.right, vw) - Math.max(r.left, 0));
    const h = Math.max(0, Math.min(r.bottom, vh) - Math.max(r.top, 0));
    const area = (w * h) / (vw * vh);
    const dialog = el.matches('dialog[open],[role="dialog"],[role="alertdialog"],[aria-modal="true"]');
    const onTop = hits.some((x) => x && inside(x, el));
    const hasThings = found.some((f) => inside(f.el, el));
    if (!text && !hasThings) {
      // An empty sheet over the page: a backdrop.
      if (area > 0.5 && onTop) covered = true;
      continue;
    }
    if (!consent && !dialog) {
      if (tag === 'nav' || tag === 'header' || tag === 'footer' || role === 'navigation' || role === 'banner') continue;
      if (area < 0.08) continue;
      if (r.height < vh * 0.25 && (r.top <= 4 || r.bottom >= vh - 4) && r.width > vw * 0.6) continue;
      if (!onTop) continue;
    }
    if (consent && area < 0.005 && !onTop) continue;
    if (onTop && (area > 0.3 || dialog)) covered = true;
    if (consent && hits[0] && inside(hits[0], el)) covered = true;
    layerEls.push({ el, consent, dialog, text });
  }

  // ── What is told about each ─────────────────────────────────────────────
  const counts = {};
  const items = [];
  for (const f of found) {
    const label = labelOf(f.el, f.kind);
    items.push({ f, label });
  }
  // A thing that is only clickable by its cursor and wraps a listed thing
  // of the same name says nothing new.
  const listed = new Set(items.map((i) => i.f.el));
  const kept = items.filter((i) => {
    if (i.f.kind !== 'clickable') return true;
    if (!i.label) return false;
    for (const other of items) {
      if (other !== i && other.f.kind !== 'clickable' && other.label === i.label && inside(other.f.el, i.f.el)) return false;
    }
    return true;
  });
  for (const i of kept) counts[i.f.kind + '|' + i.label] = (counts[i.f.kind + '|' + i.label] || 0) + 1;
  const elements = [];
  for (const { f, label } of kept) {
    const el = f.el;
    const tag = el.localName;
    const e = { ref: refOf(el), kind: f.kind, label };
    const layer = layerEls.findIndex((l) => inside(el, l.el));
    if (layer >= 0) e.layer = layer;
    if (f.kind === 'link') {
      const href = el.getAttribute('href');
      if (href === null || href === '') e.noAddress = true;
      else e.href = href.length > 140 ? href.slice(0, 139) + '…' : href;
      if ((el.getAttribute('target') || '').toLowerCase() === '_blank') e.newTab = true;
    }
    if (tag === 'input' || tag === 'textarea' || tag === 'select' || f.kind === 'input' || f.kind === 'textarea') {
      const type = (el.getAttribute('type') || (tag === 'input' ? 'text' : '')).toLowerCase();
      if (type) e.type = type;
      const name = el.getAttribute('name');
      if (name) e.name = cut(name, 40);
      const ph = el.getAttribute('placeholder');
      if (ph) e.placeholder = cut(norm(ph), 60);
      const v = el.value !== undefined ? String(el.value) : norm(el.innerText);
      if (type === 'password') {
        if (v) e.value = '(hidden)';
      } else if (type !== 'checkbox' && type !== 'radio' && v) e.value = cut(v, 60);
      if (type === 'checkbox' || type === 'radio') e.checked = !!el.checked;
      if (tag === 'select') {
        const os = Array.from(el.options);
        e.options = os.slice(0, 8).map((o) => cut(norm(o.text), 40));
        if (os.length > 8) e.moreOptions = os.length - 8;
        const sel = os.filter((o) => o.selected).map((o) => cut(norm(o.text), 40));
        e.value = sel.join(', ');
      }
    }
    for (const a of ['aria-expanded', 'aria-selected', 'aria-pressed', 'aria-checked']) {
      const v = el.getAttribute(a);
      if (v === 'true') e[a.slice(5)] = true;
    }
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') e.disabled = true;
    if (counts[f.kind + '|' + label] > 1 || !label) {
      const c = contextOf(el, label);
      if (c) e.context = c;
      const id = nearId(el);
      if (id) e.near = cut(id, 60);
    }
    const r = f.rect;
    if (r.bottom < 0 || r.top > vh || r.right < 0 || r.left > vw) e.off = true;
    elements.push(e);
  }

  const pictures = [];
  const seen = new Set();
  // What an open layer shows comes first: on a page with many pictures
  // those of the window that just opened must not fall off the end.
  for (const p of pictureEls) p.layer = layerEls.findIndex((l) => inside(p.el, l.el));
  const ordered = pictureEls.filter((p) => p.layer >= 0).concat(pictureEls.filter((p) => p.layer < 0));
  for (const p of ordered) {
    const key = p.src || p.how + ':' + Math.round(p.rect.left) + ',' + Math.round(p.rect.top);
    if (seen.has(key)) continue;
    seen.add(key);
    if (pictures.length >= 120) break;
    const pic = { ref: refOf(p.el), how: p.how, width: Math.round(p.rect.width), height: Math.round(p.rect.height) };
    if (p.src && !p.src.startsWith('data:')) pic.src = p.src;
    const alt = norm(p.el.getAttribute('alt') || p.el.getAttribute('title') || p.el.getAttribute('aria-label') || '');
    if (alt) pic.alt = cut(alt, 80);
    if (p.layer >= 0) pic.layer = p.layer;
    pictures.push(pic);
  }

  let text = document.body ? document.body.innerText || '' : '';
  const layers = layerEls.map((l) => {
    const raw = l.el.innerText || '';
    if (raw) {
      const i = text.indexOf(raw);
      if (i >= 0) text = text.slice(0, i) + text.slice(i + raw.length);
    }
    const head = l.el.querySelector('h1,h2,h3,h4,[role="heading"]');
    return {
      ref: refOf(l.el),
      consent: !!l.consent,
      label: cut(norm(l.el.getAttribute('aria-label') || (head ? head.innerText : '') || ''), 80),
      text: raw.length > 6000 ? raw.slice(0, 6000) : raw,
    };
  });
  if (shadowText.length) text += '\n' + shadowText.join('\n');
  if (text.length > 600000) text = text.slice(0, 600000);

  let hash = 2166136261;
  const mix = (s) => {
    for (let i = 0; i < s.length; i++) {
      hash ^= s.charCodeAt(i);
      hash = Math.imul(hash, 16777619);
    }
  };
  mix(state.join('|'));
  const active = document.activeElement && document.activeElement !== document.body ? document.activeElement.getAttribute(ATTR) || document.activeElement.localName : '';
  return {
    next: counter,
    url: location.href,
    title: document.title || '',
    elements,
    pictures,
    layers,
    covered,
    text,
    state: (hash >>> 0).toString(16),
    scroll: Math.round(window.scrollY) + ',' + Math.round(window.scrollX),
    focus: active,
    height: Math.round(document.documentElement.scrollHeight),
    viewport: vh,
  };
}
"""

# Resolves when the page has stopped building itself: nothing added or
# removed for `quiet` ms, or `most` ms at the latest.
SETTLE = r"""
([quiet, most]) => new Promise((resolve) => {
  let timer = null;
  let observer = null;
  const done = () => {
    if (observer) observer.disconnect();
    clearTimeout(timer);
    resolve(true);
  };
  try {
    observer = new MutationObserver(() => {
      clearTimeout(timer);
      timer = setTimeout(done, quiet);
    });
    observer.observe(document.documentElement, { childList: true, subtree: true, characterData: true });
  } catch (e) {}
  timer = setTimeout(done, quiet);
  setTimeout(done, most);
})
"""

# Marks elements whose own text matches, for a click by text that found
# nothing among the listed elements.  `opts`: { text, start, prefix }.
MARK_BY_TEXT = r"""
(opts) => {
  const ATTR = 'data-selu-ref';
  const want = opts.text.replace(/\s+/g, ' ').trim().toLowerCase();
  let counter = opts.start;
  const out = [];
  const tw = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_ELEMENT);
  let el;
  const exact = [];
  const partial = [];
  while ((el = tw.nextNode())) {
    const own = Array.from(el.childNodes).filter((n) => n.nodeType === 3).map((n) => n.textContent).join(' ').replace(/\s+/g, ' ').trim().toLowerCase();
    if (!own) continue;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    if (r.width < 1 || r.height < 1 || cs.display === 'none' || cs.visibility === 'hidden') continue;
    if (own === want) exact.push(el);
    else if (own.includes(want)) partial.push(el);
  }
  for (const m of (exact.length ? exact : partial).slice(0, 12)) {
    let r = m.getAttribute(ATTR);
    if (!r) {
      r = (opts.prefix || '') + 'e' + counter++;
      m.setAttribute(ATTR, r);
    }
    out.push({ ref: r, label: (m.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 80), kind: 'text' });
  }
  return { next: counter, matches: out };
}
"""

# Finds the button of a consent layer.  `opts`: { rules, refuse, accept,
# layers (refs), whole, allowAccept }.  Marks it and returns what it is.
CONSENT_BUTTON = r"""
(opts) => {
  const ATTR = 'data-selu-ref';
  const norm = (s) => (s || '').replace(/[\s ]+/g, ' ').replace(/[^\p{L}\p{N} ,]/gu, '').trim().toLowerCase();
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    return r.width > 1 && r.height > 1 && cs.display !== 'none' && cs.visibility !== 'hidden';
  };
  const roots = [document];
  for (let i = 0; i < roots.length && roots.length < 200; i++) {
    for (const el of roots[i].querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
  }
  const within = (root) => roots.filter((r) => r === root || (r.host && root.contains && root.contains(r.host)));
  const deep = (root, sel, out) => {
    for (const r of root === document ? roots : [root, ...within(root)]) {
      try {
        for (const el of r.querySelectorAll(sel)) out.push(el);
      } catch (e) {}
    }
    return out;
  };
  const mark = (el, how, choice, name) => {
    let r = el.getAttribute(ATTR);
    if (!r) {
      r = 'c' + Math.random().toString(36).slice(2, 9);
      el.setAttribute(ATTR, r);
    }
    return { ref: r, how, choice, name, label: (el.innerText || el.value || el.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim().slice(0, 60) };
  };
  const choices = opts.allowAccept ? ['refuse', 'accept'] : ['refuse'];
  for (const choice of choices) {
    for (const rule of opts.rules) {
      for (const sel of rule[choice] || []) {
        const el = deep(document, sel, []).find(visible);
        if (el) return mark(el, 'rule', choice, rule.name);
      }
    }
    let roots = [];
    if (opts.whole) roots = [document];
    else for (const ref of opts.layers) roots.push(...deep(document, '[' + ATTR + '="' + ref + '"]', []));
    const buttons = [];
    for (const root of roots) deep(root, 'button,a,[role="button"],input[type="button"],input[type="submit"],span[onclick],div[onclick],[class*="btn" i],[class*="button" i]', buttons);
    const patterns = opts[choice].map((p) => new RegExp(p, 'i'));
    for (const pattern of patterns) {
      for (const b of buttons) {
        if (!visible(b)) continue;
        const t = norm(b.innerText || b.value || b.getAttribute('aria-label') || '');
        if (t && t.length <= 60 && pattern.test(t)) return mark(b, 'text', choice, '');
      }
    }
  }
  return null;
}
"""

# The fields of a sign-in form in one frame; marks them.
SIGN_IN_FIELDS = r"""
() => {
  const ATTR = 'data-selu-ref';
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    return r.width > 1 && r.height > 1 && cs.display !== 'none' && cs.visibility !== 'hidden' && !el.disabled && !el.readOnly;
  };
  const mark = (el) => {
    let r = el.getAttribute(ATTR);
    if (!r) {
      r = 's' + Math.random().toString(36).slice(2, 9);
      el.setAttribute(ATTR, r);
    }
    return r;
  };
  const inputs = Array.from(document.querySelectorAll('input')).filter(visible);
  const password = inputs.find((i) => (i.getAttribute('type') || '').toLowerCase() === 'password');
  const isUser = (i) => {
    const type = (i.getAttribute('type') || 'text').toLowerCase();
    if (!['text', 'email', 'tel', ''].includes(type)) return false;
    return true;
  };
  const hint = (i) => /user|login|e-?mail|name|kennung|benutzer|account|identifier|mitglied/i.test((i.getAttribute('autocomplete') || '') + ' ' + (i.name || '') + ' ' + (i.id || '') + ' ' + (i.getAttribute('placeholder') || '') + ' ' + (i.getAttribute('type') || ''));
  let user = null;
  if (password) {
    const scope = password.form ? Array.from(password.form.querySelectorAll('input')).filter(visible) : inputs;
    const before = scope.slice(0, scope.indexOf(password)).filter(isUser);
    user = before.filter(hint).pop() || before.pop() || null;
  } else {
    user = inputs.filter(isUser).find(hint) || null;
  }
  return { password: password ? mark(password) : null, user: user ? mark(user) : null, host: location.hostname };
}
"""

LOCAL_STORAGE = "() => { try { return Object.entries(localStorage); } catch (e) { return []; } }"

# The page as a person would read it top to bottom, in one string: headings,
# paragraphs, lists, tables, links with their addresses, and in place the
# things that can be clicked or filled (with their references) and the
# pictures.  Parts that are in the page but folded away (a closed layer, an
# accordion, a tab that is not chosen, "read more") are read as well and
# marked.  `opts`: { start, prefix, kinds: {ref: kind}, skip: [refs] }.
# Returns { next, text, pictures, stats }.
READ = r"""
(opts) => {
  const ATTR = 'data-selu-ref';
  let counter = opts.start;
  const prefix = opts.prefix || '';
  const kinds = opts.kinds || {};
  const skip = new Set(opts.skip || []);
  const norm = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const cut = (s, n) => (s.length > n ? s.slice(0, n - 1) + '…' : s);
  const q = (s) => '"' + cut(norm(s), 80).replace(/"/g, "'") + '"';
  const SKIP = new Set(['script', 'style', 'noscript', 'template', 'head', 'meta', 'link', 'iframe', 'frame', 'object',
    'embed', 'audio', 'video', 'source', 'track', 'datalist', 'option', 'optgroup', 'map', 'area', 'title']);
  const BLOCK = new Set(['p', 'div', 'section', 'article', 'main', 'aside', 'header', 'footer', 'nav', 'ul', 'ol', 'li',
    'dl', 'dt', 'dd', 'table', 'thead', 'tbody', 'tfoot', 'tr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote',
    'pre', 'form', 'fieldset', 'figure', 'figcaption', 'details', 'summary', 'address', 'legend', 'dialog', 'hr']);
  const refOf = (el) => {
    let r = el.getAttribute(ATTR);
    if (!r || !r.startsWith(prefix + 'e')) {
      r = prefix + 'e' + counter++;
      el.setAttribute(ATTR, r);
    }
    return r;
  };
  const bodyText = norm(document.body ? document.body.innerText : '');
  const CLICKS = 'a, button, [role=menuitem], [role=tab], [role=button], [role=option], [role=link], [onclick]';
  let shownLinks = null;
  const linkKey = (a) => norm(a.textContent).toLowerCase() + '|' + (a.getAttribute('href') || '');
  const repeatsShownLinks = (el) => {
    const links = Array.from(el.querySelectorAll('a[href]'));
    if (links.length < 2 || el.querySelector('button, [onclick], a:not([href])')) return false;
    if (!shownLinks) {
      shownLinks = new Set();
      for (const a of document.querySelectorAll('a[href]')) if (a.getClientRects().length) shownLinks.add(linkKey(a));
    }
    return links.every((a) => shownLinks.has(linkKey(a)));
  };
  const pictures = [];
  const seenPictures = new Set();
  const stats = { hiddenParts: 0, hiddenChars: 0, links: 0, fields: 0, passwordFields: 0, pictures: 0, tables: 0 };
  let budget = 400000;

  // A buffer of lines; `cur` is the line being written.
  const buffer = () => ({ lines: [], cur: '' });
  const flush = (b) => {
    const line = b.cur.replace(/\s+/g, ' ').trim();
    if (line && line !== '-' && !/^#+$/.test(line)) b.lines.push(line);
    b.cur = '';
  };
  const put = (b, s) => {
    if (!s) return;
    if (budget <= 0) return;
    budget -= s.length;
    b.cur += s;
  };
  const inlineOf = (el, ctx) => {
    const b = buffer();
    for (const c of el.childNodes) walk(c, b, Object.assign({}, ctx, { inline: true }));
    flush(b);
    return b.lines.join(' ');
  };
  const hiddenNow = (el, cs) => {
    if (cs.display === 'none' || cs.visibility === 'hidden' || cs.visibility === 'collapse') return true;
    if (el.hidden) return true;
    return false;
  };
  const sameOrigin = (href) => {
    try {
      const u = new URL(href, document.baseURI);
      if (u.origin === location.origin) return u.pathname + u.search + u.hash;
      return u.href;
    } catch (e) {
      return href;
    }
  };
  const picture = (el, how, src, rect, hidden) => {
    let w = Math.round(rect.width), h = Math.round(rect.height);
    if (how === 'image' && (hidden || w < 2)) {
      w = el.naturalWidth || parseInt(el.getAttribute('width') || '0', 10) || 0;
      h = el.naturalHeight || parseInt(el.getAttribute('height') || '0', 10) || 0;
      if (!w && !h && src) { w = 0; h = 0; }
      else if (w < 100 || h < 60) return '';
    } else if (w < 100 || h < 60) return '';
    const key = src || how + ':' + Math.round(rect.left) + ',' + Math.round(rect.top);
    const alt = norm(el.getAttribute('alt') || el.getAttribute('title') || el.getAttribute('aria-label') || '');
    if (seenPictures.has(key)) return '';
    seenPictures.add(key);
    if (pictures.length >= 120) return '';
    const ref = refOf(el);
    const pic = { ref, how, width: w, height: h };
    if (src && !src.startsWith('data:')) pic.src = src;
    if (alt) pic.alt = cut(alt, 80);
    if (hidden) pic.hidden = true;
    pictures.push(pic);
    stats.pictures++;
    return '![' + (alt ? cut(alt, 80) : how === 'image' ? 'picture' : how) + ']{' + ref + (w ? ' ' + w + 'x' + h : '') + '}';
  };
  const fieldLabel = (el) => {
    let t = '';
    if (el.labels && el.labels.length) {
      // A label that wraps its field: its words, not the field's options.
      const copy = el.labels[0].cloneNode(true);
      for (const inner of copy.querySelectorAll('select, textarea, input, button')) inner.remove();
      t = norm(copy.textContent);
    }
    if (!t) t = norm(el.getAttribute('aria-label') || el.getAttribute('title') || '');
    const by = el.getAttribute('aria-labelledby');
    if (!t && by) t = norm(by.split(/\s+/).map((i) => (document.getElementById(i) || {}).textContent || '').join(' '));
    if (!t) t = norm(el.getAttribute('placeholder') || el.getAttribute('name') || '');
    return t;
  };
  const field = (el, tag) => {
    const type = (el.getAttribute('type') || (tag === 'input' ? 'text' : '')).toLowerCase();
    if (type === 'hidden') return '';
    const ref = refOf(el);
    const label = fieldLabel(el);
    stats.fields++;
    if (tag === 'input' && ['button', 'submit', 'reset', 'image'].includes(type)) {
      return '{' + ref + ' button ' + q(el.value || el.getAttribute('alt') || label || type) + '}';
    }
    if (type === 'password') {
      stats.passwordFields++;
      return '{' + ref + ' password field' + (label ? ' ' + q(label) : '') + '}';
    }
    if (type === 'checkbox' || type === 'radio') {
      return '{' + ref + ' ' + type + (label ? ' ' + q(label) : '') + (el.checked ? ' checked' : '') + '}';
    }
    if (tag === 'select') {
      const os = Array.from(el.options);
      const chosen = os.filter((o) => o.selected).map((o) => norm(o.text)).join(', ');
      const shown = os.slice(0, 12).map((o) => cut(norm(o.text), 40)).join(', ');
      return '{' + ref + ' choice' + (label ? ' ' + q(label) : '') + ' = ' + q(chosen) + ' of [' + shown + (os.length > 12 ? ', +' + (os.length - 12) + ' more' : '') + ']}';
    }
    const v = el.value !== undefined ? String(el.value) : '';
    return '{' + ref + ' ' + (tag === 'textarea' ? 'text field' : 'field ' + type) + (label ? ' ' + q(label) : '') + (v ? ' = ' + q(v) : '') + '}';
  };

  function walk(node, b, ctx) {
    if (budget <= 0) return;
    if (node.nodeType === 3) {
      const t = ctx.pre ? node.textContent : node.textContent.replace(/\s+/g, ' ');
      if (t.trim() || (t && b.cur && !b.cur.endsWith(' '))) put(b, t);
      return;
    }
    if (node.nodeType !== 1) return;
    const el = node;
    const tag = el.localName;
    if (SKIP.has(tag)) return;
    const own = el.getAttribute(ATTR);
    if (own && skip.has(own)) return;
    const cs = getComputedStyle(el);
    let hidden = ctx.hidden;
    if (!hidden && hiddenNow(el, cs)) {
      // Folded away, but in the page: read it, unless it only repeats what
      // is shown (a second menu for phones) or says next to nothing.
      const text = norm(el.textContent);
      // The entries of a closed menu are short and are what leads on (a
      // year to choose, "older entries"): always read.
      const linked = el.querySelector && (el.matches(CLICKS) || el.querySelector(CLICKS));
      if (text.length < 25 && !linked) return;
      if (text.length < 2) return;
      if (text.length >= 25 && bodyText.includes(text.slice(0, 160))) return;
      // A second copy of a menu that is shown (the one for phones): every
      // link in it is on the page already.
      if (linked && repeatsShownLinks(el)) return;
      if (stats.hiddenChars > 60000) return;
      if (/^(input|select|textarea|button)$/.test(tag)) return;
      stats.hiddenParts++;
      stats.hiddenChars += text.length;
      if (ctx.inline) {
        put(b, ' (hidden: ');
        for (const c of el.childNodes) walk(c, b, Object.assign({}, ctx, { hidden: true }));
        put(b, ') ');
        return;
      }
      flush(b);
      b.lines.push('(folded away on the page until it is opened:)');
      for (const c of el.childNodes) walk(c, b, Object.assign({}, ctx, { hidden: true }));
      flush(b);
      b.lines.push('(end of the folded part)');
      return;
    }
    const rect = el.getBoundingClientRect();
    if (tag === 'img') {
      const src = el.currentSrc || el.src || '';
      const mark = picture(el, 'image', src, rect, hidden);
      if (mark) put(b, ' ' + mark + ' ');
      else {
        const alt = norm(el.getAttribute('alt') || '');
        if (alt && ctx.inLink) put(b, alt);
      }
      return;
    }
    if (tag === 'canvas') {
      const mark = hidden ? '' : picture(el, 'canvas', '', rect, false);
      if (mark) put(b, ' ' + mark + ' ');
      return;
    }
    if (tag === 'svg') {
      if (!hidden && rect.width >= 200 && rect.height >= 120) {
        const mark = picture(el, 'drawing', '', rect, false);
        if (mark) put(b, ' ' + mark + ' ');
      } else if (ctx.inLink) {
        const t = el.querySelector('title');
        if (t) put(b, norm(t.textContent));
      }
      return;
    }
    if (tag === 'br') {
      if (ctx.inline) put(b, ' ');
      else flush(b);
      return;
    }
    if (tag === 'hr') {
      flush(b);
      b.lines.push('---');
      return;
    }
    if (tag === 'input' || tag === 'select' || tag === 'textarea') {
      const mark = field(el, tag);
      if (mark) put(b, ' ' + mark + ' ');
      return;
    }
    const bg = /url\((["']?)(.*?)\1\)/.exec(cs.backgroundImage || '');
    if (bg && bg[2] && !bg[2].startsWith('data:image/svg') && !hidden && rect.width >= 120 && rect.height >= 80) {
      let src = bg[2];
      try { src = new URL(bg[2], document.baseURI).href; } catch (e) {}
      const mark = picture(el, 'background', src, rect, false);
      if (mark) {
        if (!ctx.inline) flush(b);
        put(b, mark + ' ');
        if (!ctx.inline && !norm(el.textContent)) flush(b);
      }
    }
    const kind = own ? kinds[own] : null;
    const role = (el.getAttribute('role') || '').toLowerCase();
    if (tag === 'a') {
      const href = el.getAttribute('href');
      let label = inlineOf(el, Object.assign({}, ctx, { inLink: true }));
      if (!label) label = norm(el.getAttribute('aria-label') || el.getAttribute('title') || '');
      if (!label) return;
      stats.links++;
      const real = href && !/^\s*(javascript:|#\s*$)/i.test(href);
      if (real) put(b, ' [' + label + '](' + cut(sameOrigin(href), 160) + ') ');
      else put(b, ' [' + label + ']{' + refOf(el) + '} ');
      return;
    }
    if (tag === 'button' || role === 'button' || tag === 'summary' || (kind && kind !== 'link' && kind !== 'input' && kind !== 'textarea' && kind !== 'select')) {
      const text = norm(el.textContent);
      const holds = el.querySelector && el.querySelector('a[href],button,input,select,textarea,[' + ATTR + ']');
      const leaf = tag === 'button' || tag === 'summary' || role === 'button' || (text.length <= 100 && !holds);
      if (leaf) {
        let label = inlineOf(el, Object.assign({}, ctx, { inLink: true }));
        if (!label) label = norm(el.getAttribute('aria-label') || el.getAttribute('title') || '');
        if (!label) {
          const hint = (typeof el.className === 'string' ? el.className : '') + ' ' + (el.id || '');
          if (/clos|schlie|dismiss/i.test(hint)) label = 'close';
          else if (/menu|burger|nav-?toggle/i.test(hint)) label = 'menu';
          else if (/search|such/i.test(hint)) label = 'search';
          else if (/next|weiter|forward/i.test(hint)) label = 'next';
          else if (/prev|zur(ü|ue)ck|back/i.test(hint)) label = 'previous';
        }
        if (!label) return;
        const block = !ctx.inline && (BLOCK.has(tag) || (cs.display !== 'inline' && cs.display !== 'inline-block' && cs.display !== 'contents' && cs.display !== 'none'));
        if (block && tag !== 'button') flush(b);
        const word = tag === 'summary' ? 'section' : role === 'tab' || kind === 'tab' ? 'tab' : 'button';
        put(b, ' {' + refOf(el) + ' ' + word + ' ' + q(label) + (el.getAttribute('aria-expanded') === 'true' || el.getAttribute('aria-selected') === 'true' ? ' open' : '') + '} ');
        if (block && tag !== 'button') flush(b);
        return;
      }
    }
    if (tag === 'table' && !ctx.inline) {
      flush(b);
      stats.tables++;
      const rows = el.querySelectorAll('tr');
      let n = 0;
      for (const row of rows) {
        if (row.closest('table') !== el) continue;
        const cells = Array.from(row.children).filter((c) => c.localName === 'td' || c.localName === 'th');
        const texts = cells.map((c) => inlineOf(c, ctx).replace(/\|/g, '/'));
        if (!texts.some((t) => t)) continue;
        b.lines.push('| ' + texts.join(' | ') + ' |');
        if (++n >= 400) { b.lines.push('| … more rows |'); break; }
      }
      return;
    }
    const heading = /^h[1-6]$/.test(tag) ? parseInt(tag[1], 10) : role === 'heading' ? parseInt(el.getAttribute('aria-level') || '2', 10) : 0;
    const display = cs.display;
    const block = BLOCK.has(tag) || (display !== 'none' && !display.startsWith('inline') && display !== 'contents');
    if (ctx.inline) {
      if (block && b.cur && !b.cur.endsWith(' ')) put(b, ' ');
      for (const c of el.childNodes) walk(c, b, ctx);
      if (el.shadowRoot) for (const c of el.shadowRoot.childNodes) walk(c, b, ctx);
      if (block && b.cur && !b.cur.endsWith(' ')) put(b, ' ');
      return;
    }
    if (block) flush(b);
    if (heading) b.cur = '#'.repeat(Math.min(6, Math.max(1, heading))) + ' ';
    else if (tag === 'li') b.cur = '- ';
    else if (tag === 'dt') b.cur = '';
    const inner = Object.assign({}, ctx, { hidden, pre: ctx.pre || tag === 'pre' });
    if (tag === 'details' && !el.open) {
      for (const c of el.childNodes) {
        if (c.nodeType === 1 && c.localName === 'summary') walk(c, b, inner);
      }
      flush(b);
      const rest = Array.from(el.childNodes).filter((c) => !(c.nodeType === 1 && c.localName === 'summary'));
      if (norm(rest.map((c) => c.textContent).join(' ')).length >= 4) {
        stats.hiddenParts++;
        b.lines.push('(folded away on the page until it is opened:)');
        for (const c of rest) walk(c, b, Object.assign({}, inner, { hidden: true }));
        flush(b);
        b.lines.push('(end of the folded part)');
      }
      return;
    }
    for (const c of el.childNodes) walk(c, b, inner);
    if (el.shadowRoot) for (const c of el.shadowRoot.childNodes) walk(c, b, inner);
    if (kind === 'clickable' || (kind && !['link', 'input', 'textarea', 'select'].includes(kind) && tag !== 'button')) {
      const holds = el.querySelector('a,button,[' + ATTR + ']');
      if (!holds || !Array.from(el.querySelectorAll('[' + ATTR + ']')).some((x) => kinds[x.getAttribute(ATTR)])) put(b, ' {' + own + ' click} ');
    }
    if (block) flush(b);
  }

  const out = buffer();
  if (document.body) walk(document.body, out, { hidden: false, inline: false, inLink: false, pre: false });
  flush(out);
  const captcha = !!document.querySelector('iframe[src*="recaptcha"],iframe[src*="hcaptcha"],iframe[src*="challenges.cloudflare"],iframe[src*="captcha"],.g-recaptcha,.h-captcha,#challenge-form,#cf-challenge-running,[class*="cf-turnstile"]');
  stats.captcha = captcha;
  stats.shownChars = bodyText.length;
  stats.scripts = document.scripts.length;
  stats.forms = document.forms.length;
  stats.truncated = budget <= 0;
  const meta = (n) => {
    const m = document.querySelector('meta[name="' + n + '"],meta[property="' + n + '"]');
    return m ? norm(m.getAttribute('content') || '') : '';
  };
  return {
    next: counter,
    url: location.href,
    title: document.title || '',
    description: cut(meta('description') || meta('og:description'), 300),
    text: out.lines.join('\n'),
    pictures,
    stats,
  };
}
"""

# Whether the page is about to send the browser elsewhere: by a refresh
# line in its head (`seconds` until then), or, when it shows little, by a
# script of its own that sets the address (`seconds` not known).
FORWARDS = r"""() => {
  const here = location.href.split('#')[0];
  for (const meta of document.querySelectorAll('meta[http-equiv]')) {
    if ((meta.getAttribute('http-equiv') || '').toLowerCase() !== 'refresh') continue;
    const found = /^\s*(\d+(?:\.\d+)?)\s*[;,]\s*(?:url\s*=\s*)?['"]?([^'"]+)/i.exec(meta.getAttribute('content') || '');
    if (!found) continue;
    let to;
    try { to = new URL(found[2].trim(), location.href).href.split('#')[0]; } catch (e) { continue; }
    if (to !== here) return { seconds: parseFloat(found[1]) };
  }
  const shown = document.body ? document.body.innerText.trim().length : 0;
  if (shown < 600) {
    for (const script of document.scripts) {
      if (script.src) continue;
      if (/\blocation(\.href)?\s*=[^=]|\blocation\.(replace|assign)\s*\(/.test(script.textContent || '')) return { seconds: null };
    }
  }
  return null;
}"""

/* ojee-ui v3 helpers — tiny, dependency-free, ES module.

   Inside the console it is served at /ojee-ui3.js, so a mounted module can
   `import { spark, placeSegs } from '/ojee-ui3.js'`. Standalone, vendor it
   next to ojee-ui3.css.

   Everything returns HTML strings (escape your own data with esc()) except
   placeSegs/bindSeg, which position the sliding indicator of `.seg` controls. */

export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/** <svg class="i"><use href="#i-name"/></svg>; name with or without the i- prefix. */
export const ic = (name, cls = '') => `<svg class="i${cls ? ` ${cls}` : ''}" aria-hidden="true"><use href="#${name.startsWith('i-') ? name : `i-${name}`}"/></svg>`;

/** Status → CSS colour. ok | warn | err | anything else (neutral). */
export const col = (s) => (s === 'err' || s === 'critical' ? 'var(--err)' : s === 'warn' ? 'var(--warn)' : s === 'ok' ? 'var(--ok)' : s === 'acc' ? 'var(--acc)' : 'var(--fg-3)');

/** A metric value: 71<span class="u">%</span>, coloured by status when given. */
export const mv = (v, unit = '', status = null, cls = '') =>
  `<div class="mv${cls ? ` ${cls}` : ''}"${status && status !== 'n' ? ` style="--c:${col(status)}"` : ''}>${esc(v)}${unit ? `<span class="u">${esc(unit)}</span>` : ''}</div>`;

/** Label above a value. */
export const metric = (label, v, unit, status) => `<div class="metric"><div class="ml">${esc(label)}</div>${mv(v, unit, status)}</div>`;

export const tag = (t, status) => `<span class="tag${status ? ` ${status === 'critical' ? 'err' : status}` : ''}">${esc(t)}</span>`;

/** Status dot + text. */
export const st = (status, text, live = false) => `<span class="st"><span class="dot${live ? ' live' : ''}" style="--c:${col(status)}"></span><span>${esc(text)}</span></span>`;

/** A thin bar; colour follows the value unless given. */
export const bar = (pct, status) => {
  const p = Math.max(0, Math.min(100, Number(pct) || 0));
  const s = status || (p >= 90 ? 'err' : p >= 80 ? 'warn' : null);
  return `<div class="bar"${s ? ` style="--c:${col(s)}"` : ''}><i style="width:${p}%"></i></div>`;
};

/**
 * Sparkline. points: numbers (nulls are gaps). opts: { status, threshold, min, max, height, label }
 * Draws in a 120×32 box stretched to the container (non-scaling strokes).
 */
export function spark(points, { status = null, threshold = null, min = null, max = null, height = null, label = '' } = {}) {
  const a = (Array.isArray(points) ? points : []).map((v) => (v == null || !Number.isFinite(Number(v)) ? null : Number(v)));
  const vals = a.filter((v) => v !== null);
  const style = `--c:${status ? col(status) : 'var(--acc)'}${height ? `;height:${height}px` : ''}`;
  const aria = label ? ` role="img" aria-label="${esc(label)}"` : ' aria-hidden="true"';
  if (vals.length < 2) return `<div class="sp empty" style="${style}"${aria}></div>`;
  let lo = Math.min(...vals); let hi = Math.max(...vals);
  if (threshold != null) { lo = Math.min(lo, threshold); hi = Math.max(hi, threshold); }
  const span = hi - lo || Math.abs(hi) || 1;
  lo = min ?? lo - span * 0.15; hi = max ?? hi + span * 0.1;
  if (hi === lo) hi = lo + 1;
  const W = 120; const H = 32;
  const y = (v) => H - ((v - lo) / (hi - lo)) * H;
  const x = (i) => (a.length === 1 ? W : (i / (a.length - 1)) * W);
  let line = ''; let area = ''; let seg = [];
  const flush = () => {
    if (seg.length > 1) {
      const d = `M${seg.map(([i, v]) => `${x(i).toFixed(2)},${y(v).toFixed(2)}`).join('L')}`;
      line += d;
      area += `${d}L${x(seg[seg.length - 1][0]).toFixed(2)},${H}L${x(seg[0][0]).toFixed(2)},${H}Z`;
    }
    seg = [];
  };
  a.forEach((v, i) => { if (v === null) flush(); else seg.push([i, v]); });
  flush();
  const last = a[a.length - 1];
  const t = threshold != null ? `<line class="t" x1="0" x2="${W}" y1="${y(threshold).toFixed(2)}" y2="${y(threshold).toFixed(2)}"/>` : '';
  const end = last != null ? `<span class="end" style="top:${Math.max(0, Math.min(100, (y(last) / H) * 100)).toFixed(1)}%"></span>` : '';
  return `<div class="sp" style="${style}"${aria}><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${t}<path class="a" d="${area}"/><path class="l" d="${line}"/></svg>${end}</div>`;
}

/* ── sheet ──────────────────────────────────────────────────────────── */
/**
 * A side sheet on desktop (≥1000px), a bottom sheet on phones — for a task
 * that needs more room than a row but should not leave the page (the AC's
 * full controls, a form). Focus-trapped, Escape and the scrim close it, and
 * on a phone it follows the finger down and dismisses on a flick.
 *
 *   const s = openSheet({ title, sub, body: html|Node, actions: [{ label, value, variant }], width: 480, onClose })
 *   s.body       the scrolling body element (render into it)
 *   s.close(v)   closes; `await s.done` resolves with v (or null)
 */
/**
 * While any sheet is open on a phone the page behind must not scroll: iOS
 * hands a scroll that starts on a short sheet (or one already at its top) to
 * whatever is underneath. Counted, so nested sheets release in order.
 */
/**
 * The app frame's height comes from the window, not from CSS viewport units:
 * in an iPhone home-screen web app, 100dvh / inset:0 can come out shorter than
 * the screen, leaving the bottom bar floating above an empty band. innerHeight
 * is what iOS actually gives the page. Kept current on every kind of resize.
 */
function syncAppHeight() {
  // iPhone home-screen app (iOS 18/26, viewport-fit=cover): the page is drawn
  // from the very top of the screen, under the status bar, but innerHeight
  // leaves the status bar out (measured: screen 926, innerHeight 879, safe-area
  // top 47). outerHeight is the real drawn height there. Elsewhere innerHeight.
  const standalone = navigator.standalone === true || matchMedia('(display-mode: standalone)').matches;
  const ios = /iP(hone|ad|od)/.test(navigator.userAgent);
  let h = Math.round(window.innerHeight);
  if (standalone && ios && window.outerHeight > h && window.outerHeight <= screen.height + 1) h = Math.round(window.outerHeight);
  if (h > 0) document.documentElement.style.setProperty('--app-h', `${h}px`);
}
if (typeof window !== 'undefined' && !window.__ojeeAppH) {
  window.__ojeeAppH = true;
  syncAppHeight();
  for (const ev of ['resize', 'orientationchange', 'pageshow']) window.addEventListener(ev, () => { syncAppHeight(); setTimeout(syncAppHeight, 250); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) syncAppHeight(); });
}

let locks = 0;
export function lockScroll(on) {
  locks = Math.max(0, locks + (on ? 1 : -1));
  document.documentElement.classList.toggle('sheet-lock', locks > 0);
}

/**
 * Drag a bottom sheet down to close it (phones only). The grab handle and the
 * header always drag; the body drags only when it is scrolled to the top and
 * the finger moves down, otherwise it scrolls normally. 1:1 tracking,
 * rubber-band upward, a flick or a third of the height closes it.
 * Touch events rather than pointer events: a pointer stream is cancelled the
 * moment the browser decides the gesture is a scroll.
 */
export function sheetGestures(el, { dismiss, handle = '[data-grab], .sheet-h, .ih', body = '.sheet-b, .ibody', wide = 700 } = {}) {
  let y0 = 0; let t0 = 0; let dy = 0; let mode = null; let sc = null;
  const active = () => !matchMedia(`(min-width: ${wide}px)`).matches;
  const apply = (d) => { el.style.transform = `translateY(${d < 0 ? -(Math.abs(d) * 60) / (60 + Math.abs(d)) : d}px)`; };
  el.addEventListener('touchstart', (e) => {
    if (!active() || e.touches.length !== 1) return;
    const t = e.target;
    if (t.closest('input, textarea, select, [contenteditable="true"]')) return;
    y0 = e.touches[0].clientY; t0 = performance.now(); dy = 0; mode = null;
    if (t.closest(handle) && !t.closest('button, a')) mode = 'drag';
    else { sc = t.closest(body); mode = sc ? 'maybe' : 'drag'; }
  }, { passive: true });
  el.addEventListener('touchmove', (e) => {
    if (!mode) return;
    const d = e.touches[0].clientY - y0;
    if (mode === 'maybe') {
      if (Math.abs(d) < 4) return;
      if (d > 0 && sc.scrollTop <= 0) { mode = 'drag'; y0 = e.touches[0].clientY; t0 = performance.now(); }
      else { mode = null; return; }
    }
    if (mode === 'drag') {
      e.preventDefault();
      dy = e.touches[0].clientY - y0;
      el.style.transition = 'none';
      apply(dy);
    }
  }, { passive: false });
  const end = () => {
    if (mode !== 'drag') { mode = null; return; }
    mode = null;
    const v = dy / Math.max(1, performance.now() - t0);
    el.style.transition = '';
    el.style.transform = '';
    if (dy > el.offsetHeight * 0.3 || v > 0.11) dismiss();
  };
  el.addEventListener('touchend', end);
  el.addEventListener('touchcancel', end);
}

export function openSheet({ title = '', sub = '', body = '', actions = [], width = 480, onClose = null, flush = false, root = null, side = false } = {}) {
  const host = root || document.getElementById('app') || document.body;
  const opener = document.activeElement;
  const bg = document.createElement('div');
  bg.className = 'sheet-bg';
  const el = document.createElement('section');
  el.className = 'sheet';
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-modal', 'true');
  el.tabIndex = -1;
  el.style.setProperty('--sheet-w', `${width}px`);
  const tid = `sheet-${Math.random().toString(36).slice(2, 8)}`;
  el.setAttribute('aria-labelledby', tid);
  el.innerHTML = `<div class="grab" data-grab><i></i></div>
    <header class="sheet-h"><div style="min-width:0;margin-right:auto"><h2 id="${tid}"></h2>${sub ? '<div class="sub"></div>' : ''}</div><button class="ib" type="button" data-sheet-close aria-label="Close">${ic('x')}</button></header>
    <div class="sheet-b${flush ? ' flush' : ''}"></div>
    ${actions.length ? '<footer class="sheet-f"></footer>' : ''}`;
  el.querySelector('h2').textContent = title;
  if (sub) el.querySelector('.sub').textContent = sub;
  const b = el.querySelector('.sheet-b');
  if (typeof body === 'string') b.innerHTML = body; else if (body instanceof Node) b.append(body);
  let resolve;
  const done = new Promise((r) => { resolve = r; });
  let closed = false;
  const close = (v = null) => {
    if (closed) return;
    closed = true;
    document.removeEventListener('keydown', onKey, true);
    el.classList.remove('on'); bg.classList.remove('on');
    lockScroll(false);
    setTimeout(() => { el.remove(); bg.remove(); }, 300);
    opener?.focus?.({ preventScroll: true });
    onClose?.(v);
    resolve(v);
  };
  for (const a of actions) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `btn${a.variant === 'primary' ? ' pri' : a.variant === 'danger' ? ' danger solid' : a.variant === 'ghost' ? ' ghost' : ''}`;
    btn.textContent = a.label;
    btn.addEventListener('click', () => (a.onClick ? a.onClick({ close }) : close(a.value ?? a.label)));
    el.querySelector('.sheet-f').append(btn);
  }
  const focusables = () => [...el.querySelectorAll('button:not(:disabled), [href], input:not([type=hidden]), select, textarea, [tabindex]:not([tabindex="-1"])')].filter((x) => x.offsetParent !== null);
  const onKey = (e) => {
    if (e.key === 'Escape') {
      if (document.querySelector('.modal-backdrop')) return;
      e.preventDefault(); e.stopImmediatePropagation(); close(null); return;
    }
    if (e.key !== 'Tab') return;
    const f = focusables(); if (!f.length) return;
    const i = f.indexOf(document.activeElement);
    if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); } else if (!e.shiftKey && i === f.length - 1) { e.preventDefault(); f[0].focus(); }
  };
  el.addEventListener('click', (e) => { if (e.target.closest('[data-sheet-close]')) close(null); });
  bg.addEventListener('click', () => close(null));
  document.addEventListener('keydown', onKey, true);
  // Drag to dismiss (phones): from the handle/header, or the body at its top.
  sheetGestures(el, { dismiss: () => close(null) });
  bg.addEventListener('touchmove', (e) => e.preventDefault(), { passive: false });
  lockScroll(true);
  host.append(bg, el);
  // v4: on desktop a short sheet (a confirm, a rename) is a centred dialog,
  // not a full-height side panel holding two lines. Long ones stay sheets.
  if (innerWidth >= 1000 && !side && b.scrollHeight <= 300 && !b.querySelector('.sheet-tall')) el.classList.add('as-dialog');
  void el.offsetWidth;
  bg.classList.add('on'); el.classList.add('on');
  (focusables().find((x) => !x.matches('[data-sheet-close]')) || el).focus({ preventScroll: true });
  return { el, body: b, close, done };
}

/* ── glides: segmented controls, view tabs, the tab bar, the sidebar ────
   Every pill group with one current option has a sliding indicator (.ind,
   added here when the markup has none). It slides when the option changes,
   and on touch it can be dragged: press the current option (or anywhere on
   the tab bar), slide, let go on the one you want. Shared through window so
   the console's copy and every module's copy keep one memory. */
const reduceMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
const W = typeof window !== 'undefined' ? window : {};
const G = W.__ojeeGlide || (W.__ojeeGlide = { memo: new WeakMap(), key: new Map() });
const GLIDE = '.seg:not(.pph-segs), .vtabs, .tabbar, .side, .ojnav';
const SCRUB = '.seg:not(.pph-segs), .vtabs, .tabbar';
const SEL = '[aria-pressed="true"], [aria-current="page"], [aria-selected="true"]';
const isSel = (x) => x.matches(SEL);
const itemsOf = (c) => [...c.children].filter((x) => (x.tagName === 'BUTTON' || x.tagName === 'A') && (!c.classList.contains('side') || x.classList.contains('nav')));
const sigOf = (c) => itemsOf(c).map((x) => x.dataset.v ?? x.dataset.value ?? x.textContent.trim()).join('|');
const keyOf = (c) => {
  if (c.dataset.seg) return c.dataset.seg;
  if (c.id === 'tabbar' || c.id === 'side' || c.id === 'ojnav') return `id:${c.id}`;
  if (c.id) return `id:${c.id}:${sigOf(c)}`;
  const sig = sigOf(c);
  const same = [...document.querySelectorAll('.seg')].filter((o) => o === c || sigOf(o) === sig);
  return `auto:${location.hash.split('?')[0]}:${sig}:${same.indexOf(c)}`;
};

function geom(c, ind, on) {
  const y = c.classList.contains('side');
  if (y) {
    const track = Math.max(c.scrollHeight, c.clientHeight);
    return { y, pad: 0, track, x: on.offsetTop, w: on.offsetHeight };
  }
  const pad = ind.offsetLeft || 2;
  return { y, pad, track: Math.max(c.scrollWidth, c.clientWidth) - pad * 2, x: on.offsetLeft - pad, w: on.offsetWidth };
}
function setInd(ind, y, track, p) {
  ind.style[y ? 'height' : 'width'] = `${track}px`;
  ind.style.setProperty('--l', `${p.x}px`);
  ind.style.setProperty('--r', `${Math.max(0, track - p.x - p.w)}px`);
}

function placeOne(c, { instant = false } = {}) {
  if (c._noglide) return;
  let ind = c.querySelector(':scope > .ind');
  if (!ind) {
    if (!itemsOf(c).length) return;
    ind = document.createElement('span');
    ind.className = 'ind'; ind.setAttribute('aria-hidden', 'true');
    c.prepend(ind);
  }
  c.classList.add('js');
  if (c._scrub) return;                      // a finger owns it
  if (!c.getClientRects().length) return;    // not on screen (desktop tab bar, phone sidebar)
  const items = itemsOf(c);
  const on = items.find(isSel);
  const k = keyOf(c);
  if (!on) { ind.style.opacity = '0'; G.memo.set(c, { hidden: true }); return; }
  // options that wrap onto a second line keep their own per-option highlight
  if (!c.classList.contains('side') && items.some((x) => x.offsetTop !== items[0].offsetTop)) { c._noglide = true; ind.remove(); c.classList.remove('js'); return; }
  const { y, track, x, w } = geom(c, ind, on);
  if (!w) return;
  const now = performance.now();
  const prev = G.memo.get(c) || (k ? G.key.get(k) : null);
  // Released on another option: the indicator waits there while the page
  // catches up (a route, a module call), instead of bouncing back first.
  if (prev?.park && now < prev.park.until && items.indexOf(on) !== prev.park.idx) {
    ind.style.transition = 'none'; ind.style.opacity = '1';
    setInd(ind, y, track, prev); void ind.offsetWidth; ind.style.transition = '';
    G.memo.set(c, prev);
    return;
  }
  const fresh = !ind.style.getPropertyValue('--l');
  const known = G.memo.has(c) && !G.memo.get(c).hidden;
  const live = prev && !prev.hidden;
  const moved = live && (prev.x !== x || prev.w !== w);
  // A module that re-renders right after a click replaces the indicator that
  // had just started sliding; the new one resumes from the same start.
  const recent = !moved && live && prev.from && (fresh || !known) && now - prev.t < 240;
  const slide = !instant && (moved || recent) && !reduceMotion();
  if (known && !moved && !fresh && prev.track === track) { ind.style.opacity = '1'; return; }
  const from = recent ? prev.from : prev;
  if (slide && (fresh || !known)) { ind.style.transition = 'none'; setInd(ind, y, track, from); void ind.offsetWidth; ind.style.transition = ''; }
  if (!slide) ind.style.transition = 'none';
  ind.style.opacity = '1';
  setInd(ind, y, track, { x, w });
  if (!slide) { void ind.offsetWidth; ind.style.transition = ''; }
  const pos = moved ? { x, w, track, from: { x: prev.x, w: prev.w }, t: now } : recent ? { x, w, track, from: prev.from, t: prev.t } : { x, w, track };
  G.memo.set(c, pos);
  if (k) G.key.set(k, pos);
}

/** Position every indicator under root (and root itself). Safe to call after
    each render; a change of option slides, anything else lands in place. */
export function placeSegs(root = document) {
  if (root.matches?.(GLIDE)) placeOne(root);
  root.querySelectorAll?.(GLIDE).forEach((c) => placeOne(c));
}

/** Make a .seg behave as a single choice: moves aria-pressed and the indicator, then calls onChange(value). */
export function bindSeg(seg, onChange) {
  seg.addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b || !seg.contains(b) || b.getAttribute('aria-pressed') === 'true') return;
    seg.querySelectorAll(':scope > button').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
    placeSegs(seg.parentElement || document);
    onChange?.(b.dataset.v ?? b.textContent.trim());
  });
}

/* drag the current option to another one (touch, pen, and mouse on the current option) */
function scrub(c, ind, e) {
  const id = e.pointerId; const x0 = e.clientX; const y0 = e.clientY; const touch = e.pointerType !== 'mouse';
  let on = false; let hot = null; let lens = null; let g = null; let pad = 0; let track = 0; let lastX = x0; let raf = 0;
  const paint = () => {
    raf = 0;
    const r = c.getBoundingClientRect();
    // near an edge of a strip that scrolls: scroll it under the finger
    if (c.scrollWidth > c.clientWidth + 1) {
      const vx = lastX - r.left;
      const d = vx < 32 ? -7 : vx > r.width - 32 ? 7 : 0;
      if (d) { c.scrollLeft += d; raf = requestAnimationFrame(paint); }
    }
    const fx = lastX - r.left - c.clientLeft + c.scrollLeft;
    const cs = g.map((o) => o.l + o.w / 2);
    const cx = Math.min(cs[cs.length - 1], Math.max(cs[0], fx));
    let i = 0; while (i < cs.length - 2 && cx > cs[i + 1]) i++;
    const j = Math.min(i + 1, cs.length - 1);
    const f = j === i ? 0 : (cx - cs[i]) / (cs[j] - cs[i] || 1);
    const w = g[i].w + (g[j].w - g[i].w) * f;
    lens = { x: cx - w / 2 - pad, w };
    setInd(ind, false, track, lens);
    const n = g.reduce((b, o) => (Math.abs(o.l + o.w / 2 - fx) < Math.abs(b.l + b.w / 2 - fx) ? o : b)).el;
    if (n !== hot) {
      hot?.removeAttribute('data-hot'); n.setAttribute('data-hot', '');
      if (hot && touch) navigator.vibrate?.(5);
      hot = n;
    }
  };
  const move = (ev) => {
    if (ev.pointerId !== id) return;
    const dx = ev.clientX - x0; const dy = ev.clientY - y0;
    if (!on) {
      if (Math.abs(dy) > 10 && Math.abs(dy) > Math.abs(dx)) { done(null); return; }
      if (Math.abs(dx) < 6) return;
      g = itemsOf(c).filter((x) => !x.disabled && x.getAttribute('aria-disabled') !== 'true').map((x) => ({ el: x, l: x.offsetLeft, w: x.offsetWidth }));
      if (g.length < 2) { done(null); return; }
      on = true; c._scrub = true; c.classList.add('scrubbing');
      try { c.setPointerCapture(id); } catch { /* the pointer is gone */ }
      pad = ind.offsetLeft || 2; track = Math.max(c.scrollWidth, c.clientWidth) - pad * 2;
      ind.style.transition = 'none';
    }
    if (ev.cancelable) ev.preventDefault();
    lastX = ev.clientX;
    if (!raf) raf = requestAnimationFrame(paint);
  };
  const done = (ev) => {
    if (ev && ev.pointerId !== undefined && ev.pointerId !== id) return;
    removeEventListener('pointermove', move, true);
    removeEventListener('pointerup', done, true);
    removeEventListener('pointercancel', done, true);
    if (raf) { cancelAnimationFrame(raf); raf = 0; }
    if (!on) return;
    if (ev?.type === 'pointerup') { lastX = ev.clientX; paint(); if (raf) { cancelAnimationFrame(raf); raf = 0; } }
    c._scrub = false; c.classList.remove('scrubbing');
    hot?.removeAttribute('data-hot');
    ind.style.transition = '';
    const target = ev?.type === 'pointerup' ? hot : null;
    const k = keyOf(c);
    const items = itemsOf(c);
    // the native click that follows this release lands on the strip: drop it
    const swallow = (ce) => { if (ce.isTrusted && c.contains(ce.target)) { ce.preventDefault(); ce.stopPropagation(); } };
    addEventListener('click', swallow, true);
    setTimeout(() => removeEventListener('click', swallow, true), 400);
    if (target && !isSel(target)) {
      const t = { x: target.offsetLeft - pad, w: target.offsetWidth };
      setInd(ind, false, track, t);           // glide from the finger into the option
      const pos = { ...t, track, park: { idx: items.indexOf(target), until: performance.now() + 1500 } };
      G.memo.set(c, pos); if (k) G.key.set(k, pos);
      target.click();
      setTimeout(() => { document.querySelectorAll(GLIDE).forEach((x) => placeOne(x)); }, 1550);
    } else {
      const pos = { ...lens, track };
      G.memo.set(c, pos); if (k) G.key.set(k, pos);
      placeOne(c);                            // back to the current option
    }
  };
  addEventListener('pointermove', move, true);
  addEventListener('pointerup', done, true);
  addEventListener('pointercancel', done, true);
}

/* ojee-ui5.css stays the last stylesheet: sheets added later (a module's own,
   on mount) go in just before it. It is never moved, because a moved <link>
   is dropped and fetched again, and for that moment the old look shows. */
if (typeof document !== 'undefined' && !W.__ojeeUi5Order) {
  W.__ojeeUi5Order = true;
  const head = document.head;
  const sheet = (n) => n && (n.nodeName === 'STYLE' || (n.nodeName === 'LINK' && /stylesheet/i.test(n.rel || '')));
  const ui5 = () => document.getElementById('ojee-ui5');
  const before = (n) => { const l = ui5(); return sheet(n) && l && l.parentNode === head && n !== l ? l : null; };
  const ac = head.appendChild.bind(head); const ib = head.insertBefore.bind(head); const ap = head.append.bind(head);
  head.appendChild = (n) => { const l = before(n); return l ? ib(n, l) : ac(n); };
  head.insertBefore = (n, ref) => { const l = before(n); return ib(n, ref == null && l ? l : ref); };
  head.append = (...ns) => { for (const n of ns) { const l = before(n); if (l) ib(n, l); else ap(n); } };
  new MutationObserver((ms) => {
    const l = ui5(); if (!l) return;
    for (const m of ms) for (const n of m.addedNodes) if (sheet(n) && n.parentNode === head && (l.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_FOLLOWING)) ib(n, l);
  }).observe(head, { childList: true });
}

if (typeof document !== 'undefined' && !W.__ojeeGlideOn) {
  W.__ojeeGlideOn = true;
  // Keep indicators right whenever the page changes, whoever rendered it.
  const dirty = new Set(); let raf = 0;
  const flush = () => { raf = 0; for (const c of dirty) if (c.isConnected) placeOne(c); dirty.clear(); };
  const near = (n) => { const c = n.nodeType === 1 ? n.closest(GLIDE) : n.parentElement?.closest(GLIDE); if (c) dirty.add(c); };
  const inside = (n) => { if (n.nodeType !== 1) return; near(n); n.querySelectorAll(GLIDE).forEach((x) => dirty.add(x)); };
  new MutationObserver((ms) => {
    for (const m of ms) { near(m.target); if (m.type === 'childList') m.addedNodes.forEach(inside); }
    if (dirty.size && !raf) raf = requestAnimationFrame(flush);
  }).observe(document.documentElement, { subtree: true, childList: true, attributes: true, attributeFilter: ['aria-pressed', 'aria-current', 'aria-selected', 'hidden'] });
  const settle = () => document.querySelectorAll(GLIDE).forEach((c) => placeOne(c, { instant: true }));
  let rt = 0;
  addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(settle, 60); });
  document.fonts?.ready?.then(settle);
  const boot = () => { document.querySelectorAll(GLIDE).forEach((c) => placeOne(c)); };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else requestAnimationFrame(boot);

  document.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || e.isPrimary === false) return;
    const item = e.target.closest?.('button, a');
    const c = item?.parentElement;
    if (!c?.matches?.(SCRUB) || c._scrub) return;
    const ind = c.querySelector(':scope > .ind');
    if (!ind || ind.style.opacity === '0' || item.disabled) return;
    const sel = isSel(item);
    if (!sel && (e.pointerType === 'mouse' || !c.classList.contains('tabbar'))) return;
    scrub(c, ind, e);
  }, true);
  // links and buttons in these strips never start a native drag
  document.addEventListener('dragstart', (e) => { if (e.target.closest?.(SCRUB)) e.preventDefault(); }, true);

  // arrow keys walk a strip (the sidebar: up and down)
  document.addEventListener('keydown', (e) => {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    const item = e.target.closest?.('button, a');
    const c = item?.parentElement;
    if (!c?.matches?.(GLIDE)) return;
    const vert = c.classList.contains('side');
    const keys = vert ? ['ArrowUp', 'ArrowDown'] : ['ArrowLeft', 'ArrowRight'];
    if (![...keys, 'Home', 'End'].includes(e.key)) return;
    const its = itemsOf(c).filter((x) => !x.disabled && x.getClientRects().length);
    const i = its.indexOf(item); if (i < 0) return;
    const n = e.key === 'Home' ? 0 : e.key === 'End' ? its.length - 1 : Math.max(0, Math.min(its.length - 1, i + (e.key === keys[0] ? -1 : 1)));
    e.preventDefault();
    its[n].focus();
    its[n].scrollIntoView({ block: 'nearest', inline: 'nearest' });
  });

  // icon-only buttons say what they do on hover (desktop)
  if (matchMedia('(hover: hover) and (pointer: fine)').matches) {
    document.addEventListener('mouseover', (e) => {
      const b = e.target.closest?.('button[aria-label]:not([title]), a[aria-label]:not([title])');
      if (b && !b.textContent.trim()) b.title = b.getAttribute('aria-label');
    }, { passive: true });
  }
}

/** Load icons3.svg into the page once (standalone pages; the console inlines it). */
export async function ensureSprite(url = 'icons3.svg') {
  if (document.getElementById('ui3-sprite')) return;
  const txt = await (await fetch(url)).text();
  const box = document.createElement('div');
  box.innerHTML = txt;
  const svg = box.querySelector('svg');
  if (svg) document.body.prepend(svg);
}

/** Relative time, short: "now", "4m", "2h", "3d". */
export function ago(ms, now = Date.now()) {
  const s = Math.max(0, Math.round((now - ms) / 1000));
  if (s < 45) return 'now';
  const m = Math.round(s / 60); if (m < 60) return `${m}m`;
  const h = Math.round(m / 60); if (h < 36) return `${h}h`;
  return `${Math.round(h / 24)}d`;
}

export default { esc, ic, col, mv, metric, tag, st, bar, spark, placeSegs, bindSeg, ensureSprite, ago, openSheet, sheetGestures, lockScroll };

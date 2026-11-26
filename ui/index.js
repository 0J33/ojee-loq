/* ============================================================
   ojee-loq — module UI. READ ONLY.

   Two views over one telemetry stream: Monitor and Battery.

   This module shows the machine; it does not drive it. Controls
   live in the PyQt desktop app, which runs at the machine with
   a person sitting at it.

   That split is deliberate. Three surfaces — the desktop app,
   the browser on a desktop, the browser on a phone — had drifted
   into three different subsets of the same controls, which is
   worse than one surface having them and one not. It also means
   the auto-revert, the confirm dialogs and the privileged write
   paths no longer need to be reachable over the tailnet.

   The agent still SERVES /api/control, /api/revert and /api/kill
   for the desktop app; this UI simply never calls them.

   Design points that are not obvious:

   * The skeleton is built ONCE per view and repainted by id.
     Re-rendering innerHTML on every SSE tick would restart the
     sparklines and flicker every readout once a second.

   * Readouts use tabular figures. Proportional digits re-flow the
     row as values change, and a number that dances is harder to
     read than one that is still.
   ============================================================ */

let ctx = null;
let root = null;
let view = 'monitor';

let snap = null;
let caps = {};

const HIST = 90;              // ~90s of history at one sample a second
const hist = { cpuTemp: [], gpuTemp: [], cpuUsage: [], gpuUsage: [], cpuW: [], gpuW: [] };

/* ── helpers ──────────────────────────────────────────────────────────── */

const esc = (s) => String(s ?? '').replace(/[&<>"']/g,
  (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const $ = (sel) => root?.querySelector(sel);
const num = (v, d = 0) => (v === null || v === undefined || Number.isNaN(v) ? '—' : Number(v).toFixed(d));

function fmtBytes(n) {
  if (!n && n !== 0) return '—';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i += 1; }
  return `${n.toFixed(i ? 1 : 0)} ${u[i]}`;
}
const fmtRate = (bps) => `${fmtBytes(bps)}/s`;
/* Splits "20.5 KB/s" into ["20.5", "KB/s"] so the number renders at .value
   size and the unit in the <sup>, like every other tile. Baked together it
   was one long string that wrapped onto a second line. */
const splitRate = (bps) => { const t = fmtRate(bps); const i = t.indexOf(' ');
  return i < 0 ? [t, ''] : [t.slice(0, i), t.slice(i + 1)]; };

/** Heat band for a temperature readout. Colour is reinforcement; the number
 *  is always right next to it. */
function heat(c, warn, hot) {
  if (c === null || c === undefined) return '';
  if (c >= hot) return 'hot';
  if (c >= warn) return 'warn';
  return '';
}

function push(arr, v) {
  if (v === null || v === undefined || Number.isNaN(v)) return;
  arr.push(Number(v));
  if (arr.length > HIST) arr.shift();
}

/* ── small render primitives (ojee-ui v3) ────────────────────────────── */

/* A v3 metric cell: .ml label, .mv figure with its unit in .u, .cap note.
 * Cells sit in a .panel.lq-grid and are separated by hairlines, not boxed. */
function stat(id, k, v, unit = '', sub = '') {
  return `<div class="metric" id="${id}">
      <div class="ml">${esc(k)}</div>
      <div class="mv lg"><span data-v>${esc(v)}</span>${
        unit ? `<span class="u">${esc(unit)}</span>` : ''}</div>
      ${sub !== null ? `<div class="cap"><span data-sub>${esc(sub)}</span></div>` : ''}
    </div>`;
}

function setStat(id, v, sub, band) {
  const el = $(`#${id}`);
  if (!el) return;
  const vEl = el.querySelector('[data-v]');
  if (vEl && vEl.textContent !== String(v)) vEl.textContent = v;
  if (sub !== undefined) {
    const s = el.querySelector('[data-sub]');
    if (s && s.textContent !== String(sub)) s.textContent = sub;
  }
  if (band !== undefined) {
    // v3 status on the figure and its label: .warn / .err — never colour
    // alone, the number is right there.
    const cls = band === 'hot' ? 'err' : band ? 'warn' : '';
    for (const e of [el.querySelector('.mv'), el.querySelector('.ml')]) {
      if (!e) continue;
      e.classList.remove('warn', 'err');
      if (cls) e.classList.add(cls);
    }
  }
}

/* Writes both halves of a rate readout: the number into [data-v] and the
   unit into the cell's .u. */
function setRate(id, bps) {
  const [n, u] = splitRate(bps);
  setStat(id, n);
  const unit = $(`#${id}`)?.querySelector('.u');
  if (unit && unit.textContent !== u) unit.textContent = u;
}

function sparkline(id, label, unit) {
  return `<div class="panel lq-chart">
    <div class="ml">${esc(label)}</div>
    <div class="mv"><span id="${id}-now">—</span><span class="u">${esc(unit)}</span></div>
    <div class="sp" id="${id}" role="img" aria-label="${esc(label)} over the last 90 seconds"></div>
  </div>`;
}

/** v3 .sp into a fixed 300x48 viewBox: dashed midline, a 10% area, the
 *  line, and the end dot. The SVG scales; the geometry never recomputes. */
function drawSpark(id, data, { min = 0, max = 100 } = {}) {
  const box = $(`#${id}`);
  if (!box) return;
  if (data.length < 2) { box.classList.add('empty'); box.innerHTML = ''; return; }
  box.classList.remove('empty');
  const lo = Math.min(min, ...data);
  const hi = Math.max(max, ...data);
  const span = Math.max(1e-6, hi - lo);
  const step = 300 / Math.max(1, HIST - 1);
  const pts = data.map((v, i) => [(i + (HIST - data.length)) * step, 46 - ((v - lo) / span) * 44]);
  const d = pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`).join('');
  const [lx, ly] = pts[pts.length - 1];
  box.innerHTML =
    `<svg viewBox="0 0 300 48" preserveAspectRatio="none" aria-hidden="true">
       <line class="t" x1="0" y1="24" x2="300" y2="24"/>
       <path class="a" d="${d}L${lx.toFixed(1)},48L${pts[0][0].toFixed(1)},48Z"/>
       <path class="l" d="${d}"/></svg>
     <span class="end" style="top:${(ly / 48 * 100).toFixed(1)}%"></span>`;
}

const sec = (title, note = '', body = '') => `<section class="sec">
    <div class="sh"><h2>${title}</h2>${note ? `<span class="note" ${note.startsWith('id=') ? note : ''}>${note.startsWith('id=') ? '—' : esc(note)}</span>` : ''}</div>
    ${body}</section>`;

function viewMonitor() {
  return `
    ${sec('CPU', 'id="lq-cpu-model"', `<div class="panel">
      <div class="lq-grid c4">
        ${stat('lq-cpu-usage', 'Load', '—', '%', null)}
        ${stat('lq-cpu-temp', 'Temperature', '—', '°C', null)}
        ${stat('lq-cpu-w', 'Package', '—', 'W', 'of — W limit')}
        ${stat('lq-cpu-thr', 'Throttle events', '—', '', null)}
      </div>
      <div class="lq-cores" id="lq-cores" role="img" aria-label="Per-core load"></div>
    </div>`)}

    ${sec('GPU', 'id="lq-gpu-model"', `<div class="panel lq-grid">
        ${stat('lq-gpu-usage', 'Load', '—', '%', null)}
        ${stat('lq-gpu-temp', 'Temperature', '—', '°C', null)}
        ${stat('lq-gpu-w', 'Draw', '—', 'W', null)}
        ${stat('lq-gpu-clk', 'Core clock', '—', 'MHz', 'mem — MHz')}
        ${stat('lq-gpu-vram', 'VRAM', '—', '', '— of —')}
      </div>`)}

    ${sec('History', 'last 90 seconds', `<div class="lq-charts">
      ${sparkline('lq-sp-cput', 'CPU temperature', '°C')}
      ${sparkline('lq-sp-gput', 'GPU temperature', '°C')}
      ${sparkline('lq-sp-cpuu', 'CPU load', '%')}
      ${sparkline('lq-sp-gpuu', 'GPU load', '%')}
    </div>`)}

    ${sec('Cooling and I/O', '', `<div class="panel lq-grid">
      ${stat('lq-fan-cpu', 'CPU fan', '—', 'rpm', null)}
      ${stat('lq-fan-gpu', 'GPU fan', '—', 'rpm', null)}
      ${stat('lq-net-rx', 'Network down', '—', 'B/s', null)}
      ${stat('lq-net-tx', 'Network up', '—', 'B/s', null)}
      ${stat('lq-dsk-r', 'Disk read', '—', 'B/s', null)}
      ${stat('lq-dsk-w', 'Disk write', '—', 'B/s', null)}
    </div>`)}`;
}

function viewBattery() {
  const h = snap?.battery?.history;
  const on = !!snap?.state?.conservation;
  return `
    ${sec('Battery', '', `<div class="panel lq-grid">
      ${stat('lq-bat-pct', 'Charge', '—', '%', null)}
      ${stat('lq-bat-status', 'Status', '—', '', null)}
      ${stat('lq-bat-w', 'Flow', '—', 'W', null)}
      ${stat('lq-bat-health', 'Health', '—', '%', null)}
      ${stat('lq-bat-cycles', 'Cycles', '—', '', null)}
    </div>`)}
    ${sec('Charging', '', `<div class="panel">
      <div class="set">
        <div class="t">Conservation mode</div>
        <div class="d">Caps charging at about 80% to extend the pack’s life. Change it in the desktop app.</div>
        <div class="ctrl"><span class="tag${on ? ' ok' : ''}">${on ? 'On' : 'Off'}</span></div>
      </div>
    </div>`)}
    ${h ? sec('Health history', '', `<div class="panel rows">
      <div class="row"><span class="grow">Tracking since</span><span class="m">${esc(h.since || '—')}</span></div>
      <div class="row"><span class="grow">First reading</span><span class="m">${esc(h.first_h ?? '—')}%</span></div>
      <div class="row"><span class="grow">Latest reading</span><span class="m">${esc(h.cur_h ?? '—')}%</span></div>
      <div class="row"><span class="grow">Samples</span><span class="m">${esc(h.n ?? 0)}</span></div>
    </div>`) : ''}`;
}

function paint() {
  if (!snap || !root) return;

  if (view === 'monitor') {
    const c = snap.cpu || {}; const g = snap.gpu || {}; const f = snap.fans || {}; const io = snap.io || {};
    const m = $('#lq-cpu-model'); if (m) m.textContent = c.model || '';
    const gm = $('#lq-gpu-model'); if (gm) gm.textContent = g.model || '';

    setStat('lq-cpu-usage', num(c.usage, 1));
    setStat('lq-cpu-temp', num(c.tempC, 0), undefined, heat(c.tempC, 85, 95));
    setStat('lq-cpu-w', num(c.watts, 1), `of ${num(c.tdp)} W limit`);
    setStat('lq-cpu-thr', c.throttled === null ? '—' : Number(c.throttled).toLocaleString());

    setStat('lq-gpu-usage', num(g.usage, 0));
    setStat('lq-gpu-temp', num(g.tempC, 0), undefined, heat(g.tempC, 80, 88));
    setStat('lq-gpu-w', num(g.watts, 1));
    setStat('lq-gpu-clk', num(g.clockMhz, 0), `mem ${num(g.memClockMhz, 0)} MHz`);
    setStat('lq-gpu-vram', `${Math.round((g.vramUsedMb / (g.vramTotalMb || 1)) * 100)}%`,
      `${num(g.vramUsedMb, 0)} of ${num(g.vramTotalMb, 0)} MB`);

    setStat('lq-fan-cpu', f.cpuRpm ?? '—');
    setStat('lq-fan-gpu', f.gpuRpm ?? '—');
    setRate('lq-net-rx', io.netRxPerS);
    setRate('lq-net-tx', io.netTxPerS);
    setRate('lq-dsk-r', io.diskReadPerS);
    setRate('lq-dsk-w', io.diskWritePerS);

    const grid = $('#lq-cores');
    if (grid) {
      const cores = c.cores || [];
      if (grid.children.length !== cores.length) {
        grid.innerHTML = cores.map((_, i) =>
          `<div class="lq-cell" title="Core ${i}"><span></span></div>`).join('');
      }
      cores.forEach((v, i) => {
        const cell = grid.children[i];
        if (!cell) return;
        const band = v >= 75 ? 3 : v >= 45 ? 2 : v >= 15 ? 1 : 0;
        if (cell.getAttribute('data-load') !== String(band)) cell.setAttribute('data-load', String(band));
        const t = String(Math.round(v));
        if (cell.firstChild.textContent !== t) cell.firstChild.textContent = t;
      });
    }

    drawSpark('lq-sp-cput', hist.cpuTemp, { min: 30, max: 100 });
    drawSpark('lq-sp-gput', hist.gpuTemp, { min: 30, max: 95 });
    drawSpark('lq-sp-cpuu', hist.cpuUsage, { min: 0, max: 100 });
    drawSpark('lq-sp-gpuu', hist.gpuUsage, { min: 0, max: 100 });
    const setNow = (id, v, d) => { const e = $(id); if (e) e.textContent = num(v, d); };
    setNow('#lq-sp-cput-now', snap.cpu?.tempC, 0);
    setNow('#lq-sp-gput-now', snap.gpu?.tempC, 0);
    setNow('#lq-sp-cpuu-now', snap.cpu?.usage, 1);
    setNow('#lq-sp-gpuu-now', snap.gpu?.usage, 0);
  }

  if (view === 'battery') {
    const b = snap.battery || {};
    setStat('lq-bat-pct', b.percent ?? '—', undefined,
      b.percent !== null && b.percent <= 15 ? 'hot' : '');
    setStat('lq-bat-status', b.status || '—');
    setStat('lq-bat-w', num(b.powerW, 1));
    setStat('lq-bat-health', b.healthPct ?? '—');
    setStat('lq-bat-cycles', b.cycles ?? '—');
  }

}


function renderView() {
  const body = $('#lq-body');
  if (!body) return;
  body.innerHTML = view === 'battery' ? viewBattery() : viewMonitor();
  paint();
}

/* ── module contract ──────────────────────────────────────────────────── */

export default {
  async mount(mountEl, context) {
    root = mountEl;
    ctx = context;
    // The host mounts us AT a view — a deep link or a reload on #/loq/battery
    // arrives here, not through setView.
    view = context.view || 'monitor';

    if (!document.getElementById('lq-css')) {
      const link = document.createElement('link');
      link.id = 'lq-css';
      link.rel = 'stylesheet';
      link.href = `${ctx.base}/ui/loq.css`;
      document.head.appendChild(link);
    }

    mountEl.innerHTML = `<div class="lq"><div id="lq-body">
      <div class="skeleton" style="height:220px;border-radius:8px"></div>
    </div></div>`;

    try {
      snap = await ctx.api('/state');
      caps = snap.controls || {};
    } catch (e) {
      mountEl.innerHTML = `<div class="panel"><div class="empty">
        <b>The LOQ agent is not answering.</b> ${esc(e.message)}</div></div>`;
      return;
    }

    renderView();

    ctx.sse('/events', {
      onMessage: (data) => {
        snap = data;
        caps = data.controls || caps;
        push(hist.cpuTemp, data.cpu?.tempC);
        push(hist.gpuTemp, data.gpu?.tempC);
        push(hist.cpuUsage, data.cpu?.usage);
        push(hist.gpuUsage, data.gpu?.usage);
        push(hist.cpuW, data.cpu?.watts);
        push(hist.gpuW, data.gpu?.watts);
        paint();
      },
    });
  },

  async setView(next) {
    if (next && next !== view) {
      view = next;
      renderView();
    }
  },

  async unmount() {
    snap = null;
    caps = {};
    for (const k of Object.keys(hist)) hist[k].length = 0;
    view = 'monitor';
    root = null;
    ctx = null;
  },
};

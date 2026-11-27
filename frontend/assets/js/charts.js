// Small dependency-free SVG charts for the Model insights page: horizontal bars, a labelled scatter, and line charts
// with a crosshair. Conventions (dataviz method): thin marks (bars ≤ 22 px, 4 px rounded data-end, square at the
// baseline; 2 px lines; ≥ 8 px dots with a 2 px surface ring), solid hairline grid, values labelled selectively, a
// legend for ≥ 2 series, a tooltip on hover *and* keyboard focus with hit areas ≥ 24 px, and a table view for every
// chart (tooltips never gate a value). Text uses text tokens, never the series colour. Every label is inserted with
// textContent — names come from the server.

const NS = 'http://www.w3.org/2000/svg';

function el(tag, attrs = {}, parent) {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (parent) parent.appendChild(n);
  return n;
}

function text(parent, x, y, s, attrs = {}) {
  const t = el('text', { x, y, ...attrs }, parent);
  t.textContent = s;
  return t;
}

const niceTicks = (max, n = 4) => {
  if (max <= 0) return [0];
  const raw = max / n, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw);
  // ceil: the last tick must reach the largest value, or bars run past the axis (and out of the card)
  return Array.from({ length: Math.ceil(max / step - 1e-9) + 1 }, (_, i) => +(i * step).toPrecision(6));
};

/** One tooltip per chart. rows: [{value, label, color}] — value is the strong part, the series name follows. */
function tooltip(host) {
  const tip = document.createElement('div');
  tip.className = 'chart-tip';
  tip.hidden = true;
  host.appendChild(tip);
  return {
    show(title, rows, x, y) {
      tip.replaceChildren();
      const h = document.createElement('div');
      h.className = 'chart-tip-title';
      h.textContent = title;
      tip.appendChild(h);
      for (const r of rows) {
        const row = document.createElement('div');
        row.className = 'chart-tip-row';
        if (r.color) { const k = document.createElement('span'); k.className = 'key'; k.style.background = r.color; row.appendChild(k); }
        const v = document.createElement('strong'); v.textContent = r.value; row.appendChild(v);
        const l = document.createElement('span'); l.className = 'muted'; l.textContent = ` ${r.label}`; row.appendChild(l);
        tip.appendChild(row);
      }
      tip.hidden = false;
      const w = host.clientWidth, tw = tip.offsetWidth;
      tip.style.left = `${Math.min(Math.max(4, x + 12), w - tw - 4)}px`;
      tip.style.top = `${Math.max(4, y - tip.offsetHeight - 10)}px`;
    },
    hide() { tip.hidden = true; },
  };
}

/** Hover + focus on a hit target → tooltip. */
function bindTip(target, tip, host, title, rows) {
  const at = (e) => {
    const r = host.getBoundingClientRect();
    const b = target.getBoundingClientRect();
    const x = e?.clientX ?? b.left + b.width / 2, y = e?.clientY ?? b.top;
    tip.show(title, rows, x - r.left, y - r.top);
  };
  target.addEventListener('pointermove', at);
  target.addEventListener('focus', () => at());
  target.addEventListener('pointerleave', () => tip.hide());
  target.addEventListener('blur', () => tip.hide());
}

function legend(host, items) {
  const lg = document.createElement('div');
  lg.className = 'chart-legend';
  for (const it of items) {
    const s = document.createElement('span');
    const k = document.createElement('span');
    k.className = `key ${it.kind || 'dot'}`;
    k.style.background = it.color;
    s.append(k, document.createTextNode(it.label));
    lg.appendChild(s);
  }
  host.appendChild(lg);
}

/** A <details> table view: columns [{key, label, fmt?, num?}], rows = objects. */
export function tableView(host, columns, rows, summary = 'Show as table') {
  const d = document.createElement('details');
  d.className = 'chart-table';
  const s = document.createElement('summary');
  s.textContent = summary;
  d.appendChild(s);
  const wrap = document.createElement('div');
  wrap.className = 'table-wrap';
  const t = document.createElement('table');
  t.className = 'table';
  const hr = t.createTHead().insertRow();
  for (const c of columns) { const th = document.createElement('th'); th.textContent = c.label; hr.appendChild(th); }
  const tb = t.createTBody();
  for (const r of rows) {
    const tr = tb.insertRow();
    for (const c of columns) {
      const td = tr.insertCell();
      if (c.num) td.className = 'num';
      const v = r[c.key];
      td.textContent = v === null || v === undefined ? '—' : c.fmt ? c.fmt(v, r) : String(v);
    }
  }
  wrap.appendChild(t);
  d.appendChild(wrap);
  host.appendChild(d);
}

/**
 * Horizontal bars. rows: [{label, value, color, detail: [{value, label}]}]; value label at the bar tip.
 * opts: {fmt(v) → string, max?}
 */
export function hbars(host, rows, { fmt = (v) => String(v), max } = {}) {
  host.replaceChildren();
  host.classList.add('chart');
  const W = Math.max(280, host.clientWidth), bar = 18, gap = 14, left = Math.min(150, W * 0.34), right = 64;
  const H = rows.length * (bar + gap) + 26;
  const top = Math.max(...rows.map((r) => r.value), 0) || 1;
  const ticks = niceTicks(max ?? top);
  const xmax = ticks[ticks.length - 1] || 1;
  const sx = (v) => left + (v / xmax) * (W - left - right);
  const svg = el('svg', { width: W, height: H, role: 'img', 'aria-label': rows.map((r) => `${r.label} ${fmt(r.value)}`).join(', ') }, host);
  const tip = tooltip(host);
  for (const t of ticks) {
    el('line', { x1: sx(t), x2: sx(t), y1: 0, y2: H - 20, class: 'grid' }, svg);
    text(svg, sx(t), H - 6, fmt(t), { class: 'tick', 'text-anchor': 'middle' });
  }
  rows.forEach((r, i) => {
    const y = i * (bar + gap) + 6, w = Math.max(0, sx(r.value) - left);
    text(svg, left - 10, y + bar / 2 + 4, r.label, { class: 'label', 'text-anchor': 'end' });
    // square at the baseline, 4 px rounded data-end
    const rr = Math.min(4, w / 2);
    el('path', { d: `M${left},${y}h${w - rr}a${rr},${rr} 0 0 1 ${rr},${rr}v${bar - 2 * rr}a${rr},${rr} 0 0 1 -${rr},${rr}h-${w - rr}z`, fill: r.color, class: 'mark' }, svg);
    text(svg, left + w + 6, y + bar / 2 + 4, fmt(r.value), { class: 'value' });
    const hit = el('rect', { x: 0, y: y - gap / 2, width: W, height: bar + gap, fill: 'transparent', tabindex: 0, 'aria-label': `${r.label}: ${fmt(r.value)}` }, svg);
    bindTip(hit, tip, host, r.label, [{ value: fmt(r.value), label: r.valueLabel || '', color: r.color }, ...(r.detail || [])]);
  });
}

/**
 * Scatter with direct labels. points: [{label, x, y, color, muted?, detail}]
 * opts: {xLabel, yLabel, xFmt, yFmt, xLog, yMin, yMax}
 */
export function scatter(host, points, o = {}) {
  host.replaceChildren();
  host.classList.add('chart');
  const W = Math.max(300, host.clientWidth), H = 300, m = { l: 52, r: 24, t: 14, b: 44 };
  const xs = points.map((p) => p.x), ys = points.map((p) => p.y);
  const xlo = o.xLog ? 10 ** Math.floor(Math.log10(Math.min(...xs))) : 0;
  const xhi = o.xLog ? 10 ** Math.ceil(Math.log10(Math.max(...xs))) : Math.max(...xs) * 1.1;
  const ylo = o.yMin ?? Math.min(...ys), yhi = o.yMax ?? Math.max(...ys);
  const fx = (v) => o.xLog ? (Math.log10(v) - Math.log10(xlo)) / (Math.log10(xhi) - Math.log10(xlo)) : (v - xlo) / (xhi - xlo);
  const sx = (v) => m.l + fx(v) * (W - m.l - m.r);
  const sy = (v) => m.t + (1 - (v - ylo) / (yhi - ylo || 1)) * (H - m.t - m.b);
  const svg = el('svg', { width: W, height: H, role: 'img', 'aria-label': `${o.yLabel} against ${o.xLabel}` }, host);
  const tip = tooltip(host);
  const xt = o.xLog ? Array.from({ length: Math.round(Math.log10(xhi / xlo)) + 1 }, (_, i) => xlo * 10 ** i) : niceTicks(xhi);
  for (const t of xt) { el('line', { x1: sx(t), x2: sx(t), y1: m.t, y2: H - m.b, class: 'grid' }, svg); text(svg, sx(t), H - m.b + 16, o.xFmt(t), { class: 'tick', 'text-anchor': 'middle' }); }
  const yt = Array.from({ length: 5 }, (_, i) => ylo + (i * (yhi - ylo)) / 4);
  for (const t of yt) { el('line', { x1: m.l, x2: W - m.r, y1: sy(t), y2: sy(t), class: 'grid' }, svg); text(svg, m.l - 8, sy(t) + 4, o.yFmt(t), { class: 'tick', 'text-anchor': 'end' }); }
  text(svg, (m.l + W - m.r) / 2, H - 6, o.xLabel, { class: 'axis-title', 'text-anchor': 'middle' });
  text(svg, 12, m.t + (H - m.t - m.b) / 2, o.yLabel, { class: 'axis-title', 'text-anchor': 'middle', transform: `rotate(-90 12 ${m.t + (H - m.t - m.b) / 2})` });
  for (const p of points) {
    const cx = sx(p.x), cy = sy(Math.min(Math.max(p.y, ylo), yhi));
    el('circle', { cx, cy, r: 5, fill: p.color, class: 'dot' }, svg);
    const right = cx < W - 120;
    text(svg, cx + (right ? 10 : -10), cy - 8, p.label, { class: 'label', 'text-anchor': right ? 'start' : 'end' });
    const hit = el('circle', { cx, cy, r: 14, fill: 'transparent', tabindex: 0, 'aria-label': `${p.label}: ${o.xFmt(p.x)}, ${o.yFmt(p.y)}` }, svg);
    bindTip(hit, tip, host, p.label, [{ value: o.yFmt(p.y), label: o.yLabel }, { value: o.xFmt(p.x), label: o.xLabel }, ...(p.detail || [])]);
  }
}

/**
 * Lines over a shared numeric x. series: [{label, color, values}] (same length as x).
 * opts: {x: number[], xLabel, yFmt, yMax?, marker?: {x, label}} — a crosshair snaps to the nearest x and lists every
 * series (arrow keys move it when focused). Identity comes from the legend (added for ≥ 2 series): these curves
 * converge at their ends, where direct end labels would collide.
 */
export function lines(host, series, o) {
  host.replaceChildren();
  host.classList.add('chart');
  const W = Math.max(260, host.clientWidth), H = 220, m = { l: 48, r: 16, t: 12, b: 40 };
  const x = o.x, x0 = x[0], x1 = x[x.length - 1];
  const yhi = o.yMax ?? Math.max(1e-9, ...series.flatMap((s) => s.values));
  const yt = niceTicks(yhi), ytop = yt[yt.length - 1] || yhi;
  const sx = (v) => m.l + ((v - x0) / (x1 - x0)) * (W - m.l - m.r);
  const sy = (v) => m.t + (1 - v / ytop) * (H - m.t - m.b);
  const svg = el('svg', { width: W, height: H, role: 'img', 'aria-label': `${series.map((s) => s.label).join(', ')} by ${o.xLabel}` }, host);
  for (const t of yt) { el('line', { x1: m.l, x2: W - m.r, y1: sy(t), y2: sy(t), class: 'grid' }, svg); text(svg, m.l - 8, sy(t) + 4, o.yFmt(t), { class: 'tick', 'text-anchor': 'end' }); }
  for (const t of niceTicks(x1 - x0, 5).map((d) => +(x0 + d).toFixed(2)).filter((t) => t <= x1 + 1e-9)) {
    text(svg, sx(t), H - m.b + 16, t.toFixed(2), { class: 'tick', 'text-anchor': 'middle' });
  }
  text(svg, (m.l + W - m.r) / 2, H - 4, o.xLabel, { class: 'axis-title', 'text-anchor': 'middle' });
  if (o.marker) {
    el('line', { x1: sx(o.marker.x), x2: sx(o.marker.x), y1: m.t, y2: H - m.b, class: 'marker' }, svg);
    text(svg, sx(o.marker.x) + 5, m.t + 10, o.marker.label, { class: 'marker-label' });
  }
  for (const s of series) {
    const d = s.values.map((v, i) => `${i ? 'L' : 'M'}${sx(x[i]).toFixed(1)},${sy(v).toFixed(1)}`).join('');
    el('path', { d, stroke: s.color, class: 'line' }, svg);
  }
  const cross = el('line', { y1: m.t, y2: H - m.b, class: 'crosshair', visibility: 'hidden' }, svg);
  const tip = tooltip(host);
  const hit = el('rect', { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: 'transparent', tabindex: 0, 'aria-label': 'Move across to read values' }, svg);
  let ki = Math.round(x.length / 2);
  const showAt = (i, px, py) => {
    const cx = sx(x[i]);
    cross.setAttribute('x1', cx); cross.setAttribute('x2', cx); cross.setAttribute('visibility', 'visible');
    tip.show(`${o.xLabel} ${x[i].toFixed(2)}`, series.map((s) => ({ value: o.yFmt(s.values[i]), label: s.label, color: s.color })), px ?? cx, py ?? m.t + 20);
  };
  hit.addEventListener('pointermove', (e) => {
    const r = svg.getBoundingClientRect();
    const v = x0 + ((e.clientX - r.left - m.l) / (W - m.l - m.r)) * (x1 - x0);
    ki = Math.max(0, Math.min(x.length - 1, Math.round((v - x0) / ((x1 - x0) / (x.length - 1)))));
    showAt(ki, e.clientX - host.getBoundingClientRect().left, e.clientY - host.getBoundingClientRect().top);
  });
  hit.addEventListener('focus', () => showAt(ki));
  hit.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') { ki = Math.max(0, Math.min(x.length - 1, ki + (e.key === 'ArrowRight' ? 1 : -1))); showAt(ki); e.preventDefault(); }
  });
  const hide = () => { tip.hide(); cross.setAttribute('visibility', 'hidden'); };
  hit.addEventListener('pointerleave', hide);
  hit.addEventListener('blur', hide);
  if (series.length >= 2) legend(host, series.map((s) => ({ label: s.label, color: s.color, kind: 'line' })));
}

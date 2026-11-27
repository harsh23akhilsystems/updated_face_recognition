// Model insights: which model is best from every angle — speed, memory, accuracy, sign-in safety, licence — and *why*
// each recent sign-in / recognition ended the way it did.
//
// Two data sources (GET /api/v1/insights):
// * live, in-memory server metrics: stage latency, process CPU/RAM, the last decisions with every model's score vs its
//   threshold and a one-sentence reason (refreshed every few seconds, previous render kept while refetching);
// * the last `facegate benchmark` report: every model on disk measured alone (load time, RAM, latency) and, when run
//   on a labelled folder, accuracy (AUC, EER, TAR@FAR) and a 1:N sign-in simulation across thresholds.
// Charts come from charts.js (each has hover/focus tooltips and a table view). Model colours are the validated
// categorical tokens; models not in use are drawn in the neutral ink so a chart never carries more than three hues.

import { api } from '../api.js';
import { hbars, lines, scatter, tableView } from '../charts.js';
import { emptyState, esc, fmtNum, icon, loadingRow, meter, MODEL_COLOR, MODEL_LABEL, timeAgo } from '../ui.js';

export const title = 'Model insights';
export const subtitle = 'Speed, resources and accuracy of every model — and why each decision was made';

const REFRESH_MS = 4000;
const NEUTRAL = 'var(--text-muted)';
const pct = (v, d = 1) => (v === null || v === undefined ? '—' : `${(v * 100).toFixed(d)}%`);
const ms = (v) => (v === null || v === undefined ? '—' : v >= 100 ? `${Math.round(v)} ms` : `${v.toFixed(1)} ms`);
const mb = (v) => (v === null || v === undefined ? '—' : `${Math.round(v)} MB`);
const label = (m) => MODEL_LABEL[m] || m;
const color = (m, inUse = true) => (inUse ? MODEL_COLOR[m] || NEUTRAL : NEUTRAL);
const STAGE = { request: 'Whole request', detect: 'Find face', embed: 'Recognise', match: 'Match in gallery' };
const OUTCOME = {
  signed_in: ['success', 'Signed in'], match: ['success', 'Recognised'], unknown: ['danger', 'Unknown'],
  uncertain: ['warning', 'Uncertain'], refused: ['danger', 'Refused'], no_account: ['warning', 'No linked login'],
  framing: ['info', 'Framing hint'], locked: ['danger', 'Locked out'], liveness: ['danger', 'Liveness failed'],
  no_face: ['', 'No face'], unavailable: ['warning', 'Unavailable'], off: ['', 'Turned off'],
};

export function render() {
  return `
  <div class="grid grid-4" id="ins-kpis">${loadingRow(92).repeat(4)}</div>
  <section class="card" style="margin-top:16px"><div class="card-head"><h2>Active setup</h2>
    <a class="btn btn-sm" href="#/settings">${icon('sliders')}Thresholds</a></div>
    <div class="card-body ins-setup" id="ins-setup">${loadingRow(32)}</div></section>
  <section class="card" style="margin-top:16px"><div class="card-head"><h2>Best model, by perspective</h2>
    <span class="small muted" id="ins-bench-when"></span></div>
    <div class="card-body" id="ins-best">${loadingRow(80)}</div></section>
  <div class="ins-grid-2" style="margin-top:16px">
    <section class="card"><div class="card-head"><h2>Where the time goes</h2><span class="small muted">live · median per step</span></div>
      <div class="card-body" id="ins-time">${loadingRow(160)}</div></section>
    <section class="card"><div class="card-head"><h2>Memory per model</h2><span class="small muted">benchmark · each model alone</span></div>
      <div class="card-body" id="ins-mem">${loadingRow(160)}</div></section>
  </div>
  <section class="card" style="margin-top:16px"><div class="card-head"><h2>Speed vs accuracy</h2>
    <span class="small muted">up-left is better</span></div>
    <div class="card-body" id="ins-scatter">${loadingRow(260)}</div></section>
  <section class="card" style="margin-top:16px"><div class="card-head"><h2>All models compared</h2></div>
    <div id="ins-table">${loadingRow(160)}</div></section>
  <section class="card" style="margin-top:16px"><div class="card-head"><h2 id="ins-thr-title">Why the sign-in threshold is set where it is</h2></div>
    <div class="card-body" id="ins-thr">${loadingRow(220)}</div></section>
  <div class="ins-grid-2" style="margin-top:16px">
    <section class="card"><div class="card-head"><h2>Recent sign-ins — why</h2><span class="small muted">live</span></div>
      <div id="ins-why-sign">${loadingRow(120)}</div></section>
    <section class="card"><div class="card-head"><h2>Recent recognitions — why</h2><span class="small muted">live</span></div>
      <div id="ins-why-rec">${loadingRow(120)}</div></section>
  </div>
  <section class="card card-pad" style="margin-top:16px" id="ins-howto"></section>`;
}

const kpi = (ic, cls, lab, value, sub) => `
  <div class="card kpi"><div class="kpi-icon ${cls}">${icon(ic)}</div>
  <div><div class="kpi-label">${lab}</div><div class="kpi-value">${value}</div><div class="kpi-sub">${sub}</div></div></div>`;

function paintKpis(root, d) {
  const s = d.latency['request:sign_in'], r = d.latency['request:recognize'], res = d.resources;
  root.querySelector('#ins-kpis').innerHTML =
    kpi('key', '', 'Face sign-in time', s ? ms(s.p50) : '—', s ? `95% under ${ms(s.p95)} · ${fmtNum(s.count)} attempts` : 'No sign-ins since the server started') +
    kpi('camera', '', 'Recognition per frame', r ? ms(r.p50) : '—', r ? `95% under ${ms(r.p95)} · ${fmtNum(r.count)} frames` : 'Open Live recognition to measure') +
    kpi('layers', '', 'Server memory', mb(res.process_rss_mb), `machine ${res.machine_memory_used_percent}% of ${fmtNum(Math.round(res.machine_memory_total_mb / 1024))} GB used`) +
    kpi('cpu', res.process_cpu_of_machine_percent > 80 ? 'warning' : '', 'Server CPU', `${res.process_cpu_of_machine_percent}%`, `of ${res.logical_cpus} logical CPUs · machine ${res.machine_cpu_percent}%`);
}

function paintSetup(root, d) {
  const u = d.setup;
  const chip = (t, v) => `<span class="badge plain">${esc(t)}: <strong>${esc(v)}</strong></span>`;
  root.querySelector('#ins-setup').innerHTML = [
    chip('Detector', `${label(u.detector)} @ ${u.detector_input.join('×')}`),
    chip('Recognizers', u.recognizers.map(label).join(' + ') || 'none'),
    chip('Live mode', `${label(u.effective_mode)} ≥ ${u.effective_mode === 'fusion' || u.effective_mode === 'strict' ? u.fusion_threshold : u.thresholds[u.effective_mode]}`),
    chip('Sign-in', `${label(u.face_mode)} ≥ ${u.face_threshold ?? 'matching thresholds'}`),
    u.learn_min_score !== null ? chip('Learns from sign-ins', `≥ ${u.learn_min_score}`) : chip('Learning', 'off'),
    ...Object.entries(u.thresholds).filter(([m]) => u.recognizers.includes(m)).map(([m, t]) => chip(`${label(m)} threshold`, t)),
  ].join('');
}

function paintTime(root, d) {
  const host = root.querySelector('#ins-time');
  const lat = d.latency;
  const keys = Object.keys(lat).filter((k) => !k.startsWith('request:')).sort((a, b) => lat[b].p50 - lat[a].p50);
  if (!keys.length) { host.innerHTML = emptyState('clock', 'No traffic yet', 'Sign in by face or open Live recognition — each step is timed here.'); return; }
  const rows = keys.map((k) => {
    const [stage, model] = k.split(':');
    return {
      label: model ? `${STAGE[stage]} · ${label(model)}` : STAGE[stage] || k,
      value: lat[k].p50, color: stage === 'embed' ? color(model) : NEUTRAL, valueLabel: 'median',
      detail: [{ value: ms(lat[k].p95), label: '95th percentile' }, { value: fmtNum(lat[k].count), label: 'runs' }],
    };
  });
  hbars(host, rows, { fmt: ms });
  const note = document.createElement('p');
  note.className = 'ins-note';
  note.textContent = '"Recognise" is per face. A sign-in runs find face → recognise (every model) → match once per frame.';
  host.appendChild(note);
  tableView(host, [{ key: 'label', label: 'Step' }, { key: 'p50', label: 'Median', fmt: ms, num: true }, { key: 'p95', label: '95th pct', fmt: ms, num: true }, { key: 'count', label: 'Runs', fmt: fmtNum, num: true }],
    keys.map((k, i) => ({ label: rows[i].label, ...lat[k] })));
}

const tar = (acc, m, far = '0.001') => acc?.models?.[m]?.tar_at_far?.[far]?.tar ?? null;

function benchRows(d) {
  const b = d.benchmark, acc = b?.accuracy, inUse = new Set(d.setup.recognizers);
  const rows = (b?.speed || []).map((r) => ({ ...r, auc: acc?.models?.[r.name]?.auc ?? null, eer: acc?.models?.[r.name]?.eer ?? null, tar3: tar(acc, r.name), tar4: tar(acc, r.name, '0.0001') }));
  if (acc?.models?.fusion) {
    const parts = rows.filter((r) => acc.fused_models.includes(r.name));
    rows.push({
      name: 'fusion', label: `Fusion (${acc.fused_models.map(label).join(' + ')})`, role: 'recognizer', in_use: acc.fused_models.every((m) => inUse.has(m)),
      licence: parts.every((p) => p.commercial) ? 'as its parts' : 'mixed', commercial: parts.every((p) => p.commercial),
      architecture: 'mean of cosine scores', file_mb: parts.reduce((a, p) => a + (p.file_mb || 0), 0),
      rss_mb: parts.reduce((a, p) => a + (p.rss_mb || 0), 0), p50_ms: parts.reduce((a, p) => a + (p.p50_ms || 0), 0),
      auc: acc.models.fusion.auc, eer: acc.models.fusion.eer, tar3: tar(acc, 'fusion'), tar4: tar(acc, 'fusion', '0.0001'),
    });
  }
  return rows;
}

function paintBest(root, d) {
  const host = root.querySelector('#ins-best');
  const b = d.benchmark;
  if (!b) { host.innerHTML = emptyState('cpu', 'No benchmark yet', 'Run the benchmark below to compare every model on this machine.'); return; }
  root.querySelector('#ins-bench-when').textContent = `benchmark ${timeAgo(b.created)} · ${b.machine.cpu || ''} · ${b.machine.logical_cpus} CPUs`;
  const recs = benchRows(d).filter((r) => r.role === 'recognizer' && !r.error);
  const by = (f, dir = 1) => [...recs].filter((r) => f(r) !== null && f(r) !== undefined).sort((a, c) => dir * (f(a) - f(c)))[0];
  const tile = (t, r, v, why) => `<div><div class="t">${t}</div><div class="v">${r ? esc(r.label || label(r.name)) : '—'}</div>
    <div class="small">${r ? (v ? `${esc(v)} — ${esc(why)}` : esc(why)) : 'Needs a benchmark with a labelled folder'}</div></div>`;
  const fastest = by((r) => r.p50_ms), light = by((r) => r.rss_mb), acc = by((r) => r.tar3, -1);
  const comm = [...recs].filter((r) => r.commercial && r.tar3 !== null).sort((a, c) => c.tar3 - a.tar3)[0];
  const curves = b.accuracy?.sign_in;
  let safest = null, safeWhy = '';
  if (curves && !curves.error) {
    const thr = d.setup.face_threshold ?? d.setup.fusion_threshold;
    const i = curves.thresholds.reduce((bi, t, k) => (Math.abs(t - thr) < Math.abs(curves.thresholds[bi] - thr) ? k : bi), 0);
    const cand = Object.entries(curves.curves).map(([m, c]) => ({ m, s: c.stranger[i], g: c.genuine[i] })).filter((x) => x.g >= 0.9).sort((a, c) => a.s - c.s || c.g - a.g)[0];
    if (cand) { safest = recs.find((r) => r.name === cand.m) || { name: cand.m }; safeWhy = `at ${curves.thresholds[i].toFixed(2)}: ${pct(cand.s, 2)} of strangers, ${pct(cand.g)} of genuine accepted`; }
  }
  host.innerHTML = `<div class="ins-best">
    ${tile('Fastest', fastest, fastest ? ms(fastest.p50_ms) + ' per face' : '', 'lowest latency, measured alone')}
    ${tile('Lightest', light, light ? mb(light.rss_mb) : '', 'least RAM once loaded')}
    ${tile('Most accurate', acc, acc ? pct(acc.tar3) : '', 'right-person rate at 1 false accept in 1,000')}
    ${tile('Safest for sign-in', safest, '', safeWhy || 'needs the sign-in simulation')}
    ${tile('Best you may ship', comm, comm ? pct(comm.tar3) : '', 'most accurate with a commercial licence')}
  </div>`;
}

function paintMem(root, d) {
  const host = root.querySelector('#ins-mem');
  const rows = (d.benchmark?.speed || []).filter((r) => !r.error && r.rss_mb !== undefined).sort((a, b) => b.rss_mb - a.rss_mb);
  if (!rows.length) { host.innerHTML = emptyState('layers', 'No benchmark yet', 'Memory is measured per model by the benchmark.'); return; }
  hbars(host, rows.map((r) => ({
    label: `${label(r.name)}${r.in_use ? '' : ' (not in use)'}`, value: r.rss_mb, color: color(r.name, r.in_use), valueLabel: 'RAM once loaded',
    detail: [{ value: `${r.file_mb} MB`, label: 'file' }, { value: ms(r.load_ms), label: 'load time' }],
  })), { fmt: mb });
  tableView(host, [{ key: 'name', label: 'Model', fmt: label }, { key: 'rss_mb', label: 'RAM', fmt: mb, num: true }, { key: 'file_mb', label: 'File', fmt: mb, num: true }, { key: 'load_ms', label: 'Load', fmt: ms, num: true }], rows);
}

function paintScatter(root, d) {
  const host = root.querySelector('#ins-scatter');
  const pts = benchRows(d).filter((r) => r.role === 'recognizer' && r.tar3 !== null && r.p50_ms);
  if (!pts.length) {
    host.innerHTML = emptyState('compare', 'Accuracy not measured yet', 'Run the benchmark with a labelled photo folder (see the bottom of this page).');
    return;
  }
  const lo = Math.min(...pts.map((p) => p.tar3)), hi = Math.max(...pts.map((p) => p.tar3));
  scatter(host, pts.map((p) => ({
    label: p.name === 'fusion' ? 'Fusion' : `${label(p.name)}${p.commercial ? '' : ' · research only'}`, x: p.p50_ms, y: p.tar3,
    color: color(p.name, p.in_use),
    detail: [{ value: p.licence, label: 'licence' }, { value: mb(p.rss_mb), label: 'RAM' }, ...(p.tar4 !== null ? [{ value: pct(p.tar4), label: 'at 1 in 10,000' }] : [])],
  })), { xLabel: 'Time per face (log scale)', yLabel: 'Right person at 1 false accept in 1,000', xFmt: ms, yFmt: (v) => pct(v), xLog: true,
    yMin: Math.max(0, Math.floor((lo - 0.01) * 100) / 100), yMax: Math.min(1, Math.ceil((hi + 0.005) * 100) / 100) });
  const note = document.createElement('p');
  note.className = 'ins-note';
  note.textContent = 'Coloured = in use; grey = on disk but not in use. Fusion time is the sum of its models. Accuracy is pairwise on the benchmark photos — webcam frames usually score lower.';
  host.appendChild(note);
}

function paintTable(root, d) {
  const host = root.querySelector('#ins-table');
  const rows = benchRows(d);
  if (!rows.length) { host.innerHTML = `<div class="card-body">${emptyState('list', 'No benchmark yet', 'Run it to fill this table.')}</div>`; return; }
  const lic = (r) => `<span class="badge ${r.commercial ? 'success' : 'warning'}">${r.commercial ? 'Commercial OK' : 'Research only'}</span> <span class="small muted">${esc(r.licence)}</span>`;
  host.innerHTML = `<div class="table-wrap"><table class="table"><thead><tr>
    <th>Model</th><th>Licence</th><th>Status</th><th>Architecture</th><th>File</th><th>RAM</th><th>Time</th><th>AUC</th><th>EER</th><th>@1:1,000</th><th>@1:10,000</th></tr></thead><tbody>
    ${rows.map((r) => `<tr><td><span class="model-swatch" style="display:inline-block;height:10px;width:10px;border-radius:50%;margin-right:6px;background:${color(r.name, r.in_use)}"></span><strong>${esc(r.label && r.name === 'fusion' ? r.label : label(r.name))}</strong><div class="small muted">${esc(r.role)}</div></td>
      <td>${lic(r)}</td><td>${r.error ? `<span class="badge danger">Error</span>` : r.in_use ? '<span class="badge success">In use</span>' : '<span class="badge">Not in use</span>'}</td>
      <td class="small">${esc(r.architecture || '')}</td><td class="num">${mb(r.file_mb)}</td><td class="num">${mb(r.rss_mb)}</td>
      <td class="num">${ms(r.p50_ms)}${r.p95_ms ? `<div class="small muted">95%: ${ms(r.p95_ms)}</div>` : ''}</td>
      <td class="num">${r.auc?.toFixed?.(4) ?? '—'}</td><td class="num">${pct(r.eer, 2)}</td><td class="num">${pct(r.tar3)}</td><td class="num">${pct(r.tar4)}</td></tr>`).join('')}
    </tbody></table></div>
    <p class="ins-note" style="padding:0 20px 14px">Time = one face for recognizers (align + embed), one frame for detectors, each model loaded alone. @1:1,000 = share of same-person pairs accepted when 1 in 1,000 different-person pairs is wrongly accepted (higher is better). EER = error rate where false accepts equal false rejects (lower is better).</p>`;
}

function paintThreshold(root, d) {
  const host = root.querySelector('#ins-thr');
  const si = d.benchmark?.accuracy?.sign_in;
  if (!si || si.error) { host.innerHTML = emptyState('shield', 'No sign-in simulation yet', si?.error || 'The benchmark simulates sign-in when run on a labelled folder.'); return; }
  const thr = d.setup.face_threshold ?? d.setup.fusion_threshold;
  root.querySelector('#ins-thr-title').textContent = `Why the sign-in threshold is ${thr}`;
  const shown = Object.keys(si.curves).filter((m) => m === 'fusion' || d.setup.recognizers.includes(m));
  const series = (key) => shown.map((m) => ({ label: label(m), color: color(m), values: si.curves[m][key] }));
  const i = si.thresholds.reduce((bi, t, k) => (Math.abs(t - thr) < Math.abs(si.thresholds[bi] - thr) ? k : bi), 0);
  const main = si.curves.fusion ? 'fusion' : shown[0];
  host.innerHTML = `<p class="small" style="margin-bottom:12px">Simulated on ${fmtNum(si.gallery_people)} enrolled people (${si.enrolled_photos_per_person} photos each):
    ${fmtNum(si.genuine_attempts)} sign-ins by enrolled people and ${fmtNum(si.stranger_attempts)} by strangers. At <strong>${thr}</strong>, ${esc(label(main))}
    accepts <strong>${pct(si.curves[main].genuine[i])}</strong> of genuine frames, the wrong person <strong>${pct(si.curves[main].wrong_person[i], 2)}</strong>,
    and <strong>${pct(si.curves[main].stranger[i], 2)}</strong> of strangers. A genuine miss just retries on the next frame; a stranger accepted signs in as someone else.</p>
    <div class="ins-grid-2"><div><h3 style="margin-bottom:6px">Right person accepted</h3><div id="ins-thr-g"></div></div>
    <div><h3 style="margin-bottom:6px">Strangers accepted</h3><div id="ins-thr-s"></div></div></div>`;
  const marker = { x: thr, label: `sign-in ${thr}` };
  lines(host.querySelector('#ins-thr-g'), series('genuine'), { x: si.thresholds, xLabel: 'threshold', yFmt: (v) => pct(v, 0), yMax: 1, marker });
  lines(host.querySelector('#ins-thr-s'), series('stranger'), { x: si.thresholds, xLabel: 'threshold', yFmt: (v) => pct(v, 1), marker });
  tableView(host, [{ key: 't', label: 'Threshold' }, ...shown.flatMap((m) => [{ key: `${m}_g`, label: `${label(m)} genuine`, fmt: (v) => pct(v), num: true }, { key: `${m}_s`, label: `${label(m)} strangers`, fmt: (v) => pct(v, 2), num: true }])],
    si.thresholds.map((t, k) => ({ t: t.toFixed(2), ...Object.fromEntries(shown.flatMap((m) => [[`${m}_g`, si.curves[m].genuine[k]], [`${m}_s`, si.curves[m].stranger[k]]])) })).filter((_, k) => k % 2 === 0));
}

function why(list, emptyTitle, emptyBody) {
  if (!list?.length) return emptyState('help', emptyTitle, emptyBody);
  return list.slice(0, 8).map((x) => {
    const [cls, text] = OUTCOME[x.outcome] || ['', x.outcome];
    const meters = Object.entries(x.per_model || {}).map(([m, v]) => meter(label(m), v.score, v.threshold ?? 0, color(m)));
    if (x.mode === 'fusion' && x.score !== undefined) meters.push(meter(`Fusion${x.kind === 'sign_in' ? ' (sign-in bar)' : ''}`, x.score, x.threshold, color('fusion')));
    return `<div class="ins-why"><div class="ins-why-head"><span class="badge ${cls}">${esc(text)}</span>
      <span class="small muted">${timeAgo(x.ts)}${x.repeats > 1 ? ` · ×${x.repeats}` : ''} · ${ms(x.ms)}${x.source ? ` · ${esc(x.source)}` : ''}</span></div>
      <div class="small">${esc(x.explanation || '')}</div>
      ${meters.length ? `<div class="ins-why-meters">${meters.join('')}</div>` : ''}</div>`;
  }).join('');
}

function paintWhy(root, d) {
  root.querySelector('#ins-why-sign').innerHTML = why(d.decisions.sign_in, 'No face sign-ins yet', 'Each attempt is explained here: every model’s score against its bar.');
  root.querySelector('#ins-why-rec').innerHTML = why(d.decisions.recognize, 'No recognitions yet', 'Open Live recognition or upload a photo.');
}

function paintHowto(root, d) {
  const b = d.benchmark;
  root.querySelector('#ins-howto').innerHTML = `<h2 style="margin-bottom:8px">Refresh the benchmark</h2>
    <p class="small muted" style="margin-bottom:8px">Measures every model file in <code>models/</code> on this machine (each loaded alone), and with a folder of labelled photos
    (<code>root/&lt;person&gt;/*.jpg</code>, ideally your own staff from your own cameras) accuracy and the sign-in simulation. Close other heavy apps first — timings include anything else running.</p>
    <div class="ins-cmd">make benchmark DATA=path/to/labelled_faces</div>
    ${b ? `<p class="ins-note">Last run ${esc(new Date(b.created).toLocaleString())} on ${esc(b.machine.os)}, ONNX Runtime ${esc(b.machine.onnxruntime)}, CPU ${b.machine.cpu_busy_before_percent ?? '—'}% busy before timing${b.accuracy ? ` · accuracy on “${esc(b.accuracy.dataset)}”: ${fmtNum(b.accuracy.people)} people, ${fmtNum(b.accuracy.images)} photos` : ' · speed only'}. Report: <code>${esc(d.benchmark_path)}</code>.</p>` : ''}`;
}

export async function mounted(root) {
  let data = null, timer = null, alive = true;
  const paintStatic = () => { if (!data) return; paintBest(root, data); paintMem(root, data); paintScatter(root, data); paintTable(root, data); paintThreshold(root, data); paintHowto(root, data); };
  const paintLive = () => { if (!data) return; paintKpis(root, data); paintSetup(root, data); paintTime(root, data); paintWhy(root, data); };
  const load = async (first) => {
    try {
      const d = await api.insights();
      if (!alive) return;
      const benchChanged = !data || data.benchmark?.created !== d.benchmark?.created;
      data = d;
      paintLive();
      if (first || benchChanged) paintStatic();
    } catch (e) {
      if (first) root.querySelector('#ins-kpis').innerHTML = `<div class="card card-pad">${esc(e.message)}</div>`;
    }
  };
  await load(true);
  timer = setInterval(() => load(false), REFRESH_MS);
  let rt = null;
  const ro = new ResizeObserver(() => { clearTimeout(rt); rt = setTimeout(() => { paintStatic(); if (data) paintTime(root, data); }, 150); });
  ro.observe(root);
  return () => { alive = false; clearInterval(timer); clearTimeout(rt); ro.disconnect(); };
}

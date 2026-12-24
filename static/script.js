'use strict';
const el = id => document.getElementById(id);
const charts = {};
const names = ['alpha', 'chord', 'reynolds', 'mach'];
const VIEWS = ['home', 'theory', 'calculator', 'geometry', 'results', 'compare', 'about', 'account', 'adminPanel'];
let csrf = '';
let person = null;
let authMode = 'login';
let loginBy = 'username';
let dataLoaded = false;
const EMAIL_RE = /^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$/;
let cpCache = null;
let refCache = null;
let su2Cache = null;
const status = message => { el('status').textContent = message; };
const authStatus = (message, kind = 'info') => {
  const box = el('authStatus');
  if (!message) { box.textContent = ''; box.hidden = true; return; }
  box.textContent = message;
  box.className = `status auth-status ${kind}`;
  box.hidden = false;
};
const inputs = () => Object.fromEntries(names.map(k => [k, Number(el(k).value)]));
const fmt = (v, d, suffix = '') => v == null ? 'requires SU2' : `${v.toFixed(d)}${suffix}`;

function showView(rawHash) {
  let target = (rawHash || '#home').replace(/^#/, '');
  if (!person) {
    target = 'account';
  } else {
    if (!VIEWS.includes(target)) target = 'home';
    if (target === 'adminPanel' && person.role !== 'admin') target = 'account';
  }
  VIEWS.forEach(v => { el(v).hidden = (v !== target); });
  document.querySelectorAll('#mainNav a[data-view]').forEach(a => {
    a.classList.toggle('active', a.dataset.view === target);
  });
  el('mainNav').classList.remove('open');
  el('navToggle').setAttribute('aria-expanded', 'false');
  Object.values(charts).forEach(ch => { if (ch && typeof ch.resize === 'function') ch.resize(); });
  window.scrollTo({ top: 0, behavior: 'auto' });
}

function clearAppData() {
  dataLoaded = false;
  cpCache = null;
  refCache = null;
  su2Cache = null;
  Object.keys(charts).forEach(k => {
    if (charts[k] && typeof charts[k].destroy === 'function') charts[k].destroy();
    delete charts[k];
  });
}

async function loadAppData() {
  if (!person || dataLoaded) return;
  dataLoaded = true;
  try { drawGeometry(await api('/api/geometry')); } catch (e) { el('geoStatus').textContent = `(${e.message})`; }
  try { drawFreestream(await api('/api/reference')); } catch (e) { el('freestreamBody').innerHTML = `<tr><td colspan="9">${e.message}</td></tr>`; }
  try { cpCache = await api('/api/cp'); } catch (e) { cpCache = { available: false, message: e.message }; }
  try { su2Cache = await api('/api/su2'); drawSu2Summary(su2Cache); drawSu2Detail(el('su2CaseSelect').value); } catch (e) { el('su2Summary').textContent = e.message; }
  drawCompare();
  await analyze();
}

function downloadPlot(canvasId, filename) {
  const ch = charts[canvasId];
  const canvas = el(canvasId);
  if (!ch || !canvas) return;
  const link = document.createElement('a');
  link.href = canvas.toDataURL('image/png');
  link.download = filename;
  link.click();
}

async function api(path, options = {}) {
  const response = await fetch(path, { credentials: 'same-origin', ...options });
  let data;
  try { data = await response.json(); } catch { throw Error('Invalid server response.'); }
  if (!response.ok) throw Error(data.error || `Server error ${response.status}`);
  return data;
}
function post(path, obj) {
  return api(path, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf }, body: JSON.stringify(obj) });
}
function chart(id, type, labels, datasets, xlabel, ylabel, reverse = false, extraScales = {}) {
  if (typeof Chart === 'undefined') throw Error('Chart.js unavailable. Check network connection.');
  if (charts[id]) charts[id].destroy();
  charts[id] = new Chart(el(id), {
    type, data: { labels, datasets },
    options: {
      responsive: true, maintainAspectRatio: false,
      scales: { x: { title: { display: true, text: xlabel }, ...extraScales.x }, y: { reverse, title: { display: true, text: ylabel }, ...extraScales.y } },
    },
  });
}
const line = (label, data, color) => ({ label, data, borderColor: color, backgroundColor: color, pointRadius: 0, tension: .2 });

function badgeEl(text, cls) {
  const s = document.createElement('span');
  s.className = `badge ${cls}`;
  s.textContent = text;
  return s;
}

function drawGeometry(geo) {
  const ds = [
    { label: 'Upper surface (Theory)', data: geo.upper, borderColor: '#164c78', backgroundColor: '#164c78', showLine: true, pointRadius: 0, tension: 0 },
    { label: 'Lower surface (Theory)', data: geo.lower, borderColor: '#1686cf', backgroundColor: '#1686cf', showLine: true, pointRadius: 0, tension: 0 },
  ];
  if (geo.dat_available && geo.dat_points) {
    ds.push({ label: 'data/naca0012.dat', data: geo.dat_points, borderColor: '#ec8b26', backgroundColor: '#ec8b26', showLine: false, pointRadius: 2 });
  }
  el('geoStatus').textContent = `(Theory equation; max t/c = ${geo.max_thickness_pct}% | .dat: ${geo.dat_status})`;
  chart('geometryChart', 'scatter', undefined, ds, 'x/c', 'y/c', false, { x: { type: 'linear', min: 0, max: 1 }, y: { type: 'linear', min: -0.2, max: 0.2 } });
}

function drawFreestream(ref) {
  refCache = ref;
  const tbody = el('freestreamBody');
  tbody.replaceChildren();
  for (const r of ref.freestream) {
    const tr = tbody.insertRow();
    const clText = r.cl_pg == null ? 'requires SU2' : `${r.cl_pg.toFixed(4)}${r.warning ? ` (${r.warning})` : ''}`;
    [r.mach.toFixed(2), r.velocity.toFixed(2), r.density.toFixed(4), r.q.toFixed(0),
     r.cp_crit.toFixed(4), r.pg == null ? 'requires SU2' : r.pg.toFixed(4),
     clText, r.xfoil_status, r.su2_status].forEach(v => { tr.insertCell().textContent = v; });
  }
  const projPts = ref.freestream.map(r => ({ x: r.mach, y: r.cp_crit }));
  chart('cpCritChart', 'scatter', undefined, [
    { label: 'Cp* isentropic (Theory)', data: ref.cp_crit_curve, borderColor: '#164c78', backgroundColor: '#164c78', showLine: true, pointRadius: 0 },
    { label: 'Project Machs (Theory)', data: projPts, borderColor: '#ec8b26', backgroundColor: '#ec8b26', showLine: false, pointRadius: 5 },
  ], 'Mach number', 'Critical Cp* (Theory)', true, { x: { type: 'linear', min: 0.3, max: 0.9 } });
}

function drawCp(cp, cpCrit, mach) {
  const palette = ['#164c78', '#1686cf', '#ec8b26', '#2e8b57', '#9b59b6', '#c0392b'];
  const datasets = [];
  const cpVals = [];
  if (cp && cp.available) {
    el('cpSource').textContent = `(XFOIL-based PG: ${cp.source} — ${cp.row_count} pts)`;
    el('cpMessage').textContent = `Loaded columns: ${cp.columns.join(', ')} (split at LE into upper/lower; y-axis inverted).`;
    cp.columns.forEach((col, i) => {
      const color = palette[i % palette.length];
      if (cp.upper[col] && cp.upper[col].length) {
        cp.upper[col].forEach(pt => { if (Number.isFinite(pt.y)) cpVals.push(pt.y); });
        datasets.push({ label: `${col} (upper)`, data: cp.upper[col], borderColor: color, backgroundColor: color, showLine: true, pointRadius: 0 });
      }
      if (cp.lower[col] && cp.lower[col].length) {
        cp.lower[col].forEach(pt => { if (Number.isFinite(pt.y)) cpVals.push(pt.y); });
        datasets.push({ label: `${col} (lower)`, data: cp.lower[col], borderColor: color, backgroundColor: color, borderDash: [5, 4], showLine: true, pointRadius: 0 });
      }
    });
  } else {
    el('cpSource').textContent = '(Not yet simulated)';
    el('cpMessage').textContent = cp ? cp.message : 'Not yet simulated.';
  }
  if (mach >= 0.5 && typeof cpCrit === 'number' && Number.isFinite(cpCrit)) {
    datasets.push({ label: `Cp* Theory (${cpCrit.toFixed(3)})`, data: [{ x: 0, y: cpCrit }, { x: 1, y: cpCrit }], borderColor: '#b03a2e', backgroundColor: '#b03a2e', borderDash: [6, 4], showLine: true, pointRadius: 0 });
  }
  const yScale = {};
  if (cpVals.length) {
    const lo = Math.min(...cpVals);
    const hi = Math.max(...cpVals);
    const pad = Math.max(0.05, (hi - lo) * 0.08);
    yScale.min = lo - pad;
    yScale.max = hi + pad;
  }
  chart('cpChart', 'scatter', undefined, datasets, 'x/c', 'Cp (inverted)', true, { x: { type: 'linear', min: 0, max: 1 }, y: yScale });
}

function drawSu2Summary(data) {
  const box = el('su2Summary');
  box.replaceChildren();
  for (const label of ['M080', 'M085']) {
    const c = data[label];
    const card = document.createElement('div');
    card.className = 'subcard';
    const h3 = document.createElement('h3');
    h3.textContent = `SU2 ${label} (M = ${c.mach.toFixed(2)}) `;
    h3.appendChild(badgeEl(c.status, c.status === 'Converged' ? 'ok' : c.status === 'Not converged' ? 'warn' : 'pending'));
    card.appendChild(h3);
    const p = document.createElement('p');
    if (!c.available) {
      p.className = 'status';
      p.textContent = 'Not yet simulated (missing data/su2/' + label + '/history.csv).';
    } else {
      p.innerHTML = `<strong>CL (SU2):</strong> ${c.cl.toFixed(4)} &nbsp;|&nbsp; <strong>CD (SU2):</strong> ${c.cd.toFixed(5)}<br>`
        + `<strong>log₁₀(RMS ρ) drop:</strong> ${c.residual_drop.toFixed(2)} orders (${c.iterations} iters)<br>`
        + `<strong>Tail ΔCL / ΔCD:</strong> ${c.cl_span == null ? 'n/a' : c.cl_span.toExponential(2)} / ${c.cd_span == null ? 'n/a' : c.cd_span.toExponential(2)}<br>`
        + `<strong>Files:</strong> history ✓ | surface ${c.has_surface ? '✓' : 'missing'} | volume ${c.has_volume ? '✓' : 'missing'} | contours ${c.image_count}/3`;
    }
    card.appendChild(p);
    box.appendChild(card);
  }
}

function drawSu2Detail(label) {
  const c = su2Cache && su2Cache[label];
  const contourBox = el('su2Contours');
  contourBox.replaceChildren();
  if (!c || !c.available) {
    el('su2CpStatus').textContent = '(Not yet simulated)';
    el('su2ResStatus').textContent = '(Not yet simulated)';
    chart('su2CpChart', 'scatter', undefined, [], 'x/c', 'Cp (SU2, inverted)', true, { x: { type: 'linear', min: 0, max: 1 } });
    chart('su2ResChart', 'line', [], [], 'Iteration', 'log₁₀ RMS(ρ)');
    const p = document.createElement('p');
    p.className = 'status';
    p.textContent = 'Not yet simulated.';
    contourBox.appendChild(p);
    return;
  }
  el('su2ResStatus').textContent = `(SU2 — ${c.status}, drop ${c.residual_drop.toFixed(2)} orders)`;
  chart('su2ResChart', 'line', c.history.iter.map(String),
    [line('log₁₀ RMS(ρ) (SU2)', c.history.rms_rho, '#164c78')], 'Iteration', 'log₁₀ RMS(ρ)');
  if (c.surface && (c.surface.upper.length || c.surface.lower.length)) {
    el('su2CpStatus').textContent = `(SU2 — ${c.surface.row_count} pts)`;
    const vals = [...c.surface.upper, ...c.surface.lower].map(pt => pt.y).filter(Number.isFinite);
    const lo = Math.min(...vals), hi = Math.max(...vals);
    const pad = Math.max(0.05, (hi - lo) * 0.08);
    const ds = [
      { label: 'Upper (SU2)', data: c.surface.upper, borderColor: '#164c78', backgroundColor: '#164c78', showLine: true, pointRadius: 0 },
      { label: 'Lower (SU2)', data: c.surface.lower, borderColor: '#ec8b26', backgroundColor: '#ec8b26', showLine: true, pointRadius: 0 },
      { label: `Cp* Theory (${c.cp_crit.toFixed(3)})`, data: [{ x: 0, y: c.cp_crit }, { x: 1, y: c.cp_crit }], borderColor: '#b03a2e', backgroundColor: '#b03a2e', borderDash: [6, 4], showLine: true, pointRadius: 0 },
    ];
    chart('su2CpChart', 'scatter', undefined, ds, 'x/c', 'Cp (SU2, inverted)', true,
      { x: { type: 'linear', min: 0, max: 1 }, y: { min: lo - pad, max: hi + pad } });
  } else {
    el('su2CpStatus').textContent = '(surface_flow.csv missing — Not yet simulated)';
    chart('su2CpChart', 'scatter', undefined, [], 'x/c', 'Cp (SU2, inverted)', true, { x: { type: 'linear', min: 0, max: 1 } });
  }
  const cnames = [['mach', 'Mach Contour (SU2)'], ['pressure', 'Pressure Contour (SU2)'], ['velocity', 'Velocity Contour (SU2)']];
  let shown = 0;
  for (const [k, title] of cnames) {
    if (c.images && c.images[k]) {
      shown++;
      const fig = document.createElement('figure');
      const img = document.createElement('img');
      img.src = c.images[k];
      img.alt = `${label} ${title}`;
      const cap = document.createElement('figcaption');
      cap.append(document.createTextNode(title));
      const dl = document.createElement('a');
      dl.className = 'btn-sm link-btn';
      dl.href = `${c.images[k]}?download=1`;
      dl.textContent = 'PNG';
      cap.appendChild(dl);
      fig.append(img, cap);
      contourBox.appendChild(fig);
    }
  }
  if (!shown) {
    const p = document.createElement('p');
    p.className = 'status';
    p.textContent = 'Contour PNGs not yet simulated.';
    contourBox.appendChild(p);
  }
}

function getXfoilColStats(cp, mach) {
  if (!cp || !cp.available) return null;
  const col = cp.columns.find(c => c.includes(mach.toFixed(2)) || c.includes(mach.toFixed(1)));
  if (!col) return null;
  const ys = [...(cp.upper[col] || []), ...(cp.lower[col] || [])].map(p => p.y).filter(Number.isFinite);
  if (!ys.length) return null;
  return { col, min: Math.min(...ys), max: Math.max(...ys) };
}

function drawCompare() {
  if (!refCache) return;
  const tbody = el('compareMatrixBody');
  tbody.replaceChildren();
  const labels = [];
  const clTheory = [];
  const clSu2 = [];
  const cpMinPg = [];
  const cpMinSu2 = [];
  const cpCritArr = [];

  for (const r of refCache.freestream) {
    const tr = tbody.insertRow();
    const isTransonic = r.mach >= 0.8;
    const su2Key = r.mach === 0.8 ? 'M080' : r.mach === 0.85 ? 'M085' : null;
    const su2 = su2Key && su2Cache ? su2Cache[su2Key] : null;
    const xStats = getXfoilColStats(cpCache, r.mach);

    labels.push(`M ${r.mach.toFixed(2)}`);
    cpCritArr.push(r.cp_crit);
    clTheory.push(r.cl_pg);
    clSu2.push(su2 && su2.available ? su2.cl : null);
    cpMinPg.push(!isTransonic && xStats ? xStats.min : null);
    cpMinSu2.push(su2 && su2.available && su2.surface ? Math.min(...[...su2.surface.upper, ...su2.surface.lower].map(p => p.y)) : null);

    tr.insertCell().textContent = r.mach.toFixed(2);
    tr.insertCell().textContent = isTransonic ? 'Transonic' : (r.mach > 0.64 ? 'Subsonic (> Mcr)' : 'Subsonic');

    const clCell = tr.insertCell();
    if (!isTransonic && r.cl_pg != null) {
      clCell.append(`${r.cl_pg.toFixed(4)} `, badgeEl('Theory', 'theory'));
    } else if (su2 && su2.available) {
      clCell.append(`${su2.cl.toFixed(4)} `, badgeEl('SU2', 'su2'));
    } else {
      clCell.textContent = 'Not yet simulated';
    }

    const cdCell = tr.insertCell();
    if (isTransonic && su2 && su2.available) {
      cdCell.append(`${su2.cd.toFixed(5)} `, badgeEl('SU2', 'su2'));
    } else if (isTransonic) {
      cdCell.textContent = 'Not yet simulated';
    } else {
      cdCell.textContent = 'N/A (inviscid PG)';
    }

    const pgCell = tr.insertCell();
    if (!isTransonic && r.pg != null) {
      pgCell.append(`${r.pg.toFixed(4)} `, badgeEl('Theory', 'theory'));
    } else {
      pgCell.textContent = 'requires SU2';
    }

    const cpcCell = tr.insertCell();
    cpcCell.append(`${r.cp_crit.toFixed(4)} `, badgeEl('Theory', 'theory'));

    const cpCell = tr.insertCell();
    if (!isTransonic && xStats) {
      cpCell.append(`${xStats.min.toFixed(3)} / ${xStats.max.toFixed(3)} `, badgeEl('XFOIL-based PG', 'xfoil'));
    } else if (isTransonic && su2 && su2.available && su2.surface) {
      const ys = [...su2.surface.upper, ...su2.surface.lower].map(p => p.y);
      cpCell.append(`${Math.min(...ys).toFixed(3)} / ${Math.max(...ys).toFixed(3)} `, badgeEl('SU2', 'su2'));
    } else {
      cpCell.textContent = 'Not yet simulated';
    }

    const stCell = tr.insertCell();
    if (isTransonic) {
      const st = su2 ? su2.status : 'Not yet simulated';
      stCell.appendChild(badgeEl(st, st === 'Converged' ? 'ok' : st === 'Not converged' ? 'warn' : 'pending'));
    } else {
      stCell.appendChild(badgeEl(r.warning || 'Subcritical PG', r.warning ? 'warn' : 'ok'));
    }
  }

  chart('machChart', 'bar', labels, [
    { label: 'CL (Theory / PG)', data: clTheory, backgroundColor: '#164c78' },
    { label: 'CL (SU2 Euler)', data: clSu2, backgroundColor: '#7c3aed' },
  ], 'Mach Number', 'CL');

  chart('cpMinChart', 'bar', labels, [
    { label: 'Cp min (XFOIL-based PG)', data: cpMinPg, backgroundColor: '#ec8b26' },
    { label: 'Cp min (SU2)', data: cpMinSu2, backgroundColor: '#7c3aed' },
    { label: 'Cp* (Theory)', data: cpCritArr, type: 'line', borderColor: '#b03a2e', backgroundColor: '#b03a2e', pointRadius: 4, tension: 0 },
  ], 'Mach Number', 'Cp (inverted)', true);
}

function draw(c, mach) {
  drawCp(cpCache, c.cp_crit, mach);
  chart('clChart', 'line', c.angles, [line('CL (Theory / PG)', c.cls, '#1686cf')], 'Angle of attack (°)', 'CL (Theory)');
  chart('cdChart', 'line', c.angles, [line('CD (illustrative)', c.cds, '#ec8b26')], 'Angle of attack (°)', 'CD (illustrative)');
}

function show(r) {
  el('velocity').value = r.velocity.toFixed(2);
  el('density').value = r.density.toFixed(4);
  const data = {
    clResult: fmt(r.cl, 4), clIncompressible: fmt(r.cl0, 4), clCorrected: fmt(r.cl, 4),
    pgFactor: fmt(r.pg, 4), cdResult: fmt(r.cd, 5), ldResult: fmt(r.ld, 2), qResult: `${r.q.toFixed(0)} Pa`,
    liftResult: fmt(r.lift, 2, ' N/m'), dragResult: fmt(r.drag, 2, ' N/m'),
  };
  Object.entries(data).forEach(([id, v]) => { el(id).textContent = v; });
}

async function analyze() {
  try {
    status('Calculating...');
    const data = await post('/api/analyze', inputs());
    show(data.results);
    draw(data.curves, data.results.mach);
    const warns = data.results.warnings || [];
    status(warns.length ? warns.join(' ') : 'Theory (PG) complete. Drag is illustrative only.');
  } catch (error) { status(error.message); }
}

function setLoginBy(method) {
  loginBy = method === 'email' ? 'email' : 'username';
  const useEmail = loginBy === 'email';
  el('tabLoginUsername').classList.toggle('active', !useEmail);
  el('tabLoginUsername').setAttribute('aria-selected', String(!useEmail));
  el('tabLoginEmail').classList.toggle('active', useEmail);
  el('tabLoginEmail').setAttribute('aria-selected', String(useEmail));
  if (authMode === 'login') {
    el('usernameGroup').hidden = useEmail;
    el('emailGroup').hidden = !useEmail;
    el('usernameHint').hidden = true;
    el('emailHint').hidden = true;
  }
  authStatus('');
}

function setAuthMode(mode) {
  authMode = mode === 'register' ? 'register' : 'login';
  const isReg = authMode === 'register';
  el('tabLogin').classList.toggle('active', !isReg);
  el('tabLogin').setAttribute('aria-selected', String(!isReg));
  el('tabRegister').classList.toggle('active', isReg);
  el('tabRegister').setAttribute('aria-selected', String(isReg));
  el('accountTitle').textContent = isReg ? 'Create a new account' : 'Sign in to your account';
  el('authSubmitBtn').textContent = isReg ? 'Create account' : 'Log in';
  el('loginMethodGroup').hidden = isReg;
  if (isReg) {
    el('usernameGroup').hidden = false;
    el('emailGroup').hidden = false;
    el('usernameHint').hidden = false;
    el('emailHint').hidden = false;
  } else {
    setLoginBy(loginBy);
  }
  el('passwordHint').hidden = !isReg;
  el('confirmPwGroup').hidden = !isReg;
  el('password').autocomplete = isReg ? 'new-password' : 'current-password';
  el('authNote').replaceChildren(
    document.createTextNode(isReg ? 'Already have an account? ' : 'Rate limited for security. Don’t have an account? '),
    Object.assign(document.createElement('button'), {
      type: 'button', className: 'link-inline', id: 'switchAuthModeBtn',
      textContent: isReg ? 'Sign in' : 'Create one',
    }),
    document.createTextNode('.'),
  );
  el('switchAuthModeBtn').addEventListener('click', () => setAuthMode(isReg ? 'login' : 'register'));
  el('confirmPassword').value = '';
  authStatus('');
}

async function updateSession(info) {
  person = info.user; csrf = info.csrf;
  const signedIn = Boolean(person);
  const admin = Boolean(person && person.role === 'admin');
  el('mainNav').hidden = !signedIn;
  el('navToggle').hidden = !signedIn;
  el('authSignedOut').hidden = signedIn;
  el('authSignedIn').hidden = !signedIn;
  if (signedIn) {
    el('profileAvatar').textContent = person.username.charAt(0).toUpperCase();
    el('profileName').textContent = person.username;
    el('loggedInAs').textContent = person.email
      ? `${person.email} · Saved cases are private to this account.`
      : 'Signed in. Your saved cases are private to this account.';
    el('profileRole').textContent = person.role;
    el('profileRole').className = `badge ${admin ? 'su2' : 'theory'}`;
  } else {
    clearAppData();
  }
  el('adminNav').hidden = !admin;
  el('adminShortcutBtn').hidden = !admin;
  await loadCases();
  if (admin) await loadAdmin();
}

async function loadCases() {
  const tbody = el('comparisonBody'); tbody.replaceChildren();
  if (!person) { const tr = tbody.insertRow(); const td = tr.insertCell(); td.colSpan = 9; td.textContent = 'Log in to view your saved cases.'; return; }
  try {
    const records = await api('/api/cases');
    if (!records.length) { const tr = tbody.insertRow(); const td = tr.insertCell(); td.colSpan = 9; td.textContent = 'No saved cases.'; return; }
    for (const r of records) {
      const tr = tbody.insertRow();
      [r.id, r.alpha.toFixed(1), r.velocity.toFixed(2), r.reynolds.toFixed(0), r.mach.toFixed(2), fmt(r.cl, 4), fmt(r.cd, 5), fmt(r.ld, 2)].forEach(v => { tr.insertCell().textContent = v; });
      const button = document.createElement('button'); button.type = 'button'; button.className = 'delete'; button.textContent = 'Delete';
      button.addEventListener('click', async () => { try { await api(`/api/cases/${r.id}`, { method: 'DELETE', headers: { 'X-CSRF-Token': csrf } }); await loadCases(); status(`Deleted case ${r.id}.`); } catch (e) { status(e.message); } });
      tr.insertCell().appendChild(button);
    }
  } catch (e) { status(e.message); }
}

async function loadAdmin() {
  try {
    const data = await api('/api/admin/overview');
    el('adminCount').textContent = `${data.users.length} recent accounts | ${data.case_count} saved cases overall`;
    const userBox = el('adminUsers'); userBox.replaceChildren();
    for (const u of data.users) { const row = document.createElement('div'); row.textContent = `#${u.id} ${u.username}${u.email ? ` <${u.email}>` : ''} (${u.role})`; userBox.appendChild(row); }
    const caseBox = el('adminCases'); caseBox.replaceChildren();
    for (const c of data.cases) {
      const row = document.createElement('div'); row.append(document.createTextNode(`#${c.id} | ${c.username} | AoA ${c.alpha}° | Mach ${c.mach}`));
      const remove = document.createElement('button'); remove.className = 'delete'; remove.type = 'button'; remove.textContent = 'Delete case';
      remove.addEventListener('click', async () => { if (!confirm(`Delete case #${c.id}?`)) return;
        try { await api(`/api/admin/cases/${c.id}`, { method: 'DELETE', headers: { 'X-CSRF-Token': csrf } }); await loadAdmin(); await loadCases(); } catch (e) { authStatus(e.message, 'error'); } });
      row.append(remove); caseBox.appendChild(row);
    }
  } catch (e) { authStatus(e.message, 'error'); }
}

el('navToggle').addEventListener('click', () => {
  const open = el('mainNav').classList.toggle('open');
  el('navToggle').setAttribute('aria-expanded', String(open));
});
window.addEventListener('hashchange', () => showView(window.location.hash));
document.querySelectorAll('[data-dl-plot]').forEach(btn => {
  btn.addEventListener('click', () => downloadPlot(btn.dataset.dlPlot, btn.dataset.dlName));
});
el('inputForm').addEventListener('submit', e => { e.preventDefault(); analyze(); });
el('compareBtn').addEventListener('click', async () => {
  if (!person) { status('Please log in on Account to save analysis results.'); window.location.hash = '#account'; return; }
  try { const r = await post('/api/cases', inputs()); await loadCases(); if (person.role === 'admin') await loadAdmin(); status(`Saved case #${r.id}.`); } catch (e) { status(e.message); }
});
el('downloadBtn').addEventListener('click', () => { if (!person) { status('Log in to download your saved cases.'); return; } window.location.href = '/api/export'; });
document.querySelectorAll('[data-auth-mode]').forEach(btn => {
  btn.addEventListener('click', () => setAuthMode(btn.dataset.authMode));
});
document.querySelectorAll('[data-login-by]').forEach(btn => {
  btn.addEventListener('click', () => setLoginBy(btn.dataset.loginBy));
});
el('switchAuthModeBtn').addEventListener('click', () => setAuthMode(authMode === 'login' ? 'register' : 'login'));
el('togglePw').addEventListener('click', () => {
  const pw = el('password');
  const showPw = pw.type === 'password';
  pw.type = showPw ? 'text' : 'password';
  el('confirmPassword').type = showPw ? 'text' : 'password';
  el('togglePw').textContent = showPw ? 'Hide' : 'Show';
  el('togglePw').setAttribute('aria-pressed', String(showPw));
  el('togglePw').setAttribute('aria-label', showPw ? 'Hide password' : 'Show password');
});
el('authForm').addEventListener('submit', async e => {
  e.preventDefault();
  const username = el('username').value.trim().toLowerCase();
  const email = el('email').value.trim().toLowerCase();
  const password = el('password').value;
  const isReg = authMode === 'register';
  let payload;
  if (isReg) {
    if (!/^[a-z0-9_]{3,30}$/.test(username)) {
      authStatus('Username must be 3–30 lowercase letters, numbers, or underscores.', 'error');
      el('username').focus();
      return;
    }
    if (email && (email.length > 254 || !EMAIL_RE.test(email))) {
      authStatus('Please enter a valid Email ID.', 'error');
      el('email').focus();
      return;
    }
    payload = { username, email, password };
  } else if (loginBy === 'email') {
    if (!email || email.length > 254 || !EMAIL_RE.test(email)) {
      authStatus('Please enter a valid Email ID.', 'error');
      el('email').focus();
      return;
    }
    payload = { login_by: 'email', email, password };
  } else {
    if (!/^[a-z0-9_]{3,30}$/.test(username)) {
      authStatus('Username must be 3–30 lowercase letters, numbers, or underscores.', 'error');
      el('username').focus();
      return;
    }
    payload = { login_by: 'username', username, password };
  }
  if (password.length < 12 || password.length > 128) {
    authStatus('Password must be 12–128 characters.', 'error');
    el('password').focus();
    return;
  }
  if (isReg && password !== el('confirmPassword').value) {
    authStatus('Passwords do not match.', 'error');
    el('confirmPassword').focus();
    return;
  }
  const btn = el('authSubmitBtn');
  btn.disabled = true;
  btn.textContent = isReg ? 'Creating account...' : 'Signing in...';
  authStatus('');
  try {
    if (!csrf) {
      const s = await api('/api/session');
      csrf = s.csrf;
    }
    const res = await post(isReg ? '/api/register' : '/api/login', payload);
    await updateSession(res);
    el('password').value = '';
    el('confirmPassword').value = '';
    authStatus(isReg ? 'Account created. You can now save results.' : 'Successfully signed in.', 'success');
    showView('#home');
    await loadAppData();
  } catch (error) {
    authStatus(error.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = authMode === 'register' ? 'Create account' : 'Log in';
  }
});
el('logoutBtn').addEventListener('click', async () => {
  try {
    await post('/api/logout', {});
    await updateSession(await api('/api/session'));
    setAuthMode('login');
    authStatus('Signed out.', 'info');
    window.location.hash = '#account';
    showView('#account');
  } catch (e) { authStatus(e.message, 'error'); }
});

(async () => {
  el('su2CaseSelect').addEventListener('change', () => drawSu2Detail(el('su2CaseSelect').value));
  try { await updateSession(await api('/api/session')); } catch (e) { authStatus(e.message, 'error'); }
  if (person) {
    showView(window.location.hash && window.location.hash !== '#account' ? window.location.hash : '#home');
    await loadAppData();
  } else {
    showView('#account');
  }
})();
